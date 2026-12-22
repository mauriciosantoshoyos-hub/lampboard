package config

import (
	"encoding/json"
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

// LoadTranslations reads the built-in Translations for one OS ("linux" or "mac").
func LoadTranslations(files fs.FS, os string) (Translations, error) {
	data, err := fs.ReadFile(files, "data/translations.json")
	if err != nil {
		return nil, fmt.Errorf("read translations: %w", err)
	}
	doc, err := jsondoc.Parse(data)
	if err != nil {
		return nil, fmt.Errorf("parse translations: %w", err)
	}
	mine, _ := doc.Get(os)
	return decodeTranslations(mine), nil
}

// LoadShortcutNames returns the names of the built-in Shortcuts for one OS.
func LoadShortcutNames(files fs.FS, os string) (map[string]bool, error) {
	data, err := fs.ReadFile(files, "data/shortcuts-"+os+".json")
	if err != nil {
		return nil, fmt.Errorf("read shortcuts: %w", err)
	}
	var shortcuts map[string]string
	if err := json.Unmarshal(data, &shortcuts); err != nil {
		return nil, fmt.Errorf("parse shortcuts: %w", err)
	}
	names := map[string]bool{}
	for name := range shortcuts {
		names[name] = true
	}
	return names, nil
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
