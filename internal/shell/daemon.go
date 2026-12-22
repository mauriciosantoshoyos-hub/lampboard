// Package shell is the Daemon's outer layer. It gathers what happens into
// Events, hands them to the core one at a time, and carries out the Effects.
package shell

import (
	"context"
	"fmt"
	"runtime/debug"
	"strings"
	"sync"
	"sync/atomic"
	"time"

	"lampboard/internal/config"
	"lampboard/internal/core"
	"lampboard/internal/link"
	"lampboard/internal/logs"
	"lampboard/internal/midi"
	"lampboard/internal/paths"
	"lampboard/internal/platform"
	"lampboard/internal/runner"
)

// Options is everything a Daemon needs.
type Options struct {
	Paths    paths.Paths
	Rules    config.Rules
	Env      core.Env
	Platform platform.Platform
	Home     string
	Clean    bool // the last run ended cleanly
}

const (
	eventQueue   = 1024
	inputQueue   = 256
	commandLimit = 30 * time.Second
	retryHalt    = 60 * time.Second
	cleanEvery   = time.Hour
	wakeCheck    = 5 * time.Second
	wakeJump     = 30 * time.Second
	editorWait   = 10 * time.Second
)

// stamped is an Event with the moment it happened.
type stamped struct {
	at    core.Moment
	event core.Event
}

// Daemon runs Lampboard. Make one with New and call Run once.
type Daemon struct {
	Options
	began    time.Time
	state    core.State // only the loop touches it
	events   chan stamped
	input    chan []byte
	parser   midi.Parser // only the loop touches it
	painter  *painter
	log      *logs.Writer
	server   *server
	commands *runner.Runner
	context  context.Context
	cancel   context.CancelFunc
	jobs     sync.WaitGroup
	quit     chan string
	lastLink string // the last state sent, encoded
	lastTray platform.TrayState
	paused   atomic.Bool // what the tray shows, for its Pause/Resume item
}

// New returns a Daemon that's ready to run.
func New(o Options) *Daemon {
	ctx, cancel := context.WithCancel(context.Background())
	d := &Daemon{
		Options: o, began: time.Now(), state: core.New(o.Env),
		events: make(chan stamped, eventQueue), input: make(chan []byte, inputQueue),
		commands: runner.New(o.Paths.Config, o.Home, commandLimit),
		context:  ctx, cancel: cancel, quit: make(chan string, 1),
	}
	d.painter = newPainter(o.Rules.Layout, o.Platform.SendMIDI)
	d.log = logs.New(logs.RealDisk{}, time.Now, o.Paths.Logs,
		func(h logs.Halt) {
			cause := core.LogsWrite
			if h.Full {
				cause = core.LogsFull
			}
			d.post(core.HaltStarted{Cause: cause, Kind: h.Kind})
		},
		func() { d.post(core.HaltEnded{}) })
	return d
}

// LogOnce writes one line to the Daemon's log, for a start that ends before the
// Daemon runs. If it can't be written, nothing else happens.
func LogOnce(p paths.Paths, rules config.Rules, level, event, text string) {
	settings, _ := readSettings(p.Config, rules)
	if settings == nil {
		defaults := config.DefaultSettings()
		settings = &defaults
	}
	w := logs.New(logs.RealDisk{}, time.Now, p.Logs, func(logs.Halt) {}, func() {})
	w.Open(settings.Log)
	w.Write(logs.Entry{Level: level, Event: event, Text: text})
	w.Close()
}

func (d *Daemon) now() core.Moment { return time.Since(d.began) }

// post adds an Event for the loop. It never blocks: if the loop is that far
// behind, the Event is dropped and logged.
func (d *Daemon) post(e core.Event) {
	select {
	case d.events <- stamped{d.now(), e}:
	default:
		d.write(core.Log{Level: "warn", Event: "daemon.overload", Text: "An event was dropped because too many were waiting"})
	}
}

// bytes takes MIDI input. When the loop falls behind, the oldest input goes.
func (d *Daemon) bytes(b []byte) {
	for {
		select {
		case d.input <- b:
			return
		default:
		}
		select {
		case <-d.input:
		default:
		}
	}
}

// Stop asks the Daemon to end. reason goes in the log.
func (d *Daemon) Stop(reason string) {
	select {
	case d.quit <- reason:
	default: // it's already stopping
	}
}

