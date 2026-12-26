package core

import (
	"fmt"
	"maps"
	"reflect"
	"strings"
	"testing"
	"time"

	"lampboard/internal/audio"
	"lampboard/internal/config"
	"lampboard/internal/keys"
	"lampboard/internal/layout"
	"lampboard/internal/link"
	"lampboard/shared"
)

const ms = time.Millisecond

// rig plays Events into the core and keeps what came out.
type rig struct {
	t     *testing.T
	s     State
	now   Moment
	out   []Effect
	rules config.Rules
}

func must[T any](t *testing.T, v T, err error) T {
	t.Helper()
	if err != nil {
		t.Fatal(err)
	}
	return v
}

func newRig(t *testing.T, mac bool) *rig {
	system := map[bool]string{false: "linux", true: "mac"}[mac]
	rules, err := config.LoadRules(shared.Files, "apc-mini-mk2", system)
	must(t, 0, err)
	builtIn, err := config.LoadBuiltIn(shared.Files, rules)
	must(t, 0, err)
	r := &rig{t: t, rules: rules, now: time.Hour}
	r.s = New(Env{Layout: rules.Layout, Table: rules.Table, Mac: mac, Builtin: builtIn.Translations, Shortcuts: builtIn.Shortcuts, StartedBy: "none"})
	r.do(Controller{Connected: true, Matches: 1})
	return r
}

func (r *rig) do(events ...Event) []Effect {
	r.out = nil
	for _, e := range events {
		var out []Effect
		r.s, out = Step(r.s, r.now, e)
		r.out = append(r.out, out...)
	}
	return r.out
}

// press waits out the debounce, then presses.
func (r *rig) press(id string) []Effect {
	r.now += 200 * ms
	return r.do(Press{Control: layout.ControlID(id)})
}

// run moves time on in small steps, ticking whenever the core asks for it.
func (r *rig) run(d time.Duration, keyHeld bool) []Effect {
	var all []Effect
	end := r.now + d
	for {
		at, ok := r.s.NextDeadline()
		if !ok || at > end {
			break
		}
		r.now = max(r.now, at)
		all = append(all, r.do(Tick{KeyHeld: keyHeld})...)
	}
	r.now, r.out = end, all
	return all
}

func (r *rig) load(maps ...string) {
	world := r.s.world
	r.loadWorld(world, maps...)
}

// loadWorld loads a Config. Each entry is "layer|mapping JSON".
func (r *rig) loadWorld(world World, entries ...string) {
	r.t.Helper()
	layers, order := map[string][]string{"default": nil}, []string{"default"}
	for _, e := range entries {
		layer, m, _ := strings.Cut(e, "|")
		if _, ok := layers[layer]; !ok {
			order = append(order, layer)
		}
		if m != "" {
			layers[layer] = append(layers[layer], m)
		} else {
			layers[layer] = layers[layer][:len(layers[layer]):len(layers[layer])]
		}
	}
	var parts []string
	for _, id := range order {
		parts = append(parts, fmt.Sprintf(`{"id":%q,"mappings":[%s]}`, id, strings.Join(layers[id], ",")))
	}
	text := `{"schema":1,"controller":"apc-mini-mk2","layers":[` + strings.Join(parts, ",") + `]}`
	c, rejected := config.ParseConfig([]byte(text), "apc-mini-mk2.json", r.rules)
	if rejected != nil {
		r.t.Fatal(rejected)
	}
	r.do(ConfigLoaded{Config: &c, World: world})
}

func (r *rig) setting(change func(*config.Settings)) {
	s := r.s.settings
	change(&s)
	r.do(ConfigLoaded{Settings: &s, Config: &r.s.config, World: r.s.world})
}

func find[T Effect](out []Effect) (found []T) {
	for _, e := range out {
		if v, ok := e.(T); ok {
			found = append(found, v)
		}
	}
	return found
}

// logged returns the reason fields of log lines with this event.
func logged(out []Effect, event string) (reasons []string) {
	for _, l := range find[Log](out) {
		if l.Event == event {
			reason := ""
			for _, f := range l.Fields {
				if f.Name == "reason" {
					reason = f.Value
				}
			}
			reasons = append(reasons, reason)
		}
	}
	return reasons
}

func (r *rig) wantFail(out []Effect, kind string) {
	r.t.Helper()
	if got := logged(out, "action.failed"); len(got) != 1 || got[0] != kind {
		r.t.Fatalf("want a failure %q, got %v from %+v", kind, got, out)
	}
}

func (r *rig) wantDrop(out []Effect, reason string) {
	r.t.Helper()
	if got := logged(out, "input.dropped"); len(got) != 1 || got[0] != reason {
		r.t.Fatalf("want dropped %q, got %v from %+v", reason, got, out)
	}
	if n := len(find[Start](out)) + len(find[SendKeys](out)) + len(find[SendScroll](out)) + len(find[ChangeVolume](out)); n != 0 {
		r.t.Fatalf("a dropped press still ran something: %+v", out)
	}
}

func (r *rig) finish(kind string) []Effect { return r.do(Finished{Token: r.s.lastToken, Kind: kind}) }

func sent(out []Effect) string {
	var parts []string
	for _, k := range find[SendKeys](out) {
		for _, c := range k.Keys {
			parts = append(parts, c.String())
		}
	}
	return strings.Join(parts, " ")
}

const (
	padApp    = `default|{"control":"pad-1-1","color":"orange","action":{"type":"launch_app","app":"firefox.desktop"}}`
	padEmacs  = `default|{"control":"pad-1-2","color":"purple","action":{"type":"launch_app","app":"emacs.desktop"}}`
	padCopy   = `default|{"control":"pad-8-1","color":"sky","action":{"type":"send_shortcut","name":"Copy","keys":"C-c"}}`
	padRedo   = `default|{"control":"pad-8-5","color":"sky","action":{"type":"send_shortcut","name":"Redo","keys":"C-S-z"}}`
	padCmd    = `default|{"control":"pad-3-1","action":{"type":"run_command","command":"sleep 1"}}`
	sideOff   = `default|{"control":"side-6","action":{"type":"shut_down"}}`
	sideBoot  = `default|{"control":"side-7","action":{"type":"reboot"}}`
	volume1   = `default|{"control":"fader-1","action":{"type":"volume"}}`
	scroll2   = `default|{"control":"fader-2","action":{"type":"scroll"}}`
	emacsGit  = `emacs.desktop|{"control":"pad-1-1","color":"orange","action":{"type":"send_shortcut","keys":"C-x g"}}`
	emacsPlay = `emacs.desktop|{"control":"pad-2-1","action":{"type":"send_shortcut","keys":"C-x b"}}`
	emacsNone = `emacs.desktop|{"control":"pad-1-2","action":{"type":"nothing"}}`
)

func TestDebounceAt149And150(t *testing.T) {
	r := newRig(t, false)
	r.load(padCmd)
	if len(find[Start](r.press("pad-3-1"))) != 1 {
		t.Fatal("first press should run")
	}
	r.finish("")
	r.now += 149 * ms
	if out := r.do(Press{Control: "pad-3-1"}); len(find[Start](out)) != 0 || logged(out, "input.ignored")[0] != "rate_limited" {
		t.Fatalf("149 ms should be ignored: %+v", out)
	}
	r.now += 1 * ms
	if len(find[Start](r.do(Press{Control: "pad-3-1"}))) != 1 {
		t.Fatal("150 ms should be accepted")
	}
}

