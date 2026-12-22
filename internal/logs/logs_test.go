package logs

import (
	"encoding/json"
	"fmt"
	"io"
	"io/fs"
	"path/filepath"
	"slices"
	"strings"
	"syscall"
	"testing"
	"time"

	"lampboard/internal/config"
)

// fakeDisk keeps files in memory and fails on request.
type fakeDisk struct {
	files   map[string]*File
	text    map[string][]byte
	clock   *time.Time
	failing map[string]error // by operation
	denied  map[string]bool  // folders that can't be made
	stuck   bool             // nothing can be deleted
}

type fakeFile struct {
	disk *fakeDisk
	path string
}

func (f fakeFile) Write(b []byte) (int, error) {
	if err := f.disk.failing["write"]; err != nil {
		return 0, err
	}
	f.disk.text[f.path] = append(f.disk.text[f.path], b...)
	f.disk.files[f.path].Size += int64(len(b))
	f.disk.files[f.path].Modified = *f.disk.clock
	return len(b), nil
}
func (fakeFile) Close() error { return nil }

func (d *fakeDisk) OpenAppend(path string) (io.WriteCloser, int64, error) {
	if err := d.failing["open"]; err != nil {
		return nil, 0, err
	}
	if d.files[path] == nil {
		d.files[path] = &File{Name: filepath.Base(path), Modified: *d.clock}
	}
	return fakeFile{d, path}, d.files[path].Size, nil
}

func (d *fakeDisk) Rename(from, to string) error {
	if err := d.failing["rename"]; err != nil {
		return err
	}
	d.files[to], d.text[to] = d.files[from], d.text[from]
	d.files[to].Name = filepath.Base(to)
	delete(d.files, from)
	delete(d.text, from)
	return nil
}

func (d *fakeDisk) Remove(path string) error {
	if d.stuck {
		return syscall.EACCES
	}
	if d.files[path] == nil {
		return fs.ErrNotExist
	}
	delete(d.files, path)
	return nil
}

func (d *fakeDisk) MakeFolder(path string) error {
	if d.denied[path] {
		return syscall.EACCES
	}
	return nil
}

func (d *fakeDisk) List(folder string) (out []File, err error) {
	for path, f := range d.files {
		if filepath.Dir(path) == folder {
			out = append(out, *f)
		}
	}
	slices.SortFunc(out, func(a, b File) int { return strings.Compare(a.Name, b.Name) })
	return out, nil
}

func (d *fakeDisk) names(folder string) (out []string) {
	files, _ := d.List(folder)
	for _, f := range files {
		out = append(out, f.Name)
	}
	return out
}

type rig struct {
	*Writer
	disk    *fakeDisk
	now     time.Time
	halts   []Halt
	resumed int
}

func newRig(limits config.LogSettings) *rig {
	r := &rig{now: time.Date(2026, 12, 21, 12, 39, 0, 0, time.Local)}
	r.disk = &fakeDisk{files: map[string]*File{}, text: map[string][]byte{}, clock: &r.now, failing: map[string]error{}, denied: map[string]bool{}}
	r.Writer = New(r.disk, func() time.Time { return r.now }, "/logs", func(h Halt) { r.halts = append(r.halts, h) }, func() { r.resumed++ })
	r.Open(limits)
	return r
}

func (r *rig) add(name string, size int64, age time.Duration) {
	r.disk.files["/logs/"+name] = &File{Name: name, Size: size, Modified: r.now.Add(-age)}
}

func line(text string) Entry { return Entry{Level: "info", Event: "test", Text: text} }

func TestLineFormat(t *testing.T) {
	now := time.Date(2026, 12, 21, 6, 56, 0, 123e6, time.FixedZone("", -5*3600))
	got := string(Format(Entry{Level: "error", Event: "action.failed", Text: "An Action failed", Fields: []Field{{Name: "app", Null: true}, {Name: "reason", Value: "timeout"}}}, "daemon", now))
	want := `{"t":"2026-12-21T06:56:00.123-05:00","lvl":"error","src":"daemon","ev":"action.failed","msg":"An Action failed","app":null,"reason":"timeout"}` + "\n"
	if got != want || !json.Valid([]byte(got)) {
		t.Fatalf("got  %s\nwant %s", got, want)
	}
}