// Run starts everything and returns when the Daemon has stopped cleanly.
func (d *Daemon) Run() error {
	settings, _ := readSettings(d.Paths.Config, d.Rules)
	if settings == nil {
		defaults := config.DefaultSettings()
		settings = &defaults
	}
	d.log.Open(settings.Log)
	defer d.log.Close()
	d.write(core.Log{Level: "info", Event: "daemon.start", Text: "Lampboard started"})
	if !d.Clean {
		d.write(core.Log{Level: "warn", Event: "daemon.restarted", Text: "The last run didn't end cleanly"})
	}
	d.commands.CleanUp()

	server, err := listen(d.Paths.Socket(),
		func(conn int) { d.post(core.Opened{Conn: conn}) }, d.request, d.connectionClosed)
	if err != nil {
		return fmt.Errorf("open the Link: %w", err)
	}
	d.server = server
	d.Platform.Start(platform.Events{
		Post: d.post, Bytes: d.bytes,
		Plugged: func(n int) { d.post(core.Controller{Connected: true, Matches: n}) },
		Pulled:  func() { d.post(core.Controller{}) },
		Log:     d.write, Tray: d.tray, World: d.lookAgain,
	})
	d.Platform.ReleaseKeys() // in case a crashed run left one down
	go d.painter.run(d.context.Done())
	d.load(core.Load{}, true)

	reason := d.loop()
	d.shutDown(reason)
	return nil
}

// loop handles Events one at a time until something asks the Daemon to stop.
func (d *Daemon) loop() (reason string) {
	timer := time.NewTimer(time.Hour)
	defer timer.Stop()
	hourly, minutely, checks := time.NewTicker(cleanEvery), time.NewTicker(retryHalt), time.NewTicker(wakeCheck)
	defer hourly.Stop()
	defer minutely.Stop()
	defer checks.Stop()
	clock := newWakeClock(time.Now())
	d.refresh()
	for {
		if at, ok := d.state.NextDeadline(); ok {
			timer.Reset(max(at-d.now(), 0))
		} else {
			timer.Reset(time.Hour)
		}
		select {
		case reason := <-d.quit:
			return reason
		case b := <-d.input:
			d.midi(b)
		case e := <-d.events:
			d.handle(e.at, e.event)
		case <-timer.C:
			if at, ok := d.state.NextDeadline(); ok && at <= d.now() {
				d.handle(d.now(), core.Tick{KeyHeld: d.Platform.KeyHeld()})
			}
		case <-hourly.C:
			go d.log.Clean()
		case <-minutely.C:
			go d.log.Retry()
		case <-checks.C:
			if clock.jumped(time.Now()) {
				d.handle(d.now(), core.Waking{ByClock: true})
			}
		}
	}
}

// midi parses controller input. The keyboard is checked here, at the moment a
// Control is used, and only if there's something to check it for.
func (d *Daemon) midi(b []byte) {
	at := d.now()
	parser, messages := d.parser.Feed(b)
	d.parser = parser
	for _, m := range messages {
		if len(midi.Decode(d.Rules.Layout, m, false)) == 0 {
			continue
		}
		for _, e := range midi.Decode(d.Rules.Layout, m, d.Platform.KeyHeld()) {
			d.handle(at, e)
		}
	}
}

// handle runs one Event through the core and carries out what comes back.
func (d *Daemon) handle(at core.Moment, e core.Event) {
	if c, ok := e.(core.Controller); ok && !c.Connected {
		d.painter.unplugged()
		d.parser = midi.Parser{}
	}
	state, effects := core.Step(d.state, at, e)
	d.state = state
	for _, effect := range effects {
		d.perform(effect)
	}
	d.refresh()
}

// refresh sends the lights, the state message and the tray whatever changed.
func (d *Daemon) refresh() {
	d.painter.set(d.state.Lights())
	message := d.state.LinkState()
	if text := string(link.Encode(message)); text != d.lastLink {
		d.lastLink = text
		d.server.broadcast(message)
	}
	d.paused.Store(d.state.Paused())
	tray := platform.TrayState{Status: d.state.StatusText(), Paused: d.state.Paused(), Halted: d.state.Halted(),
		HasEditor: d.Platform.HasEditor(), Healthy: len(message.Causes) == 0}
	if tray != d.lastTray {
		d.lastTray = tray
		d.Platform.SetTray(tray)
	}
}

