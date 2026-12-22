package linux

import (
	"errors"
	"io/fs"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"syscall"

	"lampboard/internal/config"
	"lampboard/internal/desktop"
	"lampboard/internal/logs"
	"lampboard/internal/paths"
	"lampboard/internal/platform"
)

// appFolders returns where .desktop files are looked for, in order.
func appFolders(env func(string) string, home string) []string {
	roots := []string{paths.XDG(env, "XDG_DATA_HOME", home, ".local/share")}
	shared := env("XDG_DATA_DIRS")
	if shared == "" {
		shared = "/usr/local/share:/usr/share"
	}
	roots = append(roots, filepath.SplitList(shared)...)
	roots = append(roots, filepath.Join(home, ".guix-profile/share"), filepath.Join(home, ".guix-home/profile/share"), "/run/current-system/profile/share")
	var out []string
	for _, r := range roots {
		if r != "" {
			out = append(out, filepath.Join(r, "applications"))
		}
	}
	return out
}

// readApps reads every .desktop file in the folders and their subfolders. Each
// real folder is read once, so a loop of links ends.
func readApps(folders []string) []desktop.File {
	var out []desktop.File
	seen := map[string]bool{}
	for order, folder := range folders {
		out = append(out, readFolder(folder, "", order, seen)...)
	}
	return out
}

// readFolder reads one folder. seen is shared by the whole walk.
func readFolder(folder, prefix string, order int, seen map[string]bool) []desktop.File {
	real, err := filepath.EvalSymlinks(folder)
	if err != nil || seen[real] {
		return nil
	}
	seen[real] = true
	entries, err := os.ReadDir(real)
	if err != nil {
		return nil
	}
	var out []desktop.File
	for _, e := range entries {
		path := filepath.Join(real, e.Name())
		info, err := os.Stat(path) // follows links, which Guix profiles are made of
		if err != nil {
			continue
		}
		if info.IsDir() {
			out = append(out, readFolder(path, prefix+e.Name()+"-", order, seen)...)
			continue
		}
		if !strings.HasSuffix(e.Name(), ".desktop") {
			continue
		}
		if text, err := os.ReadFile(path); err == nil {
			out = append(out, desktop.File{ID: config.AppID(prefix + e.Name()), Order: order, Text: string(text)})
		}
	}
	return out
}

func installed(program string) bool { _, err := exec.LookPath(program); return err == nil }

// commandFor returns the arguments that start an app, or nil if it can't be started.
func commandFor(app desktop.App, terminal string, has func(string) bool) []string {
	args := desktop.SplitExec(app.Exec)
	if len(args) == 0 {
		return nil
	}
	if !app.Terminal {
		return args
	}
	program, ok := desktop.Terminal(terminal, has)
	if !ok {
		return nil
	}
	return append([]string{program, "-e"}, args...)
}

// detach starts a program that outlives the Daemon: in its own session, and
// under systemd in its own scope too. It counts as started once it's running.
func detach(args []string, systemd bool, home string) platform.Result {
	program, err := exec.LookPath(args[0])
	if err != nil {
		return platform.Fail("spawn_failed")
	}
	full := append([]string{program}, args[1:]...)
	if systemd && installed("systemd-run") {
		full = append([]string{"systemd-run", "--user", "--scope", "--quiet", "--collect", "--"}, full...)
	}
	cmd := exec.Command(full[0], full[1:]...)
	cmd.Dir = home
	cmd.SysProcAttr = &syscall.SysProcAttr{Setsid: true}
	if err := cmd.Start(); err != nil {
		return platform.Fail("spawn_failed")
	}
	go func() { _ = cmd.Wait() }() // only to clear it away; how it exits doesn't matter
	return platform.OK
}

// expand turns a saved path into a full one. Only ~ and a leading ~/ mean home.
func expand(path, home string) string {
	if path == "~" {
		return home
	}
	if rest, ok := strings.CutPrefix(path, "~/"); ok {
		return filepath.Join(home, rest)
	}
	return path
}

func checkFile(path string) platform.Result {
	_, err := os.Stat(path)
	switch {
	case err == nil:
		return platform.OK
	case errors.Is(err, fs.ErrNotExist):
		return platform.Fail("file_not_found")
	}
	return platform.Fail(logs.ErrorKind(err))
}
