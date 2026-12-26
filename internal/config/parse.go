package config

import (
	"fmt"
	"slices"

	"lampboard/internal/jsondoc"
	"lampboard/internal/keys"
	"lampboard/internal/layout"
	"lampboard/internal/schema"
)

// Rejection says why a file was turned down. Reasons are in file order, and none
// of them holds a value from the file.
type Rejection struct{ Reasons []string }

// Error returns the first reason, which is the one the Daemon shows.
func (r Rejection) Error() string { return r.Reasons[0] }

// Upgrade turns a document of one schema version into the next one.
type Upgrade func(jsondoc.Node) jsondoc.Node

// Rules is everything needed to judge a file. Checkers and Upgrades are keyed by
// the schema version they read.
type Rules struct {
	System           string // "linux" or "mac"
	Table            keys.Table
	Common           map[string]string // the everyday Shortcuts and their keys
	Known            map[string]string // the App ID that each app's file in data/apps is about, by file name
	AppCheckers      map[int]schema.Checker
	Layout           layout.Layout
	ConfigCheckers   map[int]schema.Checker
	SettingsCheckers map[int]schema.Checker
	ConfigUpgrades   map[int]Upgrade
	SettingsUpgrades map[int]Upgrade
	Newest           int
}

// version returns a document's schema version. ok is false when the field is
// absent or isn't a plain whole number from 1 to MaxVersion.
func version(doc jsondoc.Node) (v int, ok bool) {
	field, found := doc.Get("schema")
	if !found {
		return 0, false
	}
	n, whole := field.WholeNumber()
	return int(n), whole && n >= 1 && n <= MaxVersion
}

// open parses a file, checks it against its own version's schema, and brings it
// up to the newest version in memory.
func open(data []byte, file string, newest int, checkers map[int]schema.Checker, upgrades map[int]Upgrade) (jsondoc.Node, *Rejection) {
	doc, err := jsondoc.Parse(data)
	if err != nil {
		return doc, reject(file, err.Error())
	}
	v, ok := version(doc)
	if !ok {
		return doc, reject(file, fmt.Sprintf("schema version missing, expected at most %d", newest))
	}
	if v > newest {
		return doc, reject(file, fmt.Sprintf("schema version %d, expected at most %d", v, newest))
	}
	if problems := checkers[v].Check(doc); len(problems) > 0 {
		return doc, rejectAll(file, problems)
	}
	for ; v < newest; v++ {
		doc = upgrades[v](doc)
	}
	return doc, nil
}

func reject(file, reason string) *Rejection {
	return &Rejection{Reasons: []string{file + ": " + reason}}
}

func rejectAll(file string, problems []schema.Problem) *Rejection {
	out := &Rejection{}
	for _, p := range schema.Sorted(problems) {
		out.Reasons = append(out.Reasons, file+": "+p.String())
	}
	return out
}

// ParseConfig reads a controller's Config. file is the name used in reasons.
func ParseConfig(data []byte, file string, rules Rules) (Config, *Rejection) {
	doc, rejected := open(data, file, rules.Newest, rules.ConfigCheckers, rules.ConfigUpgrades)
	if rejected != nil {
		return Config{}, rejected
	}
	var problems []schema.Problem
	if id, _ := doc.Get("controller"); id.Text != rules.Layout.ID {
		problems = append(problems, schema.Problem{Index: id.Index, Path: "/controller", Rule: "doesn't match this controller"})
	}
	layers, _ := doc.Get("layers")
	problems = append(problems, checkLayers(layers, rules.Layout)...)
	if len(problems) > 0 {
		return Config{}, rejectAll(file, problems)
	}
	out := Config{}
	for _, l := range layers.Items {
		out.Layers = append(out.Layers, decodeLayer(l, rules.Layout))
	}
	return out, nil
}

// checkLayers applies the rules that JSON Schema can't express.
func checkLayers(layers jsondoc.Node, l layout.Layout) []schema.Problem {
	var out []schema.Problem
	seen := map[string]bool{}
	for i, layer := range layers.Items {
		path := fmt.Sprintf("/layers/%d", i)
		id, _ := layer.Get("id")
		switch {
		case i == 0 && id.Text != string(DefaultLayer):
			out = append(out, schema.Problem{Index: id.Index, Path: path + "/id", Rule: "the first Layer must be default"})
		case seen[id.Text]:
			out = append(out, schema.Problem{Index: id.Index, Path: path + "/id", Rule: "repeated Layer"})
		}
		seen[id.Text] = true
		mappings, _ := layer.Get("mappings")
		out = append(out, checkMappings(mappings, path+"/mappings", i > 0, l)...)
	}
	return out
}

