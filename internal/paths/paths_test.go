package paths

import (
	"strings"
	"testing"
)

func TestFor(t *testing.T) {
	env := func(pairs ...string) func(string) string {
		return func(name string) string {
			for i := 0; i < len(pairs); i += 2 {
				if pairs[i] == name {
					return pairs[i+1]
				}
			}
			return ""
		}
	}
	long := "/" + strings.Repeat("a", 90)
	for name, c := range map[string]struct {
		got, want string
	}{
		"linux":              {For(false, "/home/m", 1000, env("XDG_RUNTIME_DIR", "/run/user/1000")).Socket(), "/run/user/1000/lampboard/lampboard.sock"},
		"linux, no runtime":  {For(false, "/home/m", 1000, env()).Socket(), "/tmp/lampboard-1000/lampboard.sock"},
		"linux, too long":    {For(false, "/home/m", 1000, env("XDG_RUNTIME_DIR", long)).Socket(), "/tmp/lampboard-1000/lampboard.sock"},
		"linux config":       {For(false, "/home/m", 1000, env("XDG_CONFIG_HOME", "/c")).Config, "/c/lampboard"},
		"linux logs":         {For(false, "/home/m", 1000, env("XDG_STATE_HOME", "relative")).Logs, "/home/m/.local/state/lampboard"},
		"mac":                {For(true, "/Users/m", 501, env("TMPDIR", "/t")).Socket(), "/Users/m/Library/Application Support/Lampboard/run/lampboard.sock"},
		"mac, long home":     {For(true, long, 501, env("TMPDIR", "/t")).Socket(), "/t/lampboard/lampboard.sock"},
		"mac, both too long": {For(true, long, 501, env("TMPDIR", long)).Socket(), "/tmp/lampboard-501/lampboard.sock"},
		"mac, long, no $TMP": {For(true, long, 501, env()).Socket(), "/tmp/lampboard-501/lampboard.sock"},
	} {
		if c.got != c.want {
			t.Errorf("%s: got %s, want %s", name, c.got, c.want)
		}
	}
}