func TestRotationHappensBeforeTheLimit(t *testing.T) {
	limits := config.DefaultLog
	limits.MaxFileMB = 1
	r := newRig(limits)
	big := line(strings.Repeat("x", MB/2))
	r.Write(big)
	r.Write(big)
	r.Write(big)
	want := []string{"2026-12-21T123900-2-daemon.log", "2026-12-21T123900-daemon.log", "daemon.log"}
	if got := r.disk.names("/logs"); !slices.Equal(got, want) {
		t.Fatalf("got %v", got)
	}
	r.now = r.now.Add(time.Second)
	r.Write(line(strings.Repeat("x", 2*MB)))
	r.now = r.now.Add(time.Second)
	if got := len(r.disk.names("/logs")); got != 4 || r.disk.files["/logs/daemon.log"].Size < 2*MB {
		t.Fatalf("one long line is written whole to an empty file: %v", r.disk.names("/logs"))
	}
}

func TestTwentyBackupsAfter21Rotations(t *testing.T) {
	limits := config.LogSettings{Level: "info", MaxFileMB: 1, KeepDays: 365, MaxBackups: 20, MaxFolderMB: 10240}
	r := newRig(limits)
	for i := 0; i < 22; i++ {
		r.now = r.now.Add(time.Second)
		r.Write(line(strings.Repeat("x", MB*3/4)))
	}
	names := r.disk.names("/logs")
	if len(names) != 21 || names[19] != "2026-12-21T123922-daemon.log" || names[0] != "2026-12-21T123903-daemon.log" {
		t.Fatalf("%d: %v", len(names), names)
	}
}

func TestAgeLimit(t *testing.T) {
	r := newRig(config.DefaultLog)
	r.add("2026-12-01T000000-daemon.log", 1, 240*time.Hour)
	r.add("2026-12-01T000001-daemon.log", 1, 240*time.Hour+time.Second)
	r.add("2026-12-01T000002-editor.log", 1, 999*time.Hour)
	r.Clean()
	want := []string{"2026-12-01T000000-daemon.log", "2026-12-01T000002-editor.log", "daemon.log"}
	if got := r.disk.names("/logs"); !slices.Equal(got, want) {
		t.Fatalf("exactly N days stays, a second more goes, and the Editor's are its own: %v", got)
	}
}

func TestFolderLimitDeletesOldestFirstThenStrays(t *testing.T) {
	r := newRig(config.DefaultLog)
	r.add("2026-12-02T000000-editor.log", 20*MB, time.Hour)
	r.add("2026-12-03T000000-daemon.log", 20*MB, time.Hour)
	r.add("2026-12-04T000000-daemon.log", 20*MB, time.Hour)
	r.add("daemon.log.001", 1, time.Hour)
	r.add("editor.log", 5*MB, 0)
	r.add("notes.txt", 500*MB, 0)
	r.Clean()
	want := []string{"2026-12-03T000000-daemon.log", "2026-12-04T000000-daemon.log", "daemon.log", "daemon.log.001", "editor.log", "notes.txt"}
	if got := r.disk.names("/logs"); !slices.Equal(got, want) || len(r.halts) != 0 {
		t.Fatalf("%v %v", got, r.halts)
	}
}

func TestMaxBackupsZero(t *testing.T) {
	limits := config.DefaultLog
	limits.MaxFileMB, limits.MaxBackups = 1, 0
	r := newRig(limits)
	r.Write(line(strings.Repeat("x", MB*3/4)))
	r.Write(line(strings.Repeat("x", MB*3/4)))
	if got := r.disk.names("/logs"); !slices.Equal(got, []string{"daemon.log"}) {
		t.Fatalf("%v", got)
	}
}

func TestHaltWhenTheFolderCannotShrink(t *testing.T) {
	r := newRig(config.DefaultLog)
	r.add("2026-12-02T000000-daemon.log", 60*MB, time.Hour)
	r.disk.stuck = true
	r.Clean()
	r.Clean()
	if len(r.halts) != 1 || !r.halts[0].Full {
		t.Fatalf("%+v", r.halts)
	}
	r.Write(line("dropped"))
	r.Retry()
	if r.resumed != 0 {
		t.Fatal("nothing changed, so it stays Halted")
	}
	r.disk.stuck = false
	r.Retry()
	text := string(r.disk.text["/logs/daemon.log"])
	if r.resumed != 1 || strings.Contains(text, "dropped") || !strings.Contains(text, `"ev":"daemon.halted"`) {
		t.Fatalf("resumed %d, log %s", r.resumed, text)
	}
}

