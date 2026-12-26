package core

import (
	"maps"
	"slices"

	"lampboard/internal/config"
	"lampboard/internal/keys"
	"lampboard/internal/layout"
	"lampboard/internal/link"
)

// Step returns the State after an Event, and what to do about it. now is the
// moment the Event happened.
func Step(s State, now Moment, e Event) (State, []Effect) {
	s, out := step(s, now, e)
	s, more := pump(s)
	return s, append(out, more...)
}

func step(s State, now Moment, e Event) (State, []Effect) {
	switch e := e.(type) {
	case Press:
		return press(s, now, e)
	case Move:
		return move(s, now, e)
	case Tick:
		return tick(s, now, e.KeyHeld)
	case ModeChanged:
		if !e.Grid {
			return s, []Effect{info("controller.mode", "The controller went into its Drum or Note mode, so its pads don't work until it's changed back")}
		}
		return s, []Effect{Repaint{}, info("controller.mode", "The controller is back in its normal mode")}
	case Controller:
		return controller(s, e)
	case Focus:
		return focus(s, e)
	case Display:
		return display(s, e)
	case WorldChanged:
		s.world = e.World
		return s, nil
	case ConfigLoaded:
		return loaded(s, e)
	case Finished:
		return finished(s, e)
	case Asked:
		return asked(s, now, e)
	case Opened:
		return s, []Effect{
			Reply{e.Conn, link.Hello{Type: "hello", Protocol: link.Protocol}}, Reply{e.Conn, s.LinkState()},
			debug("link.connected", "A Link connection opened"),
		}
	case Closed:
		var out []Effect
		if s.mapping.conn == e.Conn {
			s, out = leaveMapping(s)
		}
		return s, append(out, debug("link.disconnected", "A Link connection closed"))
	case Tray:
		return setPaused(s, e.Pause)
	case Lock:
		return lock(s, e.Locked)
	case LockDetection:
		s.lockDetection = e.Available
		return s, nil
	case Sleeping:
		s = clearInput(s)
		s.asleep = true
		return s, []Effect{ReleaseKeys{}, info("system.sleep", "The computer is going to sleep"), AllowSleep{}}
	case Waking:
		return wake(s, now, e.ByClock)
	case HaltStarted:
		return halt(s, e)
	case HaltEnded:
		return recovered(s)
	case OutputsChanged:
		s.outputs = e.Outputs
		return s, nil
	case PermissionChanged:
		return permission(s, e.Permission)
	case NotificationsChanged:
		s.notifications = e.Answer
		return s, nil
	case NoticeClicked:
		return openEditor(s, "", link.Show{Type: "show", Target: "held_key_notice"})
	}
	return s, nil
}

func logAt(level, event, text string, fields ...LogField) Log {
	return Log{Level: level, Event: event, Text: text, Fields: fields}
}
func debug(event, text string, f ...LogField) Log { return logAt("debug", event, text, f...) }
func info(event, text string, f ...LogField) Log  { return logAt("info", event, text, f...) }
func warn(event, text string, f ...LogField) Log  { return logAt("warn", event, text, f...) }

func field(name, value string) LogField { return LogField{Name: name, Value: value} }

// withFader returns s with one Fader replaced.
func withFader(s State, id layout.ControlID, f fader) State {
	s.faders = maps.Clone(s.faders)
	s.faders[id] = f
	return s
}

// disarm stops a Fader until its value is inside the Dead Zone. One that's
// already resting there is ready straight away.
func disarm(s State, id layout.ControlID, f fader) State {
	f.armed = f.known && s.joystick(id).Rests(f.value)
	f.moving, f.total, f.waiting = false, 0, 0
	f.sent, f.later, f.hasNext = false, job{}, false
	return withFader(s, id, f)
}

func disarmAll(s State) State {
	for id, f := range s.faders {
		s = disarm(s, id, f)
	}
	return s
}

// clearInput drops everything that's waiting to run and stops the Faders.
func clearInput(s State) State {
	for _, q := range s.queue {
		s = forget(s, q.token)
	}
	s.queue = nil
	return disarmAll(s)
}

