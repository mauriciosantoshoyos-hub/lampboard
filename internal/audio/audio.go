// Package audio reads what pactl says about the audio outputs, and matches a
// saved output to the ones that are connected. It runs nothing itself.
package audio

import (
	"regexp"
	"strings"
)

// Outputs are the outputs that are connected now.
type Outputs struct {
	Default string          // the name of the one the computer uses
	Muted   map[string]bool // every output's name, and whether it's muted
}

// ParseOutputs reads the output of "pactl list sinks" and "pactl get-default-sink".
func ParseOutputs(list, defaultName string) Outputs {
	out := Outputs{Default: strings.TrimSpace(defaultName), Muted: map[string]bool{}}
	name := ""
	for _, line := range strings.Split(list, "\n") {
		if strings.HasPrefix(line, "Sink #") {
			name = ""
		}
		if v, ok := strings.CutPrefix(line, "\tName: "); ok && name == "" {
			name = v
			out.Muted[name] = false
		}
		if v, ok := strings.CutPrefix(line, "\tMute: "); ok && name != "" {
			out.Muted[name] = v == "yes"
		}
	}
	return out
}

// bluetooth matches the name of a Bluetooth output. The rest of the name changes
// with the sound server and with what the headset is used for, such as a call.
var bluetooth = regexp.MustCompile(`^bluez_(?:sink|output)\.([0-9A-Fa-f]{2}(?:[_:][0-9A-Fa-f]{2}){5})`)

func address(name string) string {
	if found := bluetooth.FindStringSubmatch(name); found != nil {
		return strings.ToUpper(strings.ReplaceAll(found[1], ":", "_"))
	}
	return ""
}

// Find returns the connected output that a saved name means now. An empty name
// means the default output. ok is false if it isn't connected.
func (o Outputs) Find(saved string) (name string, ok bool) {
	if saved == "" {
		saved = o.Default
	}
	if _, ok := o.Muted[saved]; ok {
		return saved, true
	}
	want := address(saved)
	for each := range o.Muted {
		if want != "" && address(each) == want {
			return each, true
		}
	}
	return "", false
}

// IsMuted reports whether the output that a saved name means is muted.
func (o Outputs) IsMuted(saved string) bool {
	name, ok := o.Find(saved)
	return ok && o.Muted[name]
}

// Equal reports whether nothing changed.
func (o Outputs) Equal(other Outputs) bool {
	if o.Default != other.Default || len(o.Muted) != len(other.Muted) {
		return false
	}
	for name, muted := range o.Muted {
		if was, ok := other.Muted[name]; !ok || was != muted {
			return false
		}
	}
	return true
}
