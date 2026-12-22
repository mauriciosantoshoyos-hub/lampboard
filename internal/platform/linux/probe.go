package linux

/*
#include "alsa.h"
*/
import "C"

import (
	"errors"
	"time"
	"unsafe"

	"lampboard/internal/midi"
)

// What can be wrong when opening a Probe.
var (
	ErrNoMIDI       = errors.New("the MIDI system can't be opened")
	ErrNoController = errors.New("no MIDI port is the controller")
	ErrBusy         = errors.New("the controller can't be opened")
)

// Probe is a plain connection to the controller, for "lampboard doctor". Only one
// goroutine may use it.
type Probe struct {
	Port   string // the port's name
	handle *C.lb_midi
}

// OpenProbe connects to the first controller. seen names every MIDI port, also
// when it fails.
func OpenProbe(prefixes []string) (probe *Probe, seen string, err error) {
	handle := C.lb_open()
	if handle == nil {
		return nil, "", ErrNoMIDI
	}
	ports := listPorts(handle)
	fits := matchPorts(ports, prefixes)
	for _, p := range fits {
		if C.lb_attach(handle, C.int(p.client), C.int(p.number)) == 0 {
			return &Probe{Port: p.portName, handle: handle}, describe(ports), nil
		}
	}
	C.lb_close(handle)
	if len(fits) > 0 {
		return nil, describe(ports), ErrBusy
	}
	return nil, describe(ports), ErrNoController
}

// Send sends messages to the controller and returns the first error.
func (p *Probe) Send(messages []midi.Message) error { return sendAll(p.handle, messages) }

// Next returns the next bytes from the controller, or nil if none came in time.
func (p *Probe) Next(limit time.Duration) []byte {
	buffer := make([]byte, C.LB_CHUNK)
	for end := time.Now().Add(limit); ; {
		left := time.Until(end)
		if left <= 0 {
			return nil
		}
		var length C.int
		switch C.lb_next(p.handle, (*C.uchar)(unsafe.Pointer(&buffer[0])), C.LB_CHUNK, &length, C.int(left.Milliseconds()+1)) {
		case C.LB_BYTES:
			return buffer[:length]
		case C.LB_GONE, C.LB_FAILED:
			time.Sleep(10 * time.Millisecond) // so a caller that tries again doesn't spin
			return nil
		}
	}
}

// Close ends the connection.
func (p *Probe) Close() {
	C.lb_detach(p.handle)
	C.lb_close(p.handle)
}
