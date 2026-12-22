package shell

import (
	"errors"
	"io/fs"
	"os"
	"path/filepath"
	"syscall"

	"lampboard/internal/config"
	"lampboard/internal/core"
	"lampboard/internal/logs"
)

// readConfig reads the Config, the Settings file and scan.json, and judges each
// file on its own.
func readConfig(folder string, rules config.Rules, look func() core.World) core.ConfigLoaded {
	name := rules.Layout.ID + ".json"
	out := core.ConfigLoaded{World: look()}
	data, err := os.ReadFile(filepath.Join(folder, name))
	switch {
	case errors.Is(err, fs.ErrNotExist):
		out.ConfigMissing = true
	case err != nil:
		out.ConfigReason = name + ": can't be read (" + logs.ErrorKind(err) + ")"
	default:
		if parsed, rejected := config.ParseConfig(data, name, rules); rejected != nil {
			out.ConfigReason = rejected.Error()
		} else {
			out.Config = &parsed
		}
	}
	out.Settings, out.SettingsWhy = readSettings(folder, rules)
	if data, err := os.ReadFile(filepath.Join(folder, "scan.json")); err == nil {
		if names, ok := config.ParseScanNames(data); ok {
			out.World.Scan = names
		}
	}
	return out
}

// readSettings reads the Settings file. A missing one gives the defaults.
func readSettings(folder string, rules config.Rules) (settings *config.Settings, reason string) {
	const name = "settings.json"
	data, err := os.ReadFile(filepath.Join(folder, name))
	if errors.Is(err, fs.ErrNotExist) {
		defaults := config.DefaultSettings()
		return &defaults, ""
	}
	if err != nil {
		return nil, name + ": can't be read (" + logs.ErrorKind(err) + ")"
	}
	parsed, rejected := config.ParseSettings(data, name, rules)
	if rejected != nil {
		return nil, rejected.Error()
	}
	return &parsed, ""
}

// SafeFolder creates the socket folder if it isn't there, and checks that it's a
// real folder that belongs to this user and that nobody else can open.
func SafeFolder(path string) error {
	if err := os.MkdirAll(filepath.Dir(path), 0o700); err != nil {
		return err
	}
	if err := os.Mkdir(path, 0o700); err != nil && !errors.Is(err, fs.ErrExist) {
		return err
	}
	info, err := os.Lstat(path)
	if err != nil {
		return err
	}
	stat, ok := info.Sys().(*syscall.Stat_t)
	if !ok || !info.IsDir() || int(stat.Uid) != os.Getuid() || info.Mode().Perm() != 0o700 {
		return errUnsafe
	}
	return nil
}

var errUnsafe = errors.New("the socket folder isn't safe to use")

// TakeLock takes an exclusive lock on a file. ok is false if another process has
// it. The lock lasts until the returned file is closed or the process ends.
func TakeLock(path string) (file *os.File, ok bool, err error) {
	file, err = os.OpenFile(path, os.O_CREATE|os.O_RDWR, 0o600)
	if err != nil {
		return nil, false, err
	}
	err = syscall.Flock(int(file.Fd()), syscall.LOCK_EX|syscall.LOCK_NB)
	if err == nil {
		return file, true, nil
	}
	file.Close() // it was only opened to try the lock
	if errors.Is(err, syscall.EWOULDBLOCK) {
		return nil, false, nil
	}
	return nil, false, err
}

// lockHeld reports whether another process holds the lock on a file.
func lockHeld(path string) bool {
	file, err := os.OpenFile(path, os.O_RDWR, 0)
	if err != nil {
		return false
	}
	defer file.Close()
	return errors.Is(syscall.Flock(int(file.Fd()), syscall.LOCK_EX|syscall.LOCK_NB), syscall.EWOULDBLOCK)
}
