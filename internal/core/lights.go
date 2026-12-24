package core

import (
	"lampboard/internal/config"
	"lampboard/internal/layout"
)

// Mode is how a light is lit.
type Mode int

// The light modes.
const (
	Off Mode = iota
	Solid
	Dim
	Blink
)

// Light is what one Pad or Button shows. Color is a palette name, or "red" for a
// problem, and is only set for Pads that are lit.
type Light struct {
	Mode  Mode
	Color string
}

const (
	problemColor = "red"
	plainColor   = "white"
)

// Lights returns what every Control with a light should show (see spec: Pad state
// priority). A Control that isn't in it is turned off once and then left alone. In
// MIDI Mode that's all of them but its own Button, so music software can use them.
func (s State) Lights() map[layout.ControlID]Light {
	out := map[layout.ControlID]Light{}
	if s.midiMode {
		for _, c := range s.env.Layout.Controls {
			if c.Role == layout.MIDIMode {
				out[c.ID] = Light{Mode: Solid}
			}
		}
		return out
	}
	dim := s.paused || s.locked
	for _, c := range s.env.Layout.Controls {
		switch {
		case c.LED.Type == "rgb" && s.halt != "":
			out[c.ID] = Light{Solid, problemColor}
		case c.LED.Type == "rgb":
			out[c.ID] = padLight(s.padColor(c.ID), dim)
		case c.LED.Type == "single" && (s.halt != "" || dim):
			out[c.ID] = Light{}
		case c.LED.Type == "single":
			out[c.ID] = Light{Mode: s.buttonMode(c)}
		}
	}
	return out
}

func padLight(color string, dim bool) Light {
	switch {
	case color == "":
		return Light{}
	case dim:
		return Light{Dim, color}
	}
	return Light{Solid, color}
}

// padColor returns a Pad's Normal color, or "" for off (see spec: Pad Colors).
// The rules are about the Mapping itself, so they're the same for one that comes
// through from the Default Layer.
func (s State) padColor(id layout.ControlID) string {
	m, from, ok := s.lookup(id)
	switch {
	case !ok, m.Action.Type == config.Nothing, s.unavailable(m.Action):
		return ""
	case s.missing(m.Action):
		return problemColor
	case m.Color != "":
		return m.Color
	case from != config.DefaultLayer:
		return s.appColor(config.AppID(from))
	}
	return plainColor
}

// appColor returns the color of the app's first Launch App Pad on the Default
// Layer, counting from the top left, or white if it has none.
func (s State) appColor(app config.AppID) string {
	base, _ := s.config.Layer(config.DefaultLayer)
	for _, c := range s.env.Layout.Controls {
		if c.Kind != layout.Pad {
			continue
		}
		m, ok := base.Find(c.ID)
		if ok && m.Action.Type == config.LaunchApp && m.Action.App == app {
			if m.Color == "" {
				return plainColor
			}
			return m.Color
		}
	}
	return plainColor
}

func (s State) buttonMode(c layout.Control) Mode {
	on := false
	switch c.Role {
	case layout.FaderButton:
		return s.faderLight(c.Fader)
	case layout.ClipStop:
		on = s.clipStop
	case layout.LaunchSwap:
		on = s.swapLaunch
	case layout.Side:
		m, _, ok := s.lookup(c.ID)
		on = ok && m.Action.Type != config.Nothing && !s.unavailable(m.Action)
	}
	if on {
		return Solid
	}
	return Off
}

// faderLight returns a Fader Button's state: for Scroll, see spec: Scroll Light.
// For Volume it's solid while the output is muted.
func (s State) faderLight(id layout.ControlID) Mode {
	m, _, ok := s.lookup(id)
	f := s.faders[id]
	switch {
	case ok && m.Action.Type == config.Volume && s.outputs.IsMuted(m.Action.Device):
		return Solid
	case !ok || m.Action.Type != config.Scroll:
		return Off
	case !f.scrollOn:
		return Solid
	case f.moving && s.blocked() == "":
		return Blink
	}
	return Off
}