func forget(s State, t Token) State {
	s.jobs = maps.Clone(s.jobs)
	delete(s.jobs, t)
	return s
}

func closeConfirm(s State) (State, []Effect) {
	if !s.confirm.open {
		return s, nil
	}
	s.confirm = confirm{}
	return s, []Effect{HideConfirm{}}
}

// changedLayer disarms the Faders if the Active Layer isn't the one it was before.
func changedLayer(before, s State) (State, []Effect) {
	if before.activeLayer().ID == s.activeLayer().ID {
		return s, nil
	}
	return disarmAll(s), []Effect{debug("layer.changed", "The Active Layer changed")}
}

func dropped(s State, id layout.ControlID, reason string) (State, []Effect) {
	return s, []Effect{debug("input.dropped", "Controller input dropped", field("control", string(id)), field("reason", reason))}
}

func ignored(s State, id layout.ControlID, reason string) (State, []Effect) {
	return s, []Effect{debug("input.ignored", "A press was ignored", field("control", string(id)), field("reason", reason))}
}

// press handles a Pad or Button going down, in the order the rules apply.
func press(s State, now Moment, e Press) (State, []Effect) {
	c, ok := s.env.Layout.Control(e.Control)
	if !ok {
		return s, nil
	}
	if s.woke && now < s.wokeAt {
		return dropped(s, c.ID, "asleep")
	}
	if last, seen := s.pressedAt[c.ID]; seen && now-last < DebounceTime {
		return ignored(s, c.ID, "rate_limited")
	}
	s.pressedAt = maps.Clone(s.pressedAt)
	s.pressedAt[c.ID] = now
	if !e.KeyHeld {
		s.notice = false
	}
	// The way out always works, unless nobody is there. In Mapping Mode, a press only
	// selects the Button, the same as any other.
	if c.Role == layout.MIDIMode && !s.locked && !s.asleep && (s.midiMode || !s.mapping.on) {
		return toggleMIDI(s)
	}
	why := s.blocked()
	switch {
	case why == "mapping_mode":
		s, out := dropped(s, c.ID, why)
		return s, append(out, controlEvent(c.ID, "press", 127))
	case why != "" && (why != "paused" || c.Role != layout.Shift):
		return dropped(s, c.ID, why)
	case e.KeyHeld:
		return keyHeld(s, now, c.ID)
	case s.confirm.open:
		return answerConfirm(s, c.ID)
	case c.Role == layout.Shift:
		return openEditor(s, c.ID, link.Show{Type: "show", Target: "editor"})
	}
	return runControl(s, now, c)
}

func controlEvent(id layout.ControlID, kind string, value int) Effect {
	return Broadcast{link.ControlEvent{Type: "control_event", ControlID: id, Kind: kind, Value: value}}
}

// keyHeld drops input because the keyboard has priority, with a reminder the first time.
func keyHeld(s State, now Moment, id layout.ControlID) (State, []Effect) {
	s, out := dropped(s, id, "key_held")
	if s.notice || !s.settings.HeldKeyNotice {
		return s, out
	}
	s.notice, s.nextPoll = true, now+keyPollInterval
	return s, append(out, Notify{Text: "Lampboard ignores the controller while a keyboard key is held.", Button: "Turn this off"})
}

func answerConfirm(s State, id layout.ControlID) (State, []Effect) {
	c := s.confirm
	s, out := closeConfirm(s)
	if c.test || c.control != id {
		return s, out
	}
	s, more := start(s, job{control: id, action: c.action, app: s.focus})
	return s, append(out, more...)
}

func openEditor(s State, id layout.ControlID, show link.Show) (State, []Effect) {
	s, token := newJob(s, job{control: id, app: s.focus})
	return s, []Effect{OpenEditor{Token: token, Show: show}}
}

func newJob(s State, j job) (State, Token) {
	s.lastToken++
	s.jobs = maps.Clone(s.jobs)
	s.jobs[s.lastToken] = j
	return s, s.lastToken
}

func start(s State, j job) (State, []Effect) {
	s, token := newJob(s, j)
	return s, []Effect{Start{Token: token, Action: j.action}}
}

