// Package linux is Lampboard's Linux side: X11, ALSA, D-Bus and PulseAudio.
package linux

import (
	"bufio"
	"bytes"
	"context"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"sync"
	"time"

	"lampboard/internal/config"
	"lampboard/internal/core"
	"lampboard/internal/desktop"
	"lampboard/internal/keys"
	"lampboard/internal/midi"
	"lampboard/internal/platform"
)

// Controller is where MIDI comes from. The real one is ALSA; the simulator
// provides another.
type Controller interface {
	Run()
	Stop()
	Reconnect()
	Send([]midi.Message)
}

// Options is what the Linux Platform needs to know.
type Options struct {
	Table      keys.Table
	Prefixes   []string // the controller's port names
	Home       string
	StartedBy  string
	Controller func(func() platform.Events) Controller // nil for ALSA
}

// Platform is the Linux platform.Platform.
type Platform struct {
	options    Options
	events     platform.Events
	controller Controller
	display    *display
	session    *session
	system     *system
	outputs    *outputsWatcher

	mu   sync.RWMutex
	apps []desktop.App
}

type alsaController struct{ *alsa }

func (a alsaController) Run()                  { a.run() }
func (a alsaController) Stop()                 { close(a.done) }
func (a alsaController) Reconnect()            { a.reconnect() }
func (a alsaController) Send(m []midi.Message) { a.send(m) }

// New returns a Platform that isn't started yet.
func New(o Options) *Platform {
	p := &Platform{options: o}
	events := func() platform.Events { return p.events }
	if o.Controller != nil {
		p.controller = o.Controller(events)
	} else {
		p.controller = alsaController{newAlsa(o.Prefixes, events)}
	}
	return p
}

var _ platform.Platform = (*Platform)(nil)

// Start begins connecting to everything in the background.
func (p *Platform) Start(e platform.Events) {
	p.events = e
	p.readApps()
	p.display = newDisplay(p.options.Table, p.match, e.Post, e.World, func() (string, string) { return serviceDisplay(p.options.StartedBy) })
	p.session = &session{post: e.Post, log: e.Log, tray: &tray{clicked: e.Tray, log: e.Log}, done: make(chan struct{})}
	p.system = &system{post: e.Post, log: e.Log, done: make(chan struct{}), inhibit: -1}
	p.outputs = &outputsWatcher{post: e.Post, done: make(chan struct{}), ended: make(chan struct{})}
	go p.outputs.run()
	go p.display.run()
	go p.session.run()
	go p.system.run()
	go p.controller.Run()
}

// Stop lets go of everything.
func (p *Platform) Stop() {
	p.controller.Stop()
	close(p.session.done)
	close(p.system.done)
	p.outputs.stop()
	p.display.stop()
	p.system.AllowSleep()
}

// Reconnect starts the controller's and the display's connections afresh.
func (p *Platform) Reconnect() {
	p.controller.Reconnect()
	p.display.reconnect()
}

func (p *Platform) readApps() {
	found := desktop.Apps(readApps(appFolders(os.Getenv, p.options.Home)))
	p.mu.Lock()
	defer p.mu.Unlock()
	p.apps = found
}

func (p *Platform) appList() []desktop.App { p.mu.RLock(); defer p.mu.RUnlock(); return p.apps }

func (p *Platform) match(class string) config.AppID { return desktop.Match(p.appList(), class) }

// Look reads the desktop files again and returns what's on this computer.
func (p *Platform) Look() core.World {
	p.readApps()
	apps := map[config.AppID]bool{}
	for _, a := range p.appList() {
		apps[a.ID] = true
	}
	return core.World{Apps: apps, Keyboard: p.display.names()}
}

// SendMIDI sends messages to the controller.
func (p *Platform) SendMIDI(m []midi.Message) { p.controller.Send(m) }

// KeyHeld reports whether a keyboard key is down.
func (p *Platform) KeyHeld() bool { return p.display.keyHeld() }

// SendKeys sends a key sequence.
func (p *Platform) SendKeys(c []keys.Combo) platform.Result { return p.display.sendKeys(c) }

// Scroll scrolls at the pointer.
func (p *Platform) Scroll(steps int) platform.Result { return p.display.scroll(steps) }

// SendMediaKey isn't used on Linux, where MPRIS does it.
func (p *Platform) SendMediaKey(string) platform.Result { return serviceFailed }

// SendLockKeys isn't used on Linux, where loginctl does it.
func (p *Platform) SendLockKeys() platform.Result { return serviceFailed }

// ReleaseKeys lets go of everything held.
func (p *Platform) ReleaseKeys() { p.display.releaseKeys() }

// Launch brings an app to the front if it's open, and starts it if it isn't or if
// another window is wanted.
func (p *Platform) Launch(id config.AppID, newWindow bool) platform.Result {
	app, ok := desktop.Find(p.appList(), id)
	if !ok {
		return platform.Fail("app_not_found")
	}
	if !newWindow && p.display.raise(id) {
		return platform.OK
	}
	args := commandFor(app, os.Getenv("TERMINAL"), installed)
	if args == nil {
		return platform.Fail("spawn_failed")
	}
	return p.detach(args...)
}

