package config

import (
	"fmt"
	"regexp"
	"strings"

	"lampboard/internal/jsondoc"
	"lampboard/internal/layout"
	"lampboard/internal/schema"
)

// A setup is a folder with one file for each app, and one for the Default Layer.
// A file with a mistake is still used: a mistake in one Pad turns that Pad red,
// and any other mistake turns all of the app's Pads red.
//
// The Editor reads the files the same way, in apps.py. Both run on the samples in
// shared/samples/apps.json.

// The rows of Pads that a file's layer can fill, from the second row down.
const (
	firstRow = 2
	maxRows  = 6
	rowSize  = 8
)

// File is one file of a setup. Err says why it couldn't be read, or is "".
type File struct {
	Name string
	Data []byte
	Err  string
}

// App is what one file says about an app on this system.
type App struct {
	ID           LayerID
	Shortcuts    map[string]string // the app's own Shortcuts and their keys
	Translations map[string]Override
	Layer        *Layer   // nil if the file has no Pads
	Problems     []string // in file order, and none holds a value from the file
}

// Assemble puts a setup together from its files. old is the single file that
// earlier versions used, or nil; its Layers fill in for the ones without a file.
func Assemble(old *Config, files []File, rules Rules) Config {
	out := Config{Shortcuts: map[string]bool{}, Translations: Translations{}}
	from := map[LayerID]string{}
	base := Layer{ID: DefaultLayer}
	var others []Layer
	keep := func(l Layer) {
		if l.ID == DefaultLayer {
			base = l
		} else {
			others = append(others, l)
		}
	}
	for _, f := range files {
		app := ParseApp(f, rules)
		if first, taken := from[app.ID]; taken {
			out.Problems = append(out.Problems, f.Name+": ignored, because "+first+" is about the same app")
			continue
		}
		out.Problems = append(out.Problems, app.Problems...)
		if app.ID == "" {
			continue
		}
		from[app.ID] = f.Name
		for name := range app.Shortcuts {
			out.Shortcuts[name] = true
		}
		if len(app.Translations) > 0 {
			out.Translations[AppID(app.ID)] = app.Translations
		}
		if app.Layer != nil {
			keep(*app.Layer)
		}
	}
	if old != nil {
		for _, l := range old.Layers {
			if _, taken := from[l.ID]; !taken {
				keep(l)
			}
		}
	}
	out.Layers = append([]Layer{base}, others...)
	return out
}

// ParseApp reads one file. It never gives up on one: see App.Problems.
func ParseApp(f File, rules Rules) App {
	doc, whole := openApp(f, rules)
	if whole != "" {
		id := idIn(f, rules)
		return App{ID: id, Layer: allBroken(id, whole, rules.Layout), Problems: []string{f.Name + ": " + whole}}
	}
	other := map[string]string{"linux": "/mac", "mac": "/linux"}[rules.System]
	var problems []schema.Problem
	for _, p := range rules.AppCheckers[rules.Newest].Check(doc) {
		if !under(p.Path, other) {
			problems = append(problems, p)
		}
	}
	mine, here := doc.Get(rules.System)
	if _, there := doc.Get(other[1:]); !here && !there {
		problems = append(problems, schema.Problem{Index: doc.Index, Rule: "has no linux or mac part"})
	}
	r := appReader{rules: rules, root: "/" + rules.System, doc: mine, problems: problems}
	return r.read(f)
}

// openApp parses a file and checks its version. whole says why none of it can be used, or is "".
func openApp(f File, rules Rules) (doc jsondoc.Node, whole string) {
	if f.Err != "" {
		return doc, f.Err
	}
	doc, err := jsondoc.Parse(f.Data)
	if err != nil {
		return doc, err.Error()
	}
	if _, found := doc.Get("schema"); !found {
		return doc, "" // version 1
	}
	v, ok := version(doc)
	switch {
	case !ok:
		return doc, fmt.Sprintf("schema version missing, expected at most %d", rules.Newest)
	case v > rules.Newest:
		return doc, fmt.Sprintf("schema version %d, expected at most %d", v, rules.Newest)
	}
	return doc, ""
}

