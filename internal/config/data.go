package config

import (
	"fmt"
	"io/fs"

	"lampboard/internal/jsondoc"
	"lampboard/internal/keys"
	"lampboard/internal/layout"
	"lampboard/internal/schema"
)

// LoadRules reads the schemas, the keysym table and one Layout File.
func LoadRules(files fs.FS, controller string) (Rules, error) {
	table, err := keys.LoadTable(files)
	if err != nil {
		return Rules{}, err
	}
	l, err := layout.Load(files, controller)
	if err != nil {
		return Rules{}, err
	}
	rules := Rules{
		Table: table, Layout: l, Newest: Newest,
		ConfigCheckers: map[int]schema.Checker{}, SettingsCheckers: map[int]schema.Checker{},
		ConfigUpgrades: map[int]Upgrade{}, SettingsUpgrades: map[int]Upgrade{},
	}
	for v := 1; v <= Newest; v++ {
		if rules.ConfigCheckers[v], err = schema.Load(files, fmt.Sprintf("schema/config.v%d.schema.json", v), table); err != nil {
			return Rules{}, err
		}
		if rules.SettingsCheckers[v], err = schema.Load(files, fmt.Sprintf("schema/settings.v%d.schema.json", v), table); err != nil {
			return Rules{}, err
		}
	}
	return rules, nil
}

// BuiltIn is what Lampboard knows about shortcuts on one OS.
type BuiltIn struct {
	Shortcuts    map[string]bool // the names of the built-in Shortcuts
	Translations Translations
}

// LoadBuiltIn reads the everyday Shortcuts for one OS ("linux" or "mac"), and
// what every file in data/apps adds to them. There's one file per app.
func LoadBuiltIn(files fs.FS, os string) (BuiltIn, error) {
	out := BuiltIn{Shortcuts: map[string]bool{}, Translations: Translations{}}
	common, err := loadDoc(files, "data/shortcuts-"+os+".json")
	if err != nil {
		return BuiltIn{}, err
	}
	addNames(out.Shortcuts, common)
	names, err := fs.Glob(files, "data/apps/*.json")
	if err != nil {
		return BuiltIn{}, fmt.Errorf("list apps: %w", err)
	}
	for _, name := range names {
		app, err := loadDoc(files, name)
		if err != nil {
			return BuiltIn{}, err
		}
		mine, ok := app.Get(os)
		if !ok {
			continue
		}
		own, _ := mine.Get("shortcuts")
		addNames(out.Shortcuts, own)
		if translations, ok := mine.Get("translations"); ok {
			out.Translations[AppID(text(mine, "id"))] = decodeOverrides(translations)
		}
	}
	return out, nil
}

func loadDoc(files fs.FS, name string) (jsondoc.Node, error) {
	data, err := fs.ReadFile(files, name)
	if err != nil {
		return jsondoc.Node{}, fmt.Errorf("read %s: %w", name, err)
	}
	doc, err := jsondoc.Parse(data)
	if err != nil {
		return jsondoc.Node{}, fmt.Errorf("parse %s: %w", name, err)
	}
	return doc, nil
}

func addNames(names map[string]bool, shortcuts jsondoc.Node) {
	for _, s := range shortcuts.Fields {
		names[s.Name] = true
	}
}

// ParseScanNames returns the Shortcut names listed in scan.json. ok is false if
// there's no usable Scan, in which case nothing imported counts as Missing.
func ParseScanNames(data []byte) (names map[string]bool, ok bool) {
	doc, err := jsondoc.Parse(data)
	if err != nil {
		return nil, false
	}
	shortcuts, ok := doc.Get("shortcuts")
	if !ok {
		return nil, false
	}
	names = map[string]bool{}
	for _, s := range shortcuts.Items {
		names[text(s, "name")] = true
	}
	return names, true
}