// runControl runs what a Control does in Normal state.
func runControl(s State, now Moment, c layout.Control) (State, []Effect) {
	switch c.Role {
	case layout.ClipStop:
		before := s
		if _, ok := s.openedLayer(); ok {
			s.opened = "" // the way out of a Layer that a Pad opened
		} else {
			s.clipStop = !s.clipStop
		}
		return changedLayer(before, s)
	case layout.NewWindow:
		s.newWindow = !s.newWindow
		s.launchedAt = map[config.AppID]Moment{} // the next press of the same Pad is meant, however soon it comes
		if s.newWindow {
			return s, []Effect{info("new_window.on", "Launch App Pads open another window")}
		}
		return s, []Effect{info("new_window.off", "Launch App Pads bring an open app to the front")}
	case layout.FaderButton:
		if m, layer, _ := s.lookup(c.Fader); m.Action.Type == config.Volume {
			s, token := newJob(s, job{control: c.ID, action: m.Action, app: s.focus, layer: layer})
			return s, []Effect{ToggleMute{token, m.Action.Device}}
		}
		if m, _, _ := s.lookup(c.Fader); m.Action.Type == config.Range {
			return s, nil // it doesn't move by itself, so there's nothing to turn off
		}
		f := s.faders[c.Fader]
		f.scrollOn = !f.scrollOn
		return disarm(s, c.Fader, f), nil
	}
	m, layer, ok := s.lookup(c.ID)
	if !ok || m.Action.Type == config.Nothing {
		return s, nil
	}
	m.Action.NewWindow = s.newWindow && m.Action.Type == config.LaunchApp
	return run(s, now, job{control: c.ID, action: m.Action, app: s.focus, layer: layer})
}

// run starts one Action, after the checks that a press and a test share.
func run(s State, now Moment, j job) (State, []Effect) {
	if s.needsPermission(j.action) {
		return failed(s, j, "no_accessibility", 0)
	}
	switch j.action.Type {
	case config.LaunchApp:
		return launch(s, now, j)
	case config.SendShortcut:
		return shortcut(s, j)
	case config.RunCommand:
		return command(s, j)
	case config.ShutDown, config.Reboot:
		return askFirst(s, now, j)
	case config.ShowLayer:
		return showLayer(s, j)
	case config.CloseWindow:
		if s.editorFocus {
			return failed(s, j, "no_window", 0) // it isn't the window anyone means, and it may have unsaved edits
		}
	case config.MediaControl, config.LockScreen:
		if s.env.Mac {
			return enqueue(s, j, queued{kind: j.action.Type, media: j.action.Media})
		}
	case config.Nothing, config.FromDefault:
		return answered(s, j, "")
	case config.Broken:
		return failed(s, j, "config_mistake", 0)
	}
	return start(s, j)
}

// showLayer opens a Layer, or closes it if it's the one that's open.
func showLayer(s State, j job) (State, []Effect) {
	if s.missing(j.action) {
		return failed(s, j, "layer_not_found", 0)
	}
	before := s
	if s.opened == j.action.Layer {
		s.opened = ""
	} else {
		s.opened, s.clipStop = j.action.Layer, false
	}
	s, out := changedLayer(before, s)
	s, more := answered(s, j, "")
	return s, append(out, more...)
}

func launch(s State, now Moment, j job) (State, []Effect) {
	if last, ok := s.launchedAt[j.action.App]; ok && now-last < LaunchInterval {
		if j.isTest {
			return failed(s, j, "rate_limited", 0)
		}
		return ignored(s, j.control, "rate_limited")
	}
	s.launchedAt = maps.Clone(s.launchedAt)
	s.launchedAt[j.action.App] = now
	if s.missing(j.action) {
		return failed(s, j, "app_not_found", 0)
	}
	return start(s, j)
}

