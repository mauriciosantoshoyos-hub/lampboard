package logs

import (
	"errors"
	"io"
	"io/fs"
	"os"
	"path/filepath"
	"strconv"
	"sync"
	"syscall"
	"time"

	"lampboard/internal/config"
)

// Disk is the part of the file system the Writer uses. Tests pass one that fails.
type Disk interface {
	OpenAppend(path string) (io.WriteCloser, int64, error)
	Rename(from, to string) error
	Remove(path string) error
	List(folder string) ([]File, error)
	MakeFolder(path string) error
}

// Halt tells the Daemon that logging failed. Full is true when the folder can't
// be brought under its limit, and false when a write failed.
type Halt struct {
	Full bool
	Kind string // the error kind, such as ENOSPC
}

// Writer owns the Daemon's Live File. It's safe to use from several goroutines.
type Writer struct {
	mu       sync.Mutex
	disk     Disk
	clock    func() time.Time
	standard string // the default log folder
	folder   string
	limits   config.LogSettings
	file     io.WriteCloser
	size     int64
	halted   bool
	onHalt   func(Halt)
	onResume func()
	entry    []byte // the Halt entry, kept until logging works again
}

const liveName = "daemon.log"

// New returns a Writer that isn't open yet. onHalt and onResume are called with
// no lock held, so they may log. standard is the default log folder.
func New(disk Disk, clock func() time.Time, standard string, onHalt func(Halt), onResume func()) *Writer {
	return &Writer{disk: disk, clock: clock, standard: standard, limits: config.DefaultLog, onHalt: onHalt, onResume: onResume}
}

// Open starts logging in the settings' folder, or in the default one if that
// can't be used. If neither works, the Daemon Halts.
func (w *Writer) Open(settings config.LogSettings) {
	w.mu.Lock()
	w.limits = settings
	wanted := w.folderFor(settings)
	err := w.switchTo(wanted)
	fellBack := err != nil && wanted != w.standard
	if fellBack {
		err = w.switchTo(w.standard)
	}
	halt := w.haltIf(err)
	if halt == nil {
		halt = w.clean()
	}
	w.mu.Unlock()
	w.report(halt)
	if fellBack {
		w.Write(Entry{Level: "warn", Event: "log.folder", Text: "The log folder can't be used, so the default one is"})
	}
}

func (w *Writer) folderFor(s config.LogSettings) string {
	if s.Folder == "" {
		return w.standard
	}
	return s.Folder
}

// Apply switches to new settings while running. A folder that can't be used
// isn't an error: logging stays where it is.
func (w *Writer) Apply(settings config.LogSettings) {
	w.mu.Lock()
	same := settings == w.limits
	w.limits = settings
	var err error
	if folder := w.folderFor(settings); folder != w.folder {
		err = w.switchTo(folder)
	}
	halted := w.halted
	var halt *Halt
	if !halted && !same {
		halt = w.clean()
	}
	w.mu.Unlock()
	w.report(halt)
	if err != nil && !halted {
		w.Write(Entry{Level: "warn", Event: "log.folder", Text: "The new log folder can't be used, so logging stays where it is",
			Fields: []Field{{Name: "reason", Value: ErrorKind(err)}}})
	}
}

// switchTo opens the Live File in another folder, and only then lets go of the
// old one. The lock is held.
func (w *Writer) switchTo(folder string) error {
	if err := w.disk.MakeFolder(folder); err != nil {
		return err
	}
	file, size, err := w.disk.OpenAppend(filepath.Join(folder, liveName))
	if err != nil {
		return err
	}
	if w.file != nil {
		w.file.Close() // a close error can't lose a line that was already written
	}
	w.file, w.size, w.folder = file, size, folder
	return nil
}

