package linux

import (
	"fmt"
	"os"
	"sync"

	"github.com/godbus/dbus/v5"

	"lampboard/internal/core"
	"lampboard/internal/platform"
)

const (
	watcherName = "org.kde.StatusNotifierWatcher"
	itemPath    = dbus.ObjectPath("/StatusNotifierItem")
	itemIface   = "org.kde.StatusNotifierItem"
	menuPath    = dbus.ObjectPath("/MenuBar")
	menuIface   = "com.canonical.dbusmenu"
)

// The menu items' numbers. 0 is the menu itself.
const (
	menuStatus int32 = iota + 1
	menuEditor
	menuPause
	menuReload
	menuSeparator
	menuQuit
)

// tray is the Tray Icon: a StatusNotifierItem with a menu, over D-Bus.
type tray struct {
	clicked func(platform.TrayItem)
	log     func(core.Log)

	mu       sync.Mutex
	conn     *dbus.Conn
	state    platform.TrayState
	revision uint32
	told     bool
}

// attach puts the icon on a fresh connection.
func (t *tray) attach(conn *dbus.Conn) {
	t.mu.Lock()
	t.conn = conn
	t.mu.Unlock()
	for _, e := range []struct {
		object any
		path   dbus.ObjectPath
		iface  string
	}{
		{trayItem{t}, itemPath, itemIface}, {trayItem{t}, itemPath, properties},
		{trayMenu{t}, menuPath, menuIface}, {trayMenu{t}, menuPath, properties},
	} {
		if conn.Export(e.object, e.path, e.iface) != nil {
			return
		}
	}
	if _, err := conn.RequestName(itemName(), dbus.NameFlagDoNotQueue); err != nil {
		return
	}
	t.register(conn)
}

func itemName() string { return fmt.Sprintf("org.kde.StatusNotifierItem-%d-1", os.Getpid()) }

// register shows the icon in whatever tray is there. Without one, that's logged
// once and everything else still works.
func (t *tray) register(conn *dbus.Conn) {
	err := call(conn, watcherName, "/StatusNotifierWatcher", watcherName+".RegisterStatusNotifierItem", itemName()).Err
	t.mu.Lock()
	defer t.mu.Unlock()
	if err != nil && !t.told {
		t.told = true
		t.log(core.Log{Level: "warn", Event: "tray.missing", Text: "No tray was found, so there's no Tray Icon. On i3bar, run snixembed"})
	}
}

func (t *tray) detach() {
	t.mu.Lock()
	defer t.mu.Unlock()
	t.conn = nil
}

// set updates the icon and the menu.
func (t *tray) set(state platform.TrayState) {
	t.mu.Lock()
	t.state = state
	t.revision++
	conn, revision := t.conn, t.revision
	t.mu.Unlock()
	if conn == nil {
		return
	}
	// A lost signal only means the tray shows this a little later.
	_ = conn.Emit(itemPath, itemIface+".NewIcon")
	_ = conn.Emit(itemPath, itemIface+".NewToolTip")
	_ = conn.Emit(menuPath, menuIface+".LayoutUpdated", revision, int32(0))
}

func (t *tray) current() (platform.TrayState, uint32) {
	t.mu.Lock()
	defer t.mu.Unlock()
	return t.state, t.revision
}

type pixmap struct {
	Width, Height int32
	Data          []byte
}

// icon draws four pads in a square. The first one's color shows the status.
func icon(state platform.TrayState) []pixmap {
	const size, pad, gap = 22, 9, 2
	lit := [3]byte{0x3F, 0xCF, 0x8E}
	switch {
	case state.Halted:
		lit = [3]byte{0xF0, 0x48, 0x4E}
	case !state.Healthy:
		lit = [3]byte{0xF5, 0xA5, 0x24}
	}
	data := make([]byte, size*size*4)
	for y := 0; y < size; y++ {
		for x := 0; x < size; x++ {
			column, row := (x-1)/(pad+gap), (y-1)/(pad+gap)
			if x < 1 || y < 1 || (x-1)%(pad+gap) >= pad || (y-1)%(pad+gap) >= pad || column > 1 || row > 1 {
				continue
			}
			color := [3]byte{0x9A, 0x9F, 0xA8}
			if column == 0 && row == 0 {
				color = lit
			}
			copy(data[(y*size+x)*4:], []byte{0xFF, color[0], color[1], color[2]})
		}
	}
	return []pixmap{{size, size, data}}
}

// trayItem answers for the icon. Its methods are called over D-Bus.
type trayItem struct{ t *tray }

func (i trayItem) all() map[string]dbus.Variant {
	state, _ := i.t.current()
	return map[string]dbus.Variant{
		"Category": dbus.MakeVariant("ApplicationStatus"), "Id": dbus.MakeVariant("lampboard"), "Title": dbus.MakeVariant("Lampboard"),
		"Status": dbus.MakeVariant("Active"), "IconName": dbus.MakeVariant(""), "IconPixmap": dbus.MakeVariant(icon(state)),
		"ItemIsMenu": dbus.MakeVariant(true), "Menu": dbus.MakeVariant(menuPath),
		"ToolTip": dbus.MakeVariant(struct {
			Icon        string
			Pixmaps     []pixmap
			Title, Text string
		}{"", []pixmap{}, "Lampboard", state.Status}),
	}
}

// Get returns one property.
func (i trayItem) Get(_, name string) (dbus.Variant, *dbus.Error) { return pick(i.all(), name) }