var idPatterns = map[string]*regexp.Regexp{
	"linux": regexp.MustCompile(`"linux"\s*:\s*\{[^{}]*?"id"\s*:\s*"([^"\\]+)"`),
	"mac":   regexp.MustCompile(`"mac"\s*:\s*\{[^{}]*?"id"\s*:\s*"([^"\\]+)"`),
}

// idIn finds out which app a file is about when the file can't be parsed: from
// its text, or else from its name. It returns "" if neither says.
func idIn(f File, rules Rules) LayerID {
	if found := idPatterns[rules.System].FindSubmatch(f.Data); found != nil {
		return LayerID(found[1])
	}
	if f.Name == string(DefaultLayer)+".json" {
		return DefaultLayer
	}
	return LayerID(rules.Known[f.Name])
}

// allBroken returns a Layer with every Pad red, or nil if it isn't known whose.
func allBroken(id LayerID, rule string, l layout.Layout) *Layer {
	if id == "" {
		return nil
	}
	out := &Layer{ID: id}
	for _, c := range l.Controls {
		if c.Kind == layout.Pad && (id == DefaultLayer || !c.SystemRow) {
			out.Mappings = append(out.Mappings, brokenMapping(c.ID, rule))
		}
	}
	return out
}

func brokenMapping(control layout.ControlID, rule string) Mapping {
	return Mapping{Control: control, Action: Action{Type: Broken, Name: rule}}
}

// under reports whether a JSON pointer is at a place or inside it.
func under(path, place string) bool {
	return path == place || strings.HasPrefix(path, place+"/")
}

// appReader reads the part of a file that's about this system.
type appReader struct {
	rules    Rules
	root     string // the part's JSON pointer
	doc      jsondoc.Node
	problems []schema.Problem
	handled  []string // the places whose problems show on a Pad of their own
	pads     []Mapping
}

func (r appReader) read(f File) App {
	out := App{ID: LayerID(text(r.doc, "id")), Shortcuts: map[string]string{}}
	own, _ := r.doc.Get("shortcuts")
	for _, s := range own.Fields {
		out.Shortcuts[s.Name] = s.Value.Text
	}
	keysOf := func(name string) (string, bool) {
		if keys, ok := out.Shortcuts[name]; ok {
			return keys, true
		}
		keys, ok := r.rules.Common[name]
		return keys, ok
	}
	translations, _ := r.doc.Get("translations")
	out.Translations = decodeOverrides(translations)
	for _, t := range translations.Fields {
		if _, ok := keysOf(t.Name); !ok {
			r.add(t.Value, schema.Join(r.root+"/translations", t.Name), noShortcut)
		}
	}
	rows, hasRows := r.doc.Get("layer")
	mappings, hasMappings := r.doc.Get("mappings")
	if hasRows && hasMappings {
		r.add(mappings, r.root+"/mappings", "use either layer or mappings, not both")
	}
	r.readRows(rows, keysOf)
	r.readMappings(mappings, out.ID != DefaultLayer)

	for _, p := range schema.Sorted(r.problems) {
		out.Problems = append(out.Problems, f.Name+": "+p.String())
	}
	if out.ID == "" && len(out.Problems) > 0 {
		out.ID = idIn(f, r.rules)
	}
	if rule := r.wholeProblem(); rule != "" && (hasRows || hasMappings) {
		out.Layer = allBroken(out.ID, rule, r.rules.Layout)
	} else if (hasRows || hasMappings) && out.ID != "" {
		out.Layer = &Layer{ID: out.ID, Mappings: r.pads}
	}
	return out
}

const noShortcut = "there's no shortcut with this name"

func (r *appReader) add(n jsondoc.Node, path, rule string) {
	r.problems = append(r.problems, schema.Problem{Index: n.Index, Path: path, Rule: rule})
}

// problemAt returns the first rule that's broken at a place or inside it, or "".
func (r *appReader) problemAt(place string) string {
	for _, p := range schema.Sorted(r.problems) {
		if under(p.Path, place) {
			return p.Rule
		}
	}
	return ""
}