func checkMappings(mappings jsondoc.Node, path string, appLayer bool, l layout.Layout) []schema.Problem {
	var out []schema.Problem
	seen := map[string]bool{}
	for i, m := range mappings.Items {
		here := fmt.Sprintf("%s/%d", path, i)
		id, _ := m.Get("control")
		action, _ := m.Get("action")
		kind, _ := action.Get("type")
		color, hasColor := m.Get("color")
		add := func(n jsondoc.Node, field, rule string) {
			out = append(out, schema.Problem{Index: n.Index, Path: here + field, Rule: rule})
		}
		control, known := l.Control(layout.ControlID(id.Text))
		switch {
		case !known:
			add(id, "/control", "unknown Control")
			continue
		case control.Role.OnceMapped():
			continue // see takenOver
		case !control.Mappable():
			add(id, "/control", "this Control can't be mapped")
		case seen[id.Text]:
			add(id, "/control", "repeated Control")
		case appLayer && control.SystemRow:
			add(id, "/control", "the System Row is set only on the Default Layer")
		}
		seen[id.Text] = true
		if hasColor && control.Kind != layout.Pad {
			add(color, "/color", "only Pads have a color")
		} else if _, ok := l.PaletteColor(color.Text); hasColor && !ok {
			add(color, "/color", "unknown color")
		}
		if !slices.Contains(ActionTypesFor(control.Kind), ActionType(kind.Text)) {
			add(kind, "/action/type", "doesn't fit this Control")
		} else if !appLayer && ActionType(kind.Text) == FromDefault {
			add(kind, "/action/type", "only an app's Layer can use this")
		}
		if ActionType(kind.Text) == Range && text(action, "send_to") == ToCommand && text(action, "command") == "" {
			add(action, "/action", "missing field command")
		}
	}
	return out
}

// ActionTypesFor returns the Action Types that a kind of Control can have.
func ActionTypesFor(kind layout.Kind) []ActionType {
	if kind == layout.Fader {
		return []ActionType{Volume, Scroll, Range, Nothing}
	}
	press := []ActionType{LaunchApp, SendShortcut, OpenURL, OpenFile, RunCommand, MediaControl, LockScreen, ShutDown, Reboot, ShowLayer, CloseWindow, Nothing}
	if kind == layout.Pad {
		return append(press, FromDefault)
	}
	return press
}

func text(n jsondoc.Node, name string) string { v, _ := n.Get(name); return v.Text }

// takenOver reports whether a Mapping is for a Button that could be mapped
// once and has its own job now, so a setup that still does is fine. It's left out, not refused.
func takenOver(l layout.Layout, mapping jsondoc.Node) bool {
	c, _ := l.Control(layout.ControlID(text(mapping, "control")))
	return c.Role.OnceMapped()
}

func decodeLayer(n jsondoc.Node, l layout.Layout) Layer {
	out := Layer{ID: LayerID(text(n, "id"))}
	mappings, _ := n.Get("mappings")
	for _, m := range mappings.Items {
		if takenOver(l, m) {
			continue
		}
		action, _ := m.Get("action")
		out.Mappings = append(out.Mappings, Mapping{
			Control: layout.ControlID(text(m, "control")), Color: text(m, "color"), Action: decodeAction(action),
		})
	}
	return out
}

// usualMax is a Range's highest number when its file doesn't say.
const usualMax = 255

func decodeAction(n jsondoc.Node) Action {
	top := usualMax
	if _, ok := n.Get("max"); ok {
		top = number(n, "max")
	}
	kind := ActionType(text(n, "type"))
	if kind != Range {
		top = 0
	}
	return Action{
		Type: kind, App: AppID(text(n, "app")), Keys: text(n, "keys"), Name: text(n, "name"),
		URL: text(n, "url"), Path: text(n, "path"), Command: text(n, "command"), Media: text(n, "media"),
		Layer: LayerID(text(n, "layer")), Device: text(n, "device"), DeadZone: number(n, "dead_zone"), MaxSpeed: number(n, "max_speed"),
		Min: number(n, "min"), Max: top, Decimals: number(n, "decimals"), To: text(n, "send_to"),
	}
}

