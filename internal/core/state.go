// Package core is Lampboard's logic. Step takes the State and one Event and
// returns the next State and the Effects to carry out. Nothing here reads a
// clock, a file or a device, so every rule can be tested with plain values.
package core

import (
	"fmt"
	"slices"
	"time"

	"lampboard/internal/audio"
	"lampboard/internal/config"
	"lampboard/internal/keys"
	"lampboard/internal/layout"
	"lampboard/internal/link"
)

// The timings the spec sets.
const (
	DebounceTime     = 150 * time.Millisecond
	LaunchInterval   = 2 * time.Second
	ConfirmTime      = 5 * time.Second
	TestConfirmTime  = 2 * time.Second
	FaderMergeTime   = 30 * time.Millisecond
	FaderTick        = 50 * time.Millisecond
	keyPollInterval  = 250 * time.Millisecond
	wakeOnceInterval = 10 * time.Second
)

// The other limits the spec sets.
const (
	MaxCommands = 8
	MaxQueue    = 64
	switchLow   = 60
	switchHigh  = 68
	slowest     = 2.0
)

// Env holds what never changes while the Daemon runs.
type Env struct {
	Layout    layout.Layout
	Table     keys.Table
	Mac       bool
	Builtin   config.Translations
	Shortcuts map[string]bool // names of the built-in Shortcuts
	StartedBy string
}

// Token names one Action that was handed to the shell.
type Token int

// Moment is a time on the monotonic clock, counted from when the Daemon started.
type Moment = time.Duration

// Permission is whether the Mac lets Lampboard send keys.
type Permission string

// The permission states.
const (
	Granted   Permission = "granted"
	Missing   Permission = "missing"
	NotNeeded Permission = "not_needed"
)

// World is what was found on this computer the last time the shell looked.
type World struct {
	Apps     map[config.AppID]bool // nil means not looked yet
	Keyboard map[string]bool       // keysym names on the keyboard; nil means unknown
	Scan     map[string]bool       // Shortcut names in scan.json; nil means no Scan yet
}

// HaltCause says why the Daemon is Halted. The empty value means it isn't.
type HaltCause string

// The reasons for a Halt.
const (
	LogsFull  HaltCause = "halted_full"
	LogsWrite HaltCause = "halted_write"
)

// fader is one track Fader's state. sent is true while its latest tick moved something.
type fader struct {
	known    bool
	value    int
	armed    bool
	scrollOn bool
	moving   bool
	total    float64 // steps owed: the fraction carried between ticks
	waiting  int     // whole Volume steps held back while the last ones are applied
	busy     bool
	usedAt   Moment
	used     bool
	pending  bool // value holds a newer reading than the one that was used
	lastErr  string

	// For Range.
	number  string // the last one that was sent
	sent    bool
	running bool // its command is in progress
	later   job  // what to run after that, with the newest number, if hasNext
	hasNext bool
}

// job is an Action in progress: what to log, and who to answer.
type job struct {
	control layout.ControlID
	action  config.Action
	app     config.AppID
	reply   Address
	isTest  bool
	layer   config.LayerID
	fader   layout.ControlID
}

// Address says which Link request to answer. The zero value answers nobody.
type Address struct {
	Conn int
	ID   string
}

// queued is one key-sending Action that's waiting its turn.
type queued struct {
	token Token
	keys  []keys.Combo
	steps int // for Scroll
	kind  config.ActionType
	media string
}

type confirm struct {
	open    bool
	control layout.ControlID
	action  config.Action
	until   Moment
	test    bool
}

type mappingMode struct {
	on    bool
	conn  int // the connection that turned it on
	layer config.Layer
}

// State is everything the Daemon remembers. Its fields are private so that only
// Step can make a new one. Treat a State as a value: Step never changes the one
// it's given.
type State struct {
	env      Env
	config   config.Config
	settings config.Settings
	reject   string // why the last load was rejected, or ""
	world    World
	outputs  audio.Outputs

	paused, locked, asleep bool
	halt                   HaltCause
	haltKind               string
	held                   *ConfigLoaded // a reload that waits for recovery

	mapping       mappingMode
	connected     bool
	permission    Permission
	display       bool
	lockDetection bool
	notifications string

	focus       config.AppID
	window      uint32
	editorFocus bool
	clipStop    bool
	newWindow   bool           // Launch App Pads open another window of an app that's open
	midiMode    bool           // the controller is left to music software
	opened      config.LayerID // the Layer a Show Layer Pad opened, or ""
	faders      map[layout.ControlID]fader
	nextTick    Moment
	ticking     bool

	pressedAt  map[layout.ControlID]Moment
	launchedAt map[config.AppID]Moment
	jobs       map[Token]job
	queue      []queued
	sending    Token
	lastToken  Token
	confirm    confirm
	notice     bool // the held-key reminder was shown in this hold
	nextPoll   Moment
	wokeAt     Moment
	woke       bool
}

