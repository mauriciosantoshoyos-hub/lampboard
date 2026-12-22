package core

import (
	"math"
	"slices"
	"strconv"

	"lampboard/internal/config"
	"lampboard/internal/layout"
)

func itoa(n int) string { return strconv.Itoa(n) }

// Speed returns how many steps a second a Fader makes at a value: positive for
// up, negative for down, 0 in the Dead Zone (see spec: Joystick Faders).
func Speed(value int) float64 {
	switch {
	case value > deadHigh:
		return slowest + (fastest-slowest)*float64(value-deadHigh-1)/float64(127-deadHigh-1)
	case value < deadLow:
		return -(slowest + (fastest-slowest)*float64(deadLow-1-value)/float64(deadLow-1))
	}
	return 0
}

// position records where a Fader stands without treating it as a move.
func position(s State, e Position) State {
	f, ok := s.faders[e.Control]
	if !ok {
		return s
	}
	f.known, f.value = true, e.Value
	return withFader(s, e.Control, disarm(f))
}

// move handles a Fader reaching a new value.
func move(s State, now Moment, e Move) (State, []Effect) {
	c, ok := s.env.Layout.Control(e.Control)
	if !ok {
		return s, nil
	}
	if c.Role == layout.ScrollSwitch {
		return moveSwitch(s, now, e)
	}
	f := s.faders[c.ID]
	f.known, f.value = true, e.Value
	f.armed = f.armed || inDeadZone(e.Value)
	if f.used && now-f.usedAt < FaderMergeTime {
		f.pending = true
		return withFader(s, c.ID, f), nil
	}
	f.pending, f.used, f.usedAt = false, true, now
	return useFader(withFader(s, c.ID, f), now, c.ID, e.KeyHeld)
}

// useFader acts on a Fader's latest value.
func useFader(s State, now Moment, id layout.ControlID, keyDown bool) (State, []Effect) {
	f := s.faders[id]
	if !keyDown {
		s.notice = false
	}
	why := s.blocked()
	switch {
	case why == "mapping_mode":
		return s, []Effect{controlEvent(id, "move", f.value)}
	case why != "" && (why != "paused" || !s.shift):
		return dropped(s, id, why)
	case keyDown:
		s, out := keyHeld(s, now, id)
		return withFader(s, id, disarm(f)), out
	case s.shift:
		s = withFader(s, id, disarm(f))
		if s.shown == id {
			return s, nil
		}
		s.shown = id
		c, _ := s.env.Layout.Control(id)
		return shiftToEdit(s, c)
	}
	f.moving = s.drives(id, f)
	if !f.moving {
		f.total, f.waiting = 0, 0
	}
	s = withFader(s, id, f)
	if f.moving && !s.ticking {
		s.ticking, s.nextTick = true, now+FaderTick
	}
	return s, nil
}

// drives reports whether a Fader's current value makes something happen.
func (s State) drives(id layout.ControlID, f fader) bool {
	m, _, ok := s.lookup(id)
	if !ok || !f.armed || inDeadZone(f.value) {
		return false
	}
	return m.Action.Type == config.Volume || m.Action.Type == config.Scroll && f.scrollOn
}

// moveSwitch handles the master fader, which turns scrolling on or off for all Faders.
func moveSwitch(s State, now Moment, e Move) (State, []Effect) {
	if !e.KeyHeld {
		s.notice = false
	}
	why := s.blocked()
	switch {
	case why == "mapping_mode":
		return s, []Effect{controlEvent(e.Control, "move", e.Value)}
	case why != "" && (why != "paused" || !s.shift):
		return dropped(s, e.Control, why)
	case e.KeyHeld:
		return keyHeld(s, now, e.Control)
	case s.shift && s.shown == e.Control:
		return s, nil
	case s.shift:
		s.shown = e.Control
		c, _ := s.env.Layout.Control(e.Control)
		return shiftToEdit(s, c)
	case e.Value >= switchLow && e.Value <= switchHigh:
		return s, nil
	}
	on := e.Value > switchHigh
	for id, f := range s.faders {
		if f.scrollOn != on {
			f.scrollOn = on
			s = withFader(s, id, disarm(f))
		}
	}
	return s, nil
}

