package linux

import (
	"bufio"
	"os"
	"os/exec"
	"path/filepath"
	"slices"
	"strings"
	"sync"
	"syscall"
	"testing"
	"time"

	"github.com/godbus/dbus/v5"

	"lampboard/internal/core"
	"lampboard/internal/platform"
)

// startBus runs a private message bus that stands in for both the session and
// the system bus, so tests never reach the real ones.
func startBus(t *testing.T) string {
	t.Helper()
	if !installed("dbus-daemon") {
		t.Skip("dbus-daemon isn't installed")
	}
	bus := exec.Command("dbus-daemon", "--session", "--nofork", "--print-address")
	out, err := bus.StdoutPipe()
	if err != nil {
		t.Fatal(err)
	}
	if err := bus.Start(); err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { _ = bus.Process.Kill(); _ = bus.Wait() })
	line, err := bufio.NewReader(out).ReadString('\n')
	if err != nil {
		t.Fatal(err)
	}
	address := strings.TrimSpace(line)
	t.Setenv("DBUS_SESSION_BUS_ADDRESS", address)
	t.Setenv("DBUS_SYSTEM_BUS_ADDRESS", address)
	return address
}

type recorder struct {
	mu   sync.Mutex
	seen []string
}

func (r *recorder) add(what string) { r.mu.Lock(); defer r.mu.Unlock(); r.seen = append(r.seen, what) }
func (r *recorder) has(what string) bool {
	r.mu.Lock()
	defer r.mu.Unlock()
	return slices.Contains(r.seen, what)
}
func (r *recorder) count(what string) (n int) {
	r.mu.Lock()
	defer r.mu.Unlock()
	for _, s := range r.seen {
		if s == what {
			n++
		}
	}
	return n
}

const fakeSession = dbus.ObjectPath("/org/freedesktop/login1/session/_31")

// fakeLogin stands in for logind.
type fakeLogin struct {
	*recorder
	conn   *dbus.Conn
	held   *os.File
	locked bool
}

func (f *fakeLogin) GetSession(string) (dbus.ObjectPath, *dbus.Error) { return fakeSession, nil }
func (f *fakeLogin) GetSessionByPID(uint32) (dbus.ObjectPath, *dbus.Error) {
	return "", dbus.NewError("org.freedesktop.login1.NoSessionForPID", nil)
}
func (f *fakeLogin) GetUser(uint32) (dbus.ObjectPath, *dbus.Error) {
	return "/org/freedesktop/login1/user/_1000", nil
}
func (f *fakeLogin) PowerOff(bool) *dbus.Error { f.add("PowerOff"); return nil }
func (f *fakeLogin) Reboot(bool) *dbus.Error {
	return dbus.NewError("org.freedesktop.DBus.Error.AccessDenied", nil)
}
func (f *fakeLogin) Inhibit(what, _, _, mode string) (dbus.UnixFD, *dbus.Error) {
	var ends [2]int
	if err := syscall.Pipe2(ends[:], syscall.O_CLOEXEC); err != nil {
		return 0, dbus.MakeFailedError(err)
	}
	f.mu.Lock()
	f.held = os.NewFile(uintptr(ends[0]), "inhibitor")
	f.mu.Unlock()
	f.add("inhibit " + what + " " + mode)
	time.AfterFunc(200*time.Millisecond, func() { _ = syscall.Close(ends[1]) }) // after it was sent
	return dbus.UnixFD(ends[1]), nil
}

// released waits for the Daemon to close its end of the inhibitor.
func (f *fakeLogin) released() chan bool {
	out := make(chan bool, 1)
	f.mu.Lock()
	file := f.held
	f.mu.Unlock()
	go func() { _, err := file.Read(make([]byte, 1)); out <- err != nil }()
	return out
}
func (f *fakeLogin) SetLockedHint(locked bool) *dbus.Error {
	f.mu.Lock()
	f.locked = locked
	f.mu.Unlock()
	f.add("hint " + map[bool]string{true: "locked", false: "unlocked"}[locked])
	_ = f.conn.Emit(fakeSession, properties+".PropertiesChanged", loginSession, map[string]dbus.Variant{"LockedHint": dbus.MakeVariant(locked)}, []string{})
	return nil
}
func (f *fakeLogin) Get(iface, name string) (dbus.Variant, *dbus.Error) {
	f.mu.Lock()
	defer f.mu.Unlock()
	if name == "Display" {
		return dbus.MakeVariant(struct {
			ID   string
			Path dbus.ObjectPath
		}{"1", fakeSession}), nil
	}
	return dbus.MakeVariant(f.locked), nil
}

