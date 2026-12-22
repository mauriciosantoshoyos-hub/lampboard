// Package runner runs Run Command Actions, stops them when they take too long,
// and cleans up after a crash.
package runner

import (
	"context"
	"encoding/json"
	"errors"
	"os"
	"os/exec"
	"path/filepath"
	"runtime"
	"sync"
	"syscall"
	"time"

	"lampboard/internal/logs"
	"lampboard/internal/platform"
)

// marker is set in every command's environment, so that a leftover process
// group can be told apart from an unrelated one that got the same number.
const marker = "LAMPBOARD_COMMAND"

// grace is how long a process group gets between SIGTERM and SIGKILL.
const grace = 2 * time.Second

// record is one command in progress, as saved in commands.json.
type record struct {
	PGID      int    `json:"pgid"`
	StartTime string `json:"start_time"`
}

// Runner keeps track of the commands in progress.
type Runner struct {
	mu      sync.Mutex
	file    string
	home    string
	timeout time.Duration
	running map[int]record
}

// New returns a Runner that keeps commands.json in folder and starts commands in home.
func New(folder, home string, timeout time.Duration) *Runner {
	return &Runner{file: filepath.Join(folder, "commands.json"), home: home, timeout: timeout, running: map[int]record{}}
}

// Run runs a command with /bin/sh and waits for it. When ctx ends or time runs
// out, its whole process group is stopped.
func (r *Runner) Run(ctx context.Context, command string) platform.Result {
	done := make(chan platform.Result, 1)
	go func() {
		// The kernel sends PR_SET_PDEATHSIG when the thread that started the
		// child ends, so this goroutine keeps its thread until the command is over.
		runtime.LockOSThread()
		defer runtime.UnlockOSThread()
		done <- r.run(ctx, command)
	}()
	return <-done
}

func (r *Runner) run(ctx context.Context, command string) platform.Result {
	cmd := exec.Command("/bin/sh", "-c", command)
	cmd.Dir = r.home
	cmd.Env = append(os.Environ(), marker+"=1")
	cmd.SysProcAttr = groupAttributes() // stdin, stdout and stderr stay nil, which is /dev/null
	if err := cmd.Start(); err != nil {
		return platform.Fail("spawn_failed")
	}
	pgid := cmd.Process.Pid
	r.add(pgid)
	defer r.remove(pgid)

	finished := make(chan struct{})
	timedOut := make(chan bool, 1)
	go func() {
		timer := time.NewTimer(r.timeout)
		defer timer.Stop()
		select {
		case <-finished:
			timedOut <- false
		case <-ctx.Done():
			stopGroup(pgid, finished)
			timedOut <- false
		case <-timer.C:
			stopGroup(pgid, finished)
			timedOut <- true
		}
	}()
	err := cmd.Wait()
	close(finished)
	if <-timedOut {
		return platform.Fail("timeout")
	}
	return result(err)
}

func result(err error) platform.Result {
	var exit *exec.ExitError
	switch {
	case err == nil:
		return platform.OK
	case errors.As(err, &exit):
		code := exit.ExitCode()
		if status, ok := exit.Sys().(syscall.WaitStatus); ok && status.Signaled() {
			code = 128 + int(status.Signal()) // the way a shell reports it
		}
		return platform.Result{Kind: "exit_status", Code: code}
	}
	return platform.Fail(logs.ErrorKind(err))
}

// stopGroup sends SIGTERM to a process group, then SIGKILL if anything is left
// after the grace period. leader closes when the group's first process is gone.
func stopGroup(pgid int, leader <-chan struct{}) {
	signalGroup(pgid, syscall.SIGTERM)
	deadline := time.After(grace)
	for {
		select {
		case <-deadline:
			signalGroup(pgid, syscall.SIGKILL)
			return
		case <-time.After(20 * time.Millisecond):
			if !groupAlive(pgid) {
				return
			}
		case <-leader:
			leader = nil // the rest of the group may still be there
		}
	}
}

// signalGroup sends a signal to a process group. It fails only if the group is
// already gone, which is what was wanted.
func signalGroup(pgid int, s syscall.Signal) { _ = syscall.Kill(-pgid, s) }

func (r *Runner) add(pgid int) {
	r.mu.Lock()
	defer r.mu.Unlock()
	r.running[pgid] = record{PGID: pgid, StartTime: startTime(pgid)}
	r.save()
}

func (r *Runner) remove(pgid int) {
	r.mu.Lock()
	defer r.mu.Unlock()
	delete(r.running, pgid)
	r.save()
}

// save writes commands.json. A failure only means that a crash right now would
// leave a command running, so it isn't worth stopping the command for.
func (r *Runner) save() {
	list := []record{}
	for _, c := range r.running {
		list = append(list, c)
	}
	data, err := json.Marshal(list)
	if err != nil {
		return // plain data always encodes
	}
	temporary := r.file + ".tmp"
	if os.MkdirAll(filepath.Dir(r.file), 0o700) == nil && os.WriteFile(temporary, data, 0o600) == nil {
		_ = os.Rename(temporary, r.file)
	}
}

// CleanUp stops commands that a crashed Daemon left behind. It returns once
// they're gone or killed.
func (r *Runner) CleanUp() {
	data, err := os.ReadFile(r.file)
	if err != nil {
		return // no file means nothing was running
	}
	var left []record
	if json.Unmarshal(data, &left) != nil {
		left = nil
	}
	var wait sync.WaitGroup
	for _, c := range left {
		if c.PGID <= 1 || !stillOurs(c) {
			continue
		}
		wait.Add(1)
		go func(pgid int) {
			defer wait.Done()
			stopGroup(pgid, nil)
		}(c.PGID)
	}
	wait.Wait()
	r.mu.Lock()
	defer r.mu.Unlock()
	r.save()
}

// stillOurs reports whether a saved process group is the one that was started.
// If its first process is still there, the start times have to match. If only
// its children are left, one of them has to carry the marker.
func stillOurs(c record) bool {
	if !groupAlive(c.PGID) {
		return false
	}
	if now := startTime(c.PGID); now != "" {
		return now == c.StartTime
	}
	return groupMarked(c.PGID)
}