func (p *Platform) detach(args ...string) platform.Result {
	return detach(args, p.options.StartedBy == "systemd", p.options.Home)
}

// OpenURL opens a link in the default app.
func (p *Platform) OpenURL(url string) platform.Result { return p.detach("xdg-open", url) }

// OpenFile opens a file or folder in its default app.
func (p *Platform) OpenFile(path string) platform.Result {
	full := expand(path, p.options.Home)
	if r := checkFile(full); r.Kind != "" {
		return r
	}
	return p.detach("xdg-open", full)
}

// Media controls the active music player.
func (p *Platform) Media(what string) platform.Result { return p.session.media(what) }

// Lock locks the screen through logind, which xss-lock listens to.
func (p *Platform) Lock() platform.Result {
	program, err := exec.LookPath("loginctl")
	if err != nil {
		return platform.Fail("spawn_failed")
	}
	if exec.Command(program, "lock-session").Run() != nil {
		return serviceFailed
	}
	return platform.OK
}

// CloseWindow asks the window in front to close.
func (p *Platform) CloseWindow() platform.Result { return p.display.closeActive() }

// PowerOff shuts the computer down.
func (p *Platform) PowerOff() platform.Result { return p.system.power("PowerOff") }

// Reboot restarts the computer.
func (p *Platform) Reboot() platform.Result { return p.system.power("Reboot") }

// ChangeVolume moves the volume of an output, or of the default one if device is empty.
func (p *Platform) ChangeVolume(device string, steps int) platform.Result {
	return changeVolume(device, steps)
}

// ToggleMute mutes an output, or lets it play again.
func (p *Platform) ToggleMute(device string) platform.Result { return toggleMute(device) }

// editor returns the Editor's program: the one LAMPBOARD_EDITOR names, the one
// installed next to the Daemon, or the one on the PATH.
func editor() (string, bool) {
	if named := os.Getenv("LAMPBOARD_EDITOR"); named != "" {
		return named, true
	}
	if self, err := os.Executable(); err == nil {
		beside := filepath.Join(filepath.Dir(self), "lampboard-editor")
		if _, err := os.Stat(beside); err == nil {
			return beside, true
		}
	}
	path, err := exec.LookPath("lampboard-editor")
	return path, err == nil
}

// StartEditor starts the Editor. If it's already open, the new one brings it to
// the front and ends.
func (p *Platform) StartEditor(args ...string) platform.Result {
	program, ok := editor()
	if !ok {
		return platform.Fail("spawn_failed")
	}
	return p.detach(append([]string{program}, args...)...)
}

// HasEditor reports whether the Editor is installed.
func (p *Platform) HasEditor() bool { _, ok := editor(); return ok }

// Notify shows a notification, without making the caller wait.
func (p *Platform) Notify(text, button string) { go p.session.notify(text, button) }

// AskNotifications does nothing: Linux needs no permission.
func (p *Platform) AskNotifications() {}

// AskAccessibility does nothing: Linux needs no permission.
func (p *Platform) AskAccessibility() {}

// ShowConfirm opens the Confirm Window.
func (p *Platform) ShowConfirm(text string) { p.display.showConfirm(text) }

// HideConfirm closes it.
func (p *Platform) HideConfirm() { p.display.hideConfirm() }

// SetTray updates the Tray Icon.
func (p *Platform) SetTray(s platform.TrayState) { p.session.tray.set(s) }

// AllowSleep lets the computer sleep.
func (p *Platform) AllowSleep() { p.system.AllowSleep() }

// Quit asks the service manager to stop Lampboard, so it isn't started again.
func (p *Platform) Quit() bool {
	var args []string
	switch p.options.StartedBy {
	case "systemd":
		args = []string{"systemctl", "--user", "--no-block", "stop", "lampboard.service"}
	case "shepherd":
		args = []string{"herd", "stop", "lampboard"}
	default:
		return false
	}
	// The stop command has to outlive this process, which it's about to end.
	return p.detach(args...).Kind == ""
}

// serviceDisplay asks the service manager for DISPLAY and XAUTHORITY, for when
// Lampboard started before X did.
func serviceDisplay(startedBy string) (display, authority string) {
	args := map[string][]string{
		"systemd":  {"systemctl", "--user", "show-environment"},
		"shepherd": {"herd", "environment", "root"},
	}[startedBy]
	if args == nil {
		return "", ""
	}
	limit, cancel := context.WithTimeout(context.Background(), 2*time.Second)
	defer cancel()
	out, err := exec.CommandContext(limit, args[0], args[1:]...).Output()
	if err != nil {
		return "", ""
	}
	return environmentValue(out, "DISPLAY"), environmentValue(out, "XAUTHORITY")
}

// environmentValue finds NAME=value in a list with one variable per line.
func environmentValue(list []byte, name string) string {
	lines := bufio.NewScanner(bytes.NewReader(list))
	for lines.Scan() {
		if value, ok := strings.CutPrefix(strings.TrimSpace(lines.Text()), name+"="); ok {
			return strings.Trim(value, `"'`)
		}
	}
	return ""
}
