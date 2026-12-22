// Package keys reads and writes the key combo notation, such as "C-x C-s".
package keys

import (
	"encoding/json"
	"fmt"
	"io/fs"
	"strconv"
	"strings"
)

// Modifiers is a set of modifier keys.
type Modifiers struct{ Control, Meta, Shift, Super bool }

// Combo is one key with the modifiers held for it. Raw is a Mac virtual keycode
// recorded from the keyboard, used in place of Key when HasRaw is set.
type Combo struct {
	Mods   Modifiers
	Key    string
	Raw    uint16
	HasRaw bool
}

// Table maps every known keysym name to its X11 value.
type Table map[string]uint32

// punctuation lets a combo be written with the character itself, as the spec
// does for Emacs's C-/. The stored form always uses the keysym name.
const punctuation = "!exclam\"quotedbl#numbersign$dollar%percent&ampersand'apostrophe(parenleft)parenright*asterisk" +
	"+plus,comma-minus.period/slash:colon;semicolon<less=equal>greater?question@at[bracketleft\\backslash]bracketright" +
	"^asciicircum_underscore`grave{braceleft|bar}braceright~asciitilde"

// LoadTable reads the keysym table that ships with Lampboard.
func LoadTable(files fs.FS) (Table, error) {
	data, err := fs.ReadFile(files, "data/keysyms.json")
	if err != nil {
		return nil, fmt.Errorf("read keysyms: %w", err)
	}
	var table Table
	if err := json.Unmarshal(data, &table); err != nil {
		return nil, fmt.Errorf("parse keysyms: %w", err)
	}
	return table, nil
}

// ParseSequence reads combos separated by spaces. ok is false if the text is
// empty or any part isn't a combo made of keys that table knows.
func ParseSequence(table Table, text string) (combos []Combo, ok bool) {
	for _, part := range strings.Fields(text) {
		combo, good := parseCombo(table, part)
		if !good {
			return nil, false
		}
		combos = append(combos, combo)
	}
	return combos, len(combos) > 0
}

func parseCombo(table Table, text string) (Combo, bool) {
	combo := Combo{}
	rest := text
	for len(rest) > 2 && rest[1] == '-' {
		mods, ok := withModifier(combo.Mods, rest[0])
		if !ok {
			return Combo{}, false
		}
		combo.Mods, rest = mods, rest[2:]
	}
	if hex, found := strings.CutPrefix(rest, "mac:0x"); found {
		code, err := strconv.ParseUint(hex, 16, 16)
		combo.Raw, combo.HasRaw = uint16(code), true
		return combo, err == nil
	}
	combo.Key = keysymName(rest)
	_, known := table[combo.Key]
	return combo, known
}

// withModifier adds the modifier a letter stands for. It fails for an unknown
// letter and for one that's already there.
func withModifier(mods Modifiers, letter byte) (Modifiers, bool) {
	before := mods
	switch letter {
	case 'C':
		mods.Control = true
	case 'M':
		mods.Meta = true
	case 'S':
		mods.Shift = true
	case 's':
		mods.Super = true
	}
	return mods, mods != before
}

func keysymName(text string) string {
	if len(text) != 1 || isAlphanumeric(text[0]) {
		return text
	}
	_, after, found := strings.Cut(punctuation, text)
	if !found {
		return text
	}
	end := 0
	for end < len(after) && isAlphanumeric(after[end]) {
		end++
	}
	return after[:end]
}

func isAlphanumeric(c byte) bool {
	return c >= 'a' && c <= 'z' || c >= 'A' && c <= 'Z' || c >= '0' && c <= '9'
}

// String returns the combo in its stored form, with modifiers in the order C- M- S- s-.
func (c Combo) String() string {
	var out strings.Builder
	for _, m := range []struct {
		held bool
		text string
	}{{c.Mods.Control, "C-"}, {c.Mods.Meta, "M-"}, {c.Mods.Shift, "S-"}, {c.Mods.Super, "s-"}} {
		if m.held {
			out.WriteString(m.text)
		}
	}
	if c.HasRaw {
		fmt.Fprintf(&out, "mac:0x%02X", c.Raw)
	} else {
		out.WriteString(c.Key)
	}
	return out.String()
}

// OnKeyboard reports whether every key in the sequence is one that present has.
// A nil present means the keyboard isn't known yet, and nothing counts as missing.
func OnKeyboard(present map[string]bool, combos []Combo) bool {
	if present == nil {
		return true
	}
	for _, c := range combos {
		if !c.HasRaw && !present[c.Key] {
			return false
		}
	}
	return true
}