// job runs work in its own goroutine, reports how it went, and survives a panic.
func (d *Daemon) job(token core.Token, work func() platform.Result) {
	d.jobs.Add(1)
	go func() {
		defer d.jobs.Done()
		result := platform.Fail("internal_error")
		defer func() {
			if p := recover(); p != nil {
				d.write(core.Log{Level: "error", Event: "action.panic", Text: "An Action crashed and was stopped",
					Fields: []core.LogField{{Name: "at", Value: panicPlace()}}})
			}
			d.post(core.Finished{Token: token, Kind: result.Kind, Code: result.Code})
		}()
		result = work()
	}()
}

// panicPlace returns the function that panicked. The panic's own message could
// hold private text, so it isn't used.
func panicPlace() string {
	lines := strings.Split(string(debug.Stack()), "\n")
	for i, l := range lines {
		if strings.HasPrefix(l, "panic(") && i+2 < len(lines) {
			name, _, _ := strings.Cut(lines[i+2], "(")
			return name
		}
	}
	return "unknown"
}

// perform carries out one Effect. Nothing here blocks the loop for long.
func (d *Daemon) perform(e core.Effect) {
	p := d.Platform
	switch e := e.(type) {
	case core.Start:
		d.job(e.Token, func() platform.Result { return d.act(e.Action) })
	case core.SendKeys:
		d.job(e.Token, func() platform.Result { return p.SendKeys(e.Keys) })
	case core.SendScroll:
		d.job(e.Token, func() platform.Result { return p.Scroll(e.Steps) })
	case core.SendMedia:
		d.job(e.Token, func() platform.Result { return p.SendMediaKey(e.Media) })
	case core.SendLock:
		d.job(e.Token, p.SendLockKeys)
	case core.ChangeVolume:
		d.job(e.Token, func() platform.Result { return p.ChangeVolume(e.Device, e.Steps) })
	case core.ToggleMute:
		d.job(e.Token, func() platform.Result { return p.ToggleMute(e.Device) })
	case core.OpenEditor:
		d.job(e.Token, func() platform.Result { return d.showEditor(e.Show) })
	case core.ShowConfirm:
		p.ShowConfirm(e.Text)
	case core.HideConfirm:
		p.HideConfirm()
	case core.Notify:
		if !p.HasEditor() {
			e.Button = ""
		}
		p.Notify(e.Text, e.Button)
	case core.Reply:
		d.server.send(e.Conn, e.Message)
	case core.Broadcast:
		d.server.broadcast(e.Message)
	case core.Load:
		d.load(e, false)
	case core.ApplyLog:
		d.log.Apply(e.Log)
		if e.Retry {
			d.log.Retry()
		}
	case core.RetryLog:
		d.log.Retry()
	case core.Repaint:
		d.painter.restart()
	case core.ReleaseKeys:
		p.ReleaseKeys()
	case core.AllowSleep:
		p.AllowSleep()
	case core.Reconnect:
		p.Reconnect()
	case core.AskAccessibility:
		p.AskAccessibility()
	case core.AskNotifications:
		p.AskNotifications()
	case core.Log:
		d.write(e)
	}
}

// act runs an Action that needs no queue.
func (d *Daemon) act(a config.Action) platform.Result {
	p := d.Platform
	switch a.Type {
	case config.LaunchApp:
		return p.Launch(a.App, a.NewWindow)
	case config.OpenURL:
		return p.OpenURL(a.URL)
	case config.OpenFile:
		return p.OpenFile(a.Path)
	case config.RunCommand:
		return d.commands.Run(d.context, a.Command)
	case config.MediaControl:
		return p.Media(a.Media)
	case config.LockScreen:
		return p.Lock()
	case config.CloseWindow:
		return p.CloseWindow()
	case config.ShutDown:
		return p.PowerOff()
	case config.Reboot:
		return p.Reboot()
	}
	return platform.OK
}

// load reads the files in the background and posts what it finds.
func (d *Daemon) load(e core.Load, startup bool) {
	d.jobs.Add(1)
	go func() {
		defer d.jobs.Done()
		found := readConfig(d.Paths.Config, d.Rules, d.Platform.Look)
		found.Reply, found.Broadcast, found.Startup = e.Reply, e.Broadcast, startup
		d.post(found)
	}()
}

