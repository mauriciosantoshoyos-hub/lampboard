//go:build linux

package main

import (
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"testing"
)

const smallSetup = `{"schema":1,"controller":"apc-mini-mk2","layers":[{"id":"default","mappings":[
{"control":"pad-8-1","color":"sky","action":{"type":"send_shortcut","name":"Copy","keys":"C-c"}}]}]}`

// TestDoctor runs the real programs with a pretend controller, so it also covers
// the Daemon's MIDI code.
func TestDoctor(t *testing.T) {
	bin, home := t.TempDir(), t.TempDir()
	fake, log := filepath.Join(bin, "fakeseq.so"), filepath.Join(home, "seq.log")
	for _, command := range [][]string{
		{"gcc", "-shared", "-fPIC", "-o", fake, "testdata/fakeseq.c", "-ldl", "-lpthread"},
		{"go", "build", "-o", bin + "/", "lampboard/cmd/lampboard", "lampboard/cmd/lampboard-daemon"},
	} {
		if out, err := exec.Command(command[0], command[1:]...).CombinedOutput(); err != nil {
			t.Skipf("%s can't build here: %s", command[0], out)
		}
	}
	run := func(argument, answers string, more ...string) string {
		command := exec.Command(filepath.Join(bin, "lampboard"), argument)
		command.Env = append([]string{"HOME=" + home, "XDG_RUNTIME_DIR=" + home, "PATH=/none", "FAKESEQ_LOG=" + log}, more...)
		command.Stdin = strings.NewReader(answers)
		out, _ := command.CombinedOutput() // the exit code follows from the text
		return string(out)
	}
	with := "LD_PRELOAD=" + fake
	t.Cleanup(func() { run("stop", "") })
	check := func(name, got string, want ...string) {
		t.Helper()
		for _, w := range want {
			if !strings.Contains(got, w) {
				t.Errorf("%s: there's no %q in:\n%s", name, w, got)
			}
		}
	}

	check("no setup, and lights that work", run("doctor", "y\n", with),
		"No setup is saved yet", "The Daemon isn't running", `as "APC mini mk2 Control"`,
		"The lights work", "That was pad-1-1", "2 of the checks found a problem")
	if got := run("doctor", "y\ny\n", with); !strings.Contains(got, "The shades work") {
		t.Errorf("with shades:\n%s", got)
	}
	check("no shades", run("doctor", "y\nn\ny\n", with), "Shades don't show on this controller")
	check("dark after shades", run("doctor", "y\nn\nn\n", with), "stopped lighting up after the message for shades")
	check("nobody there", run("doctor", "", with), "weren't checked")

	config := filepath.Join(home, ".config/lampboard/apc-mini-mk2.json")
	if err := os.MkdirAll(filepath.Dir(config), 0o700); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(config, []byte(smallSetup), 0o600); err != nil {
		t.Fatal(err)
	}
	if err := os.Remove(log); err != nil {
		t.Fatal(err)
	}
	run("start", "", with)
	sent, err := os.ReadFile(log)
	if err != nil {
		t.Fatal(err)
	}
	check("what the Daemon sends", string(sent), "36:0 -> 128:0", "129:0 -> 36:0", "ch 6 note 0 vel 36", "ch 6 note 56 vel 0")

	if strings.Contains(string(sent), "F0 ") {
		t.Errorf("the Daemon sent a SysEx message, which can stop the Pads from lighting:\n%s", sent)
	}

	check("dark until it's plugged in again", run("doctor", "n\n\ny\n", with),
		"Your setup is fine. Controls set by default: 1.", "Lampboard is stopped for these tests", "now that the controller was plugged in again", "That was pad-1-1")
	check("dark either way", run("doctor", "n\n\nn\n", with), "takes messages, but its pads don't light up")
	if got := run("status", ""); strings.Contains(got, notRunning) {
		t.Error("the Daemon wasn't started again")
	}
	if _, err := os.Stat("/dev/snd/seq"); err != nil {
		check("no MIDI", run("doctor", ""), "Linux's MIDI system can't be opened", "modprobe snd-seq")
	}
}
