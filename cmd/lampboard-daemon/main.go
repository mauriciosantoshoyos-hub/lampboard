// Command lampboard-daemon is Lampboard's background program. It reads the
// controller, runs Actions and lights the Pads. It stays in the foreground, so
// whatever starts it can watch it.
package main

import (
	"flag"
	"fmt"
	"os"
	"os/signal"
	"syscall"

	"lampboard/internal/config"
	"lampboard/internal/core"
	"lampboard/internal/paths"
	"lampboard/internal/platform"
	"lampboard/internal/shell"
	"lampboard/shared"
)

// version is set by the build.
var version = "0.1.0"

const controllerID = "apc-mini-mk2"

func main() {
	showVersion := flag.Bool("version", false, "print the version and exit")
	simulate := flag.String("simulate", "", "use a pretend controller on this Unix socket instead of a real one")
	flag.Parse()
	if *showVersion {
		fmt.Println("lampboard-daemon", version)
		return
	}
	signal.Ignore(syscall.SIGPIPE) // a closed pipe must never end the Daemon
	onMainThread(func() int { return run(*simulate) })
}

// run starts the Daemon and returns its exit code. 0 means "don't restart me";
// only a crash or a broken build gives anything else.
func run(simulate string) int {
	home, err := os.UserHomeDir()
	if err != nil {
		return stopEarly("there's no home folder")
	}
	where := paths.For(isMac, home, os.Getuid(), os.Getenv)
	options, env, err := load(simulate, home)
	if err != nil {
		fmt.Fprintln(os.Stderr, "lampboard-daemon: this build is broken:", err)
		return 1
	}
	early := func(level, event, why string) int {
		shell.LogOnce(where, options.rules, level, event, "Stopping, because "+why)
		return stopEarly(why)
	}
	if err := shell.SafeFolder(where.Runtime); err != nil {
		return early("error", "link.unsafe_folder", "the socket folder can't be used safely")
	}
	lock, ok, err := shell.TakeLock(where.DaemonLock())
	if err != nil {
		return early("error", "daemon.lock_failed", "the lock file can't be opened")
	}
	if !ok {
		alreadyRunning(options)
		return early("info", "daemon.already_running", "another Daemon is already running")
	}
	defer lock.Close()
	if tooManyStarts(where.Config) {
		return early("warn", "daemon.restart_limit", "it was restarted too often")
	}
	clean := takeMark(lock)
	d := shell.New(shell.Options{Paths: where, Rules: options.rules, Env: env, Platform: options.platform, Home: home, Clean: clean})
	signals := make(chan os.Signal, 2)
	signal.Notify(signals, syscall.SIGTERM, syscall.SIGINT)
	go func() { d.Stop((<-signals).String()) }()
	started(options)
	if err := d.Run(); err != nil {
		fmt.Fprintln(os.Stderr, "lampboard-daemon:", err)
		return 1
	}
	clearMark(lock)
	return 0
}

func stopEarly(why string) int {
	fmt.Fprintln(os.Stderr, "lampboard-daemon: stopping, because", why)
	return 0
}

type loaded struct {
	rules    config.Rules
	platform platform.Platform
}

func load(simulate, home string) (loaded, core.Env, error) {
	rules, err := config.LoadRules(shared.Files, controllerID)
	if err != nil {
		return loaded{}, core.Env{}, err
	}
	system := "linux"
	if isMac {
		system = "mac"
	}
	translations, err := config.LoadTranslations(shared.Files, system)
	if err != nil {
		return loaded{}, core.Env{}, err
	}
	names, err := config.LoadShortcutNames(shared.Files, system)
	if err != nil {
		return loaded{}, core.Env{}, err
	}
	startedBy := os.Getenv("LAMPBOARD_STARTED_BY")
	if startedBy != "launchd" && startedBy != "systemd" && startedBy != "shepherd" {
		startedBy = "none"
	}
	made, err := newPlatform(rules, home, startedBy, simulate)
	if err != nil {
		return loaded{}, core.Env{}, err
	}
	env := core.Env{Layout: rules.Layout, Table: rules.Table, Mac: isMac, Builtin: translations, Shortcuts: names, StartedBy: startedBy}
	return loaded{rules, made}, env, nil
}

// takeMark writes a mark in the lock file that a clean stop removes. It reports
// whether the last run removed its own.
func takeMark(lock *os.File) (clean bool) {
	info, err := lock.Stat()
	clean = err != nil || info.Size() == 0
	_, _ = lock.WriteAt([]byte("running\n"), 0) // without it, the next start just can't tell
	return clean
}

func clearMark(lock *os.File) { _ = lock.Truncate(0) } // a failure only makes the next start log a restart
