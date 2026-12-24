package shell

import (
	"bufio"
	"encoding/json"
	"fmt"
	"math/rand"
	"net"
	"os"
	"path/filepath"
	"runtime"
	"slices"
	"strings"
	"testing"
	"time"

	"lampboard/internal/config"
	"lampboard/internal/core"
	"lampboard/internal/midi"
	"lampboard/internal/paths"
	"lampboard/shared"
)

type rig struct {
	*Daemon
	t    *testing.T
	fake *fake
	done chan error
}

const goodConfig = `{"schema":1,"controller":"apc-mini-mk2","layers":[{"id":"default","mappings":[
{"control":"pad-1-1","color":"orange","action":{"type":"launch_app","app":"firefox.desktop"}},
{"control":"pad-1-2","color":"purple","action":{"type":"launch_app","app":"emacs.desktop"}},
{"control":"pad-2-1","action":{"type":"open_url","url":"https://secret.example/page"}},
{"control":"pad-2-2","action":{"type":"open_file","path":"/secret/path"}},
{"control":"pad-2-3","action":{"type":"run_command","command":"echo secret-command; exit 4"}},
{"control":"pad-2-4","action":{"type":"media_control","media":"next"}},
{"control":"pad-8-1","color":"sky","action":{"type":"send_shortcut","name":"Copy","keys":"C-c"}},
{"control":"pad-3-3","action":{"type":"launch_app","app":"emacs.desktop","new_window":true}},
{"control":"pad-8-7","action":{"type":"close_window"}},
{"control":"pad-8-8","action":{"type":"lock_screen"}},
{"control":"fader-1","action":{"type":"volume"}},{"control":"fader-2","action":{"type":"scroll"}}]}]}`

func newRig(t *testing.T, configText, settingsText string) *rig {
	t.Helper()
	dir := t.TempDir()
	p := paths.Paths{Config: dir + "/config", Logs: dir + "/logs", Runtime: dir + "/run"}
	for _, folder := range []string{p.Config, p.Runtime} {
		if err := os.MkdirAll(folder, 0o700); err != nil {
			t.Fatal(err)
		}
	}
	rules, err := config.LoadRules(shared.Files, "apc-mini-mk2", "linux")
	if err != nil {
		t.Fatal(err)
	}
	builtIn, err := config.LoadBuiltIn(shared.Files, rules)
	if err != nil {
		t.Fatal(err)
	}
	f := newFake()
	r := &rig{t: t, fake: f, done: make(chan error, 1), Daemon: New(Options{
		Paths: p, Rules: rules, Platform: f, Home: dir, Clean: true,
		Env: core.Env{Layout: rules.Layout, Table: rules.Table, Builtin: builtIn.Translations, Shortcuts: builtIn.Shortcuts, StartedBy: "none"},
	})}
	r.save("apc-mini-mk2.json", configText)
	r.save("settings.json", settingsText)
	go func() { r.done <- r.Run() }()
	r.wait("the socket", func() bool { _, err := os.Stat(p.Socket()); return err == nil })
	r.wait("the Platform", func() bool { return slices.Contains(f.history(), "release") })
	f.Plugged(1)
	r.wait("the lights", func() bool { return f.light(119) == [2]byte{0, 0} })
	if f.setUp() && !strings.Contains(configText, "purple-4") {
		t.Error("the controller was sent a SysEx message")
	}
	return r
}

func (r *rig) save(name, text string) {
	r.t.Helper()
	if text == "" {
		return
	}
	if err := os.WriteFile(filepath.Join(r.Paths.Config, name), []byte(text), 0o600); err != nil {
		r.t.Fatal(err)
	}
}

func (r *rig) wait(what string, ok func() bool) {
	r.t.Helper()
	for end := time.Now().Add(5 * time.Second); time.Now().Before(end); time.Sleep(5 * time.Millisecond) {
		if ok() {
			return
		}
	}
	r.t.Fatalf("timed out waiting for %s; did %q", what, r.fake.history())
}

