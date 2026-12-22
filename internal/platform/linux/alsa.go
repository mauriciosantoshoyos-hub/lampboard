package linux

/*
#cgo pkg-config: alsa
#include "alsa.h"
*/
import "C"

import (
	"runtime"
	"strings"
	"sync"
	"time"
	"unsafe"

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

// matchPorts returns the ports whose name starts with one of the prefixes. ALSA
// may give the port the whole name, or only its last part after the client's.
func matchPorts(ports []port, prefixes []string) []port {
	var out []port
	for _, p := range ports {
		for _, prefix := range prefixes {
			if strings.HasPrefix(p.portName, prefix) || strings.HasPrefix(p.clientName+" "+p.portName, prefix) {
				out = append(out, p)
				break
			}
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

	mu       sync.Mutex // guards handle and attached, and sending
	handle   *C.lb_midi
	attached bool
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

func (a *alsa) ports() []port {
	list := make([]C.lb_port, maxPorts)
	n := int(C.lb_list(a.handle, &list[0], maxPorts))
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
	fits := matchPorts(a.ports(), a.prefixes)
	for _, p := range fits {
		if C.lb_attach(a.handle, C.int(p.client), C.int(p.number)) == 0 {
			a.attached = true
			break
		}
	}
	attached := a.attached
	a.mu.Unlock()
	if attached {
		a.events().Plugged(len(fits))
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
	for _, m := range messages {
		if len(m) > 0 {
			C.lb_send(a.handle, (*C.uchar)(unsafe.Pointer(&m[0])), C.int(len(m)))
		}
	}
}

func (a *alsa) reconnect() {
	select {
	case a.again <- struct{}{}:
	default: // it's already going to
	}
}
