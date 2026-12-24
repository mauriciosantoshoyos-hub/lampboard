package shell

import (
	"maps"
	"sync"
	"time"

	"lampboard/internal/core"
	"lampboard/internal/layout"
	"lampboard/internal/midi"
)

// touchUps is when everything is sent again after a change, each counted from the
// one before. The controller doesn't say what it missed, and a Pad it missed would
// stay wrong until its light changes.
var touchUps = []time.Duration{300 * time.Millisecond, 1200 * time.Millisecond}

const (
	// settle is how long the controller may take to start up. It can miss what's
	// sent before that, so everything is sent once more afterwards.
	settle = 2 * time.Second
)

// painter keeps the controller's lights the way the core wants them, sending
// only what changed.
type painter struct {
	layout layout.Layout
	send   func([]midi.Message)
	wake   chan struct{}

	mu    sync.Mutex
	want  map[layout.ControlID]core.Light
	shown map[layout.ControlID]core.Light // nil means unknown: redraw everything
	open  bool
}

func newPainter(l layout.Layout, send func([]midi.Message)) *painter {
	return &painter{layout: l, send: send, wake: make(chan struct{}, 1)}
}

// set changes what should be shown.
func (p *painter) set(want map[layout.ControlID]core.Light) {
	p.mu.Lock()
	same := maps.Equal(p.want, want)
	p.want = want
	p.mu.Unlock()
	if !same {
		p.poke()
	}
}

// restart redraws everything, now and once the controller has settled. It's for
// after a connect or a wake.
func (p *painter) restart() {
	p.mu.Lock()
	p.shown, p.open = nil, true
	p.mu.Unlock()
	p.poke()
	time.AfterFunc(settle, func() {
		p.mu.Lock()
		p.shown = nil // if it was unplugged meanwhile, this changes nothing
		p.mu.Unlock()
		p.poke()
	})
}

func (p *painter) unplugged() {
	p.mu.Lock()
	p.open, p.shown = false, nil
	p.mu.Unlock()
}

func (p *painter) poke() {
	select {
	case p.wake <- struct{}{}:
	default: // it's going to run anyway
	}
}

// next returns the next batch to send, and records it as shown.
func (p *painter) next() []midi.Message {
	p.mu.Lock()
	defer p.mu.Unlock()
	if !p.open {
		return nil
	}
	shown := maps.Clone(p.shown)
	if shown == nil {
		shown = map[layout.ControlID]core.Light{}
	}
	var out []midi.Message
	for _, c := range p.layout.Controls {
		light, wanted := p.want[c.ID]
		old, known := shown[c.ID]
		if known && old == light || !known && !wanted {
			continue // one that isn't wanted any more is turned off, and then left alone
		}
		if len(out) >= midi.BatchSize {
			break
		}
		out = append(out, midi.EncodeLight(p.layout, c.ID, light)...)
		shown[c.ID] = light
	}
	p.shown = shown
	return out
}

// repeat returns the messages for everything that's shown now.
func (p *painter) repeat() []midi.Message {
	p.mu.Lock()
	defer p.mu.Unlock()
	if !p.open {
		return nil
	}
	return midi.Repeat(p.layout, p.shown)
}

// run sends what changed, and then goes over it again, until done closes.
func (p *painter) run(done <-chan struct{}) {
	var due <-chan time.Time
	var left []time.Duration
	for {
		select {
		case <-done:
			return
		case <-p.wake:
			if !p.sendChanges(done) {
				continue
			}
			left = touchUps
		case <-due:
			if p.touchUp(done) {
				left = touchUps // something changed meanwhile, so start over
			}
		}
		due = nil
		if len(left) > 0 {
			due, left = time.After(left[0]), left[1:]
		}
	}
}

// sendChanges sends what changed, and reports whether anything did.
func (p *painter) sendChanges(done <-chan struct{}) bool {
	sent := false
	for batch := p.next(); len(batch) > 0; batch = p.next() {
		sent = true
		p.send(batch)
		if !pause(done) {
			break
		}
	}
	return sent
}

// touchUp sends everything again. A change goes first and ends it, because what's
// left could be out of date. It reports whether there was one.
func (p *painter) touchUp(done <-chan struct{}) bool {
	for messages := p.repeat(); len(messages) > 0; {
		if p.sendChanges(done) {
			return true
		}
		n := min(midi.BatchSize, len(messages))
		p.send(messages[:n])
		messages = messages[n:]
		if !pause(done) {
			break
		}
	}
	return false
}

// pause waits between two batches. It reports false if done closed.
func pause(done <-chan struct{}) bool {
	select {
	case <-done:
		return false
	case <-time.After(midi.BatchGap):
		return true
	}
}

// dark turns every light that Lampboard uses off at once, for a clean stop.
func (p *painter) dark() {
	p.mu.Lock()
	open, want := p.open, p.want
	p.mu.Unlock()
	if !open {
		return
	}
	off := map[layout.ControlID]core.Light{}
	for _, c := range p.layout.Controls {
		if _, ours := want[c.ID]; ours {
			off[c.ID] = core.Light{}
		}
	}
	messages := midi.Changes(p.layout, nil, off)
	for len(messages) > 0 {
		n := min(midi.BatchSize, len(messages))
		p.send(messages[:n])
		messages = messages[n:]
		time.Sleep(midi.BatchGap)
	}
}