func TestDroppedPressCountsForDebounce(t *testing.T) {
	r := newRig(t, false)
	r.load(padCmd)
	r.do(Tray{Pause: true})
	r.wantDrop(r.press("pad-3-1"), "paused")
	r.do(Tray{Pause: false})
	r.now += 100 * ms
	if len(find[Start](r.do(Press{Control: "pad-3-1"}))) != 0 {
		t.Fatal("a dropped press should still start the debounce")
	}
}

func TestLaunchRateLimit(t *testing.T) {
	r := newRig(t, false)
	r.load(padApp)
	r.press("pad-1-1")
	r.finish("spawn_failed")
	r.now += 1900 * ms
	if len(find[Start](r.do(Press{Control: "pad-1-1"}))) != 0 {
		t.Fatal("1.9 s is too soon, even after a failure")
	}
	r.now += 100 * ms
	r.now += 100 * ms
	if len(find[Start](r.do(Press{Control: "pad-1-1"}))) != 1 {
		t.Fatal("2 s after the last attempt should launch")
	}
}

func TestMissingApp(t *testing.T) {
	r := newRig(t, false)
	r.loadWorld(World{Apps: map[config.AppID]bool{}}, padApp)
	if got := r.s.Lights()["pad-1-1"]; got != (Light{Solid, "red"}) {
		t.Fatalf("a missing app's Pad should be red, got %+v", got)
	}
	r.wantFail(r.press("pad-1-1"), "app_not_found")
}

func TestTranslation(t *testing.T) {
	r := newRig(t, false)
	r.load(padCopy, padRedo)
	if got := sent(r.press("pad-8-1")); got != "C-c" {
		t.Fatalf("no app: %q", got)
	}
	r.finish("")
	r.do(Focus{Window: 1, App: "emacs.desktop"})
	if got := sent(r.press("pad-8-1")); got != "M-w" {
		t.Fatalf("Emacs: %q", got)
	}
	r.finish("")
	if r.s.Lights()["pad-8-5"].Mode != Off {
		t.Fatal("Redo is Unavailable in Emacs, so its Pad should be off")
	}
	r.wantFail(r.press("pad-8-5"), "unavailable")
	r.setting(func(s *config.Settings) {
		s.Translations = config.Translations{"emacs.desktop": {"Copy": {UseDefault: true}, "Redo": {Keys: "C-x C-s"}}}
	})
	if got := sent(r.press("pad-8-1")); got != "C-c" {
		t.Fatalf("Use default combo: %q", got)
	}
	r.finish("")
	if got := sent(r.press("pad-8-5")); got != "C-x C-s" {
		t.Fatalf("override: %q", got)
	}
}

func TestKeyNotOnKeyboard(t *testing.T) {
	r := newRig(t, false)
	r.loadWorld(World{Keyboard: map[string]bool{"x": true}}, padCopy)
	if r.s.Lights()["pad-8-1"].Color != "red" {
		t.Fatal("want red")
	}
	r.wantFail(r.press("pad-8-1"), "key_not_on_keyboard")
}

func TestImportedShortcutMissingOnlyAfterAScan(t *testing.T) {
	r := newRig(t, false)
	pad := `default|{"control":"pad-1-1","action":{"type":"send_shortcut","name":"i3: kill","keys":"s-q"}}`
	r.loadWorld(World{}, pad)
	if r.s.Lights()["pad-1-1"].Color != "white" {
		t.Fatal("before a Scan nothing imported is Missing")
	}
	r.loadWorld(World{Scan: map[string]bool{}}, pad, padCopy)
	if r.s.Lights()["pad-1-1"].Color != "red" || r.s.Lights()["pad-8-1"].Color != "sky" {
		t.Fatal("only the imported one should be Missing")
	}
	if got := sent(r.press("pad-1-1")); got != "s-q" {
		t.Fatalf("a Missing Shortcut still sends its keys, got %q", got)
	}
}

func TestCommandLimits(t *testing.T) {
	r := newRig(t, false)
	var pads []string
	for i := 1; i <= 8; i++ {
		pads = append(pads, fmt.Sprintf(`default|{"control":"pad-2-%d","action":{"type":"run_command","command":"sleep 9"}}`, i))
	}
	r.load(append(pads, padCmd)...)
	r.press("pad-2-1")
	if out := r.press("pad-2-1"); logged(out, "input.ignored")[0] != "already_running" {
		t.Fatalf("%+v", out)
	}
	for i := 2; i <= 8; i++ {
		if len(find[Start](r.press(fmt.Sprintf("pad-2-%d", i)))) != 1 {
			t.Fatal("up to 8 may run")
		}
	}
	r.wantFail(r.press("pad-3-1"), "too_many_commands")
	r.finish("")
	r.do(Finished{Token: 1})
	if len(find[Start](r.press("pad-3-1"))) != 1 {
		t.Fatal("a slot opened up")
	}
}

func TestConfirmWindow(t *testing.T) {
	r := newRig(t, false)
	r.load(sideOff, sideBoot, padCmd)
	open := func() {
		t.Helper()
		if out := r.press("side-6"); len(find[ShowConfirm](out)) != 1 || len(find[Start](out)) != 0 {
			t.Fatalf("the first press only asks: %+v", out)
		}
	}
	open()
	if out := r.press("side-6"); len(find[Start](out)) != 1 || find[Start](out)[0].Action.Type != config.ShutDown || len(find[HideConfirm](out)) != 1 {
		t.Fatalf("the second press does it: %+v", out)
	}
	open()
	if out := r.press("pad-3-1"); len(find[Start](out)) != 0 || len(find[HideConfirm](out)) != 1 {
		t.Fatalf("another Control only closes it: %+v", out)
	}
	open()
	if out := r.run(4900*ms, false); len(find[HideConfirm](out)) != 0 {
		t.Fatal("closed too early")
	}
	if out := r.run(200*ms, false); len(find[HideConfirm](out)) != 1 {
		t.Fatal("should close after 5 seconds")
	}
	for name, e := range map[string][]Event{
		"pause": {Tray{Pause: true}, Tray{Pause: false}}, "lock": {Lock{true}, Lock{false}},
		"unplug": {Controller{}, Controller{Connected: true}}, "halt": {HaltStarted{Cause: LogsFull}, HaltEnded{}},
		"reload": {ConfigLoaded{Config: &r.s.config}},
	} {
		open()
		if out := r.do(e...); len(find[HideConfirm](out)) != 1 {
			t.Fatalf("%s should close the window: %+v", name, out)
		}
	}
	if out := r.press("side-7"); find[ShowConfirm](out)[0].Text != "Press again to reboot" {
		t.Fatal("wrong text")
	}
}

func TestConfirmWindowInATestNeverShutsDown(t *testing.T) {
	r := newRig(t, false)
	r.load(sideOff)
	out := r.do(Asked{Conn: 1, Request: link.Request{Type: link.TestAction, ID: "a", Action: config.Action{Type: config.ShutDown}}})
	if len(find[ShowConfirm](out)) != 1 || !find[Reply](out)[0].Message.(link.Result).OK {
		t.Fatalf("%+v", out)
	}
	if out := r.press("side-6"); len(find[Start](out)) != 0 {
		t.Fatal("a press during a test must not shut down")
	}
}