func (r *rig) waitFor(what string) {
	r.t.Helper()
	r.wait(what, func() bool { return slices.Contains(r.fake.history(), what) })
}

func (r *rig) press(note byte) {
	r.fake.Bytes([]byte{0x90, note, 127})
	r.fake.Bytes([]byte{0x80, note, 0})
}

func (r *rig) stop() {
	r.t.Helper()
	r.Stop("test")
	select {
	case err := <-r.done:
		if err != nil {
			r.t.Fatal(err)
		}
	case <-time.After(5 * time.Second):
		r.t.Fatal("didn't stop")
	}
}

func (r *rig) logText() string {
	data, _ := os.ReadFile(filepath.Join(r.Paths.Logs, "daemon.log"))
	return string(data)
}

type conn struct {
	net.Conn
	*bufio.Reader
	t *testing.T
}

func (r *rig) dial() *conn {
	r.t.Helper()
	c, err := net.Dial("unix", r.Paths.Socket())
	if err != nil {
		r.t.Fatal(err)
	}
	return &conn{c, bufio.NewReader(c), r.t}
}

func (c *conn) Read(b []byte) (int, error) { return c.Reader.Read(b) }

func (c *conn) next() map[string]any {
	c.t.Helper()
	if err := c.SetReadDeadline(time.Now().Add(5 * time.Second)); err != nil {
		c.t.Fatal(err)
	}
	line, err := c.ReadBytes('\n')
	if err != nil {
		return nil
	}
	var m map[string]any
	if err := json.Unmarshal(line, &m); err != nil {
		c.t.Fatal(err)
	}
	return m
}

// ask sends a request and returns the first message that carries its id.
func (c *conn) ask(line string) map[string]any {
	c.t.Helper()
	fmt.Fprintln(c.Conn, line)
	for m := c.next(); m != nil; m = c.next() {
		if m["id"] != nil {
			return m
		}
	}
	c.t.Fatalf("no answer to %s", line)
	return nil
}

func TestEverythingEndToEnd(t *testing.T) {
	r := newRig(t, goodConfig, `{"schema":1,"log":{"level":"debug"}}`)
	r.wait("orange", func() bool { return r.fake.light(56) == [2]byte{6, 9} })
	for note, want := range map[byte]string{
		56: "launch firefox.desktop", 48: "url https://secret.example/page", 49: "file /secret/path", 51: "media next", 0: "keys C-c", 7: "lock",
	} {
		r.press(note)
		r.waitFor(want)
	}
	r.press(50)
	r.wait("the exit code", func() bool { return strings.Contains(r.logText(), `"reason":"exit_status","code":"4"`) })
	r.fake.Post(core.Focus{Window: 5, App: "emacs.desktop"})
	time.Sleep(200 * time.Millisecond)
	r.press(0)
	r.waitFor("keys M-w")
	r.fake.Bytes([]byte{0xB0, 49, 64})
	time.Sleep(40 * time.Millisecond)
	r.fake.Bytes([]byte{0xB0, 49, 127})
	r.waitFor("scroll")
	if got := r.fake.light(101); got != [2]byte{0, 2} {
		t.Errorf("the Scroll Light should blink, got %v", got)
	}
	r.fake.change(func(f *fake) { f.explode = true })
	r.fake.Bytes([]byte{0xB0, 49, 64})
	time.Sleep(200 * time.Millisecond)
	r.press(0)
	r.wait("the panic", func() bool { return strings.Contains(r.logText(), `"ev":"action.panic"`) })
	r.stop()
	if got := r.fake.light(56); got[1] != 0 {
		t.Errorf("stopping turns the Pads off, got %v", got)
	}
	log := r.logText()
	for _, secret := range []string{"secret", "C-c", "M-w", "https", r.Paths.Config} {
		if strings.Contains(log, secret) {
			t.Errorf("the log holds %q:\n%s", secret, log)
		}
	}
	for _, line := range strings.Split(strings.TrimSpace(log), "\n") {
		if !json.Valid([]byte(line)) {
			t.Errorf("not JSON: %s", line)
		}
	}
}

