package link

import (
	"strings"
	"testing"

	"lampboard/internal/config"
	"lampboard/shared"
)

func rules(t testing.TB) config.Rules {
	t.Helper()
	r, err := config.LoadRules(shared.Files, "apc-mini-mk2", "linux")
	if err != nil {
		t.Fatal(err)
	}
	return r
}

func TestParseRequest(t *testing.T) {
	r := rules(t)
	for line, want := range map[string]Verdict{
		`{"type":"pause","id":"1"}`: Accept,
		`{"type":"pause"}`:          Close,
		`{"type":"pause","id":1}`:   Close,
		`{"type":"pause","id":""}`:  Close,
		`{"type":"dance","id":"1"}`: Unknown,
		`{"type":"dance"}`:          Ignore,
		`{"type":`:                  Close,
		`[]`:                        Close,
		`{"type":"pause","id":"` + strings.Repeat("a", 65) + `"}`:                                                                Close,
		`{"type":"test_action","id":"1"}`:                                                                                        BadRequest,
		`{"type":"test_action","id":"1","action":{"type":"volume"}}`:                                                             BadRequest,
		`{"type":"test_action","id":"1","action":{"type":"lock_screen"}}`:                                                        Accept,
		`{"type":"set_mapping_layer","id":"1","layer":"default"}`:                                                                BadRequest,
		`{"type":"set_mapping_layer","id":"1","layer":"default","mappings":[]}`:                                                  Accept,
		`{"type":"set_mapping_layer","id":"1","layer":"a","mappings":[{"control":"pad-8-1","action":{"type":"nothing"}}]}`:       BadRequest,
		`{"type":"set_mapping_layer","id":"1","layer":"default","mappings":[{"control":"pad-8-1","action":{"type":"nothing"}}]}`: Accept,
	} {
		if _, got := ParseRequest([]byte(line), r); got != want {
			t.Errorf("%s: got %d, want %d", line, got, want)
		}
	}
}

func FuzzParseRequest(f *testing.F) {
	r := rules(f)
	f.Add([]byte(`{"type":"test_action","id":"1","action":{"type":"lock_screen"}}`))
	f.Fuzz(func(t *testing.T, data []byte) { ParseRequest(data, r) })
}