func (r *rig) moveTo(id string, values ...int) []Effect {
	var all []Effect
	for _, v := range values {
		all = append(all, r.run(40*ms, false)...)
		all = append(all, r.do(Move{Control: layout.ControlID(id), Value: v})...)
	}
	return all
}

func TestSpeed(t *testing.T) {
	for _, c := range []struct {
		action config.Action
		want   map[int]float64
	}{
		{config.Action{Type: config.Volume}, map[int]float64{0: -40, 55: -2, 56: 0, 64: 0, 72: 0, 73: 2, 127: 40}},
		{config.Action{Type: config.Scroll}, map[int]float64{0: -40, 55: -2, 56: 0, 64: 0, 72: 0, 73: 2, 127: 40}},
		{config.Action{Type: config.Scroll, DeadZone: 2, MaxSpeed: 10}, map[int]float64{0: -10, 62: -2, 63: 0, 65: 0, 66: 2, 127: 10}},
		{config.Action{Type: config.Scroll, DeadZone: 50, MaxSpeed: 100}, map[int]float64{0: -100, 31: -2, 32: 0, 96: 0, 97: 2, 127: 100}},
		{config.Action{Type: config.Scroll, MaxSpeed: 2}, map[int]float64{0: -2, 30: -2, 64: 0, 100: 2, 127: 2}},
	} {
		for v, want := range c.want {
			if got := NewJoystick(c.action).Speed(v); got != want {
				t.Errorf("%+v at %d: %v, want %v", c.action, v, got, want)
			}
		}
	}
}

func TestEveryScrollFaderHasItsOwnFeel(t *testing.T) {
	r := newRig(t, false)
	r.load(
		`default|{"control":"fader-1","action":{"type":"scroll","dead_zone":40,"max_speed":10}}`,
		`default|{"control":"fader-2","action":{"type":"scroll","dead_zone":3,"max_speed":60}}`,
	)
	r.moveTo("fader-1", 64, 85)
	if got := r.drain(time.Second); got != 0 {
		t.Fatalf("85 is in the wide Dead Zone, got %d steps", got)
	}
	r.moveTo("fader-1", 127)
	if got := r.drain(time.Second); got < 9 || got > 11 {
		t.Fatalf("got %d steps in a second, want 10", got)
	}
	r.moveTo("fader-1", 64)
	r.moveTo("fader-2", 70)
	if got := r.drain(time.Second); got != 0 {
		t.Fatalf("70 is outside the narrow Dead Zone, so it isn't Armed yet, got %d steps", got)
	}
	r.moveTo("fader-2", 64, 0)
	if got := r.drain(time.Second); got > -58 || got < -62 {
		t.Fatalf("got %d steps in a second, want -60", got)
	}
}

func TestVolumeFadersCanHaveTheirOwnOutput(t *testing.T) {
	r := newRig(t, false)
	r.load(
		`default|{"control":"fader-1","action":{"type":"volume","max_speed":100}}`,
		`default|{"control":"fader-2","action":{"type":"volume","device":"headset","name":"My Headset","dead_zone":3}}`,
	)
	for id, want := range map[string]string{"fader-1": "", "fader-2": "headset"} {
		r.moveTo(id, 64, 127)
		found := find[ChangeVolume](r.run(200*ms, false))
		if len(found) == 0 || found[0].Device != want {
			t.Errorf("%s: %+v", id, found)
		}
		r.moveTo(id, 64)
	}
}

func TestTheButtonOverAVolumeFaderMutes(t *testing.T) {
	r := newRig(t, false)
	r.load(
		`default|{"control":"fader-1","action":{"type":"volume"}}`,
		`default|{"control":"fader-2","action":{"type":"volume","device":"bluez_sink.11_22_33_44_55_66.a2dp_sink"}}`,
		`default|{"control":"fader-3","action":{"type":"scroll"}}`,
	)
	const headset = "bluez_output.11_22_33_44_55_66.1"
	lit := func(want ...bool) {
		t.Helper()
		for i, on := range want {
			id := layout.ControlID(fmt.Sprintf("fader-button-%d", i+1))
			if got := r.s.Lights()[id].Mode; (got == Solid) != on {
				t.Errorf("%s: %v, want lit %v", id, got, on)
			}
		}
	}
	lit(false, false, false)
	for id, want := range map[string]string{"fader-button-1": "", "fader-button-2": "bluez_sink.11_22_33_44_55_66.a2dp_sink"} {
		found := find[ToggleMute](r.press(id))
		if len(found) != 1 || found[0].Device != want {
			t.Fatalf("%s: %+v", id, found)
		}
		r.finish("")
	}
	lit(false, false, false) // it's only lit once the sound server says so
	r.do(OutputsChanged{Outputs: audio.Outputs{Default: "speakers", Muted: map[string]bool{"speakers": false, headset: true}}})
	lit(false, true, false)
	r.do(OutputsChanged{Outputs: audio.Outputs{Default: headset, Muted: map[string]bool{"speakers": false, headset: true}}})
	lit(true, true, false)
	r.do(OutputsChanged{})
	lit(false, false, false)
	r.run(time.Second, false)
	r.press("fader-button-2")
	r.wantFail(r.finish("output_not_found"), "output_not_found")
	if out := r.press("fader-button-3"); len(find[ToggleMute](out)) != 0 {
		t.Error("over a Scroll Fader it still turns scrolling off")
	}
	lit(false, false, true)
}

func steps(out []Effect) (total int) {
	for _, s := range find[SendScroll](out) {
		total += s.Steps
	}
	for _, v := range find[ChangeVolume](out) {
		total += v.Steps
	}
	return total
}

// drain runs for d and finishes every fader Action straight away.
func (r *rig) drain(d time.Duration) (total int) {
	for end := r.now + d; r.now < end; {
		total += steps(r.run(10*ms, false))
		for token := range maps.Clone(r.s.jobs) {
			total += steps(r.do(Finished{Token: token}))
		}
	}
	return total
}

func TestFaderSpeeds(t *testing.T) {
	for _, c := range []struct{ id, load string }{{"fader-1", volume1}, {"fader-2", scroll2}} {
		r := newRig(t, false)
		r.load(c.load)
		for v, want := range map[int]int{73: 4, 127: 80, 55: -4, 0: -80} {
			r.moveTo(c.id, 64)
			r.moveTo(c.id, v)
			if got := r.drain(2*time.Second + 20*ms); got < min(want, want*102/100)-1 || got > max(want, want*102/100)+1 {
				t.Errorf("%s at %d: %d steps in 2 s, want about %d", c.id, v, got, want)
			}
		}
	}
}

