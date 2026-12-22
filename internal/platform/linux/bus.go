package linux

import (
	"os"
	"path/filepath"
	"strings"
	"sync"
	"syscall"
	"time"

	"github.com/godbus/dbus/v5"

	"lampboard/internal/core"
	"lampboard/internal/platform"
)

const (
	busRetry    = 5 * time.Second
	busTimeout  = 2 * time.Second
	mprisPrefix = "org.mpris.MediaPlayer2."
	mprisPlayer = "org.mpris.MediaPlayer2.Player"
	properties  = "org.freedesktop.DBus.Properties"
)

var serviceFailed = platform.Fail("service_failed")

// keepConnected holds a connection to a message bus, making a new one whenever
// it's lost, until done closes. use sets the connection up and returns once
// it's over. missing is called the first time there's no bus to connect to.
func keepConnected(done <-chan struct{}, address func() string, use func(*dbus.Conn), missing func()) {
	told := false
	for {
		conn, err := dbus.Connect(address())
		if err == nil {
			use(conn)
			conn.Close() // it may be gone already
		} else if !told {
			told = true
			missing()
		}
		select {
		case <-done:
			return
		case <-time.After(busRetry):
		}
	}
}

// sessionAddress returns where the session bus is. Asking the library instead
// could start a new, empty bus.
func sessionAddress() string {
	if a := os.Getenv("DBUS_SESSION_BUS_ADDRESS"); a != "" {
		return a
	}
	return "unix:path=" + filepath.Join(os.Getenv("XDG_RUNTIME_DIR"), "bus")
}

func systemAddress() string {
	if a := os.Getenv("DBUS_SYSTEM_BUS_ADDRESS"); a != "" {
		return a
	}
	return "unix:path=/run/dbus/system_bus_socket"
}

// call makes a D-Bus call that can't hang.
func call(conn *dbus.Conn, name string, path dbus.ObjectPath, method string, args ...any) *dbus.Call {
	c := conn.Object(name, path).Go(method, 0, make(chan *dbus.Call, 1), args...)
	select {
	case <-c.Done:
	case <-time.After(busTimeout):
		return &dbus.Call{Err: dbus.ErrClosed}
	}
	return c
}

func property(conn *dbus.Conn, name string, path dbus.ObjectPath, iface, prop string) (dbus.Variant, bool) {
	var v dbus.Variant
	err := call(conn, name, path, properties+".Get", iface, prop).Store(&v)
	return v, err == nil
}

// session is the connection to the session bus: notifications, music players and the tray.
type session struct {
	post func(core.Event)
	log  func(core.Log)
	tray *tray
	done chan struct{}

	mu      sync.Mutex
	conn    *dbus.Conn
	players []player
	owners  map[string]string // a player's unique name, by its MPRIS name
	changes int
	notice  uint32 // the held-key reminder's notification number
}

func (s *session) run() {
	keepConnected(s.done, sessionAddress, s.use, func() {
		s.log(core.Log{Level: "warn", Event: "bus.missing", Text: "There's no session bus, so there's no tray icon and no notifications"})
	})
}

// use sets up one connection and handles its signals until it ends.
func (s *session) use(conn *dbus.Conn) {
	signals := make(chan *dbus.Signal, 256)
	conn.Signal(signals)
	for _, match := range [][]dbus.MatchOption{
		{dbus.WithMatchInterface("org.freedesktop.DBus"), dbus.WithMatchMember("NameOwnerChanged")},
		{dbus.WithMatchInterface(properties), dbus.WithMatchObjectPath("/org/mpris/MediaPlayer2")},
		{dbus.WithMatchInterface("org.freedesktop.Notifications"), dbus.WithMatchMember("ActionInvoked")},
	} {
		if conn.AddMatchSignal(match...) != nil {
			return
		}
	}
	s.mu.Lock()
	s.conn, s.players, s.owners, s.changes = conn, nil, map[string]string{}, 0
	s.mu.Unlock()
	s.findPlayers(conn)
	s.tray.attach(conn)
	defer func() {
		s.tray.detach()
		s.mu.Lock()
		s.conn = nil
		s.mu.Unlock()
	}()
	for {
		select {
		case <-s.done:
			return
		case <-conn.Context().Done():
			return
		case signal, ok := <-signals:
			if !ok {
				return
			}
			s.signal(conn, signal)
		}
	}
}

func (s *session) findPlayers(conn *dbus.Conn) {
	var names []string
	if call(conn, "org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus.ListNames").Store(&names) != nil {
		return
	}
	for _, name := range names {
		if strings.HasPrefix(name, mprisPrefix) {
			s.addPlayer(conn, name, 0)
		}
	}
}

