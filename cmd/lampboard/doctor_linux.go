package main

import (
	"bufio"
	"errors"
	"fmt"
	"io"
	"io/fs"
	"os"
	"os/signal"
	"path/filepath"
	"strings"
	"syscall"
	"time"

	"lampboard/internal/config"
	"lampboard/internal/core"
	"lampboard/internal/layout"
	"lampboard/internal/midi"
	"lampboard/internal/platform/linux"
	"lampboard/internal/shell"
	"lampboard/shared"
)

const (
	controllerID = "apc-mini-mk2"
	usbID        = "09e8:004f"
	pressTime    = 15 * time.Second
	batchSize    = 24 // the controller drops messages that come too fast
	batchGap     = 15 * time.Millisecond
)

// report prints what the doctor finds and counts the problems.
type report struct {
	out      io.Writer
	in       *bufio.Reader
	problems int
}

func (r *report) ok(text string)   { fmt.Fprintln(r.out, "  ok   ", text) }
func (r *report) note(text string) { fmt.Fprintln(r.out, "  note ", text) }

// problem prints something that's wrong, and what to do about it.
func (r *report) problem(text, advice string) {
	r.problems++
	fmt.Fprintln(r.out, "  BAD  ", text)
	fmt.Fprintln(r.out, "        ->", advice)
}

// ask asks a yes or no question. answered is false when nobody's there to answer.
func (r *report) ask(question string) (yes, answered bool) {
	for {
		fmt.Fprintf(r.out, "\n  %s [y/n] ", question)
		line, err := r.in.ReadString('\n')
		switch word := strings.ToLower(strings.TrimSpace(line)); {
		case word == "y" || word == "yes":
			return true, true
		case word == "n" || word == "no":
			return false, true
		case err != nil:
			fmt.Fprintln(r.out)
			return false, false
		}
	}
}

// doctor checks everything between the controller's plug and its lights.
func doctor(p place) (string, bool) {
	rules, err := config.LoadRules(shared.Files, controllerID, "linux")
	if err != nil {
		return "This build is broken: " + err.Error(), false
	}
	r := &report{out: os.Stdout, in: bufio.NewReader(os.Stdin)}
	fmt.Fprintln(r.out, "Your setup")
	checkSetup(r, p, rules)

	wasRunning := !stopped(p)
	fmt.Fprintln(r.out, "\nThe Daemon")
	checkDaemon(r, p, wasRunning)

	fmt.Fprintln(r.out, "\nThe controller")
	resume := func() {}
	if wasRunning {
		if text, ok := stop(p); !ok {
			return text + " So the controller can't be tested.", false
		}
		r.note("Lampboard is stopped for these tests. It's started again afterwards.")
		resume = func() { start(p) }
	}
	interrupted := make(chan os.Signal, 1)
	signal.Notify(interrupted, syscall.SIGINT, syscall.SIGTERM)
	go func() { <-interrupted; resume(); os.Exit(130) }()
	checkController(r, rules.Layout)
	signal.Stop(interrupted)
	resume()

	fmt.Fprintln(r.out)
	if r.problems > 0 {
		return fmt.Sprintf("%d of the checks found a problem. See the lines marked BAD.", r.problems), false
	}
	return "No problems found.", true
}

func checkSetup(r *report, p place, rules config.Rules) {
	const advice = "Open lampboard-editor, set up some pads, and press Save."
	parsed, reason := shell.ReadSetup(p.Config, rules)
	if reason != "" {
		r.problem("Your setup can't be used: "+reason, "Open lampboard-editor, which offers to fix it.")
		return
	}
	if parsed == nil {
		r.problem("No setup is saved yet, so every pad stays dark.", advice)
		return
	}
	for _, p := range parsed.Problems {
		r.problem("A mistake in your setup: "+p, "Its pads are red. Fix the file, or set the pads again in lampboard-editor.")
	}
	base, _ := parsed.Layer(config.DefaultLayer)
	if len(base.Mappings) == 0 {
		r.problem("Your setup is empty, so the pads stay dark.", advice)
		return
	}
	r.ok(fmt.Sprintf("Your setup is fine. Controls set by default: %d. Apps with their own pads: %d.", len(base.Mappings), len(parsed.Layers)-1))
}