// New returns the State at startup, before anything is loaded or connected.
func New(env Env) State {
	s := State{
		env: env, settings: config.DefaultSettings(), permission: NotNeeded, notifications: "unknown", display: true,
		faders: map[layout.ControlID]fader{}, pressedAt: map[layout.ControlID]Moment{},
		launchedAt: map[config.AppID]Moment{}, jobs: map[Token]job{},
	}
	for _, c := range env.Layout.TrackFaders() {
		s.faders[c.ID] = fader{scrollOn: true}
	}
	return s
}

// activeLayer returns the Layer the controller shows and runs.
func (s State) activeLayer() config.Layer {
	if s.mapping.on {
		return s.mapping.layer
	}
	if l, ok := s.openedLayer(); ok && !s.editorFocus {
		return l
	}
	if s.focus != "" && !s.clipStop && !s.editorFocus {
		if l, ok := s.config.Layer(config.LayerID(s.focus)); ok {
			return l
		}
	}
	l, _ := s.config.Layer(config.DefaultLayer)
	return l
}

// openedLayer returns the Layer that a Show Layer Pad opened. It stays, whatever
// window is in front, until that Pad or Clip Stop is pressed.
func (s State) openedLayer() (config.Layer, bool) {
	if s.opened == "" {
		return config.Layer{}, false
	}
	return s.config.Layer(s.opened)
}

// translationApp returns the app that Shortcuts are translated for.
func (s State) translationApp() config.AppID {
	switch {
	case s.mapping.on && s.mapping.layer.ID == config.DefaultLayer:
		return ""
	case s.mapping.on:
		return config.AppID(s.mapping.layer.ID)
	case s.editorFocus:
		return ""
	}
	return s.focus
}

// lookup returns a Control's Mapping: the Active Layer's, or the Default
// Layer's if that comes through. from is the Layer it came from.
func (s State) lookup(control layout.ControlID) (m config.Mapping, from config.LayerID, ok bool) {
	active := s.activeLayer()
	m, ok = active.Find(control)
	if active.ID == config.DefaultLayer || ok && m.Action.Type != config.FromDefault {
		return m, active.ID, ok
	}
	base, _ := s.config.Layer(config.DefaultLayer)
	below, found := base.Find(control)
	if !found || !ok && !s.comesThrough(active, below) {
		return config.Mapping{}, "", false
	}
	return below, config.DefaultLayer, true
}

// comesThrough reports whether a Control that isn't set on an app's Layer does
// what it does on the Default Layer. Faders, Buttons and the System Row do. A
// Pad doesn't, except the one that opened this Layer, because it also closes it.
//
// A Layer without any Pads would leave the controller dark, so there they all do.
// Not in Mapping Mode: there the Pads look the way they do in the Editor.
func (s State) comesThrough(active config.Layer, below config.Mapping) bool {
	c, _ := s.env.Layout.Control(below.Control)
	if c.Kind != layout.Pad || c.SystemRow || below.Action.Type == config.ShowLayer && below.Action.Layer == active.ID {
		return true
	}
	return !s.mapping.on && !slices.ContainsFunc(active.Mappings, func(m config.Mapping) bool {
		c, _ := s.env.Layout.Control(m.Control)
		return c.Kind == layout.Pad
	})
}

// translate returns the keys to send for a Shortcut in the given app. A recorded
// combo has no name and is never translated.
func (s State) translate(a config.Action, app config.AppID) (text string, unavailable bool) {
	if a.Name == "" {
		return a.Keys, false
	}
	t, found := s.settings.Translations[app][a.Name]
	if !found {
		t, found = s.config.Translations[app][a.Name]
	}
	if !found {
		t, found = s.env.Builtin[app][a.Name]
	}
	switch {
	case !found || t.UseDefault:
		return a.Keys, false
	case t.Unavailable:
		return "", true
	}
	return t.Keys, false
}

func (s State) unavailable(a config.Action) bool {
	if a.Type != config.SendShortcut {
		return false
	}
	_, unavailable := s.translate(a, s.translationApp())
	return unavailable
}

