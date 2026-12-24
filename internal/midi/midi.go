// Package midi parses the MIDI bytes a controller sends, and builds the ones
// that light it up. It's pure; opening ports is the platform's job.
package midi

import (
	"bytes"
	"strings"
	"time"

	"lampboard/internal/core"
	"lampboard/internal/layout"
)

// MaxSysEx is the longest SysEx message that's kept. A longer one is dropped.
const MaxSysEx = 64 << 10

// The controller drops messages that come too fast, so no more than about this
// many go out at once, with a gap before the next ones.
const (
	BatchSize = 8
	BatchGap  = 5 * time.Millisecond
)

// Message is one complete MIDI message: a channel message of up to 3 bytes, or
// a whole SysEx including its F0 and F7.
type Message []byte

// Parser turns a byte stream into messages. It keeps a partial message between
// calls, so the bytes can arrive in pieces. The zero value is ready to use.
type Parser struct {
	status  byte   // the running status, or 0
	data    []byte // data bytes collected for status
	sysex   []byte // the SysEx so far, or nil
	skipped bool   // the current SysEx went over the limit
}

// Feed takes more bytes and returns the messages they completed, along with the
// Parser to use next. Real-time bytes are dropped, because Lampboard needs none.
func (p Parser) Feed(in []byte) (Parser, []Message) {
	var out []Message
	p.data, p.sysex = bytes.Clone(p.data), bytes.Clone(p.sysex)
	for _, b := range in {
		switch {
		case b >= 0xF8: // real-time: allowed anywhere, and changes nothing around it
		case b == 0xF0:
			p = Parser{sysex: []byte{b}}
		case b == 0xF7:
			if p.sysex != nil && !p.skipped {
				out = append(out, append(p.sysex, b))
			}
			p = Parser{}
		case b >= 0xF1: // system common: cancels running status, and isn't used
			p = Parser{}
		case b >= 0x80:
			p = Parser{status: b}
		case p.sysex != nil:
			if len(p.sysex) >= MaxSysEx {
				p.sysex, p.skipped = p.sysex[:1], true
			}
			if !p.skipped {
				p.sysex = append(p.sysex, b)
			}
		case p.status != 0:
			p.data = append(p.data, b)
			if len(p.data) == dataLength(p.status) {
				out = append(out, append(Message{p.status}, p.data...))
				p.data = nil // a new array, because the message doesn't share it but later bytes would
			}
		}
	}
	return p, out
}

func dataLength(status byte) int {
	if kind := status & 0xF0; kind == 0xC0 || kind == 0xD0 {
		return 1
	}
	return 2
}

// Decode turns a message from the controller into core Events. Anything the
// Layout File doesn't list gives none.
func Decode(l layout.Layout, m Message, keyHeld bool) []core.Event {
	if len(m) == 0 {
		return nil
	}
	if m[0] == 0xF0 {
		return decodeSysEx(l, m)
	}
	if len(m) != 3 || m[0]&0x0F != 0 {
		return nil
	}
	number, value := int(m[1]), int(m[2])
	switch kind := m[0] & 0xF0; {
	case kind == 0x90 && value > 0: // letting go does nothing, so a Pad can't get stuck
		if c, ok := l.ByNote(number); ok {
			return []core.Event{core.Press{Control: c.ID, KeyHeld: keyHeld}}
		}
	case kind == 0xB0:
		if c, ok := l.ByCC(number); ok {
			return []core.Event{core.Move{Control: c.ID, Value: value, KeyHeld: keyHeld}}
		}
	}
	return nil
}

// decodeSysEx reads the message the controller sends when its mode changes.
func decodeSysEx(l layout.Layout, m Message) []core.Event {
	if change := layout.Bytes(l.SysEx.ModeChange); len(change) == 0 || !bytes.HasPrefix(m, change) {
		return nil
	}
	return []core.Event{core.ModeChanged{Grid: bytes.Equal(m, layout.Bytes(l.SysEx.GridMode))}}
}

// EncodeLight returns the messages that make a Control show a light. A shade
// takes two: the plain color first, for a controller that doesn't know the second.
func EncodeLight(l layout.Layout, id layout.ControlID, light core.Light) []Message {
	c, ok := l.Control(id)
	if !ok || c.Note == nil {
		return nil
	}
	note := byte(*c.Note)
	if c.LED.Type != "rgb" {
		value := l.ButtonLED.Off
		switch light.Mode {
		case core.Solid, core.Dim:
			value = l.ButtonLED.On
		case core.Blink:
			value = l.ButtonLED.Blink
		}
		return []Message{{0x90 | byte(l.ButtonLED.Channel), note, byte(value)}}
	}
	if light.Mode == core.Off {
		return []Message{{0x90 | byte(l.PadLED.SolidChannel), note, 0}}
	}
	color, ok := l.PaletteColor(light.Color)
	if !ok {
		color = l.ProblemColor
	}
	channel := l.PadLED.SolidChannel
	if light.Mode == core.Dim {
		channel = l.PadLED.DimChannel
	}
	out := []Message{{0x90 | byte(channel), note, byte(color.Velocity)}}
	if color.Shaded {
		out = append(out, padRGB(l, note, color.RGB, light.Mode == core.Dim))
	}
	return out
}

// dimness is how bright a dimmed shade is, the same as the dim channel.
const dimness = 0.25

// padRGB returns the message that gives one Pad any color. MIDI has 7 bits to a
// byte, so each part of the color takes two.
func padRGB(l layout.Layout, note byte, rgb string, dim bool) Message {
	parts := layout.Bytes(strings.TrimPrefix(rgb, "#"))
	out := append(Message(layout.Bytes(l.SysEx.PadRGB)), 0, byte(2+2*len(parts)), note, note)
	for _, part := range parts {
		if dim {
			part = byte(float64(part) * dimness)
		}
		out = append(out, part>>7, part&0x7F)
	}
	return append(out, 0xF7)
}

// Changes returns the messages that turn what the controller shows now into
// what it should show, in Layout File order.
func Changes(l layout.Layout, now, want map[layout.ControlID]core.Light) []Message {
	var out []Message
	for _, c := range l.Controls {
		light, lit := want[c.ID]
		if old, known := now[c.ID]; !lit || known && old == light {
			continue
		}
		out = append(out, EncodeLight(l, c.ID, light)...)
	}
	return out
}

// Repeat returns the messages that send lights the controller should already
// show. A shade goes without its plain color, which would flash. A blinking light
// is left out, because it would start over.
func Repeat(l layout.Layout, shown map[layout.ControlID]core.Light) []Message {
	var out []Message
	for _, c := range l.Controls {
		light, lit := shown[c.ID]
		if messages := EncodeLight(l, c.ID, light); lit && light.Mode != core.Blink && len(messages) > 0 {
			out = append(out, messages[len(messages)-1])
		}
	}
	return out
}
