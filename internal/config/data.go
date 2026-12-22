package config

import (
	"fmt"
	"io/fs"
	"path"

	"lampboard/internal/jsondoc"
	"lampboard/internal/keys"
	"lampboard/internal/layout"
	"lampboard/internal/schema"
)

// LoadRules reads the schemas, the keysym table, the everyday Shortcuts and one
// Layout File. system is "linux" or "mac".
func LoadRules(files fs.FS, controller, system string) (Rules, error) {
	table, err := keys.LoadTable(files)
	if err != nil {
		return Rules{}, err
	}
	l, err := layout.Load(files, controller)
	if err != nil {
		return Rules{}, err
	}
	rules := Rules{
		System: system, Table: table, Layout: l, Newest: Newest, Common: map[string]string{}, Known: map[string]string{},
		AppCheckers: map[int]schema.Checker{}, ConfigCheckers: map[int]schema.Checker{}, SettingsCheckers: map[int]schema.Checker{},
		ConfigUpgrades: map[int]Upgrade{}, SettingsUpgrades: map[int]Upgrade{},
	}
	for v := 1; v <= Newest; v++ {
		for kind, checkers := range map[string]map[int]schema.Checker{
			"app": rules.AppCheckers, "config": rules.ConfigCheckers, "settings": rules.SettingsCheckers,
		} {
			if checkers[v], err = schema.Load(files, fmt.Sprintf("schema/%s.v%d.schema.json", kind, v), table); err != nil {
				return Rules{}, err
			}
		}
	}
	common, err := loadDoc(files, "data/shortcuts-"+system+".json")
	if err != nil {
		return Rules{}, err
	}
	for _, s := range common.Fields {
		rules.Common[s.Name] = s.Value.Text
	}
	err = eachKnownApp(files, func(name string, doc jsondoc.Node) {
		if mine, ok := doc.Get(system); ok {
			rules.Known[name] = text(mine, "id")
		}
	})
	return rules, err
}

// BuiltIn is what Lampboard knows about shortcuts without any setup.
type BuiltIn struct {
	Shortcuts    map[string]bool // the names of the built-in Shortcuts
	Translations Translations
}

// LoadBuiltIn reads what each app's file in data/apps adds to the everyday
// Shortcuts.
func LoadBuiltIn(files fs.FS, rules Rules) (BuiltIn, error) {
	out := BuiltIn{Shortcuts: map[string]bool{}, Translations: Translations{}}
	for name := range rules.Common {
		out.Shortcuts[name] = true
	}
	err := eachKnownApp(files, func(_ string, doc jsondoc.Node) {
		mine, _ := doc.Get(rules.System)
		own, _ := mine.Get("shortcuts")
		for _, s := range own.Fields {
			out.Shortcuts[s.Name] = true
		}
		if translations, ok := mine.Get("translations"); ok {
			out.Translations[AppID(text(mine, "id"))] = decodeOverrides(translations)
		}
	})
	return out, err
}

// eachKnownApp calls use with the name and the content of every file in data/apps.
func eachKnownApp(files fs.FS, use func(name string, doc jsondoc.Node)) error {
	names, err := fs.Glob(files, "data/apps/*.json")
	if err != nil {
		return fmt.Errorf("list apps: %w", err)
	}
	for _, name := range names {
		doc, err := loadDoc(files, name)
		if err != nil {
			return err
		}
		use(path.Base(name), doc)
	}
	return nil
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
