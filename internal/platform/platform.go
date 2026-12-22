// Package platform says what Lampboard needs from an operating system. The
// Linux and Mac packages under it each provide one Platform, and tests use a fake.
package platform

import (
	"lampboard/internal/config"
	"lampboard/internal/core"
	"lampboard/internal/keys"
	"lampboard/internal/midi"
)

// Result is how an Action went. An empty Kind means it worked. Code is the exit
// code when Kind is exit_status.
type Result struct {
	Kind string
	Code int
}

// OK is a Result for something that worked.
var OK = Result{}

// Fail returns a Result with an error kind.
func Fail(kind string) Result { return Result{Kind: kind} }

// Events is how a Platform reports back. Every function returns at once and may
// be called from any goroutine.
type Events struct {
	Post    func(core.Event)    // something happened
	Bytes   func([]byte)        // MIDI bytes from the controller; the slice is kept
	Plugged func(matches int)   // the controller's ports are open; matches is how many controllers fit
	Pulled  func()              // the controller is gone
	Log     func(core.Log)      // something worth a log line
	Tray    func(item TrayItem) // a tray menu item was clicked
	World   func()              // the apps or the keyboard may have changed
}

// TrayItem is an item in the tray menu.
type TrayItem int

// The tray items that do something.
const (
	TrayOpenEditor TrayItem = iota
	TrayPause
	TrayReload
	TrayQuit
)

// TrayState is what the tray shows.
type TrayState struct {
	Status    string
	Paused    bool
	Halted    bool
	HasEditor bool
	Healthy   bool
}

// Platform does everything that touches the system. Unless said otherwise, its
// methods may block for a moment, are safe from any goroutine, and are never
// called before Start.
type Platform interface {
	// Start connects to the system and begins sending Events. It returns at once;
	// anything that isn't there yet is retried in the background.
	Start(events Events)
	// Stop lets go of everything. No Events follow it.
	Stop()
	// Reconnect rebuilds the connections to the controller and display after waking.
	Reconnect()

	// SendMIDI sends messages to the controller, if one is open.
	SendMIDI(messages []midi.Message)

	// KeyHeld reports whether a key on the computer keyboard is down, leaving out
	// the ones Lampboard is holding itself.
	KeyHeld() bool
	// SendKeys sends combos in order, with every key released afterwards.
	SendKeys(combos []keys.Combo) Result
	// Scroll scrolls at the pointer, up when steps is positive.
	Scroll(steps int) Result
	// SendMediaKey and SendLockKeys are the Mac's way to control music and lock.
	SendMediaKey(media string) Result
	SendLockKeys() Result
	// ReleaseKeys lets go of anything held, modifiers included.
	ReleaseKeys()

	// Look returns the apps and keyboard keys that are there now. It reads the
	// disk, and what it finds is also used to match windows to apps.
	Look() core.World

	// Launch brings an app to the front if it's open, and starts it if it isn't or
	// if another window is wanted.
	Launch(app config.AppID, newWindow bool) Result
	OpenURL(url string) Result
	OpenFile(path string) Result
	Media(media string) Result
	Lock() Result
	// CloseWindow asks the window in front to close, the way its close button does.
	CloseWindow() Result
	PowerOff() Result
	Reboot() Result
	ChangeVolume(device string, steps int) Result
	// ToggleMute mutes an output or lets it play again, like ChangeVolume. The
	// Platform posts core.OutputsChanged when that, or anything else, changes them.
	ToggleMute(device string) Result
	// StartEditor starts the Editor with the given arguments.
	StartEditor(args ...string) Result
	// HasEditor reports whether this build includes the Editor.
	HasEditor() bool

	Notify(text, button string)
	AskNotifications()
	// AskAccessibility has the Mac list Lampboard under Accessibility, so it can be switched on.
	AskAccessibility()
	ShowConfirm(text string)
	HideConfirm()
	SetTray(state TrayState)
	// AllowSleep lets the computer sleep, after Lampboard got ready for it.
	AllowSleep()
	// Quit stops the service for good if a service manager runs it, and reports
	// whether that will end this process. If not, the Daemon just exits.
	Quit() bool
}
