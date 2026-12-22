package linux

import (
	"bufio"
	"os"
	"os/exec"
	"strings"
	"time"

	"lampboard/internal/audio"
	"lampboard/internal/core"
)

const (
	outputsPause = 100 * time.Millisecond // so that a moving Fader isn't followed step by step
	longestWait  = 30 * time.Second
)

// outputsWatcher keeps the core up to date on which outputs there are and which
// are muted, whoever mutes them.
type outputsWatcher struct {
	post  func(core.Event)
	done  chan struct{}
	ended chan struct{} // closed once run has returned, and pactl with it
}

// stop ends run. It waits for pactl to end too, so that it isn't left behind.
func (w *outputsWatcher) stop() {
	close(w.done)
	select {
	case <-w.ended:
	case <-time.After(time.Second): // the sound server isn't answering
	}
}

// run follows the sound server until done is closed. If pactl isn't there, or
// the server goes away, it tries again later.
func (w *outputsWatcher) run() {
	defer close(w.ended)
	for wait := time.Second; ; wait = min(2*wait, longestWait) {
		began := time.Now()
		w.follow()
		w.post(core.OutputsChanged{})
		if time.Since(began) > longestWait {
			wait = time.Second
		}
		select {
		case <-w.done:
			return
		case <-time.After(wait):
		}
	}
}

// follow listens to the sound server until it goes away or done is closed.
func (w *outputsWatcher) follow() {
	cmd := exec.Command("pactl", "subscribe")
	cmd.Env = append(os.Environ(), "LC_ALL=C")
	out, err := cmd.StdoutPipe()
	if err != nil || cmd.Start() != nil {
		return
	}
	changed := make(chan struct{}, 1)
	over := make(chan struct{})
	go func() {
		defer close(over)
		for lines := bufio.NewScanner(out); lines.Scan(); {
			if aboutOutputs(lines.Text()) {
				select {
				case changed <- struct{}{}:
				default: // there's already a look to come
				}
			}
		}
	}()
	defer func() { _ = cmd.Process.Kill(); <-over; _ = cmd.Wait() }()
	last := audio.Outputs{}
	for {
		if now, ok := lookAtOutputs(); ok && !now.Equal(last) {
			last = now
			w.post(core.OutputsChanged{Outputs: now})
		}
		select {
		case <-w.done:
			return
		case <-over:
			return
		case <-changed:
		}
		select {
		case <-w.done:
			return
		case <-time.After(outputsPause):
		}
	}
}

// aboutOutputs reports whether a line from pactl subscribe is about an output,
// or about which one is the default.
func aboutOutputs(line string) bool {
	return strings.Contains(line, " on sink #") || strings.Contains(line, " on server")
}

func lookAtOutputs() (audio.Outputs, bool) {
	list, err := pactl("list", "sinks")
	if err != nil {
		return audio.Outputs{}, false
	}
	name, err := pactl("get-default-sink")
	if err != nil {
		return audio.Outputs{}, false
	}
	return audio.ParseOutputs(list, name), true
}
