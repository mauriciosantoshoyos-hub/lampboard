package core

import (
	"lampboard/internal/config"
	"lampboard/internal/link"
)

func controller(s State, e Controller) (State, []Effect) {
	was := s.connected
	s.connected = e.Connected
	s = disarmAll(s)
	for id, f := range s.faders {
		f.known, f.armed = false, false
		s = withFader(s, id, f)
	}
	switch {
	case e.Connected:
		out := []Effect{Repaint{}}
		if !was {
			out = append(out, info("controller.connected", "The controller connected"))
		}
		if e.Matches > 1 {
			out = append(out, warn("controller.several", "Several controllers matched, so the first is used"))
		}
		return s, out
	case was:
		s, out := closeConfirm(s)
		return s, append(out, warn("controller.disconnected", "The controller disconnected"))
	}
	return s, nil
}

func focus(s State, e Focus) (State, []Effect) {
	before := s
	s.focus, s.window, s.editorFocus = e.App, e.Window, e.Editor
	s, out := changedLayer(before, s)
	if before.window != e.Window {
		s = disarmAll(s)
	}
	return s, out
}

func display(s State, e Display) (State, []Effect) {
	if s.display == e.Up {
		return s, nil
	}
	s.display = e.Up
	if e.Up {
		return s, []Effect{info("display.connected", "Connected to the X display")}
	}
	s.focus, s.window, s.editorFocus = "", 0, false
	return clearInput(s), []Effect{warn("display.missing", "No X display")}
}

func permission(s State, p Permission) (State, []Effect) {
	if s.permission == p {
		return s, nil
	}
	s.permission = p
	if p == Missing {
		return s, []Effect{warn("permission.missing", "Accessibility permission is missing")}
	}
	return s, []Effect{info("permission.granted", "Accessibility permission is granted")}
}

func setPaused(s State, paused bool) (State, []Effect) {
	if s.halt != "" || s.paused == paused {
		return s, nil
	}
	s.paused = paused
	if !paused {
		return disarmAll(s), []Effect{info("daemon.resumed_actions", "Resumed")}
	}
	s, out := closeConfirm(clearInput(s))
	return s, append(out, info("daemon.paused", "Paused"))
}

func lock(s State, locked bool) (State, []Effect) {
	if s.locked == locked {
		return s, nil
	}
	s.locked = locked
	if !locked {
		return disarmAll(s), []Effect{info("system.unlock", "The screen was unlocked")}
	}
	s, out := closeConfirm(clearInput(s))
	s, more := leaveMapping(s)
	return s, append(append(out, more...), info("system.lock", "The screen was locked"))
}

// wake runs the wake steps once per wake, even if the signal and the Wake check
// both report it.
func wake(s State, now Moment, byClock bool) (State, []Effect) {
	if !s.asleep && s.woke && now-s.wokeAt < wakeOnceInterval {
		return s, nil
	}
	s = clearInput(s)
	s.asleep, s.woke, s.wokeAt = false, true, now
	how := "signal"
	if byClock {
		how = "clock"
	}
	return s, []Effect{ReleaseKeys{}, Reconnect{}, Repaint{}, info("system.wake", "The computer woke up", field("reason", how))}
}

func halt(s State, e HaltStarted) (State, []Effect) {
	if s.halt != "" {
		return s, nil
	}
	s = clearInput(s)
	s.halt, s.haltKind = e.Cause, e.Kind
	s, out := closeConfirm(s)
	text := "Lampboard halted: logs are full"
	if e.Cause == LogsWrite {
		text = "Lampboard halted: can't write logs (" + e.Kind + ")"
	}
	return s, append(out, Notify{Text: text})
}

// recovered ends a Halt. A reload that came in meanwhile is applied now.
func recovered(s State) (State, []Effect) {
	if s.halt == "" {
		return s, nil
	}
	s.halt, s.haltKind = "", ""
	s = disarmAll(s)
	out := []Effect{info("daemon.resumed", "Logging works again, so Lampboard is running")}
	if s.held == nil {
		return s, out
	}
	held := *s.held
	s.held = nil
	s, more := apply(s, held)
	return s, append(out, more...)
}

// loaded handles the result of reading the two files.
func loaded(s State, e ConfigLoaded) (State, []Effect) {
	accepted, reason := e.verdict()
	reply := link.ConfigResult{Type: "config_result", ID: e.Reply.ID, Accepted: accepted, Reason: reason}
	if e.Config != nil {
		reply.Problems = e.Config.Problems
	}
	var out []Effect
	if s.halt == "" {
		s, out = apply(s, e)
	} else {
		s, out = hold(s, e)
		reply.Deferred = accepted
	}
	if e.Broadcast {
		return s, append(out, Broadcast{reply})
	}
	if e.Reply.ID != "" {
		return s, append(out, Reply{e.Reply.Conn, reply})
	}
	return s, out
}

// hold keeps a reload until the Halt is over. Its log settings apply at once,
// because they may be what fixes it.
func hold(s State, e ConfigLoaded) (State, []Effect) {
	if s.held != nil { // keep a good file from an earlier reload that this one doesn't replace
		if e.Config == nil {
			e.Config = s.held.Config
		}
		if e.Settings == nil {
			e.Settings = s.held.Settings
		}
	}
	changed := e.Settings != nil && e.Settings.Log != s.settings.Log
	s.held = &e
	if !changed {
		return s, nil
	}
	return s, []Effect{ApplyLog{Log: e.Settings.Log, Retry: true}}
}