func offer(t *testing.T, address, name string, objects map[dbus.ObjectPath]map[string]any) *dbus.Conn {
	t.Helper()
	conn, err := dbus.Connect(address)
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { conn.Close() })
	for path, ifaces := range objects {
		for iface, object := range ifaces {
			if err := conn.Export(object, path, iface); err != nil {
				t.Fatal(err)
			}
		}
	}
	if _, err := conn.RequestName(name, dbus.NameFlagDoNotQueue); err != nil {
		t.Fatal(err)
	}
	return conn
}

func startLogin(t *testing.T, address string) *fakeLogin {
	f := &fakeLogin{recorder: &recorder{}}
	f.conn = offer(t, address, loginName, map[dbus.ObjectPath]map[string]any{
		loginPath:                            {loginManager: f},
		fakeSession:                          {loginSession: f, properties: f},
		"/org/freedesktop/login1/user/_1000": {properties: f},
	})
	return f
}

func TestSleepLockAndPower(t *testing.T) {
	login := startLogin(t, startBus(t))
	got := &recorder{}
	s := &system{done: make(chan struct{}), inhibit: -1, log: func(core.Log) {}, post: func(e core.Event) {
		switch e := e.(type) {
		case core.Lock:
			got.add(map[bool]string{true: "locked", false: "unlocked"}[e.Locked])
		case core.LockDetection:
			got.add(map[bool]string{true: "detection", false: "no detection"}[e.Available])
		case core.Sleeping:
			got.add("sleeping")
		case core.Waking:
			got.add("waking")
		}
	}}
	go s.run()
	eventually(t, "lock detection", func() bool { return got.has("detection") && got.has("unlocked") })
	eventually(t, "the inhibitor", func() bool { return login.has("inhibit sleep delay") })
	_ = login.SetLockedHint(true)
	eventually(t, "locking", func() bool { return got.has("locked") })

	let := login.released()
	_ = login.conn.Emit(loginPath, loginManager+".PrepareForSleep", true)
	eventually(t, "sleep", func() bool { return got.has("sleeping") })
	time.Sleep(300 * time.Millisecond)
	select {
	case <-let:
		t.Fatal("sleep was let go before Lampboard was ready")
	default:
	}
	s.AllowSleep()
	select {
	case <-let:
	case <-time.After(2 * time.Second):
		t.Fatal("the inhibitor was never let go")
	}
	_ = login.conn.Emit(loginPath, loginManager+".PrepareForSleep", false)
	eventually(t, "waking, and holding the next sleep", func() bool { return got.has("waking") && login.count("inhibit sleep delay") == 2 })

	if r := s.power("PowerOff"); r.Kind != "" || !login.has("PowerOff") {
		t.Error(r)
	}
	if r := s.power("Reboot"); r != serviceFailed {
		t.Error("a refusal is service_failed, got", r)
	}
	close(s.done)
	eventually(t, "stopping", func() bool { return got.has("no detection") })
}

type fakePlayer struct {
	*recorder
	name   string
	status string
}

func (f *fakePlayer) Next() *dbus.Error { f.add("next " + f.name); return nil }
func (f *fakePlayer) Get(_, _ string) (dbus.Variant, *dbus.Error) {
	return dbus.MakeVariant(f.status), nil
}

type fakeNotifications struct{ *recorder }

func (f fakeNotifications) GetCapabilities() ([]string, *dbus.Error) {
	return []string{"body", "actions"}, nil
}
func (f fakeNotifications) Notify(_ string, _ uint32, _, _, body string, actions []string, _ map[string]dbus.Variant, _ int32) (uint32, *dbus.Error) {
	f.add(body + "|" + strings.Join(actions, ","))
	return 7, nil
}

type fakeWatcher struct{ *recorder }

func (f fakeWatcher) RegisterStatusNotifierItem(name string) *dbus.Error { f.add(name); return nil }

