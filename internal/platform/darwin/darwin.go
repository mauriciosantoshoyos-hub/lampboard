//go:build darwin

// Package darwin is Lampboard's Mac side: AppKit, CoreMIDI, CoreGraphics and
// CoreAudio. It has to be built on a Mac.
package darwin

/*
#cgo CFLAGS: -fobjc-arc -mmacosx-version-min=13.0
#cgo LDFLAGS: -mmacosx-version-min=13.0 -framework AppKit -framework ApplicationServices -framework CoreAudio -framework CoreMIDI -framework ServiceManagement -framework UserNotifications
#include <stdlib.h>
#include "mac.h"
*/
import "C"

import (
	"encoding/json"
	"errors"
	"fmt"
	"io/fs"
	"os"
	"os/exec"
	"path/filepath"
	"runtime"
	"strings"
	"sync"
	"syscall"
	"time"
	"unsafe"

	"lampboard/internal/config"
	"lampboard/internal/core"
	"lampboard/internal/keys"
	"lampboard/internal/logs"
	"lampboard/internal/midi"
	"lampboard/internal/platform"
)

const (
	comboGap       = 10 * time.Millisecond
	permissionPoll = 15 * time.Second
	editorBundle   = "io.github.lampboard.editor"
	accessGone     = "no_accessibility"
)

// The modifier flags and keycodes macOS uses.
const (
	flagShift   = 1 << 17
	flagControl = 1 << 18
	flagOption  = 1 << 19
	flagCommand = 1 << 20

	codeCommand = 55
	codeShift   = 56
	codeOption  = 58
	codeControl = 59
)

// keyTable is mac-keys.json: which physical key makes each keysym.
type keyTable struct {
	Keycodes  map[string]uint16 `json:"keycodes"`
	MediaKeys map[string]int    `json:"media_keys"`
}

// Options is what the Mac Platform needs to know.
type Options struct {
	Prefixes []string // the controller's port names
	Home     string
	Files    fs.FS // the shared files
}

// Platform is the Mac platform.Platform.
type Platform struct {
	options  Options
	keys     keyTable
	names    map[string]bool // every key in the table
	prefixes *C.char         // kept for as long as MIDI runs
	done     chan struct{}
	again    chan struct{}
	send     sync.Mutex // one key sequence at a time

	mu     sync.Mutex
	events platform.Events
	held   []uint16
}

var _ platform.Platform = (*Platform)(nil)

// current is the Platform that C callbacks report to. They can't carry a Go
// pointer, so this one package variable is unavoidable. Start sets it once.
var (
	currentLock sync.Mutex
	current     *Platform
)

func callbacks() platform.Events {
	currentLock.Lock()
	defer currentLock.Unlock()
	if current == nil {
		nothing := func(core.Event) {}
		return platform.Events{Post: nothing, Bytes: func([]byte) {}, Plugged: func(int) {}, Pulled: func() {},
			Log: func(core.Log) {}, Tray: func(platform.TrayItem) {}, World: func() {}}
	}
	return current.events
}

// New returns a Platform that isn't started yet.
func New(o Options) (*Platform, error) {
	data, err := fs.ReadFile(o.Files, "data/mac-keys.json")
	if err != nil {
		return nil, fmt.Errorf("read Mac keys: %w", err)
	}
	p := &Platform{options: o, done: make(chan struct{}), again: make(chan struct{}, 1), names: map[string]bool{}}
	if err := json.Unmarshal(data, &p.keys); err != nil {
		return nil, fmt.Errorf("parse Mac keys: %w", err)
	}
	for name := range p.keys.Keycodes {
		p.names[name] = true
	}
	for name := range p.keys.MediaKeys {
		p.names[name] = true
	}
	return p, nil
}

// RunMain runs the Mac's main loop, which has to be on the main thread, and work
// beside it. The process exits with the code that work returns.
func RunMain(work func() int) {
	go func() { os.Exit(work()) }()
	C.lb_run_app()
}

