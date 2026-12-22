package core

import (
	"lampboard/internal/audio"
	"lampboard/internal/config"
	"lampboard/internal/keys"
	"lampboard/internal/layout"
	"lampboard/internal/link"
)

// Event is something that happened outside the core.
type Event interface{ event() }

type (
	// Press is a Pad or Button going down. KeyHeld says whether a keyboard key
	// was down at that moment.
	Press struct {
		Control layout.ControlID
		KeyHeld bool
	}
	// Release is a Pad or Button coming up. Only Shift's matters.
	Release struct{ Control layout.ControlID }
	// Move is a Fader reaching a value from 0 to 127.
	Move struct {
		Control layout.ControlID
		Value   int
		KeyHeld bool
	}
	// ModeChanged means the controller switched modes by itself, into its normal
	// grid or out of it.
	ModeChanged struct{ Grid bool }
	// Tick means a deadline from NextDeadline has passed.
	Tick struct{ KeyHeld bool }
	// Controller reports the controller being plugged in or unplugged.
	Controller struct {
		Connected bool
		Matches   int // how many controllers matched
	}
	// Focus reports the focused window and the app it belongs to.
	Focus struct {
		Window uint32
		App    config.AppID
		Editor bool // the focused window is the Lampboard Editor
	}
	// Display reports the X connection being made or lost.
	Display struct{ Up bool }
	// WorldChanged brings a fresh look at the apps, keyboard and Scan.
	WorldChanged struct{ World World }
	// ConfigLoaded brings the result of reading the Config and the Settings file.
	ConfigLoaded struct {
		Reply         Address
		Broadcast     bool // from the tray: tell every connection
		Startup       bool
		Config        *config.Config // nil when rejected or missing
		ConfigReason  string
		ConfigMissing bool
		Settings      *config.Settings
		SettingsWhy   string
		World         World
	}
	// Finished reports an Action's result. Kind is empty when it worked.
	Finished struct {
		Token Token
		Kind  string
		Code  int // the exit code, for exit_status
	}
	// Asked is a request from the Editor.
	Asked struct {
		Conn    int
		Request link.Request
		Verdict link.Verdict
	}
	// Opened and Closed report Link connections.
	Opened struct{ Conn int }
	// Closed means a connection has gone.
	Closed struct{ Conn int }
	// Tray is a click on the tray's Pause/Resume item.
	Tray struct{ Pause bool }
	// Lock reports the screen being locked or unlocked.
	Lock struct{ Locked bool }
	// LockDetection reports whether Lock events can be relied on.
	LockDetection struct{ Available bool }
	// Sleeping means the computer is about to sleep.
	Sleeping struct{}
	// Waking means it woke, seen by a signal or by the clock (the Wake check).
	Waking struct{ ByClock bool }
	// HaltStarted and HaltEnded come from the logger.
	HaltStarted struct {
		Cause HaltCause
		Kind  string
	}
	// HaltEnded means Cleanup and the test write both worked.
	HaltEnded struct{}
	// OutputsChanged reports the audio outputs that are there, and which are muted.
	OutputsChanged struct{ Outputs audio.Outputs }
	// PermissionChanged reports Mac Accessibility.
	PermissionChanged struct{ Permission Permission }
	// NotificationsChanged reports what macOS answered: granted, denied or unknown.
	NotificationsChanged struct{ Answer string }
	// NoticeClicked means Turn this off was pressed on the held-key reminder.
	NoticeClicked struct{}
)

func (OutputsChanged) event()       {}
func (Press) event()                {}
func (Release) event()              {}
func (Move) event()                 {}
func (ModeChanged) event()          {}
func (Tick) event()                 {}
func (Controller) event()           {}
func (Focus) event()                {}
func (Display) event()              {}
func (WorldChanged) event()         {}
func (ConfigLoaded) event()         {}
func (Finished) event()             {}
func (Asked) event()                {}
func (Opened) event()               {}
func (Closed) event()               {}
func (Tray) event()                 {}
func (Lock) event()                 {}
func (LockDetection) event()        {}
func (Sleeping) event()             {}
func (Waking) event()               {}
func (HaltStarted) event()          {}
func (HaltEnded) event()            {}
func (PermissionChanged) event()    {}
func (NotificationsChanged) event() {}
func (NoticeClicked) event()        {}

