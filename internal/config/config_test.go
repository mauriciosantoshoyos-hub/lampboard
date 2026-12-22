package config

import (
	"encoding/json"
	"io/fs"
	"os"
	"path"
	"slices"
	"strings"
	"testing"

	"lampboard/internal/jsondoc"
	"lampboard/internal/schema"
	"lampboard/shared"
)

type sample struct {
	Name, Kind, Text string
	Reasons          []string
}

func testRules(t testing.TB) Rules {
	t.Helper()
	rules, err := LoadRules(shared.Files, "apc-mini-mk2", "linux")
	if err != nil {
		t.Fatal(err)
	}
	return rules
}

func reasons(kind, text string, rules Rules) []string {
	var rejected *Rejection
	if kind == "config" {
		_, rejected = ParseConfig([]byte(text), "f.json", rules)
	} else {
		_, rejected = ParseSettings([]byte(text), "f.json", rules)
	}
	if rejected == nil {
		return []string{}
	}
	return rejected.Reasons
}

func TestSharedSamples(t *testing.T) {
	data, err := os.ReadFile("../../shared/samples/cases.json")
	if err != nil {
		t.Fatal(err)
	}
	var samples []sample
	if err := json.Unmarshal(data, &samples); err != nil {
		t.Fatal(err)
	}
	rules := testRules(t)
	for _, s := range samples {
		if got := reasons(s.Kind, s.Text, rules); !slices.Equal(got, s.Reasons) {
			t.Errorf("%s:\n got  %q\n want %q", s.Name, got, s.Reasons)
		}
	}
}

func TestLengthLimits(t *testing.T) {
	rules := testRules(t)
	text := func(field string, n int) string {
		return `{"schema":1,"controller":"apc-mini-mk2","layers":[{"id":"default","mappings":[{"control":"pad-1-1","action":` +
			strings.Replace(field, "@", strings.Repeat("a", n), 1) + `}]}]}`
	}
	for _, c := range []struct {
		action string
		limit  int
	}{
		{`{"type":"run_command","command":"@"}`, 4096},
		{`{"type":"open_url","url":"http://@"}`, 4096 - 7},
		{`{"type":"open_file","path":"/@"}`, 4095},
		{`{"type":"launch_app","app":"@"}`, 256},
		{`{"type":"send_shortcut","name":"@","keys":"a"}`, 512},
	} {
		if got := reasons("config", text(c.action, c.limit), rules); len(got) != 0 {
			t.Errorf("%s at the limit: %v", c.action, got)
		}
		if got := reasons("config", text(c.action, c.limit+1), rules); len(got) != 1 || !strings.HasSuffix(got[0], ": too long") {
			t.Errorf("%s over the limit: %v", c.action, got)
		}
	}
	long := text(`{"type":"send_shortcut","keys":"`+strings.Repeat("a ", 2047)+`a"}`, 0)
	if got := reasons("config", long, rules); len(got) != 0 {
		t.Errorf("2,048 combos fit in 4,096 bytes: %v", got)
	}
}

// An older file is checked against its own version, then converted in memory.
func TestAnOlderVersionIsUpgradedInMemory(t *testing.T) {
	rules := testRules(t)
	rules.Newest = 2
	rules.ConfigCheckers = map[int]schema.Checker{1: rules.ConfigCheckers[1], 2: rules.ConfigCheckers[1]}
	upgraded := false
	rules.ConfigUpgrades = map[int]Upgrade{1: func(n jsondoc.Node) jsondoc.Node { upgraded = true; return n }}
	_, rejected := ParseConfig([]byte(`{"schema":1,"controller":"apc-mini-mk2","layers":[{"id":"default","mappings":[]}]}`), "f.json", rules)
	if rejected != nil || !upgraded {
		t.Fatalf("rejected %v, upgraded %v", rejected, upgraded)
	}
}

type appSample struct {
	Name, System, File, Text, ID string
	Reasons, Red                 []string
	Good                         int // how many Controls work
}

// The Editor runs on the same samples, so both read every file the same way.
func TestAppFiles(t *testing.T) {
	data, err := os.ReadFile("../../shared/samples/apps.json")
	if err != nil {
		t.Fatal(err)
	}
	var samples []appSample
	if err := json.Unmarshal(data, &samples); err != nil {
		t.Fatal(err)
	}
	for _, s := range samples {
		rules, err := LoadRules(shared.Files, "apc-mini-mk2", s.System)
		if err != nil {
			t.Fatal(err)
		}
		app := ParseApp(File{Name: s.File, Data: []byte(s.Text)}, rules)
		red, good := []string{}, 0
		if app.Layer != nil {
			for _, m := range app.Layer.Mappings {
				if m.Action.Type == Broken {
					red = append(red, string(m.Control))
				} else {
					good++
				}
			}
		}
		slices.Sort(red)
		if slices.Equal(s.Red, []string{"all"}) && len(red) == map[bool]int{true: 64, false: 56}[app.ID == DefaultLayer] {
			red = s.Red
		}
		if string(app.ID) != s.ID || !slices.Equal(app.Problems, s.Reasons) || !slices.Equal(red, s.Red) || good != s.Good {
			t.Errorf("%s:\n got  %s %q, red %v, %d good\n want %s %q, red %v, %d good", s.Name, app.ID, app.Problems, red, good, s.ID, s.Reasons, s.Red, s.Good)
		}
	}
}

