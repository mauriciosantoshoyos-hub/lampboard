package linux

import (
	"os"
	"path/filepath"
	"slices"
	"testing"

	"lampboard/internal/desktop"
	"lampboard/internal/keys"
	"lampboard/internal/platform"
	"lampboard/shared"
)

func table(t *testing.T) keys.Table {
	t.Helper()
	out, err := keys.LoadTable(shared.Files)
	if err != nil {
		t.Fatal(err)
	}
	return out
}

func TestKeymap(t *testing.T) {
	names := table(t)
	sym := func(n string) uint32 { return names[n] }
	k := buildKeymap(10, 2, []uint32{
		sym("Control_L"), 0, sym("Alt_L"), 0, sym("Shift_L"), 0, sym("Super_L"), 0,
		'a', 0, sym("minus"), sym("underscore"), 'a', 'A',
	})
	for text, want := range map[string][]byte{
		"a": {14}, "A": {12, 14}, "S-a": {12, 14}, "underscore": {12, 15}, "C-M-S-s-minus": {10, 11, 12, 13, 15}, "b": nil, "mac:0x01": nil,
	} {
		combos, ok := keys.ParseSequence(names, text)
		if !ok {
			t.Fatal(text)
		}
		if got, _ := k.plan(names, combos[0]); !slices.Equal(got, want) {
			t.Errorf("%s: got %v, want %v", text, got, want)
		}
	}
	if on := k.names(names); !on["a"] || !on["underscore"] || on["b"] {
		t.Error("the names on the keyboard are wrong")
	}
}

func TestVolumeChange(t *testing.T) {
	for _, c := range [][3]int{{50, 5, 5}, {98, 5, 2}, {100, 5, 0}, {130, 5, 0}, {130, -5, -5}, {3, -5, -3}, {0, -5, 0}} {
		if got := volumeChange(c[0], c[1]); got != c[2] {
			t.Errorf("volumeChange(%d, %d) = %d, want %d", c[0], c[1], got, c[2])
		}
	}
	text := "Volume: front-left: 42598 /  65% / -11.22 dB,   front-right: 45875 /  70% / -9.30 dB\n        balance 0.05"
	if got, ok := loudest(text); got != 70 || !ok {
		t.Errorf("loudest = %d", got)
	}
	if _, ok := loudest("Volume: n/a"); ok {
		t.Error("no percentage means no volume control")
	}
}

func TestActivePlayer(t *testing.T) {
	var p []player
	if activePlayer(p) != "" {
		t.Fatal("no players")
	}
	p = withStatus(p, "b", true, 0)
	p = withStatus(p, "a", true, 0)
	p = withStatus(p, "c", false, 0)
	if got := activePlayer(p); got != "a" {
		t.Fatalf("a tie goes to the first name, got %s", got)
	}
	p = withStatus(p, "c", true, 1)
	if got := activePlayer(p); got != "c" {
		t.Fatalf("the one that started last, got %s", got)
	}
	for i, n := range []string{"c", "a", "b"} {
		p = withStatus(p, n, false, 2+i)
	}
	if got := activePlayer(p); got != "b" {
		t.Fatalf("the one that changed last, got %s", got)
	}
	if got := activePlayer(without(p, "b")); got != "a" {
		t.Fatalf("got %s", got)
	}
}

func TestMatchPorts(t *testing.T) {
	ports := []port{
		{20, 0, "Midi Through", "Midi Through Port-0"}, {24, 1, "APC mini mk2", "APC mini mk2 Notes"}, {24, 0, "APC mini mk2", "APC mini mk2 Contr"},
		{28, 0, "APC mini mk2", "Control"},
		{32, 0, "APC mini mk2", "APC mini mk2 APC mini mk2 Contr"}, {32, 1, "APC mini mk2", "APC mini mk2 APC mini mk2 Notes"},
		{36, 0, "APC mini mk2", "APC mini mk2 MIDI 1"}, {36, 1, "APC mini mk2", "APC mini mk2 MIDI 2"},
	}
	got := matchPorts(ports, []string{"APC mini mk2 Contr", "APC mini mk2 MIDI 1"})
	if len(got) != 4 || got[0].client != 24 || got[0].number != 0 || got[1].client != 28 || got[2] != ports[4] || got[3] != ports[6] {
		t.Fatalf("%+v", got)
	}
}

