package desktop

import (
	"slices"
	"testing"

	"lampboard/internal/config"
)

func entry(lines string) string { return "[Desktop Entry]\nType=Application\n" + lines }

func TestApps(t *testing.T) {
	apps := Apps([]File{
		{"a.desktop", 0, entry("Hidden=true")},
		{"a.desktop", 1, entry("Exec=a")},
		{"b.desktop", 0, "# note\n" + entry("Exec=first\nStartupWMClass=Bee\nTerminal=true\n[Desktop Action new]\nExec=second")},
		{"b.desktop", 1, entry("Exec=later")},
		{"link.desktop", 0, "[Desktop Entry]\nType=Link\nURL=x"},
		{"broken.desktop", 0, "what is this"},
	})
	if len(apps) != 1 || apps[0].Exec != "first" || !apps[0].Terminal || apps[0].WMClass != "Bee" {
		t.Fatalf("%+v", apps)
	}
}

func TestMatch(t *testing.T) {
	apps := []App{
		{ID: "emacs.desktop", Order: 1}, {ID: "z.desktop", Order: 0, WMClass: "Emacs"}, {ID: "y.desktop", Order: 0, WMClass: "emacs"},
		{ID: "kitty.desktop", Order: 2}, {ID: "x.desktop", Order: 3, WMClass: "emacs"},
	}
	for class, want := range map[string]config.AppID{"emacs": "y.desktop", "Kitty": "kitty.desktop", "nothing": "", "": ""} {
		if got := Match(apps, class); got != want {
			t.Errorf("Match(%q) = %q, want %q", class, got, want)
		}
	}
}

func TestSplitExec(t *testing.T) {
	for in, want := range map[string][]string{
		`firefox %u`:                    {"firefox"},
		`sh -c "echo \"hi\" \$HOME" %F`: {"sh", "-c", `echo "hi" $HOME`},
		`printf 100%%`:                  {"printf", "100%"},
		`a --file=%f b`:                 {"a", "--file=", "b"},
		`a "" b`:                        {"a", "", "b"},
		`a "open`:                       nil,
		``:                              nil,
	} {
		if got := SplitExec(in); !slices.Equal(got, want) {
			t.Errorf("SplitExec(%q) = %q, want %q", in, got, want)
		}
	}
}

func TestTerminal(t *testing.T) {
	has := func(names ...string) func(string) bool {
		return func(n string) bool { return slices.Contains(names, n) }
	}
	for _, c := range []struct {
		env  string
		has  func(string) bool
		want string
	}{{"kitty", has("kitty", "x-terminal-emulator"), "kitty"}, {"gone", has("x-terminal-emulator"), "x-terminal-emulator"}, {"", has(), ""}} {
		if got, ok := Terminal(c.env, c.has); got != c.want || ok != (c.want != "") {
			t.Errorf("Terminal(%q) = %q, %v", c.env, got, ok)
		}
	}
}
