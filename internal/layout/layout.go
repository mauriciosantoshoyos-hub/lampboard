// Package layout reads Layout Files, which describe one controller model each.
package layout

import (
	"encoding/hex"
	"encoding/json"
	"fmt"
	"io/fs"
	"strings"
)

// ControlID names one Control, such as "pad-1-1".
type ControlID string

// Kind is the sort of Control.
type Kind string

// The Control kinds.
const (
	Pad    Kind = "pad"
	Button Kind = "button"
	Fader  Kind = "fader"
)

// Role marks the Controls that have a fixed job.
type Role string

// The roles a Control can have. A Pad or a track Fader has none.
const (
	NoRole       Role = ""
	ClipStop     Role = "clip_stop"
	LaunchSwap   Role = "launch_swap"
	MIDIMode     Role = "midi_mode"
	Side         Role = "side"
	FaderButton  Role = "fader_button"
	Shift        Role = "shift"
	ScrollSwitch Role = "scroll_switch"
)

// OnceMapped reports whether Controls with this Role could be mapped before they
// got a job of their own.
func (r Role) OnceMapped() bool { return r == LaunchSwap || r == MIDIMode }

// LED describes a Control's light.
type LED struct {
	Type  string `json:"type"` // "rgb", "single" or "none"
	Color string `json:"color"`
	Blink bool   `json:"blink"`
}

// Control is one Pad, Button or Fader.
type Control struct {
	ID        ControlID `json:"id"`
	Kind      Kind      `json:"kind"`
	Role      Role      `json:"role"`
	Note      *int      `json:"note"`
	CC        *int      `json:"cc"`
	LED       LED       `json:"led"`
	Fader     ControlID `json:"fader"` // the Fader a Fader Button belongs to
	SystemRow bool      `json:"system_row"`
}

// Mappable reports whether a Mapping can be put on the Control.
func (c Control) Mappable() bool {
	return c.Role == NoRole || c.Role == Side
}

// Color is one palette entry.
type Color struct {
	Name     string   `json:"name"`
	Velocity int      `json:"velocity"` // the number the controller has for it
	RGB      string   `json:"rgb"`
	Shades   []string `json:"shades"` // from the color itself to its palest shade
	Shaded   bool     `json:"-"`      // it's a shade, so RGB says it better than Velocity
}

// Layout is one controller model.
type Layout struct {
	ID           string              `json:"id"`
	Name         string              `json:"name"`
	Ports        map[string][]string `json:"ports"` // control-port name prefixes, by OS
	Palette      []Color             `json:"palette"`
	ProblemColor Color               `json:"problem_color"`
	PadLED       struct {
		SolidChannel int `json:"solid_channel"`
		DimChannel   int `json:"dim_channel"`
	} `json:"pad_led"`
	ButtonLED struct {
		Channel int `json:"channel"`
		Off     int `json:"off"`
		On      int `json:"on"`
		Blink   int `json:"blink"`
	} `json:"button_led"`
	SysEx struct {
		GridMode   string `json:"grid_mode"`
		ModeChange string `json:"mode_change_prefix"`
		PadRGB     string `json:"pad_rgb_prefix"`
	} `json:"sysex"`
	Controls []Control `json:"controls"`

	byID   map[ControlID]Control
	byNote map[int]Control
	byCC   map[int]Control
}

// Load reads the Layout File with the given id.
func Load(files fs.FS, id string) (Layout, error) {
	data, err := fs.ReadFile(files, "data/layouts/"+id+".json")
	if err != nil {
		return Layout{}, fmt.Errorf("read layout: %w", err)
	}
	var l Layout
	if err := json.Unmarshal(data, &l); err != nil {
		return Layout{}, fmt.Errorf("parse layout: %w", err)
	}
	l.byID, l.byNote, l.byCC = map[ControlID]Control{}, map[int]Control{}, map[int]Control{}
	for _, c := range l.Controls {
		l.byID[c.ID] = c
		if c.Note != nil {
			l.byNote[*c.Note] = c
		}
		if c.CC != nil {
			l.byCC[*c.CC] = c
		}
	}
	return l, nil
}

// Control returns the Control with the given ID.
func (l Layout) Control(id ControlID) (Control, bool) { c, ok := l.byID[id]; return c, ok }

// ByNote returns the Pad or Button that uses a MIDI note.
func (l Layout) ByNote(note int) (Control, bool) { c, ok := l.byNote[note]; return c, ok }

// ByCC returns the Fader that uses a MIDI control change number.
func (l Layout) ByCC(cc int) (Control, bool) { c, ok := l.byCC[cc]; return c, ok }

// PaletteColor returns the color with the given name: a palette entry such as
// sky, or one of its paler shades, from sky-2 to sky-8. Red isn't in the
// palette, so it isn't found.
func (l Layout) PaletteColor(name string) (Color, bool) {
	base, step, shaded := strings.Cut(name, "-")
	for _, c := range l.Palette {
		if c.Name != base {
			continue
		}
		if !shaded {
			return c, true
		}
		for n := 2; n <= len(c.Shades); n++ {
			if step == fmt.Sprint(n) {
				return Color{Name: name, Velocity: c.Velocity, RGB: c.Shades[n-1], Shaded: true}, true
			}
		}
	}
	return Color{}, false
}

// TrackFaders returns the Faders that can be mapped, left to right.
func (l Layout) TrackFaders() []Control {
	var out []Control
	for _, c := range l.Controls {
		if c.Kind == Fader && c.Mappable() {
			out = append(out, c)
		}
	}
	return out
}

// Bytes turns a Layout File's SysEx text, such as "F0 47", into bytes. Text that
// isn't hex gives no bytes.
func Bytes(text string) []byte {
	out, err := hex.DecodeString(strings.ReplaceAll(text, " ", ""))
	if err != nil {
		return nil
	}
	return out
}