// wholeProblem returns the first problem that no Pad shows by itself, or "".
func (r *appReader) wholeProblem() string {
	for _, p := range schema.Sorted(r.problems) {
		shown := false
		for _, place := range r.handled {
			shown = shown || under(p.Path, place)
		}
		if !shown {
			return p.Rule
		}
	}
	return ""
}

// readRows turns the short form, a row of Shortcuts or commands at a time, into Mappings.
func (r *appReader) readRows(rows jsondoc.Node, keysOf func(string) (string, bool)) {
	for y, row := range rows.Items {
		here := fmt.Sprintf("%s/layer/%d", r.root, y)
		if y >= maxRows {
			r.add(row, here, fmt.Sprintf("only %d rows fit", maxRows))
			return
		}
		color, hasColor := row.Get("color")
		if _, ok := r.rules.Layout.PaletteColor(color.Text); hasColor && color.Kind == jsondoc.String && color.Text != "" && !ok {
			r.add(color, here+"/color", "unknown color")
		}
		shortcuts, _ := row.Get("shortcuts")
		commands, _ := row.Get("commands")
		if len(shortcuts.Items)+len(commands.Fields) > rowSize {
			r.add(row, here, fmt.Sprintf("only %d Pads fit in a row", rowSize))
		}
		type pad struct {
			place  string
			action Action
		}
		var pads []pad
		for x, s := range shortcuts.Items {
			place := fmt.Sprintf("%s/shortcuts/%d", here, x)
			keys, ok := keysOf(s.Text)
			if !ok && s.Kind == jsondoc.String && s.Text != "" {
				r.add(s, place, noShortcut)
			}
			pads = append(pads, pad{place, Action{Type: SendShortcut, Name: s.Text, Keys: keys}})
		}
		for _, c := range commands.Fields {
			pads = append(pads, pad{schema.Join(here+"/commands", c.Name), Action{Type: RunCommand, Name: c.Name, Command: c.Value.Text}})
		}
		r.handled = append(r.handled, here)
		for x := 0; x < rowSize; x++ {
			control := layout.ControlID(fmt.Sprintf("pad-%d-%d", firstRow+y, x+1))
			if rule := r.rowProblem(here); rule != "" {
				r.pads = append(r.pads, brokenMapping(control, rule))
			} else if x < len(pads) {
				if rule := r.problemAt(pads[x].place); rule != "" {
					r.pads = append(r.pads, brokenMapping(control, rule))
				} else {
					r.pads = append(r.pads, Mapping{Control: control, Color: color.Text, Action: pads[x].action})
				}
			}
		}
	}
}

// rowProblem returns the first problem of a whole row, not of one of its Pads, or "".
func (r *appReader) rowProblem(row string) string {
	for _, p := range schema.Sorted(r.problems) {
		if under(p.Path, row) && !strings.HasPrefix(p.Path, row+"/shortcuts/") && !strings.HasPrefix(p.Path, row+"/commands/") {
			return p.Rule
		}
	}
	return ""
}

// readMappings reads the long form, where every Control is on its own.
func (r *appReader) readMappings(mappings jsondoc.Node, appLayer bool) {
	root := r.root + "/mappings"
	for _, p := range checkMappings(mappings, root, appLayer, r.rules.Layout) {
		if entry := strings.Join(strings.Split(p.Path, "/")[:4], "/"); r.problemAt(entry) == "" {
			r.problems = append(r.problems, p)
		}
	}
	for i, m := range mappings.Items {
		here := fmt.Sprintf("%s/%d", root, i)
		if takenOver(r.rules.Layout, m) && r.problemAt(here) == "" {
			continue
		}
		control, known := r.rules.Layout.Control(layout.ControlID(text(m, "control")))
		rule := r.problemAt(here)
		if rule == "" {
			action, _ := m.Get("action")
			r.pads = append(r.pads, Mapping{Control: control.ID, Color: text(m, "color"), Action: decodeAction(action)})
			continue
		}
		if !known || !control.Mappable() {
			continue // it can't be shown on a Control, so it counts for the whole file
		}
		r.handled = append(r.handled, here)
		kept := r.pads[:0:0]
		for _, other := range r.pads {
			if other.Control != control.ID {
				kept = append(kept, other)
			}
		}
		r.pads = append(kept, brokenMapping(control.ID, rule))
	}
}
