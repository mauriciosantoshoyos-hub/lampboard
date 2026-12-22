package main

import (
	"os"

	"lampboard/internal/config"
	"lampboard/internal/platform"
	"lampboard/internal/platform/linux"
	"lampboard/internal/simmidi"
)

const isMac = false

// onMainThread runs the Daemon and exits with its code. Linux doesn't mind which thread.
func onMainThread(run func() int) { os.Exit(run()) }

func newPlatform(rules config.Rules, home, startedBy, simulate string) (platform.Platform, error) {
	o := linux.Options{Table: rules.Table, Prefixes: rules.Layout.Ports["linux"], Home: home, StartedBy: startedBy}
	if simulate != "" {
		o.Controller = func(events func() platform.Events) linux.Controller { return simmidi.New(simulate, events) }
	}
	return linux.New(o), nil
}

// alreadyRunning does nothing: on Linux nobody opens the Daemon by hand.
func alreadyRunning(loaded) {}

// tooManyStarts is the service manager's job on Linux.
func tooManyStarts(string) bool { return false }

func started(loaded) {}