// tick handles every deadline that has passed.
func tick(s State, now Moment, keyDown bool) (State, []Effect) {
	var out []Effect
	add := func(next State, more []Effect) { s, out = next, append(out, more...) }
	if s.confirm.open && now >= s.confirm.until {
		add(closeConfirm(s))
	}
	if s.notice && now >= s.nextPoll {
		s.notice, s.nextPoll = keyDown, now+keyPollInterval
	}
	for _, c := range s.env.Layout.TrackFaders() {
		if f := s.faders[c.ID]; f.pending && now-f.usedAt >= FaderMergeTime {
			f.pending, f.usedAt = false, now
			add(useFader(withFader(s, c.ID, f), now, c.ID, keyDown))
		}
	}
	if s.ticking && now >= s.nextTick {
		add(tickFaders(s, now, keyDown))
	}
	return s, out
}

func tickFaders(s State, now Moment, keyDown bool) (State, []Effect) {
	var out []Effect
	any := false
	for _, c := range s.env.Layout.TrackFaders() {
		f := s.faders[c.ID]
		if !f.moving {
			continue
		}
		if s.blocked() != "" || !s.drives(c.ID, f) {
			s = withFader(s, c.ID, disarm(f))
			continue
		}
		any = true
		next, more := advance(s, now, c.ID, keyDown)
		s, out = next, append(out, more...)
	}
	// Ticks keep their 50 ms rhythm even when one is late, unless it's very late.
	s.ticking, s.nextTick = any, max(s.nextTick+FaderTick, now)
	return s, out
}

// advance moves one Fader on by one 50 ms tick, and sends the whole steps it owes.
func advance(s State, now Moment, id layout.ControlID, keyDown bool) (State, []Effect) {
	f := s.faders[id]
	f.total += Speed(f.value) * FaderTick.Seconds()
	steps := int(math.Trunc(f.total + math.Copysign(1e-9, f.total)))
	f.total -= float64(steps)
	s = withFader(s, id, f)
	if steps == 0 {
		return s, nil
	}
	if keyDown {
		s, out := keyHeld(s, now, id)
		return withFader(s, id, disarm(f)), out
	}
	m, layer, _ := s.lookup(id)
	j := job{control: id, action: m.Action, app: s.focus, layer: layer, fader: id}
	if s.needsPermission(m.Action.Type) {
		return faderFailed(s, j, "no_accessibility")
	}
	if m.Action.Type == config.Scroll {
		return queueScroll(s, j, steps)
	}
	return changeVolume(s, j, steps)
}

// queueScroll adds steps to this Fader's waiting Action, or queues a new one.
func queueScroll(s State, j job, steps int) (State, []Effect) {
	at := slices.IndexFunc(s.queue, func(q queued) bool { return s.jobs[q.token].fader == j.fader })
	if at < 0 {
		return enqueue(s, j, queued{kind: config.Scroll, steps: steps})
	}
	s.queue = slices.Clone(s.queue)
	s.queue[at].steps += steps
	return s, nil
}

// changeVolume starts a change, or holds the steps if this Fader's last one is
// still being applied.
func changeVolume(s State, j job, steps int) (State, []Effect) {
	f := s.faders[j.fader]
	if f.busy {
		f.waiting += steps
		return withFader(s, j.fader, f), nil
	}
	f.busy = true
	s, token := newJob(withFader(s, j.fader, f), j)
	return s, []Effect{ChangeVolume{token, steps}}
}

func faderFinished(s State, j job, e Finished) (State, []Effect) {
	f := s.faders[j.fader]
	waiting := f.waiting
	if j.action.Type == config.Volume {
		f.busy, f.waiting = false, 0
	}
	if e.Kind == "" {
		f.lastErr = ""
	}
	s = withFader(s, j.fader, f)
	var out []Effect
	if e.Kind != "" {
		s, out = faderFailed(s, j, e.Kind)
	}
	if j.action.Type != config.Volume || waiting == 0 || !f.moving || s.blocked() != "" {
		return s, out
	}
	s, more := changeVolume(s, j, waiting)
	return s, append(out, more...)
}

// faderFailed logs a Fader's failure, but not the same kind again until it works.
func faderFailed(s State, j job, kind string) (State, []Effect) {
	f := s.faders[j.fader]
	if f.lastErr == kind {
		return s, nil
	}
	f.lastErr = kind
	return failed(withFader(s, j.fader, f), j, kind, 0)
}

// NextDeadline returns when the core next needs a Tick. ok is false if it doesn't.
func (s State) NextDeadline() (at Moment, ok bool) {
	at = math.MaxInt64
	if s.confirm.open {
		at = min(at, s.confirm.until)
	}
	if s.notice {
		at = min(at, s.nextPoll)
	}
	if s.ticking {
		at = min(at, s.nextTick)
	}
	for _, f := range s.faders {
		if f.pending {
			at = min(at, f.usedAt+FaderMergeTime)
		}
	}
	return at, at != math.MaxInt64
}
