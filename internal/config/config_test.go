package config

import (
	"encoding/json"
	"os"
	"reflect"
	"slices"
	"strings"
	"testing"
	"testing/fstest"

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
	rules, err := LoadRules(shared.Files, "apc-mini-mk2")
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

// Every app has its own file, and the Daemon reads them all.
func TestBuiltInComesFromEachAppsFile(t *testing.T) {
	files := fstest.MapFS{
		"data/shortcuts-linux.json": {Data: []byte(`{"Copy":"C-c"}`)},
		"data/shortcuts-mac.json":   {Data: []byte(`{"Copy":"s-c"}`)},
		"data/apps/one.json":        {Data: []byte(`{"name":"One","kind":"editor","linux":{"id":"one.desktop","shortcuts":{"One: Go":"g"},"translations":{"Copy":{"unavailable":true}}}}`)},
		"data/apps/two.json":        {Data: []byte(`{"name":"Two","kind":"editor","linux":{"id":"two.desktop"},"mac":{"id":"org.two","translations":{"Copy":{"keys":"M-w"}}}}`)},
	}
	for system, want := range map[string]BuiltIn{
		"linux": {map[string]bool{"Copy": true, "One: Go": true}, Translations{"one.desktop": {"Copy": {Unavailable: true}}}},
		"mac":   {map[string]bool{"Copy": true}, Translations{"org.two": {"Copy": {Keys: "M-w"}}}},
	} {
		if got, err := LoadBuiltIn(files, system); err != nil || !reflect.DeepEqual(got, want) {
			t.Errorf("%s: got %v, %v", system, got, err)
		}
	}
	files["data/apps/bad.json"] = &fstest.MapFile{Data: []byte(`{`)}
	if _, err := LoadBuiltIn(files, "linux"); err == nil || !strings.Contains(err.Error(), "bad.json") {
		t.Errorf("a broken file has to be named: %v", err)
	}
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
