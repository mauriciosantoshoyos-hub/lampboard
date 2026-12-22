package linux

import (
	"io"
	"log"
	"os"
	"slices"
	"strings"
	"sync"
	"time"

	"github.com/jezek/xgb"
	"github.com/jezek/xgb/xproto"
	"github.com/jezek/xgb/xtest"

	"lampboard/internal/config"
	"lampboard/internal/core"
	"lampboard/internal/keys"
	"lampboard/internal/platform"
)

const (
	comboGap      = 10 * time.Millisecond
	displayRetry  = 2 * time.Second
	editorWMClass = "lampboard-editor"
)

var displayFailed = platform.Fail("display_failed")

// display is the connection to the X server. It reconnects by itself.
type display struct {
	table    keys.Table
	match    func(class string) config.AppID
	post     func(core.Event)
	changed  func()                             // the keyboard map changed
	refresh  func() (display, authority string) // asks the service manager for DISPLAY
	done     chan struct{}
	sendLock sync.Mutex // one sequence at a time

	mu        sync.Mutex
	conn      *xgb.Conn
	root      xproto.Window
	atoms     map[string]xproto.Atom
	keymap    keymap
	held      []byte          // keycodes Lampboard has down now
	recent    []xproto.Window // windows that had focus, newest first
	popup     xproto.Window   // the Confirm Window, or 0
	popupText string
	focus     *core.Focus
}

func newDisplay(table keys.Table, match func(string) config.AppID, post func(core.Event), changed func(), refresh func() (string, string)) *display {
	xgb.Logger = log.New(io.Discard, "", 0) // its messages can hold window details
	return &display{table: table, match: match, post: post, changed: changed, refresh: refresh, done: make(chan struct{})}
}

// run connects, handles X events until the connection is lost, and starts over.
func (d *display) run() {
	for {
		if d.connect() {
			d.post(core.Display{Up: true})
			d.changed()
			d.watch()
			d.forget()
		}
		select {
		case <-d.done:
			return
		default:
			d.post(core.Display{Up: false})
		}
		select {
		case <-d.done:
			return
		case <-time.After(displayRetry):
		}
	}
}

// connect opens the display named by DISPLAY. It never guesses a display.
func (d *display) connect() bool {
	if os.Getenv("DISPLAY") == "" {
		name, authority := d.refresh()
		if name == "" {
			return false
		}
		// Launched apps need these too, so they go in the environment. An
		// error can only mean a malformed name, and then connecting fails below.
		_ = os.Setenv("DISPLAY", name)
		if authority != "" {
			_ = os.Setenv("XAUTHORITY", authority)
		}
	}
	conn, err := xgb.NewConn()
	if err != nil {
		return false
	}
	if xtest.Init(conn) != nil {
		conn.Close()
		return false
	}
	root := xproto.Setup(conn).DefaultScreen(conn).Root
	atoms, ok := internAtoms(conn)
	if !ok || xproto.ChangeWindowAttributesChecked(conn, root, xproto.CwEventMask, []uint32{xproto.EventMaskPropertyChange}).Check() != nil {
		conn.Close()
		return false
	}
	d.mu.Lock()
	d.conn, d.root, d.atoms, d.recent, d.popup, d.focus = conn, root, atoms, nil, 0, nil
	d.keymap = readKeymap(conn)
	d.mu.Unlock()
	d.checkFocus()
	return true
}

func internAtoms(conn *xgb.Conn) (map[string]xproto.Atom, bool) {
	atoms := map[string]xproto.Atom{}
	for _, name := range []string{"_NET_ACTIVE_WINDOW", "_NET_CLIENT_LIST_STACKING", "_NET_CLOSE_WINDOW"} {
		reply, err := xproto.InternAtom(conn, false, uint16(len(name)), name).Reply()
		if err != nil {
			return nil, false
		}
		atoms[name] = reply.Atom
	}
	return atoms, true
}

func readKeymap(conn *xgb.Conn) keymap {
	setup := xproto.Setup(conn)
	count := byte(setup.MaxKeycode - setup.MinKeycode + 1)
	reply, err := xproto.GetKeyboardMapping(conn, setup.MinKeycode, count).Reply()
	if err != nil {
		return keymap{}
	}
	table := make([]uint32, len(reply.Keysyms))
	for i, s := range reply.Keysyms {
		table[i] = uint32(s)
	}
	return buildKeymap(byte(setup.MinKeycode), int(reply.KeysymsPerKeycode), table)
}

