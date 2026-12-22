package keys

import (
	"testing"

	"lampboard/shared"
)

func TestParseAndFormat(t *testing.T) {
	table, err := LoadTable(shared.Files)
	if err != nil {
		t.Fatal(err)
	}
	for in, want := range map[string]string{
		"C-c": "C-c", "s-S-M-C-a": "C-M-S-s-a", "C-/": "C-slash", "C--": "C-minus", "-": "minus", "S-a": "S-a",
		"mac:0x6A": "mac:0x6A", "C-mac:0x6a": "C-mac:0x6A", "Return": "Return", "Control_L": "Control_L",
		"": "", "C-": "", "Q-a": "", "C-C-a": "", "C-nokey": "", "mac:0xZZ": "", "mac:0x12345": "", "é": "",
	} {
		got := ""
		if combos, ok := ParseSequence(table, in); ok {
			got = combos[0].String()
		}
		if got != want {
			t.Errorf("%q: got %q, want %q", in, got, want)
		}
	}
	combos, ok := ParseSequence(table, " C-x  C-s ")
	if !ok || len(combos) != 2 {
		t.Error("a sequence has one combo per word")
	}
	if !OnKeyboard(nil, combos) || OnKeyboard(map[string]bool{"x": true}, combos) || !OnKeyboard(map[string]bool{"x": true, "s": true}, combos) {
		t.Error("OnKeyboard is wrong")
	}
}