// Start begins watching the system and the controller.
func (p *Platform) Start(e platform.Events) {
	p.events = e
	currentLock.Lock()
	current = p
	currentLock.Unlock()
	p.prefixes = C.CString(strings.Join(p.options.Prefixes, "\n"))
	C.lb_start()
	go func() {
		runtime.LockOSThread() // CoreMIDI reports to the run loop of this thread only
		C.lb_midi_run(p.prefixes)
	}()
	e.Post(core.LockDetection{Available: true})
	go p.watchPermission()
}

// watchPermission keeps checking Accessibility, because macOS doesn't report a change.
func (p *Platform) watchPermission() {
	for {
		state := core.Missing
		if C.lb_can_post() {
			state = core.Granted
		}
		p.events.Post(core.PermissionChanged{Permission: state})
		select {
		case <-p.done:
			return
		case <-p.again:
		case <-time.After(permissionPoll):
		}
	}
}

// Stop lets go of everything.
func (p *Platform) Stop() {
	close(p.done)
	currentLock.Lock()
	current = nil
	currentLock.Unlock()
	C.lb_midi_stop()
	C.lb_stop()
}

// Reconnect finds the controller again and checks permissions.
func (p *Platform) Reconnect() {
	C.lb_midi_rescan()
	select {
	case p.again <- struct{}{}:
	default: // a check is already due
	}
}

// SendMIDI sends messages to the controller.
func (p *Platform) SendMIDI(messages []midi.Message) {
	for _, m := range messages {
		if len(m) > 0 {
			C.lb_midi_send((*C.uint8_t)(unsafe.Pointer(&m[0])), C.int(len(m)))
		}
	}
}

// KeyHeld reports whether a keyboard key is down.
func (p *Platform) KeyHeld() bool { return bool(C.lb_key_held()) }

// stroke is a key with the modifier keys to hold for it.
type stroke struct {
	modifiers []uint16
	flags     uint64
	code      uint16
	media     int
	isMedia   bool
}

// plan works out the keys for a combo. ok is false if the key isn't in the table.
func (t keyTable) plan(c keys.Combo) (s stroke, ok bool) {
	for _, m := range []struct {
		held bool
		code uint16
		flag uint64
	}{
		{c.Mods.Control, codeControl, flagControl}, {c.Mods.Meta, codeOption, flagOption},
		{c.Mods.Shift, codeShift, flagShift}, {c.Mods.Super, codeCommand, flagCommand},
	} {
		if m.held {
			s.modifiers, s.flags = append(s.modifiers, m.code), s.flags|m.flag
		}
	}
	if c.HasRaw {
		s.code = c.Raw
		return s, true
	}
	if s.media, s.isMedia = t.MediaKeys[c.Key]; s.isMedia {
		return s, true
	}
	s.code, ok = t.Keycodes[c.Key]
	return s, ok
}

// SendKeys sends a key sequence.
func (p *Platform) SendKeys(combos []keys.Combo) platform.Result {
	p.send.Lock()
	defer p.send.Unlock()
	for i, c := range combos {
		if i > 0 {
			time.Sleep(comboGap)
		}
		if !C.lb_can_post() {
			return platform.Fail(accessGone) // a blocked key fails silently, so check first
		}
		s, ok := p.keys.plan(c)
		if !ok {
			return platform.Fail("key_not_on_keyboard")
		}
		p.strike(s)
	}
	return platform.OK
}

// strike presses the modifiers and the key, and lets go in reverse, whatever happens.
func (p *Platform) strike(s stroke) {
	flags := uint64(0)
	for _, code := range s.modifiers {
		flags |= flagOf(code)
		p.key(code, true, flags)
		left := flags &^ flagOf(code)
		defer p.key(code, false, left)
	}
	if s.isMedia {
		C.lb_media_key(C.int(s.media))
		return
	}
	defer p.key(s.code, false, s.flags)
	p.key(s.code, true, s.flags)
}

