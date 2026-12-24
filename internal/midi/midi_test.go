package midi

import (
	"bytes"
	"reflect"
	"testing"

	"lampboard/internal/core"
	"lampboard/internal/layout"
	"lampboard/shared"
)

func testLayout(t testing.TB) layout.Layout {
	t.Helper()
	l, err := layout.Load(shared.Files, "apc-mini-mk2")
	if err != nil {
		t.Fatal(err)
	}
	return l
}

func feed(parts ...[]byte) (out []Message) {
	var p Parser
	for _, b := range parts {
		var more []Message
		p, more = p.Feed(b)
		out = append(out, more...)
	}
	return out
}

func TestParser(t *testing.T) {
	long := append([]byte{0xF0}, bytes.Repeat([]byte{1}, MaxSysEx+10)...)
	for name, c := range map[string]struct {
		in   [][]byte
		want []Message
	}{
		"running status":            {[][]byte{{0x90, 1, 2, 3, 4}}, []Message{{0x90, 1, 2}, {0x90, 3, 4}}},
		"in pieces":                 {[][]byte{{0x90}, {1}, {2}}, []Message{{0x90, 1, 2}}},
		"real-time inside":          {[][]byte{{0x90, 1, 0xF8, 2}}, []Message{{0x90, 1, 2}}},
		"real-time in SysEx":        {[][]byte{{0xF0, 1, 0xFE, 2, 0xF7}}, []Message{{0xF0, 1, 2, 0xF7}}},
		"SysEx cut off":             {[][]byte{{0xF0, 1, 2, 0x90, 5, 6}}, []Message{{0x90, 5, 6}}},
		"SysEx too long":            {[][]byte{long, {0xF7, 0x90, 5, 6}}, []Message{{0x90, 5, 6}}},
		"stray data":                {[][]byte{{1, 2, 3, 0x90, 5, 6}}, []Message{{0x90, 5, 6}}},
		"two-byte messages":         {[][]byte{{0xC0, 5, 0xD0, 6}}, []Message{{0xC0, 5}, {0xD0, 6}}},
		"system common ends it":     {[][]byte{{0x90, 1, 2, 0xF2, 3, 4}}, []Message{{0x90, 1, 2}}},
		"a status cuts one short":   {[][]byte{{0x90, 1, 0x80, 5, 6}}, []Message{{0x80, 5, 6}}},
		"a lone F7 means nothing":   {[][]byte{{0xF7, 0x90, 1, 2}}, []Message{{0x90, 1, 2}}},
		"messages don't share data": {[][]byte{{0x90, 1, 2}, {3, 4}}, []Message{{0x90, 1, 2}, {0x90, 3, 4}}},
	} {
		if got := feed(c.in...); !reflect.DeepEqual(got, c.want) {
			t.Errorf("%s: got % x, want % x", name, got, c.want)
		}
	}
}

func TestDecode(t *testing.T) {
	l := testLayout(t)
	for name, c := range map[string]struct {
		in   Message
		want []core.Event
	}{
		"bottom left Pad":  {Message{0x90, 0, 127}, []core.Event{core.Press{Control: "pad-8-1", KeyHeld: true}}},
		"top right Pad":    {Message{0x90, 63, 1}, []core.Event{core.Press{Control: "pad-1-8", KeyHeld: true}}},
		"velocity 0":       {Message{0x90, 122, 0}, nil},
		"Note Off":         {Message{0x80, 122, 0}, nil},
		"Clip Stop":        {Message{0x90, 112, 127}, []core.Event{core.Press{Control: "side-1", KeyHeld: true}}},
		"Fader Button":     {Message{0x90, 107, 127}, []core.Event{core.Press{Control: "fader-button-8", KeyHeld: true}}},
		"Fader":            {Message{0xB0, 48, 64}, []core.Event{core.Move{Control: "fader-1", Value: 64, KeyHeld: true}}},
		"master":           {Message{0xB0, 56, 1}, []core.Event{core.Move{Control: "fader-master", Value: 1, KeyHeld: true}}},
		"unknown note":     {Message{0x90, 90, 1}, nil},
		"another channel":  {Message{0x99, 1, 1}, nil},
		"drum mode":        {Message{0xF0, 0x47, 0x7F, 0x4F, 0x62, 0, 1, 2, 0xF7}, []core.Event{core.ModeChanged{}}},
		"grid mode itself": {Message{0xF0, 0x47, 0x7F, 0x4F, 0x62, 0, 1, 0, 0xF7}, []core.Event{core.ModeChanged{Grid: true}}},
		"other SysEx":      {Message{0xF0, 0x47, 0x7F, 0x4F, 0x61, 0, 1, 2, 0xF7}, nil},
	} {
		if got := Decode(l, c.in, true); !reflect.DeepEqual(got, c.want) {
			t.Errorf("%s: got %+v, want %+v", name, got, c.want)
		}
	}
}