func TestLink(t *testing.T) {
	r := newRig(t, goodConfig, "")
	c := r.dial()
	if m := c.next(); m["type"] != "hello" || m["protocol"] != 1.0 {
		t.Fatalf("hello first: %v", m)
	}
	if m := c.next(); m["type"] != "state" || m["id"] != nil || m["controller"] != "connected" || m["status_text"] != "Running" {
		t.Fatalf("then state: %v", m)
	}
	if m := c.ask(`{"type":"get_state","id":"s"}`); m["type"] != "state" || m["id"] != "s" {
		t.Fatalf("%v", m)
	}
	if m := c.ask(`{"type":"dance","id":"d"}`); m["error_kind"] != "unknown_type" {
		t.Fatalf("%v", m)
	}
	if m := c.ask(`{"type":"test_action","id":"t","action":{"type":"launch_app"}}`); m["error_kind"] != "bad_request" {
		t.Fatalf("%v", m)
	}
	if m := c.ask(`{"type":"test_action","id":"t","action":{"type":"launch_app","app":"emacs.desktop"}}`); m["type"] != "test_result" || m["ok"] != true {
		t.Fatalf("%v", m)
	}

	r.save("apc-mini-mk2.json", strings.Replace(goodConfig, `"orange"`, `"teal"`, 1))
	time.Sleep(100 * time.Millisecond)
	if r.fake.light(56) != [2]byte{6, 9} {
		t.Fatal("editing the file without a reload changes nothing")
	}
	second := r.dial() // like `lampboard reload`, while the Editor is connected
	if m := second.ask(`{"type":"reload_config","id":"r"}`); m["type"] != "config_result" || m["accepted"] != true {
		t.Fatalf("%v", m)
	}
	r.wait("teal", func() bool { return r.fake.light(56) == [2]byte{6, 77} })

	r.save("apc-mini-mk2.json", `{"schema":1,`)
	r.save("settings.json", `{"schema":1,"controller":{"held_key_notice":false}}`)
	if m := second.ask(`{"type":"reload_config","id":"r"}`); m["accepted"] != false || !strings.HasPrefix(m["reason"].(string), "apc-mini-mk2.json: invalid JSON at line 1") {
		t.Fatalf("%v", m)
	}
	r.fake.change(func(f *fake) { f.held = true })
	r.press(56)
	time.Sleep(100 * time.Millisecond)
	if h := strings.Join(r.fake.history(), "\n"); strings.Contains(h, "notify") {
		t.Fatal("the good Settings file should have been applied anyway")
	}
	if err := os.Remove(filepath.Join(r.Paths.Config, "apc-mini-mk2.json")); err != nil {
		t.Fatal(err)
	}
	if m := second.ask(`{"type":"reload_config","id":"r"}`); m["reason"] != "Config file missing" {
		t.Fatalf("%v", m)
	}
	if r.fake.light(56) != [2]byte{6, 77} {
		t.Fatal("the last accepted Config stays")
	}

	fmt.Fprintln(second.Conn, `{"type":"pause"}`)
	for m := second.next(); m != nil; m = second.next() {
	}
	info, err := os.Stat(r.Paths.Socket())
	if err != nil || info.Mode().Perm() != 0o600 {
		t.Fatalf("socket mode %v %v", info.Mode(), err)
	}
	r.stop()
}

func TestLineLimit(t *testing.T) {
	r := newRig(t, "", "")
	c := r.dial()
	line := func(n int) string {
		head, tail := `{"type":"get_state","id":"a","x":"`, `"}`
		return head + strings.Repeat("a", n-len(head)-len(tail)) + tail
	}
	if m := c.ask(line(4 << 20)); m["type"] != "state" {
		t.Fatal("exactly 4 MiB is accepted")
	}
	go fmt.Fprintln(c.Conn, line(4<<20+1))
	for m := c.next(); m != nil; m = c.next() {
	}
	r.stop()
}

