package core

import (
	"math"
	"slices"
	"strconv"
	"strings"

	"lampboard/internal/config"
	"lampboard/internal/keys"
)

// RangeNumber returns the number a Range gives for a Fader's value from 0 to 127,
// as text. The bottom is always exactly its Min, and the top its Max.
func RangeNumber(a config.Action, value int) string {
	scale := math.Pow10(a.Decimals)
	low, high := float64(a.Min)*scale, float64(a.Max)*scale
	n := low + math.Round((high-low)*float64(value)/127) // a whole number, so 0 never comes out as -0
	return strconv.FormatFloat(n/scale, 'f', a.Decimals, 64)
}

// numberKeys returns the keys that type a number and leave it selected. The next
// number then replaces it, the way typing over a selection does. If the person has
// clicked or typed since, nothing is selected any more, so nothing of theirs can
// be deleted.
func numberKeys(text string) string {
	typed := strings.Join(strings.Split(text, ""), " ")
	return strings.NewReplacer("-", "minus", ".", "period").Replace(typed) + strings.Repeat(" S-Left", len(text))
}

// sendNumber types a Fader's new number, or runs its command with it.
func sendNumber(s State, j job) (State, []Effect) {
	f := s.faders[j.fader]
	n := RangeNumber(j.action, f.value)
	if f.sent && f.number == n {
		return s, nil
	}
	f.sent, f.number = true, n
	s = withFader(s, j.fader, f)
	if s.needsPermission(j.action) {
		return faderFailed(s, j, "no_accessibility", 0)
	}
	if j.action.To == config.ToCommand {
		return runNumber(s, j)
	}
	combos, ok := keys.ParseSequence(s.env.Table, numberKeys(n))
	if !ok || !keys.OnKeyboard(s.world.Keyboard, combos) {
		return faderFailed(s, j, "key_not_on_keyboard", 0)
	}
	at := slices.IndexFunc(s.queue, func(q queued) bool { return q.kind == config.Range && s.jobs[q.token].fader == j.fader })
	if at < 0 {
		return enqueue(s, j, queued{kind: config.Range, keys: combos})
	}
	s.queue = slices.Clone(s.queue)
	s.queue[at].keys = combos // the one that was waiting is out of date
	return s, nil
}

// runNumber runs a Fader's command with its newest number. Only one runs at a time.
func runNumber(s State, j job) (State, []Effect) {
	f := s.faders[j.fader]
	if f.running {
		f.later, f.hasNext = j, true
		return withFader(s, j.fader, f), nil
	}
	f.running, f.later, f.hasNext = true, job{}, false
	s, token := newJob(withFader(s, j.fader, f), j)
	command := strings.ReplaceAll(j.action.Command, "{value}", f.number)
	return s, []Effect{Start{Token: token, Action: config.Action{Type: config.RunCommand, Command: command}}}
}

// numberSent handles the end of a Range's typing or command.
func numberSent(s State, j job, e Finished) (State, []Effect) {
	f := s.faders[j.fader]
	if j.action.To == config.ToCommand {
		f.running = false
	}
	if e.Kind == "" {
		f.lastErr = ""
	}
	s = withFader(s, j.fader, f)
	var out []Effect
	if e.Kind != "" {
		s, out = faderFailed(s, j, e.Kind, e.Code)
	}
	if !f.hasNext || f.running || s.blocked() != "" {
		return s, out
	}
	s, more := runNumber(s, f.later)
	return s, append(out, more...)
}
