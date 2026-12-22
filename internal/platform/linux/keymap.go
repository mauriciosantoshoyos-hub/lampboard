package linux

import (
	"lampboard/internal/keys"
)

// stroke is a physical key, and whether Shift is needed to get the keysym.
type stroke struct {
	code  byte
	shift bool
}

// keymap turns keysym values into keys, for the current keyboard layout.
type keymap map[uint32]stroke

// buildKeymap reads the X server's table: perKey keysyms for each keycode from
// first on. Only the first two columns count, which are the key by itself and
// with Shift. A key that works without Shift wins, then the lowest keycode.
func buildKeymap(first byte, perKey int, table []uint32) keymap {
	out := keymap{}
	if perKey < 1 {
		return out
	}
	for column := 0; column < min(2, perKey); column++ {
		for i := 0; i*perKey+column < len(table); i++ {
			sym := table[i*perKey+column]
			if column == 1 && sym == 0 { // an empty second column on a letter means its capital
				sym = capital(table[i*perKey])
			}
			if _, taken := out[sym]; sym != 0 && !taken {
				out[sym] = stroke{code: first + byte(i), shift: column == 1}
			}
		}
	}
	return out
}

func capital(sym uint32) uint32 {
	if sym >= 'a' && sym <= 'z' {
		return sym - 'a' + 'A'
	}
	return 0
}

// names returns the keysym names that are on the keyboard.
func (k keymap) names(table keys.Table) map[string]bool {
	out := map[string]bool{}
	for name, sym := range table {
		if _, ok := k[sym]; ok {
			out[name] = true
		}
	}
	return out
}

// plan returns the keycodes to press for a combo, in order: the modifiers, then
// the key. ok is false if any of them isn't on the keyboard.
func (k keymap) plan(table keys.Table, c keys.Combo) (codes []byte, ok bool) {
	target, found := k[table[c.Key]]
	if !found || c.HasRaw {
		return nil, false
	}
	for _, m := range []struct {
		held bool
		name string
	}{
		{c.Mods.Control, "Control_L"}, {c.Mods.Meta, "Alt_L"}, {c.Mods.Shift || target.shift, "Shift_L"}, {c.Mods.Super, "Super_L"},
	} {
		if !m.held {
			continue
		}
		s, there := k[table[m.name]]
		if !there {
			return nil, false
		}
		codes = append(codes, s.code)
	}
	return append(codes, target.code), true
}
