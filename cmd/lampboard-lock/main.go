//go:build linux

// Command lampboard-lock locks the screen with i3lock and tells logind about it,
// so Lampboard knows. Run it as: xss-lock -- lampboard-lock
package main

import (
	"context"
	"fmt"
	"os"
	"os/exec"
	"os/signal"
	"syscall"
	"time"

	"github.com/godbus/dbus/v5"

	"lampboard/internal/platform/linux"
)

func main() { os.Exit(run(os.Args[1:])) }

// run locks the screen and waits for it to be unlocked. extra goes to i3lock.
func run(extra []string) int {
	signals := make(chan os.Signal, 4)
	signal.Notify(signals, syscall.SIGTERM, syscall.SIGINT, syscall.SIGHUP)
	hint := connect()
	locker := exec.Command("i3lock", append([]string{"-n"}, extra...)...)
	locker.Stdout, locker.Stderr = os.Stdout, os.Stderr
	hint(true)
	defer hint(false)
	if err := locker.Start(); err != nil {
		fmt.Fprintln(os.Stderr, "lampboard-lock: i3lock couldn't be started")
		return 1
	}
	finished := make(chan error, 1)
	go func() { finished <- locker.Wait() }()
	select {
	case err := <-finished:
		if err != nil {
			return 1
		}
		return 0
	case <-signals:
		// The hint is about to say "unlocked", so the locker has to go too.
		_ = locker.Process.Signal(syscall.SIGTERM)
		<-finished
		return 0
	}
}

// connect returns a function that sets the session's LockedHint. If there's no
// logind session, it does nothing: the screen still has to lock.
func connect() func(locked bool) {
	conn, err := dbus.ConnectSystemBus()
	if err != nil {
		fmt.Fprintln(os.Stderr, "lampboard-lock: there's no system bus, so Lampboard won't know the screen is locked")
		return func(bool) {}
	}
	session := linux.SessionPath(conn)
	if session == "" {
		fmt.Fprintln(os.Stderr, "lampboard-lock: there's no login session, so Lampboard won't know the screen is locked")
		return func(bool) {}
	}
	return func(locked bool) {
		// A stuck logind must not keep the screen from locking.
		limit, cancel := context.WithTimeout(context.Background(), time.Second)
		defer cancel()
		err := conn.Object("org.freedesktop.login1", session).CallWithContext(limit, "org.freedesktop.login1.Session.SetLockedHint", 0, locked).Err
		if err != nil {
			fmt.Fprintln(os.Stderr, "lampboard-lock: logind didn't take the lock hint")
		}
	}
}