func TestFaderMustBeArmed(t *testing.T) {
	r := newRig(t, false)
	r.load(scroll2)
	reset := map[string][]Event{
		"connect": {Controller{}, Controller{Connected: true}},
		"wake":    {Sleeping{}, Waking{}},
		"focus":   {Focus{Window: 77}},
		"pause":   {Tray{Pause: true}, Tray{Pause: false}},
		"lock":    {Lock{true}, Lock{false}},
		"halt":    {HaltStarted{Cause: LogsFull}, HaltEnded{}},
		"mapping": {Asked{Conn: 1, Request: link.Request{Type: link.EnterMappingMode, ID: "a"}}, Asked{Conn: 1, Request: link.Request{Type: link.LeaveMappingMode, ID: "b"}}},
		"turn on": {Press{Control: "fader-button-2"}},
	}
	for name, events := range reset {
		r.moveTo("fader-2", 64, 127)
		if r.drain(200*ms) == 0 {
			t.Fatalf("%s: should scroll once armed", name)
		}
		if name == "turn on" {
			r.press("fader-button-2")
			if r.s.Lights()["fader-button-2"].Mode != Solid {
				t.Fatal("turned off should be solid")
			}
			r.now += time.Second
		}
		r.do(events...)
		r.moveTo("fader-2", 126)
		if got := r.drain(300 * ms); got != 0 {
			t.Errorf("%s: a disarmed Fader scrolled %d", name, got)
		}
		if r.s.Lights()["fader-button-2"].Mode != Off {
			t.Errorf("%s: a disarmed Fader's light should be off", name)
		}
	}
}

func TestRangeNumbers(t *testing.T) {
	for _, c := range []struct {
		min, max, decimals int
		want               map[int]string
	}{
		{0, 255, 0, map[int]string{0: "0", 1: "2", 64: "129", 126: "253", 127: "255"}},
		{0, 100, 0, map[int]string{0: "0", 1: "1", 127: "100"}},
		{100, 0, 0, map[int]string{0: "100", 127: "0"}},
		{-50, 50, 0, map[int]string{0: "-50", 63: "0", 127: "50"}},
		{0, 1, 3, map[int]string{0: "0.000", 1: "0.008", 64: "0.504", 127: "1.000"}},
		{-1, 1, 2, map[int]string{0: "-1.00", 60: "-0.06", 127: "1.00"}},
		{7, 7, 0, map[int]string{0: "7", 60: "7", 127: "7"}},
		{-1000000, 1000000, 4, map[int]string{0: "-1000000.0000", 127: "1000000.0000"}},
	} {
		for value, want := range c.want {
			if got := RangeNumber(config.Action{Min: c.min, Max: c.max, Decimals: c.decimals}, value); got != want {
				t.Errorf("%d to %d at %d: got %s, want %s", c.min, c.max, value, got, want)
			}
		}
	}
}

const (
	range1    = `default|{"control":"fader-1","action":{"type":"range"}}`
	rangeNeg  = `default|{"control":"fader-2","action":{"type":"range","min":-10,"max":10,"decimals":1}}`
	rangeRun  = `default|{"control":"fader-3","action":{"type":"range","max":100,"send_to":"command","command":"set {value} {value}%"}}`
	rangeEdit = `emacs.desktop|{"control":"fader-1","action":{"type":"range","max":10}}`
)

func TestRangeTypesTheNumber(t *testing.T) {
	r := newRig(t, false)
	r.load(range1, rangeNeg, rangeEdit)
	if got := sent(r.moveTo("fader-1", 127)); got != "2 5 5 S-Left S-Left S-Left" {
		t.Fatalf("it works from anywhere, with no Dead Zone: %q", got)
	}
	// While that's being typed, only the newest number waits.
	r.moveTo("fader-1", 100, 50, 4)
	if len(r.s.queue) != 1 {
		t.Fatalf("%d are waiting", len(r.s.queue))
	}
	first := r.s.sending
	if got := sent(r.do(Finished{Token: first})); got != "8 S-Left" {
		t.Fatalf("got %q", got)
	}
	r.do(Finished{Token: r.s.sending})
	if got := sent(r.moveTo("fader-2", 0)); got != "minus 1 0 period 0 S-Left S-Left S-Left S-Left S-Left" {
		t.Fatalf("got %q", got)
	}
	r.do(Finished{Token: r.s.sending})

	// The same number isn't typed twice, but it is on another Layer.
	r.do(Focus{Window: 5, App: "emacs.desktop"})
	if got := sent(r.moveTo("fader-1", 127)); got != "1 0 S-Left S-Left" {
		t.Fatalf("got %q", got)
	}
	r.do(Finished{Token: r.s.sending})
	if got := sent(r.moveTo("fader-1", 126, 125)); got != "" {
		t.Fatalf("got %q", got)
	}
	r.do(Focus{Window: 6, App: "firefox.desktop"})
	if got := sent(r.run(time.Second, false)); got != "" {
		t.Fatalf("nothing happens until the Fader moves: %q", got)
	}

	// Its button and the scroll switch are about other things.
	r.press("fader-button-1")
	r.moveTo("fader-master", 0)
	if r.s.Lights()["fader-button-1"].Mode != Off {
		t.Fatal("the light says nothing")
	}
	if got := sent(r.moveTo("fader-1", 0)); got != "0 S-Left" {
		t.Fatalf("got %q", got)
	}
	r.do(Finished{Token: r.s.sending})
	for name, event := range map[string]Event{"locked": Lock{true}, "paused": Tray{Pause: true}} {
		r.do(event)
		r.wantDrop(r.moveTo("fader-1", 90), name)
		r.do(Lock{false}, Tray{Pause: false})
	}
}

func TestRangeNeedsPermissionOnlyToType(t *testing.T) {
	r := newRig(t, true)
	r.load(range1, rangeRun)
	r.do(PermissionChanged{Permission: Missing})
	r.wantFail(r.moveTo("fader-1", 30), "no_accessibility")
	if len(find[Start](r.moveTo("fader-3", 30))) != 1 {
		t.Fatal("a command needs none")
	}
}

func TestRangeRunsACommand(t *testing.T) {
	r := newRig(t, false)
	r.load(rangeRun)
	ran := func(out []Effect) string {
		t.Helper()
		var all []string
		for _, s := range find[Start](out) {
			if s.Action.Type != config.RunCommand {
				t.Fatalf("%+v", s)
			}
			all = append(all, s.Action.Command)
		}
		return strings.Join(all, "; ")
	}
	if got := ran(r.moveTo("fader-3", 127)); got != "set 100 100%" {
		t.Fatalf("got %q", got)
	}
	if got := ran(r.moveTo("fader-3", 90, 60, 0)); got != "" {
		t.Fatalf("one at a time: %q", got)
	}
	if got := ran(r.finish("")); got != "set 0 0%" {
		t.Fatalf("then the newest: %q", got)
	}
	out := r.do(Finished{Token: r.s.lastToken, Kind: "exit_status", Code: 3})
	r.wantFail(out, "exit_status")
	if got := ran(out); got != "" {
		t.Fatalf("nothing is waiting: %q", got)
	}
	r.moveTo("fader-3", 64)
	r.moveTo("fader-3", 127)
	r.do(Lock{true})
	if got := ran(r.finish("")); got != "" {
		t.Fatalf("not while the screen is locked: %q", got)
	}
}

func TestScrollLightBlinksWhileMoving(t *testing.T) {
	r := newRig(t, false)
	r.load(scroll2, volume1)
	r.moveTo("fader-2", 64, 100)
	if r.s.Lights()["fader-button-2"].Mode != Blink {
		t.Fatal("want blink")
	}
	r.moveTo("fader-2", 64)
	r.drain(100 * ms)
	if r.s.Lights()["fader-button-2"].Mode != Off {
		t.Fatal("want off in the Dead Zone")
	}
	r.moveTo("fader-1", 64, 100)
	if r.s.Lights()["fader-button-1"].Mode != Off {
		t.Fatal("a Volume Fader's light stays off")
	}
}