// number returns a field's whole number, or 0 if it isn't there.
func number(n jsondoc.Node, name string) int {
	field, _ := n.Get(name)
	whole, _ := field.WholeNumber()
	return int(whole)
}

// ParseLayer reads one Layer sent over the Link, with the same checks as a
// Layer in the Config. The Editor sends unsaved edits, so they may be invalid.
func ParseLayer(id LayerID, mappings jsondoc.Node, rules Rules) (Layer, bool) {
	checker := rules.ConfigCheckers[rules.Newest]
	mappings, broken := takeBroken(mappings, rules.Layout)
	doc := jsondoc.Node{Kind: jsondoc.Object, Fields: []jsondoc.Field{
		{Name: "id", Value: jsondoc.Node{Kind: jsondoc.String, Text: string(id)}},
		{Name: "mappings", Value: mappings},
	}}
	if len(checker.CheckPart("layer", doc)) > 0 ||
		len(checkMappings(mappings, "", id != DefaultLayer, rules.Layout)) > 0 {
		return Layer{}, false
	}
	out := decodeLayer(doc, rules.Layout)
	out.Mappings = append(out.Mappings, broken...)
	return out, true
}

// takeBroken splits off the Pads that the Editor shows in red, because of a
// mistake in their file.
func takeBroken(mappings jsondoc.Node, l layout.Layout) (rest jsondoc.Node, broken []Mapping) {
	rest = mappings
	rest.Items = nil
	for _, m := range mappings.Items {
		action, _ := m.Get("action")
		control, known := l.Control(layout.ControlID(text(m, "control")))
		if known && control.Mappable() && text(action, "type") == string(Broken) {
			broken = append(broken, Mapping{Control: control.ID, Action: Action{Type: Broken}})
			continue
		}
		rest.Items = append(rest.Items, m)
	}
	return rest, broken
}

// ParseAction reads one Action sent over the Link.
func ParseAction(n jsondoc.Node, rules Rules) (Action, bool) {
	if len(rules.ConfigCheckers[rules.Newest].CheckPart("action", n)) > 0 {
		return Action{}, false
	}
	return decodeAction(n), true
}

// ParseSettings reads the Settings file and fills in the defaults.
func ParseSettings(data []byte, file string, rules Rules) (Settings, *Rejection) {
	doc, rejected := open(data, file, rules.Newest, rules.SettingsCheckers, rules.SettingsUpgrades)
	if rejected != nil {
		return Settings{}, rejected
	}
	out := DefaultSettings()
	log, _ := doc.Get("log")
	out.Log = decodeLog(log)
	if out.Log.MaxFolderMB < 4*out.Log.MaxFileMB {
		return Settings{}, reject(file, "/log/max_folder_mb: must be at least 4 times max_file_mb")
	}
	if controller, ok := doc.Get("controller"); ok {
		if notice, ok := controller.Get("held_key_notice"); ok {
			out.HeldKeyNotice = notice.Truth
		}
	}
	translations, _ := doc.Get("translations")
	out.Translations = decodeTranslations(translations)
	return out, nil
}

func decodeLog(n jsondoc.Node) LogSettings {
	out := DefaultLog
	if level := text(n, "level"); level != "" {
		out.Level = level
	}
	out.Folder = text(n, "folder")
	number := func(name string, fallback int) int {
		if v, ok := n.Get(name); ok {
			whole, _ := v.WholeNumber()
			return int(whole)
		}
		return fallback
	}
	out.MaxFileMB = number("max_file_mb", out.MaxFileMB)
	out.KeepDays = number("keep_days", out.KeepDays)
	out.MaxBackups = number("max_backups", out.MaxBackups)
	out.MaxFolderMB = number("max_folder_mb", out.MaxFolderMB)
	return out
}

func decodeTranslations(n jsondoc.Node) Translations {
	out := Translations{}
	for _, app := range n.Fields {
		out[AppID(app.Name)] = decodeOverrides(app.Value)
	}
	return out
}

func decodeOverrides(n jsondoc.Node) map[string]Override {
	out := map[string]Override{}
	for _, s := range n.Fields {
		unavailable, _ := s.Value.Get("unavailable")
		useDefault, _ := s.Value.Get("use_default")
		out[s.Name] = Override{Keys: text(s.Value, "keys"), Unavailable: unavailable.Truth, UseDefault: useDefault.Truth}
	}
	return out
}