func TestReadApps(t *testing.T) {
	dir := t.TempDir()
	write := func(path, text string) {
		full := filepath.Join(dir, path)
		if err := os.MkdirAll(filepath.Dir(full), 0o755); err != nil {
			t.Fatal(err)
		}
		if err := os.WriteFile(full, []byte(text), 0o644); err != nil {
			t.Fatal(err)
		}
	}
	write("one/applications/kde/app.desktop", "[Desktop Entry]\nType=Application\nExec=x")
	write("one/applications/readme.txt", "")
	write("two/applications/b.desktop", "[Desktop Entry]\nType=Application\nExec=y")
	if err := os.Symlink(filepath.Join(dir, "one/applications"), filepath.Join(dir, "one/applications/kde/loop")); err != nil {
		t.Fatal(err)
	}
	env := func(n string) string {
		return map[string]string{"XDG_DATA_HOME": dir + "/one", "XDG_DATA_DIRS": dir + "/two:" + dir + "/none"}[n]
	}
	apps := desktop.Apps(readApps(appFolders(env, "/nobody")))
	if len(apps) != 2 || apps[0].ID != "kde-app.desktop" || apps[1].ID != "b.desktop" || apps[1].Order != 1 {
		t.Fatalf("%+v", apps)
	}
	if got := appFolders(func(string) string { return "" }, "/h"); !slices.Equal(got, []string{"/h/.local/share/applications", "/usr/local/share/applications",
		"/usr/share/applications", "/h/.guix-profile/share/applications", "/h/.guix-home/profile/share/applications", "/run/current-system/profile/share/applications"}) {
		t.Fatalf("%v", got)
	}
}

func TestCommandFor(t *testing.T) {
	has := func(n string) bool { return n == "kitty" }
	if got := commandFor(desktop.App{Exec: "htop %f", Terminal: true}, "kitty", has); !slices.Equal(got, []string{"kitty", "-e", "htop"}) {
		t.Fatalf("%v", got)
	}
	if commandFor(desktop.App{Exec: "htop", Terminal: true}, "gone", has) != nil || commandFor(desktop.App{}, "", has) != nil {
		t.Fatal("should fail")
	}
}

func TestFiles(t *testing.T) {
	for in, want := range map[string]string{"~": "/h", "~/a b": "/h/a b", "/x": "/x"} {
		if got := expand(in, "/h"); got != want {
			t.Errorf("expand(%q) = %q", in, got)
		}
	}
	if got := checkFile("/no/such/file"); got.Kind != "file_not_found" {
		t.Error(got)
	}
	if got := detach([]string{"no-such-program-here"}, false, "/"); got != platform.Fail("spawn_failed") {
		t.Error(got)
	}
	if got := environmentValue([]byte("A=1\nDISPLAY=:1\nXAUTHORITY=\"/x\"\n"), "XAUTHORITY"); got != "/x" {
		t.Error(got)
	}
}

func TestMenu(t *testing.T) {
	labels := func(s platform.TrayState) (out []any) {
		for _, i := range menuItems(s) {
			if l, ok := i.Props["label"]; ok {
				out = append(out, l.Value(), i.Props["enabled"].Value())
			}
		}
		return out
	}
	if got := labels(platform.TrayState{Status: "Paused", Paused: true, Halted: true}); !slices.Equal(got, []any{"Paused", false, "Resume", false, "Reload Config", true, "Quit", true}) {
		t.Fatalf("%v", got)
	}
	if got := labels(platform.TrayState{HasEditor: true}); got[2] != "Open Editor" || got[4] != "Pause" || got[5] != true {
		t.Fatalf("%v", got)
	}
}