func checkDaemon(r *report, p place, running bool) {
	if !running {
		r.problem("The Daemon isn't running.", "Run: lampboard start")
		return
	}
	text, healthy, ok := state(p)
	switch {
	case !ok:
		r.problem(text, "Run: lampboard restart")
	case !healthy:
		r.problem("The Daemon is running, but says: "+text, "The checks below may say more.")
	default:
		r.ok("The Daemon is running, with no problems.")
	}
	if program, err := daemonProgram(p.Socket()); err == nil && p.daemon != "" && program != p.daemon {
		r.problem("The Daemon that's running isn't the one that's installed, so it's probably an old version.", "Run: lampboard restart")
	}
}

// daemonProgram returns the program file of the Daemon that's running.
func daemonProgram(socket string) (string, error) {
	pid, err := daemonPID(socket)
	if err != nil {
		return "", err
	}
	return os.Readlink(fmt.Sprintf("/proc/%d/exe", pid))
}

// onUSB reports whether the controller is plugged in, whatever drivers there are.
func onUSB() bool {
	read := func(path string) string {
		data, err := os.ReadFile(path)
		if err != nil {
			return "" // a device without this file isn't the controller
		}
		return strings.TrimSpace(string(data))
	}
	vendors, _ := filepath.Glob("/sys/bus/usb/devices/*/idVendor") // the pattern is fixed, so it can't be bad
	for _, v := range vendors {
		if read(v)+":"+read(filepath.Join(filepath.Dir(v), "idProduct")) == usbID {
			return true
		}
	}
	return false
}

func checkController(r *report, l layout.Layout) {
	probe, seen, err := linux.OpenProbe(l.Ports["linux"])
	switch {
	case errors.Is(err, linux.ErrNoMIDI):
		r.problem("Linux's MIDI system can't be opened.", midiAdvice())
	case errors.Is(err, linux.ErrBusy):
		r.problem("Another program is keeping the controller to itself.", "Close other music programs and try again.")
	case err != nil && onUSB():
		r.problem("The controller is plugged in, but Linux gives it no MIDI port. The ports are: "+seen, "Unplug it and plug it in again.")
	case err != nil:
		r.problem("The controller isn't plugged in. The MIDI ports are: "+seen, "Plug it in, or try another cable or USB port.")
	}
	if err != nil {
		return
	}
	defer func() { probe.Close() }()
	r.ok(fmt.Sprintf("The controller is connected, as %q.", probe.Port))
	before := r.problems
	probe = checkLights(r, l, probe)
	if probe != nil {
		if r.problems == before {
			checkShades(r, l, probe)
		}
		checkPress(r, l, probe)
		_ = light(l, probe, core.Light{}) // only tidying up
	}
}

// midiAdvice says why /dev/snd/seq can't be opened.
func midiAdvice() string {
	file, err := os.OpenFile("/dev/snd/seq", os.O_RDWR, 0)
	switch {
	case errors.Is(err, fs.ErrPermission):
		return "You aren't allowed to use /dev/snd/seq. Add yourself to the audio group and log in again."
	case err != nil:
		return "/dev/snd/seq isn't there. Run: sudo modprobe snd-seq"
	}
	file.Close()
	return "/dev/snd/seq is there, but ALSA can't use it."
}

// light gives every Pad and Button the same light.
func light(l layout.Layout, probe *linux.Probe, want core.Light) error {
	all := map[layout.ControlID]core.Light{}
	for _, c := range l.Controls {
		if c.LED.Type != "none" {
			all[c.ID] = want
		}
	}
	return sendAll(probe, midi.Changes(l, nil, all))
}

// sendAll sends messages no faster than the controller can take them.
func sendAll(probe *linux.Probe, messages []midi.Message) error {
	for ; len(messages) > 0; time.Sleep(batchGap) {
		n := min(batchSize, len(messages))
		if err := probe.Send(messages[:n]); err != nil {
			return err
		}
		messages = messages[n:]
	}
	return nil
}