func TestScrollSwitch(t *testing.T) {
	r := newRig(t, false)
	r.load(scroll2, volume1)
	on := func() bool { return r.s.faders["fader-2"].scrollOn }
	if !on() {
		t.Fatal("all on at start")
	}
	r.moveTo("fader-master", 60, 68)
	if !on() {
		t.Fatal("60 to 68 changes nothing")
	}
	r.moveTo("fader-master", 59)
	if on() {
		t.Fatal("59 turns off")
	}
	r.moveTo("fader-1", 64, 127)
	if r.drain(200*ms) == 0 {
		t.Fatal("Volume isn't affected")
	}
	r.press("fader-button-2")
	if !on() {
		t.Fatal("the Fader Button overrides")
	}
	r.moveTo("fader-master", 58)
	if on() {
		t.Fatal("the switch sets all again when it moves")
	}
	r.moveTo("fader-master", 60, 69)
	if !on() {
		t.Fatal("69 turns on")
	}
}

func TestFaderMerging(t *testing.T) {
	r := newRig(t, false)
	r.load(scroll2)
	r.do(Asked{Conn: 1, Request: link.Request{Type: link.EnterMappingMode, ID: "a"}})
	first := r.do(Move{Control: "fader-2", Value: 10})
	r.now += 10 * ms
	second := r.do(Move{Control: "fader-2", Value: 11}, Move{Control: "fader-2", Value: 12})
	later := r.run(25*ms, false)
	if len(find[Broadcast](first)) != 1 || len(find[Broadcast](second)) != 0 || len(find[Broadcast](later)) != 1 {
		t.Fatalf("first at once, the rest merged: %d %d %d", len(first), len(second), len(later))
	}
	if v := find[Broadcast](later)[0].Message.(link.ControlEvent).Value; v != 12 {
		t.Fatalf("the newest value wins, got %d", v)
	}
}

func TestScrollStepsJoinTheWaitingAction(t *testing.T) {
	r := newRig(t, false)
	r.load(scroll2)
	r.moveTo("fader-2", 64, 127)
	r.run(500*ms, false) // nothing finishes, so one is being sent and the rest wait
	if len(r.s.queue) != 1 || r.s.queue[0].steps < 10 {
		t.Fatalf("%+v", r.s.queue)
	}
}

func TestQueueDropsTheOldest(t *testing.T) {
	r := newRig(t, false)
	r.load(padCopy)
	for i := 0; i < MaxQueue+1; i++ {
		if out := r.press("pad-8-1"); len(logged(out, "action.dropped")) != 0 {
			t.Fatal("too early")
		}
	}
	if out := r.press("pad-8-1"); len(logged(out, "action.dropped")) != 1 || len(r.s.queue) != MaxQueue {
		t.Fatalf("%+v", out)
	}
}

func TestKeyboardPriority(t *testing.T) {
	r := newRig(t, false)
	r.load(padCmd, scroll2)
	held := func(id string) []Effect {
		r.now += 200 * ms
		return r.do(Press{Control: layout.ControlID(id), KeyHeld: true})
	}
	out := held("pad-3-1")
	r.wantDrop(out, "key_held")
	if len(find[Notify](out)) != 1 {
		t.Fatal("the first one shows the reminder")
	}
	if len(find[Notify](held("pad-3-1"))) != 0 {
		t.Fatal("only once per hold")
	}
	r.run(300*ms, false) // every key comes up
	if len(find[Notify](held("pad-3-1"))) != 1 {
		t.Fatal("a new hold shows it again")
	}
	if len(find[OpenEditor](held("shift"))) != 0 {
		t.Fatal("Shift is held back too")
	}
	r.setting(func(s *config.Settings) { s.HeldKeyNotice = false })
	r.run(300*ms, false)
	if len(find[Notify](held("pad-3-1"))) != 0 {
		t.Fatal("turned off")
	}
	r.moveTo("fader-2", 64, 127)
	if out := r.run(200*ms, true); steps(out) != 0 || r.s.faders["fader-2"].armed {
		t.Fatal("a held key stops and disarms a Fader")
	}
	r.do(Asked{Conn: 1, Request: link.Request{Type: link.EnterMappingMode, ID: "a"}})
	if len(find[Broadcast](held("pad-3-1"))) != 1 {
		t.Fatal("Mapping Mode still selects")
	}
}

func TestLayersAndColors(t *testing.T) {
	r := newRig(t, false)
	r.load(padApp, padEmacs, padCopy, emacsGit, emacsPlay, emacsNone)
	light := func(id string) Light { return r.s.Lights()[layout.ControlID(id)] }
	r.do(Focus{Window: 1, App: "emacs.desktop"})
	if light("pad-1-1").Color != "orange" || light("pad-2-1").Color != "purple" || light("pad-1-2").Mode != Off || light("pad-8-1").Color != "sky" {
		t.Fatalf("own %v, app color %v, nothing %v, falls through %v", light("pad-1-1"), light("pad-2-1"), light("pad-1-2"), light("pad-8-1"))
	}
	if got := sent(r.press("pad-1-1")); got != "C-x g" {
		t.Fatalf("got %q", got)
	}
	r.finish("")
	if out := r.press("pad-1-2"); len(find[Start](out)) != 0 {
		t.Fatal("Nothing does nothing")
	}
	r.press("side-1")
	if light("side-1").Mode != Solid || light("pad-1-2").Color != "purple" {
		t.Fatal("Clip Stop should show the Default Layer")
	}
	if got := sent(r.press("pad-8-1")); got != "M-w" {
		t.Fatalf("still translated for the focused app, got %q", got)
	}
	r.do(Focus{Window: 2, App: "other.desktop"}, Focus{Window: 1, App: "emacs.desktop"})
	if r.s.activeLayer().ID != config.DefaultLayer {
		t.Fatal("Clip Stop stays on when focus changes")
	}
	r.press("side-1")
	if r.s.activeLayer().ID != "emacs.desktop" {
		t.Fatal("back to the app")
	}
	r.do(Focus{Window: 3, App: "emacs.desktop", Editor: true})
	if r.s.activeLayer().ID != config.DefaultLayer {
		t.Fatal("the Editor uses the Default Layer")
	}
}