// Effect is something for the shell to do.
type Effect interface{ effect() }

type (
	// Start runs an Action that needs no queue. The shell answers with Finished.
	Start struct {
		Token  Token
		Action config.Action
	}
	// SendKeys sends a sequence. One is in progress at a time.
	SendKeys struct {
		Token Token
		Keys  []keys.Combo
	}
	// SendScroll scrolls at the pointer: up when Steps is positive.
	SendScroll struct {
		Token Token
		Steps int
	}
	// SendMedia sends a media key (Mac only).
	SendMedia struct {
		Token Token
		Media string
	}
	// SendLock sends the lock shortcut (Mac only).
	SendLock struct{ Token Token }
	// ChangeVolume moves an output's volume by Steps percentage points. An empty
	// Device means the default output.
	ChangeVolume struct {
		Token  Token
		Device string
		Steps  int
	}
	// ToggleMute mutes an output, or lets it play again. An empty Device means the
	// default output.
	ToggleMute struct {
		Token  Token
		Device string
	}
	// ShowConfirm opens the Confirm Window.
	ShowConfirm struct{ Text string }
	// HideConfirm closes it.
	HideConfirm struct{}
	// OpenEditor brings the Editor up and sends it Show. A failure comes back as Finished.
	OpenEditor struct {
		Token Token
		Show  link.Show
	}
	// Notify shows a system notification. Button is empty for none.
	Notify struct{ Text, Button string }
	// Reply sends a message to one connection.
	Reply struct {
		Conn    int
		Message link.Message
	}
	// Broadcast sends a message to every connection.
	Broadcast struct{ Message link.Message }
	// Load reads the Config and the Settings file, and answers with ConfigLoaded.
	Load struct {
		Reply     Address
		Broadcast bool
	}
	// ApplyLog switches the logger to new settings.
	ApplyLog struct {
		Log   config.LogSettings
		Retry bool // Halted: try to recover straight away
	}
	// RetryLog asks the logger to try to recover from a Halt.
	RetryLog struct{}
	// Repaint sends the controller every light again.
	Repaint struct{}
	// ReleaseKeys lets go of every key Lampboard is holding.
	ReleaseKeys struct{}
	// AllowSleep tells the system that Lampboard is ready to sleep.
	AllowSleep struct{}
	// Reconnect runs the wake steps that touch hardware: the controller, the
	// display, permissions, and a full repaint.
	Reconnect struct{}
	// AskAccessibility has macOS put Lampboard in the Accessibility list.
	AskAccessibility struct{}
	// AskNotifications asks macOS for permission to show notifications.
	AskNotifications struct{}
	// Log writes one line. Fields holds only what's safe to log.
	Log struct {
		Level  string
		Event  string
		Text   string
		Fields []LogField
	}
)

// LogField is one extra field on a log line. Null writes JSON null.
type LogField struct {
	Name  string
	Value string
	Null  bool
}

func (Start) effect()            {}
func (SendKeys) effect()         {}
func (SendScroll) effect()       {}
func (SendMedia) effect()        {}
func (SendLock) effect()         {}
func (ToggleMute) effect()       {}
func (ChangeVolume) effect()     {}
func (ShowConfirm) effect()      {}
func (HideConfirm) effect()      {}
func (OpenEditor) effect()       {}
func (Notify) effect()           {}
func (Reply) effect()            {}
func (Broadcast) effect()        {}
func (Load) effect()             {}
func (ApplyLog) effect()         {}
func (RetryLog) effect()         {}
func (Repaint) effect()          {}
func (ReleaseKeys) effect()      {}
func (AllowSleep) effect()       {}
func (Reconnect) effect()        {}
func (AskNotifications) effect() {}
func (AskAccessibility) effect() {}
func (Log) effect()              {}
