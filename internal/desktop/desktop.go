// Package desktop reads Linux .desktop files, works out which app a window
// belongs to, and turns Exec lines into argument lists.
package desktop

import (
	"slices"
	"strings"

	"lampboard/internal/config"
)

// File is one .desktop file as found on disk. Order is its folder's place in
// the search list, where 0 comes first.
type File struct {
	ID    config.AppID
	Order int
	Text  string
}

// App is one usable desktop entry.
type App struct {
	ID       config.AppID
	Order    int
	Exec     string
	Terminal bool
	WMClass  string
}

// Apps parses the files, given in search order. The first file for an ID wins,
// and one with Hidden=true hides later ones without giving an app.
func Apps(files []File) []App {
	var out []App
	claimed := map[config.AppID]bool{}
	for _, f := range files {
		if claimed[f.ID] {
			continue
		}
		entry := parseEntry(f.Text)
		if entry == nil {
			continue
		}
		claimed[f.ID] = true
		if entry["Hidden"] == "true" || entry["Type"] != "Application" {
			continue
		}
		out = append(out, App{
			ID: f.ID, Order: f.Order, Exec: unescape(entry["Exec"]),
			Terminal: entry["Terminal"] == "true", WMClass: unescape(entry["StartupWMClass"]),
		})
	}
	return out
}

// parseEntry returns the keys in the [Desktop Entry] group, or nil if there's none.
func parseEntry(text string) map[string]string {
	var out map[string]string
	inside := false
	for _, line := range strings.Split(text, "\n") {
		line = strings.TrimSpace(line)
		switch {
		case strings.HasPrefix(line, "["):
			inside = line == "[Desktop Entry]"
			if inside && out == nil {
				out = map[string]string{}
			}
		case inside && !strings.HasPrefix(line, "#"):
			key, value, found := strings.Cut(line, "=")
			if _, repeated := out[strings.TrimSpace(key)]; found && !repeated {
				out[strings.TrimSpace(key)] = strings.TrimSpace(value)
			}
		}
	}
	return out
}

// unescape handles the escapes that a desktop file's string values can hold.
func unescape(value string) string {
	return strings.NewReplacer(`\\`, `\`, `\s`, " ", `\n`, "\n", `\t`, "\t", `\r`, "\r").Replace(value)
}

// Match returns the App ID for a window's WM_CLASS class, or "" if none fits. A
// StartupWMClass match beats a desktop ID match, then the earlier folder wins,
// then the ID that sorts first.
func Match(apps []App, class string) config.AppID {
	if class == "" {
		return ""
	}
	byClass := func(a App) bool { return a.WMClass != "" && strings.EqualFold(a.WMClass, class) }
	byID := func(a App) bool { return strings.EqualFold(strings.TrimSuffix(string(a.ID), ".desktop"), class) }
	for _, fits := range []func(App) bool{byClass, byID} {
		best := slices.DeleteFunc(slices.Clone(apps), func(a App) bool { return !fits(a) })
		if len(best) > 0 {
			return slices.MinFunc(best, func(a, b App) int {
				if a.Order != b.Order {
					return a.Order - b.Order
				}
				return strings.Compare(string(a.ID), string(b.ID))
			}).ID
		}
	}
	return ""
}

// Find returns the app with the given ID.
func Find(apps []App, id config.AppID) (App, bool) {
	i := slices.IndexFunc(apps, func(a App) bool { return a.ID == id })
	if i < 0 {
		return App{}, false
	}
	return apps[i], true
}

// SplitExec turns an Exec line into arguments, following the Desktop Entry
// quoting rules. %% becomes % and every other field code is dropped. It returns
// nil for an empty line or an unfinished quote.
func SplitExec(exec string) []string {
	var out []string
	var word strings.Builder
	started, quoted := false, false
	finish := func() {
		if started {
			out = append(out, word.String())
		}
		word.Reset()
		started = false
	}
	for i := 0; i < len(exec); i++ {
		c := exec[i]
		switch {
		case c == '"':
			quoted, started = !quoted, true
		case quoted && c == '\\' && i+1 < len(exec) && strings.IndexByte("\"`$\\", exec[i+1]) >= 0:
			i++
			word.WriteByte(exec[i])
		case c == '%' && i+1 < len(exec):
			i++
			if exec[i] == '%' {
				word.WriteByte('%')
				started = true
			}
		case !quoted && (c == ' ' || c == '\t' || c == '\n'):
			finish()
		default:
			word.WriteByte(c)
			started = true
		}
	}
	finish()
	if quoted {
		return nil
	}
	return out
}

// Terminal returns the terminal program to run a Terminal=true app in: $TERMINAL
// if it's installed, then x-terminal-emulator. installed says whether a program
// can be found. ok is false if there's neither.
func Terminal(fromEnv string, installed func(string) bool) (program string, ok bool) {
	for _, name := range []string{fromEnv, "x-terminal-emulator"} {
		if name != "" && installed(name) {
			return name, true
		}
	}
	return "", false
}