func TestEmptyPadsOnAnAppsLayer(t *testing.T) {
	const side = `default|{"control":"side-3","action":{"type":"lock_screen"}}`
	const through = `emacs.desktop|{"control":"pad-3-1","action":{"type":"default_layer"}}`
	const throughNothing = `emacs.desktop|{"control":"pad-3-2","action":{"type":"default_layer"}}`
	const onlyFader = `emacs.desktop|{"control":"fader-3","action":{"type":"scroll"}}`
	r := newRig(t, false)
	light := func(id layout.ControlID) Light { return r.s.Lights()[id] }
	r.load(padApp, padEmacs, padCmd, padCopy, side, volume1, emacsPlay, through, throughNothing)
	r.do(Focus{Window: 1, App: "emacs.desktop"})
	if light("pad-1-1").Mode != Off || len(find[Start](r.press("pad-1-1"))) != 0 {
		t.Fatal("a Pad that isn't set there is off")
	}
	if light("pad-3-1").Color != "white" || len(find[Start](r.press("pad-3-1"))) != 1 {
		t.Fatal("a Pad that's set to come from the Default Layer does")
	}
	r.finish("")
	if light("pad-3-2").Mode != Off || len(find[Start](r.press("pad-3-2"))) != 0 {
		t.Fatal("there's nothing on the Default Layer")
	}
	if light("pad-8-1").Color != "sky" || light("side-3").Mode != Solid {
		t.Fatal("the System Row and the Buttons keep working")
	}
	if m, _, _ := r.s.lookup("fader-1"); m.Action.Type != config.Volume {
		t.Fatal("the Faders keep working")
	}
	r.load(padApp, onlyFader)
	if light("pad-1-1").Color != "orange" {
		t.Fatal("a Layer without Pads doesn't turn the controller dark")
	}
	r.do(Asked{Conn: 1, Request: link.Request{Type: link.EnterMappingMode, ID: "a"}},
		Asked{Conn: 1, Request: link.Request{Type: link.SetMappingLayer, ID: "b", Layer: config.Layer{ID: "emacs.desktop"}}})
	if light("pad-1-1").Mode != Off {
		t.Fatal("in Mapping Mode the Pads look like the Editor")
	}
}

func TestCloseWindow(t *testing.T) {
	r := newRig(t, false)
	r.load(`default|{"control":"pad-8-7","action":{"type":"close_window"}}`, emacsPlay)
	r.do(Focus{Window: 1, App: "emacs.desktop"})
	if got := find[Start](r.press("pad-8-7")); len(got) != 1 || got[0].Action.Type != config.CloseWindow {
		t.Fatalf("it works from an app's Layer: %+v", got)
	}
	r.finish("")
	r.do(Focus{Window: 2, Editor: true})
	r.wantFail(r.press("pad-8-7"), "no_window")
}

func TestSoloOpensAnotherWindow(t *testing.T) {
	// A setup from before Solo did this may still say new_window. It does nothing.
	const old = `default|{"control":"pad-1-6","action":{"type":"launch_app","app":"firefox.desktop","new_window":true}}`
	r := newRig(t, false)
	r.load(padApp, old, padCopy)
	opensAnother := func(id string) bool {
		t.Helper()
		r.now += LaunchInterval
		started := find[Start](r.press(id))
		if len(started) != 1 {
			t.Fatalf("%s started %d Actions", id, len(started))
		}
		r.finish("")
		return started[0].Action.NewWindow
	}
	check := func(on bool) {
		t.Helper()
		if opensAnother("pad-1-1") != on || opensAnother("pad-1-6") != on {
			t.Fatalf("wrong while on is %v", on)
		}
		if lit := r.s.Lights()["side-2"].Mode == Solid; lit != on {
			t.Fatalf("the light is wrong while on is %v", on)
		}
	}
	check(false)
	before := r.s.config
	r.press("side-2")
	check(true)
	r.do(Focus{Window: 5, App: "emacs.desktop"}, Focus{Window: 1, App: "firefox.desktop"})
	check(true)
	if out := r.press("pad-8-1"); len(find[Start](out))+len(find[SendKeys](out)) == 0 {
		t.Fatal("everything else works as usual")
	}
	if !reflect.DeepEqual(before, r.s.config) {
		t.Fatal("the setup stays as it is")
	}

	// Paused turns its light off and ignores it, like any other Button.
	r.do(Tray{Pause: true})
	if r.press("side-2"); r.s.Lights()["side-2"].Mode != Off {
		t.Fatal("Paused")
	}
	r.do(Tray{Pause: false})
	r.finish("")
	check(true)
	r.now += DebounceTime
	r.press("side-2")
	if len(find[Start](r.press("pad-1-1"))) != 1 {
		t.Fatal("the same Pad works again right after Solo")
	}
	r.finish("")
	check(false)
}

func TestMIDIMode(t *testing.T) {
	r := newRig(t, false)
	r.load(padApp, padCopy, volume1, emacsGit)
	button := map[layout.ControlID]Light{"side-8": {Mode: Solid}}
	if r.s.Lights()["side-8"].Mode != Off {
		t.Fatal("it starts off")
	}
	r.press("side-8")
	if got := r.s.Lights(); !maps.Equal(got, button) || r.s.StatusText() != "MIDI Mode" || !r.s.LinkState().MIDIMode {
		t.Fatalf("only its own light is Lampboard's: %v, %s", got, r.s.StatusText())
	}
	for _, id := range []string{"pad-1-1", "pad-8-1", "side-1", "side-2", "fader-button-1", "shift"} {
		if out := r.press(id); len(find[Start](out))+len(find[OpenEditor](out))+len(find[ToggleMute](out)) != 0 {
			t.Errorf("%s did something: %+v", id, out)
		}
	}
	r.do(Move{Control: "fader-1", Value: 64}, Move{Control: "fader-1", Value: 127})
	for i := 0; i < 10; i++ {
		r.now += FaderTick
		if out := r.do(Tick{}); len(find[ChangeVolume](out)) != 0 {
			t.Fatal("the Faders do nothing")
		}
	}

	// It stays on, whatever happens on the computer.
	r.do(Focus{Window: 5, App: "emacs.desktop"}, Tray{Pause: true}, Tray{Pause: false}, Lock{true})
	if r.press("side-8"); !maps.Equal(r.s.Lights(), button) {
		t.Fatal("nobody is there to press it while Locked")
	}
	r.do(Lock{false}, Asked{Conn: 1, Request: link.Request{Type: link.EnterMappingMode, ID: "a"}})
	if !maps.Equal(r.s.Lights(), button) || len(find[Broadcast](r.press("pad-1-1"))) > 1 {
		t.Fatal("the Editor doesn't take the controller back")
	}

	// The way out works even then, and every light is sent again.
	if out := r.press("side-8"); len(find[Repaint](out)) != 1 || r.s.Lights()["pad-1-1"].Mode != Solid {
		t.Fatalf("back to normal: %+v", out)
	}
	if r.press("side-8"); r.s.Lights()["side-8"].Mode != Off {
		t.Fatal("in Mapping Mode a press only selects it")
	}
	r.do(Asked{Conn: 1, Request: link.Request{Type: link.LeaveMappingMode, ID: "b"}}, Focus{Window: 1, App: "firefox.desktop"})
	if len(find[Start](r.press("pad-1-1"))) != 1 {
		t.Fatal("the Pads work again")
	}
}

