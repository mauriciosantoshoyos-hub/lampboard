package main

import (
	"flag"
	"fmt"
	"path/filepath"
	"runtime"
	"time"

	"lampboard/internal/config"
	"lampboard/internal/platform"
	"lampboard/internal/platform/darwin"
	"lampboard/internal/throttle"
	"lampboard/shared"
)

const isMac = true

var loginItem = flag.String("login-item", "", "start at login: on, off or status")

// The Mac's main loop has to be on the main thread, so main never leaves it.
func init() { runtime.LockOSThread() }

// onMainThread runs the Daemon beside the Mac's main loop. "--login-item" is for
// the Editor: only the main app may register itself to start at login.
func onMainThread(run func() int) {
	if *loginItem != "" {
		fmt.Println(darwin.LoginItem(*loginItem))
		return
	}
	darwin.RunMain(run)
}

func newPlatform(rules config.Rules, home, _, _ string) (platform.Platform, error) {
	return darwin.New(darwin.Options{Prefixes: rules.Layout.Ports["mac"], Home: home, Files: shared.Files})
}

// alreadyRunning opens the Editor, because someone opened Lampboard.app again.
func alreadyRunning(l loaded) { l.platform.StartEditor() }

// tooManyStarts applies the restart throttle, which launchd doesn't have.
func tooManyStarts(folder string) bool {
	return !throttle.Allow(filepath.Join(folder, "starts.json"), time.Now())
}

// started opens the Editor for First-Launch Setup. The Editor closes again by
// itself if setup is done.
func started(l loaded) { l.platform.StartEditor("--setup-if-needed") }