func flagOf(code uint16) uint64 {
	return map[uint16]uint64{codeControl: flagControl, codeOption: flagOption, codeShift: flagShift, codeCommand: flagCommand}[code]
}

func (p *Platform) key(code uint16, down bool, flags uint64) {
	p.mu.Lock()
	var held []uint16
	for _, h := range p.held {
		if h != code {
			held = append(held, h)
		}
	}
	if down {
		held = append(held, code)
	}
	p.held = held
	p.mu.Unlock()
	C.lb_key(C.uint16_t(code), C.bool(down), C.uint64_t(flags))
}

// ReleaseKeys lets go of anything held, and of every modifier in case a crashed
// run left one down.
func (p *Platform) ReleaseKeys() {
	if !C.lb_can_post() {
		return
	}
	p.mu.Lock()
	codes := append(append([]uint16{}, p.held...), codeControl, codeOption, codeShift, codeCommand)
	p.mu.Unlock()
	for _, code := range codes {
		p.key(code, false, 0)
	}
}

// Scroll scrolls at the pointer.
func (p *Platform) Scroll(steps int) platform.Result {
	if !C.lb_can_post() {
		return platform.Fail(accessGone)
	}
	C.lb_scroll(C.int(steps))
	return platform.OK
}

// SendMediaKey presses Play/Pause, Next or Previous.
func (p *Platform) SendMediaKey(media string) platform.Result {
	name := map[string]string{"play_pause": "XF86AudioPlay", "next": "XF86AudioNext", "previous": "XF86AudioPrev"}[media]
	return p.SendKeys([]keys.Combo{{Key: name}})
}

// SendLockKeys sends the system's lock shortcut, Control+Command+Q.
func (p *Platform) SendLockKeys() platform.Result {
	return p.SendKeys([]keys.Combo{{Mods: keys.Modifiers{Control: true, Super: true}, Key: "q"}})
}

// Look returns the installed apps, and every key Lampboard knows on a Mac.
func (p *Platform) Look() core.World {
	text := C.lb_app_ids()
	defer C.free(unsafe.Pointer(text))
	apps := map[config.AppID]bool{}
	for _, id := range strings.Split(C.GoString(text), "\n") {
		if id != "" {
			apps[config.AppID(id)] = true
		}
	}
	return core.World{Apps: apps, Keyboard: p.names}
}

// answer turns what a C function returned into a Result.
func answer(kind *C.char) platform.Result {
	if kind == nil {
		return platform.OK
	}
	return platform.Fail(C.GoString(kind))
}

// Launch brings an app to the front if it's open, and starts it if it isn't or if
// another window is wanted.
func (p *Platform) Launch(app config.AppID, newWindow bool) platform.Result {
	name := C.CString(string(app))
	defer C.free(unsafe.Pointer(name))
	return answer(C.lb_launch(name, C.bool(newWindow)))
}

func open(args ...string) platform.Result {
	cmd := exec.Command("/usr/bin/open", args...)
	cmd.SysProcAttr = &syscall.SysProcAttr{Setsid: true}
	if cmd.Start() != nil {
		return platform.Fail("spawn_failed")
	}
	go func() { _ = cmd.Wait() }() // only to clear it away; how it exits doesn't matter
	return platform.OK
}

// OpenURL opens a link in the default app.
func (p *Platform) OpenURL(url string) platform.Result { return open(url) }

// OpenFile opens a file or folder in its default app.
func (p *Platform) OpenFile(path string) platform.Result {
	if path == "~" {
		path = p.options.Home
	} else if rest, ok := strings.CutPrefix(path, "~/"); ok {
		path = filepath.Join(p.options.Home, rest)
	}
	if _, err := os.Stat(path); errors.Is(err, fs.ErrNotExist) {
		return platform.Fail("file_not_found")
	} else if err != nil {
		return platform.Fail(logs.ErrorKind(err))
	}
	return open(path)
}

