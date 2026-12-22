// Package paths works out where Lampboard keeps its files.
package paths

import (
	"fmt"
	"path/filepath"
)

// Paths are the folders and files for one user.
type Paths struct {
	Config  string // the Config folder
	Logs    string // the default log folder
	Runtime string // the socket folder
}

// The longest socket paths each OS allows.
const (
	maxLinuxSocket = 107
	maxMacSocket   = 103
)

// Socket returns the Link socket's path.
func (p Paths) Socket() string { return filepath.Join(p.Runtime, "lampboard.sock") }

// DaemonLock returns the path of the lock that keeps the Daemon to one instance.
func (p Paths) DaemonLock() string { return filepath.Join(p.Runtime, "lampboard.lock") }

// EditorLock returns the path of the lock the Editor holds while it's open.
func (p Paths) EditorLock() string { return filepath.Join(p.Runtime, "editor.lock") }

// For returns the paths for a user. env reads an environment variable, and
// returns "" for one that's unset.
func For(mac bool, home string, uid int, env func(string) string) Paths {
	fallback := fmt.Sprintf("/tmp/lampboard-%d", uid)
	if mac {
		support := filepath.Join(home, "Library/Application Support/Lampboard")
		options := []string{filepath.Join(support, "run")}
		if tmp := env("TMPDIR"); tmp != "" {
			options = append(options, filepath.Join(tmp, "lampboard"))
		}
		return Paths{Config: support, Logs: filepath.Join(home, "Library/Logs/Lampboard"), Runtime: firstFitting(options, fallback, maxMacSocket)}
	}
	var options []string
	if run := env("XDG_RUNTIME_DIR"); run != "" {
		options = append(options, filepath.Join(run, "lampboard"))
	}
	return Paths{
		Config:  filepath.Join(XDG(env, "XDG_CONFIG_HOME", home, ".config"), "lampboard"),
		Logs:    filepath.Join(XDG(env, "XDG_STATE_HOME", home, ".local/state"), "lampboard"),
		Runtime: firstFitting(options, fallback, maxLinuxSocket),
	}
}

func firstFitting(folders []string, fallback string, limit int) string {
	for _, f := range folders {
		if len(filepath.Join(f, "lampboard.sock")) <= limit {
			return f
		}
	}
	return fallback
}

// XDG returns an XDG folder: the variable's value, or its default under home. A
// relative value is ignored, as the XDG rules say.
func XDG(env func(string) string, name, home, fallback string) string {
	if v := env(name); filepath.IsAbs(v) {
		return v
	}
	return filepath.Join(home, fallback)
}