// addPlayer starts following a player. count is 0 for one that was there first.
func (s *session) addPlayer(conn *dbus.Conn, name string, count int) {
	var owner string
	if call(conn, "org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus.GetNameOwner", name).Store(&owner) != nil {
		return
	}
	status, _ := property(conn, name, "/org/mpris/MediaPlayer2", mprisPlayer, "PlaybackStatus")
	s.mu.Lock()
	defer s.mu.Unlock()
	s.owners[name] = owner
	s.players = withStatus(s.players, name, status.Value() == "Playing", count)
}

func (s *session) signal(conn *dbus.Conn, sig *dbus.Signal) {
	switch sig.Name {
	case "org.freedesktop.DBus.NameOwnerChanged":
		var name, before, after string
		if dbus.Store(sig.Body, &name, &before, &after) != nil {
			return
		}
		if name == watcherName && after != "" {
			s.tray.register(conn)
		}
		if !strings.HasPrefix(name, mprisPrefix) {
			return
		}
		s.mu.Lock()
		s.changes++
		count := s.changes
		if after == "" {
			s.players = without(s.players, name)
			delete(s.owners, name)
		}
		s.mu.Unlock()
		if after != "" {
			s.addPlayer(conn, name, count)
		}
	case properties + ".PropertiesChanged":
		var iface string
		var changed map[string]dbus.Variant
		if len(sig.Body) < 2 || dbus.Store(sig.Body[:2], &iface, &changed) != nil || iface != mprisPlayer {
			return
		}
		if status, ok := changed["PlaybackStatus"]; ok {
			s.statusChanged(sig.Sender, status.Value() == "Playing")
		}
	case "org.freedesktop.Notifications.ActionInvoked":
		var id uint32
		var action string
		if dbus.Store(sig.Body, &id, &action) != nil {
			return
		}
		s.mu.Lock()
		mine := id == s.notice && id != 0
		s.mu.Unlock()
		if mine {
			s.post(core.NoticeClicked{})
		}
	}
}

func (s *session) statusChanged(sender string, playing bool) {
	s.mu.Lock()
	defer s.mu.Unlock()
	s.changes++
	for name, owner := range s.owners {
		if owner == sender {
			s.players = withStatus(s.players, name, playing, s.changes)
		}
	}
}

func (s *session) media(what string) platform.Result {
	s.mu.Lock()
	conn, name := s.conn, activePlayer(s.players)
	s.mu.Unlock()
	if conn == nil || name == "" {
		return platform.Fail("no_player")
	}
	method := map[string]string{"play_pause": "PlayPause", "next": "Next", "previous": "Previous"}[what]
	if call(conn, name, "/org/mpris/MediaPlayer2", mprisPlayer+"."+method).Err != nil {
		return serviceFailed
	}
	return platform.OK
}

// notify shows a notification. The button is left out if the notification
// daemon can't show one. If nothing can show it, that's logged and skipped.
func (s *session) notify(text, button string) {
	s.mu.Lock()
	conn := s.conn
	s.mu.Unlock()
	shown := false
	if conn != nil {
		const name, path = "org.freedesktop.Notifications", "/org/freedesktop/Notifications"
		actions := []string{}
		var can []string
		if button != "" && call(conn, name, path, name+".GetCapabilities").Store(&can) == nil {
			for _, c := range can {
				if c == "actions" {
					actions = []string{"default", button, "off", button}
				}
			}
		}
		var id uint32
		err := call(conn, name, path, name+".Notify", "Lampboard", uint32(0), "", "Lampboard", text, actions,
			map[string]dbus.Variant{"desktop-entry": dbus.MakeVariant("lampboard")}, int32(-1)).Store(&id)
		shown = err == nil
		if button != "" && shown {
			s.mu.Lock()
			s.notice = id
			s.mu.Unlock()
		}
	}
	if !shown {
		s.log(core.Log{Level: "warn", Event: "notification.failed", Text: "A notification couldn't be shown", Fields: []core.LogField{{Name: "reason", Value: "service_failed"}}})
	}
}

const (
	loginName    = "org.freedesktop.login1"
	loginPath    = "/org/freedesktop/login1"
	loginManager = "org.freedesktop.login1.Manager"
	loginSession = "org.freedesktop.login1.Session"
)

// system is the connection to the system bus: sleep, the screen lock, shut down and reboot.
type system struct {
	post func(core.Event)
	log  func(core.Log)
	done chan struct{}

	mu      sync.Mutex
	conn    *dbus.Conn
	inhibit int // the file that holds sleep back, or -1
}

