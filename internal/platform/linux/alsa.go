package linux

/*
#cgo pkg-config: alsa
#include "alsa.h"
*/
import "C"

import (
	"errors"
	"fmt"
	"runtime"
	"slices"
	"strings"
	"sync"
	"time"
	"unsafe"

	"lampboard/internal/core"
	"lampboard/internal/midi"
	"lampboard/internal/platform"
)

const (
	midiRetryFirst = 2 * time.Second
	midiRetryLast  = 30 * time.Second
	midiPoll       = 500 * time.Millisecond
	maxPorts       = 256
)

// port is one MIDI port that can be read and written.
type port struct {
	client, number       int
	clientName, portName string
}

// names returns what a port may be called. A real APC mini mk2 on Linux says
// "APC mini mk2 Control". Other kernels may put the card's name in front as well,
// or leave it to the client's name.
func (p port) names() []string {
	return []string{p.portName, strings.TrimPrefix(p.portName, p.clientName+" "), p.clientName + " " + p.portName}
}

// matchPorts returns the ports with a name that starts with one of the prefixes.
func matchPorts(ports []port, prefixes []string) []port {
	var out []port
	for _, p := range ports {
		if slices.ContainsFunc(prefixes, func(prefix string) bool {
			return slices.ContainsFunc(p.names(), func(name string) bool { return strings.HasPrefix(name, prefix) })
		}) {
			out = append(out, p)
		}
	}
	return out
}

// alsa is the controller's MIDI connection. It finds the controller, follows it
// being unplugged and plugged in, and opens it again.
type alsa struct {
	prefixes []string
	events   func() platform.Events
	done     chan struct{}
	again    chan struct{} // asks for a fresh start, after waking

	mu       sync.Mutex // guards the next three, and sending
	handle   *C.lb_midi
	attached bool
	// sendFailed is whether a failed send was logged since the controller was opened.
	sendFailed bool

	noticed string // the last trouble that was logged, so each is logged once; only run's thread uses it
}

func newAlsa(prefixes []string, events func() platform.Events) *alsa {
	return &alsa{prefixes: prefixes, events: events, done: make(chan struct{}), again: make(chan struct{}, 1)}
}

// run opens the sequencer and reads it until Stop, starting over if it fails.
func (a *alsa) run() {
	runtime.LockOSThread() // the sequencer's read side belongs to one thread
	defer runtime.UnlockOSThread()
	wait := midiRetryFirst
	for {
		if handle := C.lb_open(); handle != nil {
			wait = midiRetryFirst
			a.noticed = ""
			a.mu.Lock()
			a.handle = handle
			a.mu.Unlock()
			a.find()
			again := a.read(handle)
			a.lost()
			a.mu.Lock()
			a.handle = nil
			C.lb_close(handle)
			a.mu.Unlock()
			if again {
				continue
			}
		} else {
			a.notice("midi.unavailable", "Linux's MIDI system can't be opened (/dev/snd/seq)", "")
		}
		select {
		case <-a.done:
			return
		case <-time.After(wait):
			wait = min(wait*2, midiRetryLast)
		}
	}
}

// read handles sequencer events. It returns true to start over at once, and
// false after a failure or a Stop.
func (a *alsa) read(handle *C.lb_midi) bool {
	buffer := make([]byte, C.LB_CHUNK)
	for {
		select {
		case <-a.done:
			return false
		case <-a.again:
			return true
		default:
		}
		var length C.int
		switch C.lb_next(handle, (*C.uchar)(unsafe.Pointer(&buffer[0])), C.LB_CHUNK, &length, C.int(midiPoll.Milliseconds())) {
		case C.LB_BYTES:
			a.events().Bytes(append([]byte{}, buffer[:length]...))
		case C.LB_PORTS:
			a.find()
		case C.LB_GONE:
			a.lost()
			a.find()
		case C.LB_FAILED:
			return false
		}
	}
}

// listPorts returns every MIDI port that can be read and written.
func listPorts(handle *C.lb_midi) []port {
	list := make([]C.lb_port, maxPorts)
	n := int(C.lb_list(handle, &list[0], maxPorts))
	out := make([]port, n)
	for i := range out {
		out[i] = port{int(list[i].client), int(list[i].port), C.GoString(&list[i].client_name[0]), C.GoString(&list[i].port_name[0])}
	}
	return out
}

// find opens the first controller that matches, unless one is open already.
func (a *alsa) find() {
	a.mu.Lock()
	if a.attached {
		a.mu.Unlock()
		return
	}
	ports := listPorts(a.handle)
	fits := matchPorts(ports, a.prefixes)
	for _, p := range fits {
		if C.lb_attach(a.handle, C.int(p.client), C.int(p.number)) == 0 {
			a.attached, a.sendFailed = true, false
			break
		}
	}
	attached := a.attached
	a.mu.Unlock()
	switch {
	case attached:
		a.noticed = ""
		a.events().Plugged(len(fits))
	case len(fits) > 0:
		a.notice("controller.busy", "The controller is there, but it can't be opened", fits[0].portName)
	default:
		a.notice("controller.not_found", "No MIDI port looks like the controller", describe(ports))
	}
}

// describe lists MIDI ports in one line, for the log.
func describe(ports []port) string {
	out := make([]string, len(ports))
	for i, p := range ports {
		out[i] = fmt.Sprintf("%s: %s", p.clientName, p.portName)
	}
	return strings.Join(out, "; ")
}

// notice logs trouble with finding the controller, unless it's what was logged last.
func (a *alsa) notice(event, text, ports string) {
	if now := event + ports; now != a.noticed {
		a.noticed = now
		a.events().Log(core.Log{Level: "warn", Event: event, Text: text, Fields: []core.LogField{{Name: "ports", Value: ports}}})
	}
}

func (a *alsa) lost() {
	a.mu.Lock()
	was := a.attached
	if was {
		C.lb_detach(a.handle)
	}
	a.attached = false
	a.mu.Unlock()
	if was {
		a.events().Pulled()
	}
}

// send writes messages to the controller. If it's just been unplugged they're
// lost, and everything is sent again when it comes back.
func (a *alsa) send(messages []midi.Message) {
	a.mu.Lock()
	defer a.mu.Unlock()
	if !a.attached {
		return
	}
	if err := sendAll(a.handle, messages); err != nil && !a.sendFailed {
		a.sendFailed = true
		a.events().Log(core.Log{Level: "warn", Event: "controller.send_failed", Text: "The controller didn't take a message",
			Fields: []core.LogField{{Name: "reason", Value: err.Error()}}})
	}
}

// sendAll sends messages in order. It tries them all, and returns the first error.
func sendAll(handle *C.lb_midi, messages []midi.Message) error {
	var first error
	for _, m := range messages {
		if len(m) == 0 {
			continue
		}
		if code := C.lb_send(handle, (*C.uchar)(unsafe.Pointer(&m[0])), C.int(len(m))); code < 0 && first == nil {
			first = errors.New(C.GoString(C.lb_reason(code)))
		}
	}
	return first
}

func (a *alsa) reconnect() {
	select {
	case a.again <- struct{}{}:
	default: // it's already going to
	}
}