// watch handles X events until the connection is lost.
func (d *display) watch() {
	conn := d.connection()
	for {
		event, err := conn.WaitForEvent()
		if event == nil && err == nil {
			return
		}
		switch e := event.(type) {
		case xproto.PropertyNotifyEvent:
			if e.Atom == d.atoms["_NET_ACTIVE_WINDOW"] {
				d.checkFocus()
			}
		case xproto.MappingNotifyEvent:
			if e.Request != xproto.MappingPointer {
				fresh := readKeymap(conn)
				d.mu.Lock()
				d.keymap = fresh
				d.mu.Unlock()
				d.changed()
			}
		case xproto.ExposeEvent:
			d.paintConfirm()
		}
	}
}

func (d *display) connection() *xgb.Conn {
	d.mu.Lock()
	defer d.mu.Unlock()
	return d.conn
}

func (d *display) forget() {
	d.mu.Lock()
	defer d.mu.Unlock()
	d.conn, d.keymap, d.held, d.popup = nil, nil, nil, 0
}

// reconnect drops the connection, so that run makes a new one.
func (d *display) reconnect() {
	if conn := d.connection(); conn != nil {
		conn.Close()
	}
}

func (d *display) stop() {
	close(d.done)
	d.reconnect()
}

// windowProperty reads a property that holds a list of windows.
func windowProperty(conn *xgb.Conn, window xproto.Window, atom xproto.Atom) []xproto.Window {
	reply, err := xproto.GetProperty(conn, false, window, atom, xproto.AtomWindow, 0, 4096).Reply()
	if err != nil || reply.Format != 32 {
		return nil
	}
	var out []xproto.Window
	for b := reply.Value; len(b) >= 4; b = b[4:] {
		out = append(out, xproto.Window(xgb.Get32(b)))
	}
	return out
}

// class returns the class part of a window's WM_CLASS, or "".
func class(conn *xgb.Conn, window xproto.Window) string {
	reply, err := xproto.GetProperty(conn, false, window, xproto.AtomWmClass, xproto.AtomString, 0, 256).Reply()
	if err != nil {
		return ""
	}
	parts := strings.Split(string(reply.Value), "\x00")
	if len(parts) < 2 {
		return ""
	}
	return parts[1]
}

// checkFocus reports the focused window if it isn't the one reported last.
func (d *display) checkFocus() {
	d.mu.Lock()
	conn, root, atom := d.conn, d.root, d.atoms["_NET_ACTIVE_WINDOW"]
	d.mu.Unlock()
	if conn == nil {
		return
	}
	found := core.Focus{}
	if active := windowProperty(conn, root, atom); len(active) > 0 && active[0] != 0 {
		name := class(conn, active[0])
		found.Window, found.Editor = uint32(active[0]), name == editorWMClass
		if !found.Editor {
			found.App = d.match(name)
		}
	}
	d.mu.Lock()
	same := d.focus != nil && *d.focus == found
	d.focus = &found
	if w := xproto.Window(found.Window); w != 0 {
		rest := slices.DeleteFunc(slices.Clone(d.recent), func(other xproto.Window) bool { return other == w })
		d.recent = append([]xproto.Window{w}, rest...)[:min(len(rest)+1, 200)]
	}
	d.mu.Unlock()
	if !same {
		d.post(found)
	}
}

// keyHeld asks the X server which keys are down, leaving out Lampboard's own.
func (d *display) keyHeld() bool {
	d.mu.Lock()
	conn, held := d.conn, slices.Clone(d.held)
	d.mu.Unlock()
	if conn == nil {
		return false
	}
	reply, err := xproto.QueryKeymap(conn).Reply()
	if err != nil {
		return false
	}
	return anyKeyDown(reply.Keys, held)
}

// anyKeyDown reports whether the server's 256-bit map has a key down that isn't in ours.
func anyKeyDown(bits, ours []byte) bool {
	for code := 0; code < len(bits)*8; code++ {
		if bits[code/8]&(1<<(code%8)) != 0 && !slices.Contains(ours, byte(code)) {
			return true
		}
	}
	return false
}

func (d *display) names() map[string]bool {
	d.mu.Lock()
	defer d.mu.Unlock()
	if d.keymap == nil {
		return nil
	}
	return d.keymap.names(d.table)
}

// key sends one key going down or up, and keeps track of what's held.
func (d *display) key(conn *xgb.Conn, code byte, down bool) error {
	kind := byte(xproto.KeyRelease)
	if down {
		kind = xproto.KeyPress
	}
	d.mu.Lock()
	d.held = slices.DeleteFunc(slices.Clone(d.held), func(c byte) bool { return c == code })
	if down {
		d.held = append(d.held, code)
	}
	d.mu.Unlock()
	return xtest.FakeInputChecked(conn, kind, code, 0, 0, 0, 0, 0).Check()
}