func TestShiftStartsTheEditor(t *testing.T) {
	r := newRig(t, goodConfig, "")
	shown := make(chan map[string]any, 1)
	r.fake.editor = func() {
		_, _, err := TakeLock(r.Paths.EditorLock())
		if err != nil {
			t.Error(err)
		}
		c := r.dial()
		go func() {
			for m := c.next(); m != nil; m = c.next() {
				if m["type"] == "show" {
					shown <- m
				}
			}
		}()
	}
	r.press(122)
	select {
	case m := <-shown:
		if m["target"] != "editor" {
			t.Fatalf("%v", m)
		}
	case <-time.After(5 * time.Second):
		t.Fatal("no show message")
	}
	r.stop()
}

func TestSocketFolder(t *testing.T) {
	dir := t.TempDir()
	if err := SafeFolder(dir + "/new"); err != nil {
		t.Fatal(err)
	}
	if err := os.Mkdir(dir+"/open", 0o755); err != nil {
		t.Fatal(err)
	}
	if err := os.Symlink(dir+"/new", dir+"/link"); err != nil {
		t.Fatal(err)
	}
	for _, bad := range []string{"/open", "/link"} {
		if SafeFolder(dir+bad) == nil {
			t.Errorf("%s should be refused", bad)
		}
	}
}

func TestWakeClock(t *testing.T) {
	start := time.Now()
	w := newWakeClock(start)
	if w.jumped(start.Add(5 * time.Second)) {
		t.Fatal("5 ordinary seconds aren't a sleep")
	}
	if w.jumped(start.Add(10 * time.Second).In(time.FixedZone("elsewhere", 3600))) {
		t.Fatal("a new time zone isn't a sleep")
	}
}

// A short soak: random input, reloads and broken Configs, then a check for leaks.
func TestRandomInputLeaksNothing(t *testing.T) {
	before := runtime.NumGoroutine()
	r := newRig(t, goodConfig, "")
	c := r.dial()
	random := rand.New(rand.NewSource(1))
	for i := 0; i < 3000; i++ {
		switch random.Intn(12) {
		case 0:
			r.fake.Bytes([]byte{0xB0, byte(48 + random.Intn(9)), byte(random.Intn(128))})
		case 1:
			junk := make([]byte, random.Intn(20))
			random.Read(junk)
			r.fake.Bytes(junk)
		case 2:
			r.fake.Post(core.Focus{Window: uint32(random.Intn(5)), App: "emacs.desktop"})
		case 3:
			if i%50 == 0 {
				text := []string{goodConfig, "{", `{"schema":2}`}[random.Intn(3)]
				r.save("apc-mini-mk2.json", text)
				c.ask(`{"type":"reload_config","id":"r"}`)
			}
		case 4:
			r.fake.Pulled()
			r.fake.Plugged(1)
		default:
			r.press(byte(random.Intn(128)))
		}
		time.Sleep(200 * time.Microsecond)
	}
	r.stop()
	c.Close()
	r.wait("goroutines to end", func() bool { return runtime.NumGoroutine() <= before+3 })
}

func TestShadesAreOnlySentForShades(t *testing.T) {
	r := newRig(t, strings.Replace(goodConfig, `"color":"purple"`, `"color":"purple-4"`, 1), "")
	defer r.stop()
	r.wait("the shade", func() bool { return r.fake.light(57) == [2]byte{6, 81} && r.fake.shades() == 1 })
}

// The real controller now and then misses a message, and doesn't say so.
func TestAMissedLightIsSentAgain(t *testing.T) {
	r := newRig(t, strings.Replace(goodConfig, `"color":"purple"`, `"color":"purple-4"`, 1), "")
	defer r.stop()
	time.Sleep(settle + touchUps[0] + touchUps[1] + 300*time.Millisecond) // until only a change can cause messages
	r.fake.change(func(f *fake) {
		f.lights, f.shaded, f.most = map[byte][2]byte{}, map[byte]bool{}, 0
		f.lose = map[byte]int{56: 1, 57: 3} // the shade's two messages, and the first time they're sent again
	})
	r.fake.Post(core.Tray{Pause: true})
	r.wait("the lost lights", func() bool { return r.fake.light(56)[1] != 0 && r.fake.shades() == 1 })
	r.fake.change(func(f *fake) {
		if f.lights[57] != [2]byte{} {
			t.Error("sending a shade again must not flash its plain color")
		}
		if f.most > midi.BatchSize+1 {
			t.Error("too many messages at once:", f.most)
		}
	})
}

