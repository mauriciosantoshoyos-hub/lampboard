package shell

import (
	"maps"
	"sync"
	"time"

	"lampboard/internal/core"
	"lampboard/internal/layout"
	"lampboard/internal/midi"
)

// The controller drops messages that come too fast, so they go out in batches.
const (
	batchSize = 24
	batchGap  = 15 * time.Millisecond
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
		light, lit := p.want[c.ID]
		if old, known := shown[c.ID]; !lit || known && old == light {
			continue
		}
		if len(out) >= batchSize {
			break
		}
		out = append(out, midi.EncodeLight(p.layout, c.ID, light)...)
		shown[c.ID] = light
	}
	p.shown = shown
	return out
}

// run sends batches until done closes.
func (p *painter) run(done <-chan struct{}) {
	for {
		select {
		case <-done:
			return
		case <-p.wake:
		}
		for batch := p.next(); len(batch) > 0; batch = p.next() {
			p.send(batch)
			select {
			case <-done:
				return
			case <-time.After(batchGap):
			}
		}
	}
}

// dark turns every light off at once, for a clean stop.
func (p *painter) dark() {
	p.mu.Lock()
	open := p.open
	p.mu.Unlock()
	if !open {
		return
	}
	off := map[layout.ControlID]core.Light{}
	for _, c := range p.layout.Controls {
		if c.LED.Type != "none" {
			off[c.ID] = core.Light{}
		}
	}
	messages := midi.Changes(p.layout, nil, off)
	for len(messages) > 0 {
		n := min(batchSize, len(messages))
		p.send(messages[:n])
		messages = messages[n:]
		time.Sleep(batchGap)
	}
}