// verdict sums up both files. The Config's reason comes first.
func (e ConfigLoaded) verdict() (accepted bool, reason string) {
	switch {
	case e.ConfigMissing && !e.Startup:
		return false, "Config file missing"
	case e.ConfigReason != "":
		return false, e.ConfigReason
	case e.SettingsWhy != "":
		return false, e.SettingsWhy
	}
	return true, ""
}

// apply takes whichever of the two files is good. A bad one changes nothing.
func apply(s State, e ConfigLoaded) (State, []Effect) {
	before := s
	s, out := closeConfirm(s)
	s.world = e.World
	if e.Config != nil {
		s.config = *e.Config
	}
	if e.Settings != nil {
		s.settings = *e.Settings
		out = append(out, ApplyLog{Log: e.Settings.Log})
	}
	if e.Settings != nil && !e.Startup && e.Settings.Log != before.settings.Log {
		out = append(out, info("log.settings", "A log setting changed"))
	}
	s, more := changedLayer(before, s)
	out = append(out, more...)
	accepted, reason := e.verdict()
	switch {
	case accepted:
		s.reject = ""
		out = append(out, info("config.accepted", "Config accepted"))
		for _, p := range s.config.Problems {
			out = append(out, warn("config.problem", "A setup file has a mistake", field("reason", p)))
		}
		return s, out
	case e.ConfigMissing && e.ConfigReason == "" && !e.Startup:
		s.reject = e.SettingsWhy
		return s, append(out, warn("config.missing", "The Config file is missing, so the last one stays"))
	}
	s.reject = reason
	return s, append(out, logAt("error", "config.rejected", "Config rejected", field("reason", reason)))
}

func leaveMapping(s State) (State, []Effect) {
	if !s.mapping.on {
		return s, nil
	}
	s.mapping = mappingMode{}
	return disarmAll(s), []Effect{info("mapping_mode.off", "Mapping Mode is off")}
}

// asked answers one request from the Editor.
func asked(s State, now Moment, e Asked) (State, []Effect) {
	r := e.Request
	answer := func(kind string) Effect { return Reply{e.Conn, link.NewResult(link.ReplyType(r.Type), r.ID, kind)} }
	switch e.Verdict {
	case link.BadRequest:
		return s, []Effect{Reply{e.Conn, link.NewResult("command_result", r.ID, "bad_request")},
			logAt("error", "link.bad_input", "A Link request had missing or bad fields")}
	case link.Unknown:
		return s, []Effect{Reply{e.Conn, link.NewResult("command_result", r.ID, "unknown_type")}}
	case link.Accept:
	default:
		return s, nil
	}
	switch r.Type {
	case link.GetState:
		state := s.LinkState()
		state.ID = r.ID
		return s, []Effect{Reply{e.Conn, state}}
	case link.ReloadConfig:
		return s, []Effect{Load{Reply: Address{e.Conn, r.ID}}}
	case link.RetryHalt:
		if s.halt == "" {
			return s, []Effect{answer("")}
		}
		return s, []Effect{RetryLog{}, answer("")}
	case link.EnterMappingMode:
		if s.locked {
			return s, []Effect{answer("locked")}
		}
		return enterMapping(s, e.Conn, answer(""))
	case link.LeaveMappingMode:
		s, out := leaveMapping(s)
		return s, append(out, answer(""))
	case link.SetMappingLayer:
		if s.mapping.on {
			s.mapping.layer = r.Layer
		}
		return s, []Effect{answer("")}
	}
	if s.halt != "" {
		return s, []Effect{answer("halted")}
	}
	switch r.Type {
	case link.Pause, link.Resume:
		s, out := setPaused(s, r.Type == link.Pause)
		return s, append(out, answer(""))
	case link.RequestAccessibility:
		if s.env.Mac {
			return s, []Effect{AskAccessibility{}, answer("")}
		}
		return s, []Effect{answer("")}
	case link.RequestNotifications:
		if s.env.Mac {
			return s, []Effect{AskNotifications{}, answer("")}
		}
		return s, []Effect{answer("")}
	}
	if s.locked {
		return s, []Effect{answer("locked")}
	}
	return run(s, now, job{action: r.Action, app: s.focus, isTest: true, reply: Address{e.Conn, r.ID}})
}

// enterMapping turns Mapping Mode on. It shows the Default Layer until the
// Editor says which Layer is open.
func enterMapping(s State, conn int, answer Effect) (State, []Effect) {
	if s.mapping.on {
		return s, []Effect{answer}
	}
	base, _ := s.config.Layer(config.DefaultLayer)
	s.mapping = mappingMode{on: true, conn: conn, layer: base}
	s, out := closeConfirm(clearInput(s))
	return s, append(out, info("mapping_mode.on", "Mapping Mode is on"), answer)
}

// toggleMIDI turns MIDI Mode on or off. While it's on, Lampboard does nothing with
// the controller, so music software can have it. Afterwards every light is sent
// again, because that software may have changed them.
func toggleMIDI(s State) (State, []Effect) {
	s.midiMode = !s.midiMode
	if !s.midiMode {
		return disarmAll(s), []Effect{Repaint{}, info("midi_mode.off", "MIDI Mode is off")}
	}
	s, out := closeConfirm(clearInput(s))
	return s, append(out, info("midi_mode.on", "MIDI Mode is on"))
}