// Write adds one line, if its level is shown. It never fails: a write that can't
// be done after 3 retries drops the line and Halts.
func (w *Writer) Write(e Entry) {
	w.mu.Lock()
	if w.halted || !Shown(e.Level, w.limits.Level) {
		w.mu.Unlock()
		return
	}
	line := Format(e, "daemon", w.clock())
	err := w.append(line)
	var halt *Halt
	for try := 0; err != nil && try < 3 && halt == nil; try++ {
		if halt = w.clean(); halt == nil {
			err = w.append(line)
		}
	}
	if halt == nil {
		halt = w.haltIf(err)
	}
	w.mu.Unlock()
	w.report(halt)
}

// append rotates if needed and writes one line. The lock is held.
func (w *Writer) append(line []byte) error {
	if w.file == nil {
		if err := w.switchTo(w.folder); err != nil {
			return err
		}
	}
	if MustRotate(w.size, int64(len(line)), w.limits) {
		if err := w.rotate(); err != nil {
			return err
		}
	}
	n, err := w.file.Write(line)
	w.size += int64(n)
	return err
}

// rotate renames the Live File to a Log Backup and opens a fresh one. The lock is held.
func (w *Writer) rotate() error {
	files, err := w.disk.List(w.folder)
	if err != nil {
		return err
	}
	names := map[string]bool{}
	for _, f := range files {
		names[f.Name] = true
	}
	w.file.Close() // the rename is what matters, and it's checked
	w.file = nil
	live := filepath.Join(w.folder, liveName)
	backup := filepath.Join(w.folder, BackupName(w.clock(), liveName, func(n string) bool { return names[n] }))
	if err := w.disk.Rename(live, backup); err != nil && !errors.Is(err, fs.ErrNotExist) {
		return err
	}
	if err := w.switchTo(w.folder); err != nil {
		return err
	}
	if !w.tidy() {
		return errFull
	}
	return nil
}

var errFull = errors.New("the log folder is over its limit")

// Clean runs Cleanup. The Daemon calls it every hour.
func (w *Writer) Clean() {
	w.mu.Lock()
	var halt *Halt
	if !w.halted {
		halt = w.clean()
	}
	w.mu.Unlock()
	w.report(halt)
}

// clean deletes what the limits call for. It returns a Halt if the folder is
// still too big afterwards. The lock is held.
func (w *Writer) clean() *Halt {
	if !w.tidy() {
		return w.halt(Halt{Full: true})
	}
	return nil
}

// tidy deletes what the limits call for, and reports whether the folder fits.
func (w *Writer) tidy() bool {
	files, err := w.disk.List(w.folder)
	if err != nil {
		return true // the next write finds out what's wrong with the folder
	}
	for _, f := range PlanOwn(files, "daemon", w.limits, w.clock()) {
		w.remove(f)
	}
	if files, err = w.disk.List(w.folder); err != nil {
		return true
	}
	for _, f := range PlanFolder(files) {
		if !OverLimit(files, w.limits) {
			return true
		}
		w.remove(f)
		if files, err = w.disk.List(w.folder); err != nil {
			return true
		}
	}
	return !OverLimit(files, w.limits)
}

// remove deletes one file. A failure shows up as the folder still being too big.
func (w *Writer) remove(f File) { _ = w.disk.Remove(filepath.Join(w.folder, f.Name)) }

func (w *Writer) haltIf(err error) *Halt {
	switch {
	case err == nil:
		return nil
	case errors.Is(err, errFull):
		return w.halt(Halt{Full: true})
	}
	return w.halt(Halt{Kind: ErrorKind(err)})
}

// halt stops logging and keeps the Halt entry for later. The lock is held.
func (w *Writer) halt(h Halt) *Halt {
	if w.halted {
		return nil
	}
	w.halted = true
	reason := h.Kind
	if h.Full {
		reason = "logs_full"
	}
	w.entry = Format(Entry{Level: "error", Event: "daemon.halted", Text: "Lampboard halted because logging failed",
		Fields: []Field{{Name: "reason", Value: reason}}}, "daemon", w.clock())
	return &h
}

