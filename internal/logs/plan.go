// Package logs writes Lampboard's JSON log lines, rotates the files, and keeps
// the log folder within its limits. plan.go decides; writer.go acts.
package logs

import (
	"bytes"
	"encoding/json"
	"fmt"
	"slices"
	"strings"
	"time"

	"lampboard/internal/config"
)

// MB is the megabyte that the settings count in.
const MB = 1 << 20

// Entry is one log line.
type Entry struct {
	Level  string
	Event  string
	Text   string
	Fields []Field
}

// Field is one extra field on a line. Null writes JSON null instead of Value.
type Field struct {
	Name, Value string
	Null        bool
}

// File is one file in the log folder.
type File struct {
	Name     string
	Size     int64
	Modified time.Time
}

var levels = map[string]int{"error": 0, "warn": 1, "info": 2, "debug": 3}

// Shown reports whether a line of the given level is written when the log is at atLevel.
func Shown(level, atLevel string) bool { return levels[level] <= levels[atLevel] }

// Format returns an entry as one JSON line, newline included.
func Format(e Entry, source string, now time.Time) []byte {
	var out bytes.Buffer
	put := func(name, value string) {
		encoded, err := json.Marshal(value)
		if err != nil {
			return // a string always encodes
		}
		if out.Len() > 0 {
			out.WriteByte(',')
		}
		fmt.Fprintf(&out, "%q:%s", name, encoded)
	}
	put("t", now.Format("2006-01-02T15:04:05.000Z07:00"))
	put("lvl", e.Level)
	put("src", source)
	put("ev", e.Event)
	put("msg", e.Text)
	for _, f := range e.Fields {
		if f.Null {
			fmt.Fprintf(&out, ",%q:null", f.Name)
			continue
		}
		put(f.Name, f.Value)
	}
	return []byte("{" + out.String() + "}\n")
}

// Timestamp returns the local time in the form that saved file names start with.
func Timestamp(now time.Time) string { return now.Format("2006-01-02T150405") }

// BackupName returns the Log Backup name for a rotation, adding -2, -3 and so on
// after the timestamp if taken says the name is in use.
func BackupName(now time.Time, live string, taken func(string) bool) string {
	stamp := Timestamp(now)
	name := stamp + "-" + live
	for n := 2; taken(name); n++ {
		name = fmt.Sprintf("%s-%d-%s", stamp, n, live)
	}
	return name
}

func isLive(name string) bool { return name == "daemon.log" || name == "editor.log" }

func isBackup(name, program string) bool { return strings.HasSuffix(name, "-"+program+".log") }

// isStray matches other log files of either program, such as an old daemon.log.001.
func isStray(name string) bool {
	if isLive(name) || isBackup(name, "daemon") || isBackup(name, "editor") {
		return false
	}
	return strings.HasPrefix(name, "daemon.log") || strings.HasPrefix(name, "editor.log") ||
		strings.HasSuffix(name, "daemon.log") || strings.HasSuffix(name, "editor.log")
}

// byName sorts files by name, which for backups is oldest first. A "-2" made in
// the same second as a plain name is the newer of the two, though it sorts first.
func byName(files []File) []File {
	out := slices.Clone(files)
	slices.SortFunc(out, func(a, b File) int {
		const stamp = len("2006-01-02T150405")
		if len(a.Name) > stamp && len(b.Name) > stamp && a.Name[:stamp] == b.Name[:stamp] {
			if n := sequence(a.Name[stamp:]) - sequence(b.Name[stamp:]); n != 0 {
				return n
			}
		}
		return strings.Compare(a.Name, b.Name)
	})
	return out
}

// sequence returns the N in "-N-daemon.log", or 1 when there's none.
func sequence(rest string) int {
	n := 1
	if _, err := fmt.Sscanf(rest, "-%d-", &n); err != nil {
		return 1
	}
	return n
}

// PlanOwn returns the program's own Log Backups that are too old or too many.
func PlanOwn(files []File, program string, limits config.LogSettings, now time.Time) []File {
	mine := byName(slices.DeleteFunc(slices.Clone(files), func(f File) bool { return !isBackup(f.Name, program) }))
	var out, kept []File
	for _, f := range mine {
		if now.Sub(f.Modified) > time.Duration(limits.KeepDays)*24*time.Hour {
			out = append(out, f)
		} else {
			kept = append(kept, f)
		}
	}
	extra := max(len(kept)-limits.MaxBackups, 0)
	return append(out, kept[:extra]...)
}

// FolderSize returns the size that counts toward the folder limit: Live Files
// and Log Backups.
func FolderSize(files []File) (total int64) {
	for _, f := range files {
		if isLive(f.Name) || isBackup(f.Name, "daemon") || isBackup(f.Name, "editor") {
			total += f.Size
		}
	}
	return total
}

// PlanFolder returns what may be deleted to get under the folder limit, in the
// order to delete it: Log Backups oldest first, then stray log files. The caller
// stops as soon as the folder fits.
func PlanFolder(files []File) []File {
	backups := byName(slices.DeleteFunc(slices.Clone(files), func(f File) bool {
		return !isBackup(f.Name, "daemon") && !isBackup(f.Name, "editor")
	}))
	strays := slices.DeleteFunc(slices.Clone(files), func(f File) bool { return !isStray(f.Name) })
	slices.SortStableFunc(strays, func(a, b File) int { return a.Modified.Compare(b.Modified) })
	return append(backups, strays...)
}

// OverLimit reports whether the folder is above its size limit.
func OverLimit(files []File, limits config.LogSettings) bool {
	return FolderSize(files) > int64(limits.MaxFolderMB)*MB
}

// MustRotate reports whether writing next more bytes would push a Live File of
// the given size over its limit. An empty file never rotates.
func MustRotate(size, next int64, limits config.LogSettings) bool {
	return size > 0 && size+next > int64(limits.MaxFileMB)*MB
}