// checkLights turns everything on and asks whether it can be seen. If not, it
// tries once more after the controller was plugged in again. It returns the
// connection to go on with, or nil.
func checkLights(r *report, l layout.Layout, probe *linux.Probe) *linux.Probe {
	const cantLight = "Lights can't be sent to the controller: "
	green := core.Light{Mode: core.Solid, Color: "green"}
	if err := light(l, probe, green); err != nil {
		r.problem(cantLight+err.Error(), "Unplug it and plug it in again.")
		return probe
	}
	yes, answered := r.ask("Every pad should be green now. Is it?")
	switch {
	case !answered:
		r.note("Nobody answered, so the lights weren't checked.")
		return probe
	case yes:
		r.ok("The lights work.")
		return probe
	}
	probe.Close()
	fmt.Fprint(r.out, "\n  Unplug the controller, plug it back in, wait for it to start, and press Enter. ")
	if _, err := r.in.ReadString('\n'); err != nil {
		r.problem("The pads don't light up.", "Unplug the controller, plug it in again, and run lampboard doctor again.")
		return nil
	}
	fresh, seen, err := linux.OpenProbe(l.Ports["linux"])
	if err != nil {
		r.problem("The controller didn't come back. The MIDI ports are: "+seen, "Run lampboard doctor again.")
		return nil
	}
	if err := light(l, fresh, green); err != nil {
		r.problem(cantLight+err.Error(), "Run lampboard doctor again.")
		return fresh
	}
	if yes, _ := r.ask("Is every pad green now?"); yes {
		r.ok("The lights work, now that the controller was plugged in again. Something had confused it.")
	} else {
		r.problem("The controller takes messages, but its pads don't light up.", "This may be a fault in Lampboard. Send this whole report to whoever looks after it.")
	}
	return fresh
}

// checkShades shows every shade of eight colors. They go out in another kind of
// message than the plain colors, so they're checked on their own.
func checkShades(r *report, l layout.Layout, probe *linux.Probe) {
	all := map[layout.ControlID]core.Light{}
	for row := 1; row <= 8; row++ {
		for column := 1; column <= 8; column++ {
			color := l.Palette[(row-1)%len(l.Palette)].Name
			if column > 1 {
				color = fmt.Sprintf("%s-%d", color, column)
			}
			all[layout.ControlID(fmt.Sprintf("pad-%d-%d", row, column))] = core.Light{Mode: core.Solid, Color: color}
		}
	}
	if err := sendAll(probe, midi.Changes(l, nil, all)); err != nil {
		r.problem("Shades can't be sent to the controller: "+err.Error(), "Unplug it and plug it in again.")
		return
	}
	yes, answered := r.ask("Every row should now go from a strong color on the left to a pale one on the right. Does it?")
	switch {
	case !answered:
		r.note("Nobody answered, so the shades weren't checked.")
		return
	case yes:
		r.ok("The shades work.")
		return
	}
	if err := light(l, probe, core.Light{Mode: core.Solid, Color: "green"}); err != nil {
		r.problem("Lights can't be sent to the controller any more: "+err.Error(), "Unplug it and plug it in again.")
		return
	}
	if yes, _ := r.ask("Is every pad green now?"); yes {
		r.problem("Shades don't show on this controller, but plain colors do.", "Use plain colors in lampboard-editor, and send this report to whoever looks after Lampboard.")
	} else {
		r.problem("The pads stopped lighting up after the message for shades.", "Unplug the controller and plug it in again, use only plain colors, and send this report to whoever looks after Lampboard.")
	}
}

// checkPress waits for any control to be used.
func checkPress(r *report, l layout.Layout, probe *linux.Probe) {
	fmt.Fprintf(r.out, "\n  Press any pad within %d seconds.\n", int(pressTime.Seconds()))
	var parser midi.Parser
	strange := ""
	for end := time.Now().Add(pressTime); time.Now().Before(end); {
		var messages []midi.Message
		parser, messages = parser.Feed(probe.Next(time.Until(end)))
		for _, m := range messages {
			for _, e := range midi.Decode(l, m, false) {
				switch e := e.(type) {
				case core.Press:
					r.ok("Presses arrive. That was " + string(e.Control) + ".")
					return
				case core.Move:
					r.ok("Moves arrive. That was " + string(e.Control) + ".")
					return
				}
			}
			if m[0] != 0xF0 && strange == "" {
				strange = fmt.Sprintf("% X", []byte(m))
			}
		}
	}
	if strange != "" {
		r.problem("The controller sent something Lampboard doesn't know: "+strange, "It may be in Drum or Note mode. Hold Shift and press the 6th or 7th button on the right to change that.")
		return
	}
	r.problem("Nothing arrived from the controller.", "If you did press a pad, unplug the controller, plug it in again, and run lampboard doctor again.")
}
