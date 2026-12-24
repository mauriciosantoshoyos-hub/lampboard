package shell

import (
	"sync"

	"lampboard/internal/config"
	"lampboard/internal/core"
	"lampboard/internal/keys"
	"lampboard/internal/midi"
	"lampboard/internal/platform"
)

// fake is a Platform with a pretend controller, keyboard and desktop.
type fake struct {
	platform.Events
	mu       sync.Mutex
	did      []string
	lights   map[byte][2]byte // by note: channel and velocity
	sysex    int
	shaded   map[byte]bool // the Pads that got a shade
	lose     map[byte]int  // how many more messages about a Pad go missing
	most     int           // the most messages that came at once
	held     bool
	world    core.World
	fail     map[string]string // an error kind for each kind of call
	explode  bool
	editor   func()
	noEditor bool
}

func newFake() *fake {
	return &fake{lights: map[byte][2]byte{}, shaded: map[byte]bool{}, lose: map[byte]int{}, fail: map[string]string{}, world: core.World{
		Apps: map[config.AppID]bool{"firefox.desktop": true, "emacs.desktop": true},
	}}
}

func (f *fake) note(what string) platform.Result {
	f.mu.Lock()
	defer f.mu.Unlock()
	f.did = append(f.did, what)
	return platform.Fail(f.fail[what])
}

func (f *fake) history() []string {
	f.mu.Lock()
	defer f.mu.Unlock()
	return append([]string{}, f.did...)
}

func (f *fake) light(note byte) [2]byte {
	f.mu.Lock()
	defer f.mu.Unlock()
	return f.lights[note]
}

func (f *fake) Start(e platform.Events) { f.Events = e; e.Post(core.LockDetection{Available: true}) }
func (f *fake) Stop()                   { f.note("stop") }
func (f *fake) Reconnect()              { f.note("reconnect") }
func (f *fake) SendMIDI(messages []midi.Message) {
	f.mu.Lock()
	defer f.mu.Unlock()
	f.most = max(f.most, len(messages))
	for _, m := range messages {
		about := m[1]
		if m[0] == 0xF0 {
			about = m[7]
		}
		if f.lose[about] > 0 {
			f.lose[about]--
			continue
		}
		if m[0] == 0xF0 {
			f.sysex++
			if len(m) == 16 && m[4] == 0x24 {
				f.shaded[m[7]] = true
			}
			continue
		}
		f.lights[m[1]] = [2]byte{m[0] & 0x0F, m[2]}
	}
}
func (f *fake) KeyHeld() bool { f.mu.Lock(); defer f.mu.Unlock(); return f.held }

// setUp reports whether any SysEx was sent. A real APC mini mk2 stopped lighting its Pads after two that Lampboard once sent.
func (f *fake) setUp() bool { f.mu.Lock(); defer f.mu.Unlock(); return f.sysex > 0 }

// shades returns how many Pads were given a color of their own.
func (f *fake) shades() int { f.mu.Lock(); defer f.mu.Unlock(); return len(f.shaded) }

// change alters the fake while the Daemon is running.
func (f *fake) change(how func(*fake)) { f.mu.Lock(); defer f.mu.Unlock(); how(f) }

func (f *fake) SendKeys(combos []keys.Combo) platform.Result {
	f.mu.Lock()
	explode := f.explode
	f.mu.Unlock()
	if explode {
		panic("secret text")
	}
	text := "keys"
	for _, c := range combos {
		text += " " + c.String()
	}
	return f.note(text)
}
func (f *fake) Scroll(int) platform.Result            { return f.note("scroll") }
func (f *fake) SendMediaKey(m string) platform.Result { return f.note("media key " + m) }
func (f *fake) SendLockKeys() platform.Result         { return f.note("lock keys") }
func (f *fake) ReleaseKeys()                          { f.note("release") }
func (f *fake) Look() core.World                      { f.mu.Lock(); defer f.mu.Unlock(); return f.world }
func (f *fake) Launch(a config.AppID, again bool) platform.Result {
	if again {
		return f.note("launch another " + string(a))
	}
	return f.note("launch " + string(a))
}
func (f *fake) OpenURL(u string) platform.Result         { return f.note("url " + u) }
func (f *fake) OpenFile(p string) platform.Result        { return f.note("file " + p) }
func (f *fake) Media(m string) platform.Result           { return f.note("media " + m) }
func (f *fake) Lock() platform.Result                    { return f.note("lock") }
func (f *fake) CloseWindow() platform.Result             { return f.note("close window") }
func (f *fake) PowerOff() platform.Result                { return f.note("power off") }
func (f *fake) Reboot() platform.Result                  { return f.note("reboot") }
func (f *fake) ChangeVolume(string, int) platform.Result { return f.note("volume") }
func (f *fake) ToggleMute(device string) platform.Result { return f.note("mute " + device) }
func (f *fake) StartEditor(...string) platform.Result {
	if f.editor != nil {
		f.editor()
	}
	return f.note("editor")
}
func (f *fake) HasEditor() bool              { return !f.noEditor }
func (f *fake) Notify(text, button string)   { f.note("notify " + text + "|" + button) }
func (f *fake) AskAccessibility()            { f.note("ask accessibility") }
func (f *fake) AskNotifications()            { f.note("ask notifications") }
func (f *fake) ShowConfirm(text string)      { f.note("confirm " + text) }
func (f *fake) HideConfirm()                 { f.note("hide confirm") }
func (f *fake) SetTray(s platform.TrayState) { f.note("tray " + s.Status) }
func (f *fake) AllowSleep()                  { f.note("allow sleep") }
func (f *fake) Quit() bool                   { f.note("quit"); return false }
