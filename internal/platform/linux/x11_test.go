package linux

import (
	"fmt"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"testing"
	"time"

	"github.com/jezek/xgb/xproto"

	"lampboard/internal/config"
	"lampboard/internal/core"
	"lampboard/internal/keys"
)

// startX runs a throwaway X server with i3 in it.
func startX(t *testing.T) (stop func()) {
	t.Helper()
	for _, program := range []string{"Xvfb", "i3", "xterm"} {
		if !installed(program) {
			t.Skipf("%s isn't installed", program)
		}
	}
	read, write, err := os.Pipe()
	if err != nil {
		t.Fatal(err)
	}
	server := exec.Command("Xvfb", "-displayfd", "3", "-screen", "0", "1280x800x24")
	server.ExtraFiles = []*os.File{write}
	if err := server.Start(); err != nil {
		t.Fatal(err)
	}
	write.Close()
	number := make([]byte, 16)
	n, err := read.Read(number)
	if err != nil {
		t.Fatal(err)
	}
	t.Setenv("DISPLAY", ":"+strings.TrimSpace(string(number[:n])))
	settings := filepath.Join(t.TempDir(), "i3")
	if err := os.WriteFile(settings, []byte("# i3 config file (v4)\nfont pango:monospace 8\n"), 0o600); err != nil {
		t.Fatal(err)
	}
	manager := exec.Command("i3", "-c", settings)
	if err := manager.Start(); err != nil {
		t.Fatal(err)
	}
	time.Sleep(700 * time.Millisecond)
	return func() {
		_ = manager.Process.Kill()
		_ = manager.Wait()
		_ = server.Process.Kill()
		_ = server.Wait()
	}
}

func eventually(t *testing.T, what string, ok func() bool) {
	t.Helper()
	for end := time.Now().Add(6 * time.Second); time.Now().Before(end); time.Sleep(20 * time.Millisecond) {
		if ok() {
			return
		}
	}
	t.Fatal("timed out: ", what)
}

func TestOnARealXServer(t *testing.T) {
	stop := startX(t)
	stopped := false
	defer func() {
		if !stopped {
			stop()
		}
	}()
	names := table(t)
	events := make(chan core.Event, 256)
	last := core.Focus{}
	up := false
	drain := func() {
		for {
			select {
			case e := <-events:
				switch e := e.(type) {
				case core.Focus:
					last = e
				case core.Display:
					up = e.Up
				}
			default:
				return
			}
		}
	}
	match := func(class string) config.AppID {
		if class == "" {
			return ""
		}
		return config.AppID(strings.ToLower(class) + ".desktop")
	}
	d := newDisplay(names, match, func(e core.Event) { events <- e }, func() {}, func() (string, string) { return "", "" })
	go d.run()
	defer d.stop()
	eventually(t, "connecting", func() bool { drain(); return up })

	typed := filepath.Join(t.TempDir(), "typed")
	first := exec.Command("xterm", "-class", "First", "-e", "sh", "-c", "cat > "+typed)
	second := exec.Command("xterm", "-class", editorWMClass)
	for _, c := range []*exec.Cmd{first, second} {
		if err := c.Start(); err != nil {
			t.Fatal(err)
		}
		defer func() { _ = c.Process.Kill(); _ = c.Wait() }()
		time.Sleep(500 * time.Millisecond)
	}
	eventually(t, "the Editor being recognized", func() bool { drain(); return last.Editor && last.App == "" })
	if d.raise("nothing.desktop") {
		t.Error("an app that isn't open can't be raised")
	}
	if !d.raise("first.desktop") {
		t.Fatal("the open app should be raised")
	}
	eventually(t, "focus moving", func() bool { drain(); return last.App == "first.desktop" })
	time.Sleep(200 * time.Millisecond)

	combos, _ := keys.ParseSequence(names, "h i minus S-h underscore Return")
	if got := d.sendKeys(combos); got.Kind != "" {
		t.Fatal(got)
	}
	eventually(t, "typing", func() bool { b, _ := os.ReadFile(typed); return string(b) == "hi-H_\n" })
	if d.keyHeld() {
		t.Error("nothing should be left down")
	}

	conn := d.connection()
	shift := d.keymap[names["Shift_L"]].code
	if err := d.key(conn, shift, true); err != nil {
		t.Fatal(err)
	}
	if d.keyHeld() {
		t.Error("a key Lampboard holds itself doesn't count")
	}
	d.mu.Lock()
	d.held = nil // now it looks like the person is holding it
	d.mu.Unlock()
	if !d.keyHeld() {
		t.Error("a held Shift should count")
	}
	d.releaseKeys()
	if d.keyHeld() {
		t.Error("releaseKeys should let go of every modifier")
	}
	if got := d.scroll(-3); got.Kind != "" {
		t.Error(got)
	}

	time.Sleep(300 * time.Millisecond) // scrolling at the pointer can move focus first
	drain()
	before := last
	d.showConfirm("Press again to shut down")
	time.Sleep(300 * time.Millisecond)
	image, err := xproto.GetImage(conn, xproto.ImageFormatZPixmap, xproto.Drawable(d.popup), 0, 0, 400, 100, 0xFFFFFFFF).Reply()
	if err != nil {
		t.Fatal(err)
	}
	ink := 0
	for i := 0; i < len(image.Data); i += 4 {
		if image.Data[i] == confirmInk&0xFF {
			ink++
		}
	}
	if ink < 200 {
		t.Errorf("the text wasn't drawn: %d lit pixels", ink)
	}
	if os.Getenv("LAMPBOARD_SCREENSHOT") != "" {
		_ = exec.Command("import", "-window", "root", os.Getenv("LAMPBOARD_SCREENSHOT")).Run()
	}
	drain()
	if last != before {
		t.Errorf("the Confirm Window must not take focus: %+v then %+v", before, last)
	}
	d.hideConfirm()

	// Closing asks the window in front, and leaves the others alone.
	if !d.raise("first.desktop") {
		t.Fatal("the open app should be raised")
	}
	eventually(t, "focus moving back", func() bool { drain(); return last.App == "first.desktop" })
	gone := make(chan struct{})
	go func() { _ = first.Wait(); close(gone) }()
	if got := d.closeActive(); got.Kind != "" {
		t.Fatal(got)
	}
	eventually(t, "the window closing", func() bool {
		select {
		case <-gone:
			return true
		default:
			return false
		}
	})
	eventually(t, "the other window getting focus", func() bool { drain(); return last.Editor })
	_ = second.Process.Kill()
	eventually(t, "no window being left", func() bool { drain(); return last.Window == 0 })
	if got := d.closeActive(); got.Kind != "no_window" {
		t.Error(got)
	}

	stop()
	stopped = true
	eventually(t, "noticing X is gone", func() bool { drain(); return !up })
	if got := d.sendKeys(combos); got != displayFailed {
		t.Error(got)
	}
	again := startX(t)
	defer again()
	eventually(t, "reconnecting", func() bool { drain(); return up })
	_ = fmt.Sprint()
}