func (w *Writer) report(h *Halt) {
	if h != nil {
		w.onHalt(*h)
	}
}

// Retry tries to recover from a Halt: Cleanup has to get the folder under its
// limit, and the Halt entry has to be written, which is the test write.
func (w *Writer) Retry() {
	w.mu.Lock()
	ok := w.halted && w.recover()
	w.mu.Unlock()
	if ok {
		w.onResume()
	}
}

func (w *Writer) recover() bool {
	folder := w.folderFor(w.limits)
	if w.file == nil || w.folder != folder {
		if w.switchTo(folder) != nil && w.switchTo(w.standard) != nil {
			return false
		}
	}
	if !w.tidy() || w.append(w.entry) != nil {
		return false
	}
	w.halted, w.entry = false, nil
	return true
}

// Close closes the Live File.
func (w *Writer) Close() {
	w.mu.Lock()
	defer w.mu.Unlock()
	if w.file != nil {
		w.file.Close() // nothing left to do about an error at exit
		w.file = nil
	}
}

// ErrorKind returns the short name of an error, such as "ENOSPC", so that the
// system's own message, which can hold a path, never gets logged.
func ErrorKind(err error) string {
	var errno syscall.Errno
	if errors.As(err, &errno) {
		if name, ok := errnoNames[errno]; ok {
			return name
		}
		return "errno_" + strconv.Itoa(int(errno))
	}
	if errors.Is(err, fs.ErrNotExist) {
		return "ENOENT"
	}
	return "io_error"
}

var errnoNames = map[syscall.Errno]string{
	syscall.ENOSPC: "ENOSPC", syscall.EACCES: "EACCES", syscall.ENOENT: "ENOENT", syscall.EROFS: "EROFS", syscall.EPERM: "EPERM",
	syscall.EIO: "EIO", syscall.EMFILE: "EMFILE", syscall.ENFILE: "ENFILE", syscall.ENOTDIR: "ENOTDIR", syscall.EISDIR: "EISDIR",
	syscall.EDQUOT: "EDQUOT", syscall.ENAMETOOLONG: "ENAMETOOLONG", syscall.EEXIST: "EEXIST", syscall.EBUSY: "EBUSY",
	syscall.EINVAL: "EINVAL", syscall.EPIPE: "EPIPE", syscall.ENODEV: "ENODEV", syscall.EFBIG: "EFBIG", syscall.ELOOP: "ELOOP",
}

// RealDisk is the actual file system.
type RealDisk struct{}

// OpenAppend opens a file for adding to, and returns its size so far.
func (RealDisk) OpenAppend(path string) (io.WriteCloser, int64, error) {
	file, err := os.OpenFile(path, os.O_APPEND|os.O_CREATE|os.O_WRONLY, 0o600)
	if err != nil {
		return nil, 0, err
	}
	stat, err := file.Stat()
	if err != nil {
		file.Close()
		return nil, 0, err
	}
	return file, stat.Size(), nil
}

// Rename renames a file.
func (RealDisk) Rename(from, to string) error { return os.Rename(from, to) }

// Remove deletes a file.
func (RealDisk) Remove(path string) error { return os.Remove(path) }

// MakeFolder creates a folder with mode 0700 if it isn't there.
func (RealDisk) MakeFolder(path string) error { return os.MkdirAll(path, 0o700) }

// List returns the plain files in a folder. One that disappears meanwhile is skipped.
func (RealDisk) List(folder string) ([]File, error) {
	entries, err := os.ReadDir(folder)
	if err != nil {
		return nil, err
	}
	var out []File
	for _, e := range entries {
		info, err := e.Info()
		if err != nil || !info.Mode().IsRegular() {
			continue
		}
		out = append(out, File{Name: e.Name(), Size: info.Size(), Modified: info.ModTime()})
	}
	return out, nil
}