func TestPlayersNotificationsAndTray(t *testing.T) {
	address := startBus(t)
	seen := &recorder{}
	play := func(name, status string) *dbus.Conn {
		p := &fakePlayer{seen, name, status}
		return offer(t, address, mprisPrefix+name, map[dbus.ObjectPath]map[string]any{"/org/mpris/MediaPlayer2": {mprisPlayer: p, properties: p}})
	}
	quiet := play("quiet", "Paused")
	play("loud", "Playing")
	notifier := offer(t, address, "org.freedesktop.Notifications", map[dbus.ObjectPath]map[string]any{
		"/org/freedesktop/Notifications": {"org.freedesktop.Notifications": fakeNotifications{seen}}})

	clicked := make(chan platform.TrayItem, 4)
	s := &session{done: make(chan struct{}), log: func(l core.Log) { seen.add(l.Event) }, post: func(e core.Event) {
		if _, ok := e.(core.NoticeClicked); ok {
			seen.add("clicked")
		}
	}}
	s.tray = &tray{clicked: func(i platform.TrayItem) { clicked <- i }, log: s.log}
	go s.run()
	defer close(s.done)
	eventually(t, "a missing tray to be logged", func() bool { return seen.has("tray.missing") })
	watcher := offer(t, address, watcherName, map[dbus.ObjectPath]map[string]any{"/StatusNotifierWatcher": {watcherName: fakeWatcher{seen}}})
	eventually(t, "the icon, once a tray turns up", func() bool { return seen.has(itemName()) })

	if r := s.media("next"); r.Kind != "" || !seen.has("next loud") {
		t.Errorf("the playing one should get it: %v", r)
	}
	_ = quiet.Emit("/org/mpris/MediaPlayer2", properties+".PropertiesChanged", mprisPlayer, map[string]dbus.Variant{"PlaybackStatus": dbus.MakeVariant("Playing")}, []string{})
	time.Sleep(200 * time.Millisecond)
	if s.media("next"); !seen.has("next quiet") {
		t.Error("the one that started last should get it")
	}

	s.notify("Hello", "Turn this off")
	if !seen.has("Hello|default,Turn this off,off,Turn this off") {
		t.Error("the notification should have a button")
	}
	_ = notifier.Emit("/org/freedesktop/Notifications", "org.freedesktop.Notifications.ActionInvoked", uint32(7), "off")
	eventually(t, "the button", func() bool { return seen.has("clicked") })

	s.tray.set(platform.TrayState{Status: "Running", HasEditor: true, Healthy: true})
	menu := watcher.Object(itemName(), menuPath)
	var revision uint32
	var root struct {
		ID       int32
		Props    map[string]dbus.Variant
		Children []dbus.Variant
	}
	if err := menu.Call(menuIface+".GetLayout", 0, int32(0), int32(-1), []string{}).Store(&revision, &root); err != nil || len(root.Children) != 6 {
		t.Fatalf("%v %+v", err, root)
	}
	if err := menu.Call(menuIface+".Event", 0, menuPause, "clicked", dbus.MakeVariant(int32(0)), uint32(0)).Err; err != nil {
		t.Fatal(err)
	}
	if got := <-clicked; got != platform.TrayPause {
		t.Error(got)
	}
	var all map[string]dbus.Variant
	if err := watcher.Object(itemName(), itemPath).Call(properties+".GetAll", 0, itemIface).Store(&all); err != nil || all["Id"].Value() != "lampboard" {
		t.Fatalf("%v %v", err, all)
	}
}

func TestLampboardLock(t *testing.T) {
	login := startLogin(t, startBus(t))
	dir := t.TempDir()
	program := filepath.Join(dir, "lampboard-lock")
	if out, err := exec.Command("go", "build", "-o", program, "lampboard/cmd/lampboard-lock").CombinedOutput(); err != nil {
		t.Fatalf("%v %s", err, out)
	}
	for name, script := range map[string]string{"unlocked": "sleep 0.5", "broken": "sleep 0.3; exit 1", "signalled": "exec sleep 30"} {
		if err := os.WriteFile(filepath.Join(dir, "i3lock"), []byte("#!/bin/sh\n"+script+"\n"), 0o700); err != nil {
			t.Fatal(err)
		}
		before, after := login.count("hint locked"), login.count("hint unlocked")
		cmd := exec.Command(program)
		cmd.Env = append(os.Environ(), "PATH="+dir+":"+os.Getenv("PATH"))
		if err := cmd.Start(); err != nil {
			t.Fatal(err)
		}
		eventually(t, name+": locking", func() bool { return login.count("hint locked") == before+1 })
		if name == "signalled" {
			time.Sleep(100 * time.Millisecond)
			_ = cmd.Process.Signal(syscall.SIGHUP)
		}
		_ = cmd.Wait() // "broken" is meant to fail
		if login.count("hint unlocked") != after+1 {
			t.Errorf("%s: the hint should be cleared", name)
		}
	}
}