func TestShowLayer(t *testing.T) {
	const opener = `default|{"control":"pad-1-8","color":"white","action":{"type":"show_layer","layer":"i3"}}`
	const space = `i3|{"control":"pad-2-1","color":"sky","action":{"type":"run_command","name":"Workspace 1","command":"i3-msg workspace number 1"}}`
	r := newRig(t, false)
	const through = `emacs.desktop|{"control":"pad-1-8","action":{"type":"default_layer"}}`
	r.load(padApp, padEmacs, padCopy, emacsGit, through, opener, space)
	r.do(Focus{Window: 1, App: "emacs.desktop"})
	active := func(want config.LayerID, why string) {
		t.Helper()
		if got := r.s.activeLayer().ID; got != want {
			t.Fatalf("%s: got %s, want %s", why, got, want)
		}
	}
	r.press("pad-1-8")
	active("i3", "a press opens it, whatever is in front")
	if got := find[Start](r.press("pad-2-1")); len(got) != 1 || got[0].Action.Command != "i3-msg workspace number 1" {
		t.Fatalf("its Pads work: %+v", got)
	}
	r.do(Focus{Window: 2, App: "other.desktop"}, Focus{Window: 1, App: "emacs.desktop"})
	active("i3", "it stays when the window changes")
	if got := sent(r.press("pad-8-1")); got != "M-w" {
		t.Fatalf("the System Row is still for the app in front, got %q", got)
	}
	r.press("pad-1-8")
	active("emacs.desktop", "the same Pad closes it")
	r.press("side-1")
	active(config.DefaultLayer, "Clip Stop")
	r.press("pad-1-8")
	active("i3", "from Clip Stop's Default Layer")
	r.press("side-1")
	active("emacs.desktop", "Clip Stop closes it")
	r.press("side-1")
	active(config.DefaultLayer, "and works as before")
	r.press("side-1")

	r.press("pad-1-8")
	r.load(padEmacs, padCopy, emacsGit, through, opener)
	active("emacs.desktop", "a Layer that's gone")
	if r.s.Lights()["pad-1-8"].Color != "red" {
		t.Fatal("its Pad turns red")
	}
	r.wantFail(r.press("pad-1-8"), "layer_not_found")
}

func TestPadStatePriority(t *testing.T) {
	r := newRig(t, false)
	r.load(padApp, sideOff)
	r.do(Tray{Pause: true})
	if r.s.Lights()["pad-1-1"] != (Light{Dim, "orange"}) || r.s.Lights()["side-6"].Mode != Off {
		t.Fatal("Paused dims Pads and turns Buttons off")
	}
	r.do(HaltStarted{Cause: LogsWrite, Kind: "ENOSPC"})
	if r.s.Lights()["pad-5-5"] != (Light{Solid, "red"}) {
		t.Fatal("Halted is red")
	}
	r.do(HaltEnded{})
	if !r.s.Paused() {
		t.Fatal("Paused is kept through a Halt")
	}
}

func TestShiftOpensTheEditor(t *testing.T) {
	r := newRig(t, false)
	r.load(padApp, padCopy, scroll2, emacsGit)
	r.do(Focus{Window: 1, App: "emacs.desktop"})
	if o := find[OpenEditor](r.press("shift")); len(o) != 1 || o[0].Show.Target != "editor" {
		t.Fatalf("%+v", o)
	}
	r.wantFail(r.finish("spawn_failed"), "spawn_failed")
	if out := r.press("pad-1-1"); sent(out) != "C-x g" || len(find[OpenEditor](out)) != 0 {
		t.Fatal("a Pad pressed while Shift is held does what it always does")
	}
	r.do(Tray{Pause: true})
	if len(find[OpenEditor](r.press("shift"))) != 1 {
		t.Fatal("it works while Paused")
	}
	r.do(Tray{Pause: false}, Lock{true})
	if len(find[OpenEditor](r.press("shift"))) != 0 {
		t.Fatal("not while Locked")
	}
}

func TestMappingMode(t *testing.T) {
	r := newRig(t, false)
	r.load(padCmd)
	ask := func(kind string) []Effect {
		return r.do(Asked{Conn: 1, Request: link.Request{Type: kind, ID: "x"}})
	}
	ask(link.EnterMappingMode)
	out := r.press("pad-3-1")
	r.wantDrop(out, "mapping_mode")
	if len(find[Broadcast](out)) != 1 {
		t.Fatal("want a control_event")
	}
	r.do(Asked{Conn: 1, Request: link.Request{Type: link.SetMappingLayer, ID: "y", Layer: config.Layer{ID: "emacs.desktop",
		Mappings: []config.Mapping{{Control: "pad-4-4", Color: "teal", Action: config.Action{Type: config.LockScreen}}}}}})
	if r.s.Lights()["pad-4-4"].Color != "teal" {
		t.Fatal("unsaved edits should show")
	}
	r.do(Closed{Conn: 2})
	if !r.s.mapping.on {
		t.Fatal("another connection closing doesn't matter")
	}
	r.do(Closed{Conn: 1})
	if r.s.mapping.on {
		t.Fatal("the Editor's connection closing turns it off")
	}
	ask(link.EnterMappingMode)
	r.do(Lock{true})
	if r.s.mapping.on {
		t.Fatal("locking turns it off")
	}
	if got := find[Reply](ask(link.EnterMappingMode))[0].Message.(link.Result); got.ErrorKind != "locked" {
		t.Fatalf("%+v", got)
	}
}

func TestReloads(t *testing.T) {
	r := newRig(t, false)
	r.load(padApp)
	reply := func(out []Effect) link.ConfigResult { return find[Reply](out)[0].Message.(link.ConfigResult) }
	bad := reply(r.do(ConfigLoaded{Reply: Address{1, "a"}, ConfigReason: "apc-mini-mk2.json: /layers: must be a list", Settings: &r.s.settings}))
	if bad.Accepted || bad.ID != "a" || !strings.HasPrefix(r.s.StatusText(), "Config rejected: apc-mini-mk2.json: ") {
		t.Fatalf("%+v %s", bad, r.s.StatusText())
	}
	if _, _, ok := r.s.lookup("pad-1-1"); !ok {
		t.Fatal("the last accepted Config stays")
	}
	gone := reply(r.do(ConfigLoaded{Reply: Address{1, "b"}, ConfigMissing: true, Settings: &r.s.settings}))
	if gone.Accepted || gone.Reason != "Config file missing" {
		t.Fatalf("%+v", gone)
	}
	empty := config.Config{}
	good := reply(r.do(ConfigLoaded{Reply: Address{1, "c"}, Config: &empty, Settings: &r.s.settings}))
	if !good.Accepted || r.s.StatusText() != "Running" {
		t.Fatalf("%+v", good)
	}
	if out := r.do(ConfigLoaded{Broadcast: true, Config: &empty}); find[Broadcast](out)[0].Message.(link.ConfigResult).ID != "" {
		t.Fatal("a tray reload carries no id")
	}
}

func TestAMistakeInAFile(t *testing.T) {
	r := newRig(t, false)
	c := config.Config{
		Layers: []config.Layer{{ID: "default", Mappings: []config.Mapping{
			{Control: "pad-1-1", Color: "lime", Action: config.Action{Type: config.Broken}},
			{Control: "pad-1-2", Color: "lime", Action: config.Action{Type: config.SendShortcut, Name: "A: Go", Keys: "C-g"}},
		}}},
		Shortcuts:    map[string]bool{"A: Go": true},
		Translations: config.Translations{"a": {"A: Go": {Keys: "C-h"}}},
		Problems:     []string{"a.json: one", "b.json: two"},
	}
	out := r.do(ConfigLoaded{Reply: Address{1, "a"}, Config: &c, Settings: &r.s.settings, World: World{Scan: map[string]bool{}}})
	if got := find[Reply](out)[0].Message.(link.ConfigResult); !got.Accepted || len(got.Problems) != 2 {
		t.Fatalf("%+v", got)
	}
	if got := r.s.StatusText(); got != "Mistake in a.json: one (and 1 more)" {
		t.Fatal(got)
	}
	if lights := r.s.Lights(); lights["pad-1-1"].Color != "red" || lights["pad-1-2"].Color != "lime" {
		t.Fatalf("%v %v", lights["pad-1-1"], lights["pad-1-2"])
	}
	r.wantFail(r.press("pad-1-1"), "config_mistake")
	if keys, _ := r.s.translate(c.Layers[0].Mappings[1].Action, "a"); keys != "C-h" {
		t.Fatal("a file's own translations count:", keys)
	}
	r.setting(func(s *config.Settings) { s.Translations = config.Translations{"a": {"A: Go": {Keys: "C-i"}}} })
	if keys, _ := r.s.translate(c.Layers[0].Mappings[1].Action, "a"); keys != "C-i" {
		t.Fatal("yours come first:", keys)
	}
}