// GetAll returns every property.
func (i trayItem) GetAll(string) (map[string]dbus.Variant, *dbus.Error) { return i.all(), nil }

// Activate is a left click. The menu does everything, so this opens the Editor.
func (i trayItem) Activate(_, _ int32) *dbus.Error {
	if state, _ := i.t.current(); state.HasEditor {
		i.t.clicked(platform.TrayOpenEditor)
	}
	return nil
}

func pick(all map[string]dbus.Variant, name string) (dbus.Variant, *dbus.Error) {
	if v, ok := all[name]; ok {
		return v, nil
	}
	return dbus.Variant{}, dbus.NewError("org.freedesktop.DBus.Error.UnknownProperty", nil)
}

// menuNode is one menu item, in the shape the menu protocol asks for.
type menuNode struct {
	ID       int32
	Props    map[string]dbus.Variant
	Children []dbus.Variant
}

// menuItems returns the menu for a state. Open Editor is left out of builds
// without the Editor, and Pause/Resume is disabled while Halted.
func menuItems(state platform.TrayState) []menuNode {
	item := func(id int32, label string, enabled bool) menuNode {
		return menuNode{ID: id, Props: map[string]dbus.Variant{"label": dbus.MakeVariant(label), "enabled": dbus.MakeVariant(enabled)}, Children: []dbus.Variant{}}
	}
	out := []menuNode{item(menuStatus, state.Status, false)}
	if state.HasEditor {
		out = append(out, item(menuEditor, "Open Editor", true))
	}
	pause := "Pause"
	if state.Paused {
		pause = "Resume"
	}
	separator := menuNode{ID: menuSeparator, Props: map[string]dbus.Variant{"type": dbus.MakeVariant("separator")}, Children: []dbus.Variant{}}
	return append(out, item(menuPause, pause, !state.Halted), item(menuReload, "Reload Config", true), separator, item(menuQuit, "Quit", true))
}

// trayMenu answers for the menu. Its methods are called over D-Bus.
type trayMenu struct{ t *tray }

// GetLayout returns the whole menu, or one item of it.
func (m trayMenu) GetLayout(parent, _ int32, _ []string) (uint32, menuNode, *dbus.Error) {
	state, revision := m.t.current()
	items := menuItems(state)
	for _, i := range items {
		if i.ID == parent {
			return revision, i, nil
		}
	}
	root := menuNode{Props: map[string]dbus.Variant{"children-display": dbus.MakeVariant("submenu")}}
	for _, i := range items {
		root.Children = append(root.Children, dbus.MakeVariant(i))
	}
	return revision, root, nil
}

type itemProperties struct {
	ID    int32
	Props map[string]dbus.Variant
}

// GetGroupProperties returns the properties of the items asked for, or of all of them.
func (m trayMenu) GetGroupProperties(ids []int32, _ []string) ([]itemProperties, *dbus.Error) {
	state, _ := m.t.current()
	wanted := map[int32]bool{}
	for _, id := range ids {
		wanted[id] = true
	}
	out := []itemProperties{}
	for _, i := range menuItems(state) {
		if len(ids) == 0 || wanted[i.ID] {
			out = append(out, itemProperties{i.ID, i.Props})
		}
	}
	return out, nil
}

// GetProperty returns one property of one item.
func (m trayMenu) GetProperty(id int32, name string) (dbus.Variant, *dbus.Error) {
	state, _ := m.t.current()
	for _, i := range menuItems(state) {
		if i.ID == id {
			return pick(i.Props, name)
		}
	}
	return pick(nil, name)
}

// Event is something happening to an item. Only clicks matter.
func (m trayMenu) Event(id int32, kind string, _ dbus.Variant, _ uint32) *dbus.Error {
	if kind != "clicked" {
		return nil
	}
	if action, ok := map[int32]platform.TrayItem{menuEditor: platform.TrayOpenEditor, menuPause: platform.TrayPause,
		menuReload: platform.TrayReload, menuQuit: platform.TrayQuit}[id]; ok {
		m.t.clicked(action)
	}
	return nil
}

type menuEvent struct {
	ID   int32
	Kind string
	Data dbus.Variant
	Time uint32
}

// EventGroup is several Events at once.
func (m trayMenu) EventGroup(events []menuEvent) ([]int32, *dbus.Error) {
	for _, e := range events {
		m.Event(e.ID, e.Kind, e.Data, e.Time)
	}
	return []int32{}, nil
}

// AboutToShow says whether the menu changed since it was last read. It never
// does, because LayoutUpdated has already said so.
func (m trayMenu) AboutToShow(int32) (bool, *dbus.Error) { return false, nil }

// AboutToShowGroup is AboutToShow for several items.
func (m trayMenu) AboutToShowGroup([]int32) ([]int32, []int32, *dbus.Error) {
	return []int32{}, []int32{}, nil
}

// Get returns one of the menu's own properties.
func (m trayMenu) Get(_, name string) (dbus.Variant, *dbus.Error) {
	return pick(menuProperties(), name)
}

// GetAll returns the menu's own properties.
func (m trayMenu) GetAll(string) (map[string]dbus.Variant, *dbus.Error) { return menuProperties(), nil }

func menuProperties() map[string]dbus.Variant {
	return map[string]dbus.Variant{
		"Version": dbus.MakeVariant(uint32(3)), "Status": dbus.MakeVariant("normal"),
		"TextDirection": dbus.MakeVariant("ltr"), "IconThemePath": dbus.MakeVariant([]string{}),
	}
}