func TestEveryAppThatShipsCanBeDroppedInASetup(t *testing.T) {
	names, err := fs.Glob(shared.Files, "data/apps/*.json")
	if err != nil || len(names) < 50 {
		t.Fatal(len(names), err)
	}
	for _, system := range []string{"linux", "mac"} {
		rules, err := LoadRules(shared.Files, "apc-mini-mk2", system)
		if err != nil {
			t.Fatal(err)
		}
		var files []File
		for _, name := range names {
			data, _ := fs.ReadFile(shared.Files, name) // it was just listed
			files = append(files, File{Name: path.Base(name), Data: data})
		}
		setup := Assemble(nil, files, rules)
		if len(setup.Problems) > 0 {
			t.Errorf("%s: %q", system, setup.Problems)
		}
		if l, ok := setup.Layer("blender.desktop"); system == "linux" && (!ok || len(l.Mappings) != 30) {
			t.Errorf("Blender has %d Pads", len(l.Mappings))
		}
	}
}

func TestAssemble(t *testing.T) {
	rules := testRules(t)
	file := func(name, id string) File {
		return File{Name: name, Data: []byte(`{"linux":{"id":"` + id + `","shortcuts":{"X: ` + name + `":"a"},"mappings":[{"control":"side-2","action":{"type":"reboot"}}]}}`)}
	}
	old := &Config{Layers: []Layer{{ID: DefaultLayer, Mappings: []Mapping{{Control: "pad-1-1", Action: Action{Type: Reboot}}}}, {ID: "a"}, {ID: "b"}}}
	got := Assemble(old, []File{file("one.json", "a"), file("two.json", "a"), {Name: "c.json", Err: "can't be read (EACCES)"}, file("z.json", "z")}, rules)
	var ids []LayerID
	for _, l := range got.Layers {
		ids = append(ids, l.ID)
	}
	if !slices.Equal(ids, []LayerID{"default", "a", "z", "b"}) || len(got.Layers[0].Mappings) != 1 || len(got.Layers[1].Mappings) != 1 {
		t.Errorf("got %v", got.Layers)
	}
	if want := []string{"two.json: ignored, because one.json is about the same app", "c.json: can't be read (EACCES)"}; !slices.Equal(got.Problems, want) {
		t.Errorf("got %q", got.Problems)
	}
	if !got.Shortcuts["X: one.json"] || got.Shortcuts["X: two.json"] {
		t.Errorf("got %v", got.Shortcuts)
	}
	if empty := Assemble(nil, nil, rules); len(empty.Layers) != 1 {
		t.Errorf("there's always a Default Layer: %v", empty)
	}
}

func FuzzParseApp(f *testing.F) {
	rules := testRules(f)
	f.Add([]byte(`{"linux":{"id":"a","layer":[{"color":"sky","shortcuts":["Copy","No"],"commands":{"a/b":"x"}}]}}`))
	f.Add([]byte(`{"linux":{"id":"default","mappings":[{"control":"pad-1-1","action":{"type":"nothing"}},{"control":"pad-1-1"}]}}`))
	f.Add([]byte(`{"linux":[1],"mac":{"id":5}}`))
	f.Fuzz(func(t *testing.T, data []byte) {
		app := ParseApp(File{Name: "f.json", Data: data}, rules)
		if app.Layer != nil && app.ID == "" {
			t.Fatal("a Layer needs an ID")
		}
	})
}

func FuzzParseConfig(f *testing.F) {
	rules := testRules(f)
	f.Add([]byte(`{"schema":1,"controller":"apc-mini-mk2","layers":[{"id":"default","mappings":[{"control":"pad-1-1","action":{"type":"nothing"}}]}]}`))
	f.Add([]byte(`[[[[`))
	f.Fuzz(func(t *testing.T, data []byte) {
		_, a := ParseConfig(data, "f.json", rules)
		_, b := ParseSettings(data, "f.json", rules)
		for _, r := range []*Rejection{a, b} {
			if r != nil && len(r.Reasons) == 0 {
				t.Fatal("a rejection needs a reason")
			}
		}
	})
}