func (s *system) run() {
	keepConnected(s.done, systemAddress, s.use, func() {
		s.log(core.Log{Level: "warn", Event: "bus.missing", Text: "There's no system bus, so sleep and the screen lock can't be seen"})
	})
}

func (s *system) use(conn *dbus.Conn) {
	signals := make(chan *dbus.Signal, 64)
	conn.Signal(signals)
	own := SessionPath(conn)
	if conn.AddMatchSignal(dbus.WithMatchInterface(loginManager), dbus.WithMatchMember("PrepareForSleep")) != nil {
		return
	}
	if own != "" && conn.AddMatchSignal(dbus.WithMatchInterface(properties), dbus.WithMatchObjectPath(own)) != nil {
		own = ""
	}
	s.mu.Lock()
	s.conn = conn
	s.mu.Unlock()
	s.holdSleep()
	locked, known := property(conn, loginName, own, loginSession, "LockedHint")
	known = known && own != ""
	s.post(core.LockDetection{Available: known})
	if known {
		s.post(core.Lock{Locked: locked.Value() == true})
	}
	defer func() {
		s.AllowSleep()
		s.mu.Lock()
		s.conn = nil
		s.mu.Unlock()
		s.post(core.LockDetection{})
	}()
	for {
		select {
		case <-s.done:
			return
		case <-conn.Context().Done():
			return
		case signal, ok := <-signals:
			if !ok {
				return
			}
			s.signal(signal)
		}
	}
}

func (s *system) signal(sig *dbus.Signal) {
	switch sig.Name {
	case loginManager + ".PrepareForSleep":
		var starting bool
		if dbus.Store(sig.Body, &starting) != nil {
			return
		}
		if starting {
			s.post(core.Sleeping{})
			return
		}
		s.holdSleep()
		s.post(core.Waking{})
	case properties + ".PropertiesChanged":
		var iface string
		var changed map[string]dbus.Variant
		if len(sig.Body) < 2 || dbus.Store(sig.Body[:2], &iface, &changed) != nil {
			return
		}
		if hint, ok := changed["LockedHint"]; ok {
			s.post(core.Lock{Locked: hint.Value() == true})
		}
	}
}

// SessionPath returns the login session this user is working in, or "" if there
// isn't one. A service isn't part of a session itself, so the user's displayed
// session is the last resort.
func SessionPath(conn *dbus.Conn) dbus.ObjectPath {
	var path dbus.ObjectPath
	if id := os.Getenv("XDG_SESSION_ID"); id != "" {
		if call(conn, loginName, loginPath, loginManager+".GetSession", id).Store(&path) == nil {
			return path
		}
	}
	if call(conn, loginName, loginPath, loginManager+".GetSessionByPID", uint32(os.Getpid())).Store(&path) == nil {
		return path
	}
	var user dbus.ObjectPath
	if call(conn, loginName, loginPath, loginManager+".GetUser", uint32(os.Getuid())).Store(&user) != nil {
		return ""
	}
	shown, ok := property(conn, loginName, user, "org.freedesktop.login1.User", "Display")
	if !ok {
		return ""
	}
	var pair struct {
		ID   string
		Path dbus.ObjectPath
	}
	if dbus.Store([]any{shown.Value()}, &pair) != nil || pair.Path == "/" {
		return ""
	}
	return pair.Path
}

// holdSleep asks logind to wait a moment before the next sleep, so held keys can
// be let go first.
func (s *system) holdSleep() {
	s.AllowSleep()
	s.mu.Lock()
	defer s.mu.Unlock()
	if s.conn == nil {
		return
	}
	var file dbus.UnixFD
	if call(s.conn, loginName, loginPath, loginManager+".Inhibit", "sleep", "Lampboard", "Let go of held keys", "delay").Store(&file) == nil {
		s.inhibit = int(file)
		syscall.CloseOnExec(s.inhibit) // or an app Lampboard launches would hold sleep back too
	}
}

// AllowSleep lets go of the delay.
func (s *system) AllowSleep() {
	s.mu.Lock()
	defer s.mu.Unlock()
	if s.inhibit >= 0 {
		_ = syscall.Close(s.inhibit) // closing can't fail in a way that keeps the hold
	}
	s.inhibit = -1
}

func (s *system) power(method string) platform.Result {
	s.mu.Lock()
	conn := s.conn
	s.mu.Unlock()
	if conn == nil || call(conn, loginName, loginPath, loginManager+"."+method, false).Err != nil {
		return serviceFailed
	}
	return platform.OK
}
