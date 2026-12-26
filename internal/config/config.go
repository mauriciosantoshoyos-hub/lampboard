// Package config turns the Config and the Settings file into typed values, or
// into the reasons they're rejected. It reads bytes and never touches files.
package config

import (
	"lampboard/internal/layout"
)

// Newest is the schema version this build writes and the highest it accepts.
const Newest = 1

// MaxVersion is the largest number a schema field may hold.
const MaxVersion = 1<<31 - 1

// AppID is a desktop ID on Linux, or a bundle ID on Mac.
type AppID string

// LayerID is "default", an App ID, or "i3" or "macos"
// for the Layer that manages windows.
type LayerID string

// DefaultLayer is the Layer that's always active underneath.
const DefaultLayer LayerID = "default"

// ActionType is the kind of an Action.
type ActionType string

// The Action Types.
const (
	LaunchApp    ActionType = "launch_app"
	SendShortcut ActionType = "send_shortcut"
	OpenURL      ActionType = "open_url"
	OpenFile     ActionType = "open_file"
	RunCommand   ActionType = "run_command"
	MediaControl ActionType = "media_control"
	LockScreen   ActionType = "lock_screen"
	ShutDown     ActionType = "shut_down"
	Reboot       ActionType = "reboot"
	ShowLayer    ActionType = "show_layer"
	CloseWindow  ActionType = "close_window" // the one in front
	Volume       ActionType = "volume"
	Scroll       ActionType = "scroll"
	Range        ActionType = "range" // a Fader's place as a number
	Nothing      ActionType = "nothing"

	// FromDefault has a Pad on an app's Layer do what the Default Layer's does.
	// Without it, a Pad that isn't set there is off.
	FromDefault ActionType = "default_layer"

	// Broken stands in for a Pad with a mistake in its file, so that the Pad
	// lights red. Its Name is the rule that was broken. No file can ask for it.
	Broken ActionType = "broken"
)

// Action is what a Control does. Only the fields its Type uses are set.
type Action struct {
	Type    ActionType
	App     AppID
	Keys    string // the stored combo or sequence
	Name    string // the Shortcut's name, empty for a recorded one, or what a command is called
	URL     string
	Path    string
	Command string
	Media   string
	Layer   LayerID // the Layer to show

	NewWindow bool // for LaunchApp: start the app even if it's open. Solo sets it for one press; a setup never does

	Device string // the audio output for Volume, empty for the default one

	// For Volume and Scroll. 0 means the usual one.
	DeadZone int // how far from the middle nothing happens, as a percentage
	MaxSpeed int // steps or percentage points a second, with the Fader all the way up or down

	// For Range: the numbers at the bottom and at the top, and where they go. To
	// "command" runs Command with {value} filled in. Otherwise they're typed.
	Min, Max int
	Decimals int // how many digits come after the point
	To       string
}

// ToCommand is the To of a Range that runs a command.
const ToCommand = "command"

// SendsKeys reports whether running the Action presses keys, or does something
// else that a Mac only allows with Accessibility.
func (a Action) SendsKeys() bool {
	switch a.Type {
	case SendShortcut, MediaControl, LockScreen, Scroll, CloseWindow:
		return true
	case Range:
		return a.To != ToCommand
	}
	return false
}

// Mapping links a Control to an Action. Color is empty when none was picked.
type Mapping struct {
	Control layout.ControlID
	Color   string
	Action  Action
}

// Layer is a set of Mappings.
type Layer struct {
	ID       LayerID
	Mappings []Mapping
}

// Find returns the Layer's Mapping for a Control.
func (l Layer) Find(control layout.ControlID) (Mapping, bool) {
	for _, m := range l.Mappings {
		if m.Control == control {
			return m, true
		}
	}
	return Mapping{}, false
}

// Config is one controller's setup, from all of its files. The zero value is the
// Empty Config.
type Config struct {
	Layers       []Layer
	Shortcuts    map[string]bool // Shortcuts that the files bring along, by name
	Translations Translations    // the keys that the files say their apps use
	Problems     []string        // the mistakes in the files, whose Pads are red
}

// Layer returns the Layer with the given ID.
func (c Config) Layer(id LayerID) (Layer, bool) {
	for _, l := range c.Layers {
		if l.ID == id {
			return l, true
		}
	}
	return Layer{ID: id}, false
}

// Override is one Translation: exactly one of the three is set.
type Override struct {
	Keys        string
	Unavailable bool
	UseDefault  bool
}

// Translations maps an App ID, then a Shortcut name, to a Translation.
type Translations map[AppID]map[string]Override

// LogSettings are the log block of the Settings file, with defaults filled in.
// An empty Folder means the standard location.
type LogSettings struct {
	Level       string
	Folder      string
	MaxFileMB   int
	KeepDays    int
	MaxBackups  int
	MaxFolderMB int
}

// DefaultLog holds the log settings used when none are given.
var DefaultLog = LogSettings{Level: "info", MaxFileMB: 5, KeepDays: 10, MaxBackups: 20, MaxFolderMB: 50}

// Settings is the Settings file, with defaults filled in.
type Settings struct {
	Log           LogSettings
	HeldKeyNotice bool
	Translations  Translations
}

// DefaultSettings returns what applies when there's no Settings file.
func DefaultSettings() Settings { return Settings{Log: DefaultLog, HeldKeyNotice: true} }