func TestLights(t *testing.T) {
	l := testLayout(t)
	for name, c := range map[string]struct {
		id    layout.ControlID
		light core.Light
		want  []Message
	}{
		"shade":         {"pad-8-1", core.Light{Mode: core.Solid, Color: "sky-3"}, []Message{{0x96, 0, 36}, {0xF0, 0x47, 0x7F, 0x4F, 0x24, 0, 8, 0, 0, 0, 0x79, 1, 0x52, 1, 0x7F, 0xF7}}},
		"dim shade":     {"pad-1-1", core.Light{Mode: core.Dim, Color: "white-8"}, []Message{{0x91, 56, 3}, {0xF0, 0x47, 0x7F, 0x4F, 0x24, 0, 8, 56, 56, 0, 14, 0, 14, 0, 14, 0xF7}}},
		"no such shade": {"pad-1-1", core.Light{Mode: core.Solid, Color: "sky-9"}, []Message{{0x96, 56, 5}}},
		"solid":         {"pad-8-1", core.Light{Mode: core.Solid, Color: "orange"}, []Message{Message{0x96, 0, 9}}},
		"dim":           {"pad-8-1", core.Light{Mode: core.Dim, Color: "orange"}, []Message{Message{0x91, 0, 9}}},
		"problem":       {"pad-1-1", core.Light{Mode: core.Solid, Color: "red"}, []Message{Message{0x96, 56, 5}}},
		"off":           {"pad-1-1", core.Light{}, []Message{Message{0x96, 56, 0}}},
		"Button on":     {"side-8", core.Light{Mode: core.Solid}, []Message{Message{0x90, 119, 1}}},
		"Button blink":  {"fader-button-1", core.Light{Mode: core.Blink}, []Message{Message{0x90, 100, 2}}},
		"Button off":    {"fader-button-1", core.Light{}, []Message{Message{0x90, 100, 0}}},
	} {
		if got := EncodeLight(l, c.id, c.light); !reflect.DeepEqual(got, c.want) {
			t.Errorf("%s: got % x, want % x", name, got, c.want)
		}
	}
	want := map[layout.ControlID]core.Light{"pad-1-1": {Mode: core.Solid, Color: "teal"}, "pad-1-2": {}}
	now := map[layout.ControlID]core.Light{"pad-1-1": {}, "pad-1-2": {}}
	if got := Changes(l, now, want); len(got) != 1 {
		t.Errorf("only what changed is sent: % x", got)
	}
	if got := Changes(l, nil, want); len(got) != 2 {
		t.Errorf("a full redraw sends everything: % x", got)
	}
}

func FuzzParser(f *testing.F) {
	l := testLayout(f)
	f.Add([]byte{0x90, 1, 2, 0xF0, 1, 0xF7})
	f.Fuzz(func(t *testing.T, data []byte) {
		for _, m := range feed(data[:len(data)/2], data[len(data)/2:]) {
			if len(m) > MaxSysEx+1 {
				t.Fatal("too long")
			}
			Decode(l, m, false)
		}
	})
}

func TestRepeat(t *testing.T) {
	got := Repeat(testLayout(t), map[layout.ControlID]core.Light{
		"pad-8-1":        {Mode: core.Solid, Color: "sky-3"},
		"pad-1-1":        {},
		"fader-button-1": {Mode: core.Blink},
	})
	if len(got) != 2 || !reflect.DeepEqual(got[0], Message{0x96, 56, 0}) || got[1][0] != 0xF0 {
		t.Fatalf("a shade goes on its own, and a blinking light is left out: % X", got)
	}
}