func TestReloadWhileHalted(t *testing.T) {
	r := newRig(t, false)
	if out := r.do(HaltStarted{Cause: LogsFull}); len(find[Notify](out)) != 1 {
		t.Fatal("one notification per Halt")
	}
	c := config.Config{Layers: []config.Layer{{ID: "default", Mappings: []config.Mapping{{Control: "pad-1-1", Color: "lime", Action: config.Action{Type: config.LockScreen}}}}}}
	s := config.DefaultSettings()
	s.Log.MaxFolderMB = 99
	out := r.do(ConfigLoaded{Reply: Address{1, "a"}, Config: &c, Settings: &s})
	if got := find[Reply](out)[0].Message.(link.ConfigResult); !got.Accepted || !got.Deferred {
		t.Fatalf("%+v", got)
	}
	if a := find[ApplyLog](out); len(a) != 1 || !a[0].Retry {
		t.Fatal("new log settings apply at once and start a retry")
	}
	for kind, want := range map[string]string{link.Pause: "halted", link.TestAction: "halted", link.RetryHalt: "", link.EnterMappingMode: "", link.LeaveMappingMode: ""} {
		out := r.do(Asked{Conn: 1, Request: link.Request{Type: kind, ID: "x", Action: config.Action{Type: config.LockScreen}}})
		for _, m := range find[Reply](out) {
			if got := m.Message.(link.Result).ErrorKind; got != want {
				t.Errorf("%s while Halted: %q, want %q", kind, got, want)
			}
		}
	}
	r.do(Asked{Conn: 1, Request: link.Request{Type: link.LeaveMappingMode, ID: "x"}}, HaltEnded{})
	if r.s.Lights()["pad-1-1"].Color != "lime" {
		t.Fatal("the held-back Config applies on recovery")
	}
}

func TestSleepAndWake(t *testing.T) {
	r := newRig(t, false)
	r.load(padCopy)
	r.do(Tray{Pause: true})
	out := r.do(Sleeping{})
	if len(find[ReleaseKeys](out)) != 1 || len(find[AllowSleep](out)) != 1 {
		t.Fatalf("%+v", out)
	}
	r.now += time.Minute
	if n := len(find[Reconnect](r.do(Waking{}, Waking{ByClock: true}))); n != 1 {
		t.Fatalf("the wake steps run once, got %d", n)
	}
	if !r.s.Paused() {
		t.Fatal("Paused is kept through sleep")
	}
	r.do(Tray{Pause: false})
	before := r.now
	r.now += time.Hour
	r.do(Waking{ByClock: true})
	r.s, r.out = Step(r.s, before, Press{Control: "pad-8-1"})
	r.wantDrop(r.out, "asleep")
}

func TestMacWithoutAccessibility(t *testing.T) {
	r := newRig(t, true)
	r.load(padCopy, scroll2, padApp, `default|{"control":"pad-1-3","action":{"type":"media_control","media":"next"}}`, `default|{"control":"pad-1-4","action":{"type":"lock_screen"}}`)
	r.do(PermissionChanged{Missing})
	for _, id := range []string{"pad-8-1", "pad-1-3", "pad-1-4"} {
		r.wantFail(r.press(id), "no_accessibility")
	}
	if len(find[Start](r.press("pad-1-1"))) != 1 {
		t.Fatal("apps still launch")
	}
	r.moveTo("fader-2", 64, 127)
	if got := logged(r.run(time.Second, false), "action.failed"); len(got) != 1 {
		t.Fatalf("a Fader's repeated failure is logged once, got %v", got)
	}
	r.do(PermissionChanged{Granted})
	if out := r.press("pad-1-4"); len(find[SendLock](out)) != 1 {
		t.Fatalf("Lock Screen goes through the queue on Mac: %+v", out)
	}
}

func TestTestButton(t *testing.T) {
	r := newRig(t, false)
	r.load(padApp)
	test := func(id string, a config.Action) []Effect {
		return r.do(Asked{Conn: 3, Request: link.Request{Type: link.TestAction, ID: id, Action: a}})
	}
	app := config.Action{Type: config.LaunchApp, App: "firefox.desktop"}
	r.do(Tray{Pause: true})
	if len(find[Start](test("1", app))) != 1 {
		t.Fatal("works while Paused")
	}
	if got := find[Reply](r.finish(""))[0].Message.(link.Result); got.Type != "test_result" || got.ID != "1" || !got.OK {
		t.Fatalf("%+v", got)
	}
	if got := find[Reply](test("2", app))[0].Message.(link.Result); got.ErrorKind != "rate_limited" {
		t.Fatalf("%+v", got)
	}
	r.do(Lock{true})
	if got := find[Reply](test("3", app))[0].Message.(link.Result); got.ErrorKind != "locked" {
		t.Fatalf("%+v", got)
	}
}

func TestStepNeverChangesTheOldState(t *testing.T) {
	r := newRig(t, false)
	r.load(padApp, padCopy, volume1, scroll2, padCmd)
	before := r.s
	want := fmt.Sprintf("%+v", snapshot(before))
	r.press("pad-8-1")
	r.press("pad-8-1")
	r.press("pad-1-1")
	r.moveTo("fader-2", 64, 127)
	r.run(time.Second, false)
	r.do(Sleeping{}, Waking{})
	if got := fmt.Sprintf("%+v", snapshot(before)); got != want {
		t.Fatalf("the old State changed:\n%s\n%s", want, got)
	}
}

func snapshot(s State) []any {
	return []any{s.faders, s.pressedAt, s.launchedAt, s.jobs, s.queue, s.config}
}

func TestAFailureNeverLogsPrivateText(t *testing.T) {
	r := newRig(t, false)
	r.load(padCopy, `default|{"control":"pad-3-1","action":{"type":"run_command","command":"secret-command"}}`,
		`default|{"control":"pad-3-2","action":{"type":"open_url","url":"https://secret.example"}}`,
		`default|{"control":"pad-3-3","action":{"type":"open_file","path":"/secret/file"}}`)
	var all []Effect
	for _, id := range []string{"pad-3-1", "pad-3-2", "pad-3-3", "pad-8-1"} {
		all = append(all, r.press(id)...)
		all = append(all, r.finish("spawn_failed")...)
	}
	for _, l := range find[Log](all) {
		if text := fmt.Sprintf("%+v", l); strings.Contains(text, "secret") || strings.Contains(text, "C-c") {
			t.Errorf("private text in the log: %s", text)
		}
	}
}

var _ = keys.Combo{}
