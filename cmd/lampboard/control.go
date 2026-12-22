package main

import (
	"errors"
	"net"
	"os"
	"os/exec"
	"path/filepath"
	"syscall"
	"time"

	"lampboard/internal/paths"
)

const (
	stopTime   = 5 * time.Second // the Daemon needs about 2 seconds at most
	startTime  = 5 * time.Second
	settleTime = 3 * time.Second // finding the controller takes a moment
	step       = 50 * time.Millisecond
)

// place is where this user's Lampboard is. daemon is the Daemon's program, or "".
type place struct {
	paths.Paths
	daemon string
}

// manager is a service manager that looks after the Daemon.
type manager struct{ start, stop [][]string }

// findDaemon returns the Daemon that was installed with this command, so that a
// restart after an update gives the new one, or else the one on the PATH.
func findDaemon() string {
	const name = "lampboard-daemon"
	if own, err := os.Executable(); err == nil {
		if own, err = filepath.EvalSymlinks(own); err == nil {
			beside := filepath.Join(filepath.Dir(own), name)
			if info, err := os.Stat(beside); err == nil && info.Mode().IsRegular() {
				return beside
			}
		}
	}
	found, err := exec.LookPath(name)
	if err != nil {
		return ""
	}
	return found
}

func works(command ...string) bool { return exec.Command(command[0], command[1:]...).Run() == nil }

// findManager returns the service manager that has a Lampboard service, if any.
func findManager() (manager, bool) {
	const unit = "lampboard.service"
	switch {
	case works("herd", "status", "lampboard"):
		return manager{
			start: [][]string{{"herd", "enable", "lampboard"}, {"herd", "start", "lampboard"}},
			stop:  [][]string{{"herd", "stop", "lampboard"}},
		}, true
	case works("systemctl", "--user", "cat", unit):
		return manager{
			start: [][]string{{"systemctl", "--user", "reset-failed", unit}, {"systemctl", "--user", "start", unit}},
			stop:  [][]string{{"systemctl", "--user", "stop", unit}},
		}, true
	}
	return manager{}, false
}

// all runs commands in order and reports whether the last one worked.
func all(list [][]string) bool {
	ok := false
	for _, command := range list {
		ok = works(command...)
	}
	return ok
}

// waitFor checks a condition until it's true or the time is up.
func waitFor(limit time.Duration, condition func() bool) bool {
	for end := time.Now().Add(limit); !condition(); time.Sleep(step) {
		if time.Now().After(end) {
			return false
		}
	}
	return true
}

// stopped reports whether no Daemon holds the lock. That lock goes with the
// process, however it ends.
func stopped(p place) bool {
	lock, err := os.Open(p.DaemonLock())
	if err != nil {
		return errors.Is(err, os.ErrNotExist)
	}
	defer lock.Close()
	return syscall.Flock(int(lock.Fd()), syscall.LOCK_SH|syscall.LOCK_NB) == nil
}

func start(p place) (string, bool) {
	if !stopped(p) {
		text, _ := status(p)
		return "It's already running. Status: " + text, true
	}
	if service, ok := findManager(); ok {
		if !all(service.start) {
			return "The service manager couldn't start the Daemon.", false
		}
	} else if text := launch(p.daemon); text != "" {
		return text, false
	}
	if !waitFor(startTime, func() bool { _, _, ok := state(p); return ok }) {
		return "The Daemon didn't start. Its log is in " + p.Logs + ".", false
	}
	waitFor(settleTime, func() bool { _, healthy, _ := state(p); return healthy })
	text, ok := status(p)
	return "Started. Status: " + text, ok
}

func stop(p place) (string, bool) {
	if stopped(p) {
		return notRunning, true
	}
	if service, ok := findManager(); ok {
		all(service.stop) // it may have been started by hand instead, so what counts is whether it's gone
	}
	if !stopped(p) {
		if err := terminate(p.Socket()); err != nil {
			return "The Daemon couldn't be stopped, because it isn't answering.", false
		}
	}
	if !waitFor(stopTime, func() bool { return stopped(p) }) {
		return "The Daemon is still running.", false
	}
	return "Stopped.", true
}

func restart(p place) (string, bool) {
	if text, ok := stop(p); !ok {
		return text, false
	}
	return start(p)
}

// terminate asks the Daemon behind a socket to end. The system says which
// process that is, so no other can be hit.
func terminate(socket string) error {
	pid, err := daemonPID(socket)
	if err != nil {
		return err
	}
	return syscall.Kill(pid, syscall.SIGTERM)
}

// daemonPID returns the process behind a socket.
func daemonPID(socket string) (int, error) {
	conn, err := net.Dial("unix", socket)
	if err != nil {
		return 0, err
	}
	defer conn.Close()
	raw, err := conn.(*net.UnixConn).SyscallConn()
	if err != nil {
		return 0, err
	}
	var pid int
	var failed error
	if err := raw.Control(func(fd uintptr) { pid, failed = peerPID(int(fd)) }); err != nil {
		return 0, err
	}
	if failed != nil {
		return 0, failed
	}
	if pid <= 1 { // to kill, 0 and -1 mean whole groups of processes
		return 0, errors.New("no process")
	}
	return pid, nil
}