// Media isn't used on the Mac, where media keys do it.
func (p *Platform) Media(media string) platform.Result { return p.SendMediaKey(media) }

// Lock isn't used on the Mac, where the lock shortcut goes through the Action Queue.
func (p *Platform) Lock() platform.Result { return p.SendLockKeys() }

// CloseWindow presses the close button of the window in front.
func (p *Platform) CloseWindow() platform.Result { return answer(C.lb_close_window()) }

// PowerOff shuts the Mac down.
func (p *Platform) PowerOff() platform.Result { return answer(C.lb_power(false)) }

// Reboot restarts the Mac.
func (p *Platform) Reboot() platform.Result { return answer(C.lb_power(true)) }

// ChangeVolume moves the default output's volume. Picking another output only
// works on Linux so far.
func (p *Platform) ChangeVolume(device string, steps int) platform.Result {
	if device != "" {
		return platform.Fail("output_not_found")
	}
	return answer(C.lb_volume(C.int(steps)))
}

// ToggleMute only works on Linux so far.
func (p *Platform) ToggleMute(string) platform.Result { return platform.Fail("no_volume_control") }

// editorApp returns where the Editor sits inside Lampboard.app.
func editorApp() (string, bool) {
	self, err := os.Executable()
	if err != nil {
		return "", false
	}
	path := filepath.Join(filepath.Dir(self), "..", "Helpers", "Lampboard Editor.app")
	_, err = os.Stat(path)
	return path, err == nil
}

// StartEditor opens the Editor, or brings it to the front.
func (p *Platform) StartEditor(args ...string) platform.Result {
	path, ok := editorApp()
	if !ok {
		return platform.Fail("spawn_failed")
	}
	full := []string{path}
	if len(args) > 0 {
		full = append([]string{"-n", path, "--args"}, args...)
	}
	return open(full...)
}

// HasEditor reports whether this build includes the Editor.
func (p *Platform) HasEditor() bool { _, ok := editorApp(); return ok }

// Notify shows a notification.
func (p *Platform) Notify(text, button string) {
	t, b := C.CString(text), C.CString(button)
	defer C.free(unsafe.Pointer(t))
	defer C.free(unsafe.Pointer(b))
	C.lb_notify(t, b)
}

// AskNotifications asks for permission to show notifications.
func (p *Platform) AskNotifications() { C.lb_ask_notifications() }

// AskAccessibility puts Lampboard in the Accessibility list, and checks again.
func (p *Platform) AskAccessibility() { C.lb_ask_post() }

// ShowConfirm opens the Confirm Window.
func (p *Platform) ShowConfirm(text string) {
	t := C.CString(text)
	defer C.free(unsafe.Pointer(t))
	C.lb_confirm(t)
}

// HideConfirm closes it.
func (p *Platform) HideConfirm() { C.lb_hide_confirm() }

// SetTray updates the menu bar icon.
func (p *Platform) SetTray(s platform.TrayState) {
	t := C.CString(s.Status)
	defer C.free(unsafe.Pointer(t))
	C.lb_tray(t, C.bool(s.Paused), C.bool(s.Halted), C.bool(s.HasEditor), C.bool(s.Healthy))
}

// AllowSleep lets the Mac sleep.
func (p *Platform) AllowSleep() { C.lb_allow_sleep() }

// Quit leaves it to the Daemon to exit with code 0, which launchd doesn't restart.
func (p *Platform) Quit() bool { return false }

// LoginItem switches start at login "on" or "off", or answers "status".
func LoginItem(what string) string {
	w := C.CString(what)
	defer C.free(unsafe.Pointer(w))
	if kind := C.lb_login_item(w); kind != nil {
		return C.GoString(kind)
	}
	return "ok"
}