// lookAgain checks the apps and the keyboard after one of them changed.
func (d *Daemon) lookAgain() {
	d.jobs.Add(1)
	go func() {
		defer d.jobs.Done()
		d.post(core.WorldChanged{World: readConfig(d.Paths.Config, d.Rules, d.Platform.Look).World})
	}()
}

// request handles one line from a connection.
func (d *Daemon) request(conn int, line []byte) {
	r, verdict := link.ParseRequest(line, d.Rules)
	if verdict == link.Close {
		d.badInput()
		d.server.hangUp(conn)
		return
	}
	d.post(core.Asked{Conn: conn, Request: r, Verdict: verdict})
}

func (d *Daemon) connectionClosed(conn int, badInput bool) {
	if badInput {
		d.badInput()
	}
	d.post(core.Closed{Conn: conn})
}

func (d *Daemon) badInput() {
	d.write(core.Log{Level: "error", Event: "link.bad_input", Text: "A Link connection sent something unreadable, so it was closed"})
}

func (d *Daemon) tray(item platform.TrayItem) {
	switch item {
	case platform.TrayOpenEditor:
		d.jobs.Add(1)
		go func() {
			defer d.jobs.Done()
			if got := d.Platform.StartEditor(); got.Kind != "" {
				d.write(core.Log{Level: "error", Event: "editor.failed", Text: "The Editor couldn't be started", Fields: []core.LogField{{Name: "reason", Value: got.Kind}}})
			}
		}()
	case platform.TrayPause:
		d.post(core.Tray{Pause: !d.paused.Load()})
	case platform.TrayReload:
		d.load(core.Load{Broadcast: true}, false)
	case platform.TrayQuit:
		if !d.Platform.Quit() {
			d.Stop("quit")
		}
	}
}

// showEditor brings the Editor up and tells it what to show. If it isn't open
// yet, it's started, and the message waits for it to connect.
func (d *Daemon) showEditor(show link.Show) platform.Result {
	open, newest := d.server.count()
	if open > 0 && lockHeld(d.Paths.EditorLock()) {
		d.server.broadcast(show)
		return platform.OK
	}
	if got := d.Platform.StartEditor(); got.Kind != "" {
		return platform.Fail("spawn_failed")
	}
	deadline := time.After(editorWait)
	for {
		select {
		case <-d.context.Done():
			return platform.OK
		case <-deadline:
			return platform.Fail("spawn_failed")
		case <-time.After(50 * time.Millisecond):
		}
		if open, latest := d.server.count(); open > 0 && latest > newest && lockHeld(d.Paths.EditorLock()) {
			time.Sleep(100 * time.Millisecond) // let hello and state go first
			d.server.broadcast(show)
			return platform.OK
		}
	}
}

func (d *Daemon) write(e core.Log) {
	fields := make([]logs.Field, 0, len(e.Fields))
	for _, f := range e.Fields {
		fields = append(fields, logs.Field(f))
	}
	d.log.Write(logs.Entry{Level: e.Level, Event: e.Event, Text: e.Text, Fields: fields})
}

// shutDown lets go of everything, within about 2 seconds.
func (d *Daemon) shutDown(reason string) {
	d.cancel()
	finished := make(chan struct{})
	go func() { d.jobs.Wait(); close(finished) }()
	select {
	case <-finished:
	case <-time.After(2500 * time.Millisecond): // a stopped command gets 2 s before SIGKILL
	}
	d.Platform.HideConfirm()
	d.Platform.ReleaseKeys()
	d.painter.dark()
	d.server.close()
	d.Platform.Stop()
	d.write(core.Log{Level: "info", Event: "daemon.stop", Text: "Lampboard stopped", Fields: []core.LogField{{Name: "reason", Value: reason}}})
}

// wakeClock spots a sleep that no signal reported: the wall clock keeps going
// while the monotonic clock stands still.
type wakeClock struct{ last time.Time }

func newWakeClock(now time.Time) *wakeClock { return &wakeClock{last: now} }

// jumped reports whether the wall clock ran more than 30 seconds further than
// the monotonic clock since the last call. A daylight saving or time zone change
// doesn't move the wall clock, which counts in UTC.
func (w *wakeClock) jumped(now time.Time) bool {
	monotonic := now.Sub(w.last)
	wall := now.Round(0).Sub(w.last.Round(0))
	w.last = now
	return wall-monotonic > wakeJump
}