// missing reports whether a Mapping points to something this computer doesn't
// have, or has a mistake in its file.
func (s State) missing(a config.Action) bool {
	switch a.Type {
	case config.Broken:
		return true
	case config.LaunchApp:
		return s.world.Apps != nil && !s.world.Apps[a.App]
	case config.ShowLayer:
		_, ok := s.config.Layer(a.Layer)
		return !ok
	case config.SendShortcut:
		combos, _ := keys.ParseSequence(s.env.Table, a.Keys)
		imported := a.Name != "" && !s.env.Shortcuts[a.Name] && !s.config.Shortcuts[a.Name]
		return !keys.OnKeyboard(s.world.Keyboard, combos) || imported && s.world.Scan != nil && !s.world.Scan[a.Name]
	}
	return false
}

// blocked returns why controller input can't run Actions right now, or "".
func (s State) blocked() string {
	switch {
	case s.midiMode:
		return "midi_mode"
	case s.halt != "":
		return "halted"
	case s.locked:
		return "locked"
	case s.asleep:
		return "asleep"
	case s.paused:
		return "paused"
	case s.mapping.on:
		return "mapping_mode"
	}
	return ""
}

// needsPermission reports whether an Action can't run without Accessibility.
func (s State) needsPermission(a config.Action) bool {
	return s.env.Mac && s.permission == Missing && a.SendsKeys()
}

// LinkState returns the state message for the Editor.
func (s State) LinkState() link.State {
	yes := func(b bool, yes, no string) string {
		if b {
			return yes
		}
		return no
	}
	return link.State{
		Type: "state", Paused: s.paused, Locked: s.locked, Halted: s.halt != "", MappingMode: s.mapping.on, MIDIMode: s.midiMode,
		Controller: yes(s.connected, "connected", "not_connected"), Permission: string(s.permission),
		ActiveLayer: s.activeLayer().ID, StatusText: s.StatusText(), Causes: s.causes(),
		LockDetection: yes(s.lockDetection, "available", "unavailable"),
		StartedBy:     s.env.StartedBy, Notifications: s.notifications,
	}
}

// causes lists what's wrong, most important first.
func (s State) causes() []link.Cause {
	out := []link.Cause{}
	add := func(when bool, c link.Cause) {
		if when {
			out = append(out, c)
		}
	}
	add(s.halt != "", link.Cause{Code: string(s.halt), ErrorKind: s.haltKind})
	add(s.midiMode, link.Cause{Code: "midi_mode"})
	add(s.paused, link.Cause{Code: "paused"})
	add(s.locked, link.Cause{Code: "locked"})
	add(!s.connected, link.Cause{Code: "controller_not_connected"})
	add(s.permission == Missing, link.Cause{Code: "permission_missing"})
	add(s.reject != "", link.Cause{Code: "config_rejected", Reason: s.reject})
	add(len(s.config.Problems) > 0, link.Cause{Code: "config_problem", Reason: firstOf(s.config.Problems)})
	add(!s.display, link.Cause{Code: "no_x_display"})
	return out
}

func firstOf(problems []string) string {
	switch len(problems) {
	case 0:
		return ""
	case 1:
		return problems[0]
	}
	return fmt.Sprintf("%s (and %d more)", problems[0], len(problems)-1)
}

// StatusText returns the most important cause in words, or "Running".
func (s State) StatusText() string {
	causes := s.causes()
	if len(causes) == 0 {
		return "Running"
	}
	switch c := causes[0]; c.Code {
	case string(LogsFull):
		return "Halted: logs are full"
	case string(LogsWrite):
		return "Halted: can't write logs (" + c.ErrorKind + ")"
	case "midi_mode":
		return "MIDI Mode"
	case "paused":
		return "Paused"
	case "locked":
		return "Locked"
	case "controller_not_connected":
		return "Controller not connected"
	case "permission_missing":
		return "Accessibility permission missing"
	case "config_rejected":
		return "Config rejected: " + c.Reason
	case "config_problem":
		return "Mistake in " + c.Reason
	}
	return "No X display"
}

// Paused reports whether Actions are paused, for the tray's Pause/Resume item.
func (s State) Paused() bool { return s.paused }

// Halted reports whether the Daemon is Halted, for the tray.
func (s State) Halted() bool { return s.halt != "" }

// Connected reports whether a controller is connected.
func (s State) Connected() bool { return s.connected }