func shortcut(s State, j job) (State, []Effect) {
	text, unavailable := s.translate(j.action, s.translationApp())
	if unavailable {
		return failed(s, j, "unavailable", 0)
	}
	combos, ok := keys.ParseSequence(s.env.Table, text)
	if !ok || !keys.OnKeyboard(s.world.Keyboard, combos) {
		return failed(s, j, "key_not_on_keyboard", 0)
	}
	return enqueue(s, j, queued{kind: config.SendShortcut, keys: combos})
}

func command(s State, j job) (State, []Effect) {
	running := 0
	for _, other := range s.jobs {
		if other.action.Type != config.RunCommand {
			continue
		}
		running++
		same := other.control == j.control && other.layer == j.layer && other.action == j.action
		if same && !j.isTest && !other.isTest {
			return ignored(s, j.control, "already_running")
		}
	}
	if running >= MaxCommands {
		return failed(s, j, "too_many_commands", 0)
	}
	return start(s, j)
}

func askFirst(s State, now Moment, j job) (State, []Effect) {
	text := "Press again to shut down"
	if j.action.Type == config.Reboot {
		text = "Press again to reboot"
	}
	s.confirm = confirm{open: true, control: j.control, action: j.action, until: now + ConfirmTime}
	if !j.isTest {
		return s, []Effect{ShowConfirm{text}}
	}
	s.confirm.test, s.confirm.until = true, now+TestConfirmTime
	s, out := answered(s, j, "")
	return s, append(out, ShowConfirm{text})
}

// enqueue adds a key-sending Action to the Action Queue. When the queue is full
// the oldest waiting one is dropped.
func enqueue(s State, j job, q queued) (State, []Effect) {
	var out []Effect
	if len(s.queue) >= MaxQueue {
		oldest := s.queue[0]
		old := s.jobs[oldest.token]
		s.queue = slices.Clone(s.queue[1:])
		s = forget(s, oldest.token)
		out = append(out, warn("action.dropped", "The Action Queue was full, so the oldest Action was dropped",
			field("control", string(old.control)), field("action_type", string(old.action.Type))))
	}
	s, q.token = newJob(s, j)
	s.queue = append(slices.Clone(s.queue), q)
	return s, out
}

// pump starts the next queued Action if none is being sent.
func pump(s State) (State, []Effect) {
	if s.sending != 0 || len(s.queue) == 0 {
		return s, nil
	}
	q := s.queue[0]
	s.queue, s.sending = slices.Clone(s.queue[1:]), q.token
	switch q.kind {
	case config.Scroll:
		return s, []Effect{SendScroll{q.token, q.steps}}
	case config.MediaControl:
		return s, []Effect{SendMedia{q.token, q.media}}
	case config.LockScreen:
		return s, []Effect{SendLock{q.token}}
	}
	return s, []Effect{SendKeys{q.token, q.keys}}
}

func finished(s State, e Finished) (State, []Effect) {
	if s.sending == e.Token {
		s.sending = 0
	}
	j, ok := s.jobs[e.Token]
	if !ok {
		return s, nil
	}
	s = forget(s, e.Token)
	if j.fader != "" {
		return faderFinished(s, j, e)
	}
	if e.Kind != "" {
		return failed(s, j, e.Kind, e.Code)
	}
	return answered(s, j, "")
}

// answered replies to a test, if the job was one.
func answered(s State, j job, kind string) (State, []Effect) {
	if !j.isTest {
		return s, nil
	}
	return s, []Effect{Reply{j.reply.Conn, link.NewResult("test_result", j.reply.ID, kind)}}
}

// failed logs a failed Action and answers its test, if it was one.
func failed(s State, j job, kind string, code int) (State, []Effect) {
	fields := []LogField{field("control", string(j.control)), field("action_type", string(j.action.Type))}
	if j.isTest {
		fields[0].Value = "test"
	}
	app := j.app
	if j.action.Type == config.LaunchApp {
		app = j.action.App
	}
	fields = append(fields, LogField{Name: "app", Value: string(app), Null: app == ""}, field("reason", kind))
	if kind == "exit_status" {
		fields = append(fields, field("code", itoa(code)))
	}
	s, out := answered(s, j, kind)
	return s, append(out, logAt("error", "action.failed", "An Action failed", fields...))
}