func TestHaltWhenWritesFail(t *testing.T) {
	for _, op := range []string{"write", "rename"} {
		limits := config.DefaultLog
		limits.MaxFileMB = 1
		r := newRig(limits)
		r.Write(line(strings.Repeat("x", MB*3/4)))
		r.disk.failing[op] = fmt.Errorf("write /secret/path: %w", syscall.ENOSPC)
		r.Write(line(strings.Repeat("x", MB*3/4)))
		if len(r.halts) != 1 || r.halts[0].Kind != "ENOSPC" || r.halts[0].Full {
			t.Fatalf("%s: %+v", op, r.halts)
		}
		delete(r.disk.failing, op)
		r.Retry()
		if r.resumed != 1 {
			t.Fatalf("%s: should recover", op)
		}
	}
}

func TestHaltWhenRotationFillsTheFolder(t *testing.T) {
	limits := config.LogSettings{Level: "info", MaxFileMB: 1, KeepDays: 10, MaxBackups: 20, MaxFolderMB: 4}
	r := newRig(limits)
	r.disk.stuck = true
	for i := 0; i < 12; i++ {
		r.now = r.now.Add(time.Second)
		r.Write(line(strings.Repeat("x", MB*3/4)))
	}
	if len(r.halts) != 1 || !r.halts[0].Full {
		t.Fatalf("%+v", r.halts)
	}
}

func TestLogFolders(t *testing.T) {
	r := newRig(config.DefaultLog)
	other := config.DefaultLog
	other.Folder = "/other"
	r.Apply(other)
	r.Write(line("moved"))
	if !strings.Contains(string(r.disk.text["/other/daemon.log"]), "moved") {
		t.Fatal("should have switched")
	}
	bad := other
	bad.Folder = "/bad"
	r.disk.denied["/bad"] = true
	r.Apply(bad)
	r.Write(line("still here"))
	if text := string(r.disk.text["/other/daemon.log"]); !strings.Contains(text, "still here") || !strings.Contains(text, "EACCES") || strings.Contains(text, "/bad") {
		t.Fatalf("%s", text)
	}
	r.Writer = New(r.disk, func() time.Time { return r.now }, "/logs", func(h Halt) { r.halts = append(r.halts, h) }, func() {})
	r.Open(bad)
	if len(r.halts) != 0 || !strings.Contains(string(r.disk.text["/logs/daemon.log"]), "default one") {
		t.Fatal("at startup an unusable folder falls back to the default one")
	}
	r.disk.denied["/logs"] = true
	r.Writer = New(r.disk, func() time.Time { return r.now }, "/logs", func(h Halt) { r.halts = append(r.halts, h) }, func() {})
	r.Open(bad)
	if len(r.halts) != 1 || r.halts[0].Full {
		t.Fatalf("no usable folder at all Halts: %+v", r.halts)
	}
}

func TestLevelChangesLive(t *testing.T) {
	r := newRig(config.DefaultLog)
	r.Write(Entry{Level: "debug", Event: "a", Text: "hidden"})
	loud := config.DefaultLog
	loud.Level = "debug"
	r.Apply(loud)
	r.Write(Entry{Level: "debug", Event: "a", Text: "shown"})
	if text := string(r.disk.text["/logs/daemon.log"]); strings.Contains(text, "hidden") || !strings.Contains(text, "shown") {
		t.Fatal(text)
	}
}

func TestFloodNeverPassesTheCap(t *testing.T) {
	limits := config.LogSettings{Level: "debug", MaxFileMB: 1, KeepDays: 10, MaxBackups: 100, MaxFolderMB: 4}
	r := newRig(limits)
	for i := 0; i < 400; i++ {
		r.now = r.now.Add(100 * time.Millisecond)
		r.Write(line(strings.Repeat("x", MB/10)))
		files, _ := r.disk.List("/logs")
		if size := FolderSize(files); size > 5*MB {
			t.Fatalf("folder reached %d", size)
		}
	}
	if len(r.halts) != 0 {
		t.Fatal(r.halts)
	}
}
