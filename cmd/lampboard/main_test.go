//go:build linux

package main

import (
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"testing"
)

// TestTheRealDaemon starts, restarts and stops the real program, with its own
// home folder and no service manager.
func TestTheRealDaemon(t *testing.T) {
	bin, home := t.TempDir(), t.TempDir()
	if out, err := exec.Command("go", "build", "-o", bin+"/", "lampboard/cmd/lampboard", "lampboard/cmd/lampboard-daemon").CombinedOutput(); err != nil {
		t.Skipf("the programs can't be built here: %s", out)
	}
	run := func(argument string) (string, int) {
		command := exec.Command(filepath.Join(bin, "lampboard"), strings.Fields(argument)...)
		command.Env = []string{"HOME=" + home, "XDG_RUNTIME_DIR=" + home, "PATH=/none"}
		out, _ := command.CombinedOutput()
		return strings.TrimSpace(string(out)), command.ProcessState.ExitCode()
	}
	t.Cleanup(func() { run("stop") })
	mark := func() string {
		log, err := os.ReadFile(filepath.Join(home, ".local/state/lampboard/daemon.log"))
		if err != nil {
			t.Fatal(err)
		}
		return strings.Repeat("start ", strings.Count(string(log), `"daemon.start"`)) + strings.Repeat("stop ", strings.Count(string(log), `"daemon.stop"`))
	}
	for _, c := range []struct {
		argument, want string
		code           int
		log            string
	}{
		{"status", notRunning, 1, ""},
		{"stop", notRunning, 0, ""},
		{"start", "Started. Status: ", 0, "start "},
		{"start", "It's already running.", 0, "start "},
		{"status", "", 0, "start "},
		{"restart", "Started. Status: ", 0, "start start stop "},
		{"reload", "Rejected: Config file missing", 1, "start start stop "},
		{"stop", "Stopped.", 0, "start start stop stop "},
		{"restart", "Started. Status: ", 0, "start start start stop stop "},
		{"nonsense", "usage: lampboard", 2, ""},
		{"reset", "lampboard-editor isn't installed", 1, ""},
		{"reset --yes nonsense", "usage: lampboard", 2, ""},
		{"--help", "usage: lampboard", 0, ""},
	} {
		got, code := run(c.argument)
		if !strings.HasPrefix(got, c.want) || code != c.code {
			t.Errorf("%s: %q, exit code %d; want %q, %d", c.argument, got, code, c.want, c.code)
		}
		if c.log != "" && mark() != c.log {
			t.Errorf("%s: the log has %q, want %q", c.argument, mark(), c.log)
		}
	}
}