// In MIDI Mode, the lights belong to whatever music software sets them to.
func TestMIDIModeLeavesTheLightsAlone(t *testing.T) {
	r := newRig(t, goodConfig, "")
	defer r.stop()
	time.Sleep(settle + touchUps[0] + touchUps[1] + 300*time.Millisecond)
	r.press(119)
	r.wait("the Pads going dark", func() bool { return r.fake.light(56)[1] == 0 && r.fake.light(119)[1] == 1 })
	time.Sleep(touchUps[0] + touchUps[1] + 300*time.Millisecond)
	theirs := [2]byte{6, 21}
	r.fake.change(func(f *fake) { f.lights[56], f.lights[0] = theirs, theirs })
	r.fake.Post(core.Focus{Window: 9, App: "emacs.desktop"})
	r.fake.Post(core.Sleeping{})
	r.fake.Post(core.Waking{})
	time.Sleep(settle + touchUps[0] + touchUps[1] + 300*time.Millisecond)
	if r.fake.light(56) != theirs || r.fake.light(0) != theirs || r.fake.light(119)[1] != 1 {
		t.Fatal("their lights were changed", r.fake.light(56), r.fake.light(0), r.fake.light(119))
	}
	r.press(119)
	r.wait("every light coming back", func() bool {
		return r.fake.light(56)[1] != 21 && r.fake.light(0)[1] != 21 && r.fake.light(119)[1] == 0
	})
}

func TestAnotherWindow(t *testing.T) {
	r := newRig(t, goodConfig, "")
	defer r.stop()
	r.press(42)
	r.wait("another window", func() bool { return slices.Contains(r.fake.history(), "launch another emacs.desktop") })
}

func TestCloseWindow(t *testing.T) {
	r := newRig(t, goodConfig, "")
	defer r.stop()
	r.press(6)
	r.wait("the window closing", func() bool { return slices.Contains(r.fake.history(), "close window") })
}

func TestASetupIsAFolderOfFiles(t *testing.T) {
	r := newRig(t, "", "")
	c := r.dial()
	defer c.Close()
	folder := filepath.Join(r.Paths.Config, "apc-mini-mk2")
	if err := os.Mkdir(folder, 0o700); err != nil {
		t.Fatal(err)
	}
	r.save("apc-mini-mk2/default.json", `{"linux":{"id":"default","mappings":[{"control":"pad-1-1","color":"lime","action":{"type":"reboot"}}]}}`)
	r.save("apc-mini-mk2/a.json", `{"linux":{"id":"a.desktop","layer":[{"color":"skyy","shortcuts":["Copy"]}]}}`)
	r.save("apc-mini-mk2/notes.txt", "not a setup file")
	r.save("apc-mini-mk2/.hidden.json", "{")
	reload := func(wantAccepted bool, wantProblems int) {
		t.Helper()
		m := c.ask(`{"type":"reload_config","id":"r"}`)
		problems, _ := m["problems"].([]any)
		if m["accepted"] != wantAccepted || len(problems) != wantProblems {
			t.Fatalf("%v", m)
		}
	}
	reload(true, 1)
	// A dropped-in file is used after a reload, and a fixed one stops being red.
	r.save("apc-mini-mk2/a.json", `{"linux":{"id":"a.desktop","layer":[{"color":"sky","shortcuts":["Copy"]}]}}`)
	reload(true, 0)
	if err := os.RemoveAll(folder); err != nil {
		t.Fatal(err)
	}
	reload(false, 0)
	r.stop()
	if log := r.logText(); !strings.Contains(log, `"ev":"config.problem"`) || !strings.Contains(log, "a.json: /linux/layer/0/color: unknown color") {
		t.Error(log)
	}
}