func (d *display) sendKeys(combos []keys.Combo) platform.Result {
	d.sendLock.Lock()
	defer d.sendLock.Unlock()
	for i, c := range combos {
		if i > 0 {
			time.Sleep(comboGap)
		}
		d.mu.Lock()
		conn, codes, ok := d.conn, []byte(nil), false
		if conn != nil {
			codes, ok = d.keymap.plan(d.table, c)
		}
		d.mu.Unlock()
		if conn == nil {
			return displayFailed
		}
		if !ok {
			return platform.Fail("key_not_on_keyboard")
		}
		if err := d.strike(conn, codes); err != nil {
			return displayFailed
		}
	}
	return platform.OK
}

// strike presses keys in order and lets go in reverse. Every key that went down
// comes up again, even after an error or a panic.
func (d *display) strike(conn *xgb.Conn, codes []byte) (err error) {
	for _, code := range codes {
		defer func(code byte) {
			if up := d.key(conn, code, false); err == nil {
				err = up
			}
		}(code)
		if err = d.key(conn, code, true); err != nil {
			return err
		}
	}
	return nil
}

// scroll clicks the wheel buttons: 4 is up and 5 is down.
func (d *display) scroll(steps int) platform.Result {
	d.sendLock.Lock()
	defer d.sendLock.Unlock()
	conn := d.connection()
	if conn == nil {
		return displayFailed
	}
	button, count := byte(4), steps
	if steps < 0 {
		button, count = 5, -steps
	}
	for ; count > 0; count-- {
		xtest.FakeInput(conn, xproto.ButtonPress, button, 0, 0, 0, 0, 0)
		if xtest.FakeInputChecked(conn, xproto.ButtonRelease, button, 0, 0, 0, 0, 0).Check() != nil {
			return displayFailed
		}
	}
	return platform.OK
}

// releaseKeys lets go of anything held, and of every modifier in case a crashed
// run left one down.
func (d *display) releaseKeys() {
	d.mu.Lock()
	conn, codes := d.conn, slices.Clone(d.held)
	for _, name := range []string{"Control_L", "Control_R", "Alt_L", "Alt_R", "Shift_L", "Shift_R", "Super_L", "Super_R"} {
		if s, ok := d.keymap[d.table[name]]; ok {
			codes = append(codes, s.code)
		}
	}
	d.mu.Unlock()
	if conn == nil {
		return
	}
	for _, code := range codes {
		_ = d.key(conn, code, false) // an error means the display is gone, and the keys with it
	}
}

// raise brings an app's window to the front, and reports whether it had one: the
// one that had focus last, or else the topmost.
func (d *display) raise(app config.AppID) bool {
	d.mu.Lock()
	conn, root, atoms, recent := d.conn, d.root, d.atoms, slices.Clone(d.recent)
	d.mu.Unlock()
	if conn == nil {
		return false
	}
	stacked := windowProperty(conn, root, atoms["_NET_CLIENT_LIST_STACKING"])
	slices.Reverse(stacked) // the list goes from bottom to top
	var candidates []xproto.Window
	for _, w := range recent {
		if slices.Contains(stacked, w) {
			candidates = append(candidates, w)
		}
	}
	for _, w := range append(candidates, stacked...) {
		if name := class(conn, w); name != "" && d.match(name) == app {
			return activate(conn, root, atoms["_NET_ACTIVE_WINDOW"], w)
		}
	}
	return false
}

func activate(conn *xgb.Conn, root xproto.Window, atom xproto.Atom, window xproto.Window) bool {
	return tellManager(conn, root, atom, window, []uint32{fromPager, 0, 0, 0, 0})
}

// closeActive has the window manager close the window in front, the way its close
// button does. The app can still ask about unsaved work.
func (d *display) closeActive() platform.Result {
	d.mu.Lock()
	conn, root, atoms := d.conn, d.root, d.atoms
	d.mu.Unlock()
	if conn == nil {
		return displayFailed
	}
	active := windowProperty(conn, root, atoms["_NET_ACTIVE_WINDOW"])
	if len(active) == 0 || active[0] == 0 {
		return platform.Fail("no_window")
	}
	if !tellManager(conn, root, atoms["_NET_CLOSE_WINDOW"], active[0], []uint32{xproto.TimeCurrentTime, fromPager, 0, 0, 0}) {
		return displayFailed
	}
	return platform.OK
}

const fromPager = 2 // window managers obey a pager without asking

// tellManager sends the window manager a request about a window.
func tellManager(conn *xgb.Conn, root xproto.Window, atom xproto.Atom, window xproto.Window, data []uint32) bool {
	message := xproto.ClientMessageEvent{Format: 32, Window: window, Type: atom, Data: xproto.ClientMessageDataUnionData32New(data)}
	return xproto.SendEventChecked(conn, false, root,
		xproto.EventMaskSubstructureRedirect|xproto.EventMaskSubstructureNotify, string(message.Bytes())).Check() == nil
}
