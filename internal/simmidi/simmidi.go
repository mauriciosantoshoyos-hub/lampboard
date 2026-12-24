// Package simmidi is a pretend controller for trying Lampboard without one. It
// listens on a Unix socket: connecting plugs the controller in, hanging up
// unplugs it, and MIDI bytes go both ways.
package simmidi

import (
	"net"
	"os"
	"sync"
	"time"

	"lampboard/internal/midi"
	"lampboard/internal/platform"
)

// Controller is the pretend controller.
type Controller struct {
	path   string
	events func() platform.Events

	mu       sync.Mutex
	listener net.Listener
	conn     net.Conn
}

// New returns a Controller that will listen on path.
func New(path string, events func() platform.Events) *Controller {
	return &Controller{path: path, events: events}
}

// Run accepts one connection at a time until Stop.
func (c *Controller) Run() {
	_ = os.Remove(c.path) // listening fails below if an old socket is still in the way
	listener, err := net.Listen("unix", c.path)
	if err != nil {
		return
	}
	c.mu.Lock()
	c.listener = listener
	c.mu.Unlock()
	for {
		conn, err := listener.Accept()
		if err != nil {
			return
		}
		c.mu.Lock()
		c.conn = conn
		c.mu.Unlock()
		c.events().Plugged(1)
		c.read(conn)
		c.mu.Lock()
		c.conn = nil
		c.mu.Unlock()
		c.events().Pulled()
	}
}

func (c *Controller) read(conn net.Conn) {
	buffer := make([]byte, 4096)
	for {
		n, err := conn.Read(buffer)
		if n > 0 {
			c.events().Bytes(append([]byte{}, buffer[:n]...))
		}
		if err != nil {
			conn.Close()
			return
		}
	}
}

// Send writes messages to whoever is connected.
func (c *Controller) Send(messages []midi.Message) {
	c.mu.Lock()
	defer c.mu.Unlock()
	if c.conn == nil {
		return
	}
	var all []byte
	for _, m := range messages {
		all = append(all, m...)
	}
	// Whoever is connected may have stopped reading. Stop needs the lock, so this can't wait for them forever.
	_ = c.conn.SetWriteDeadline(time.Now().Add(time.Second))
	if _, err := c.conn.Write(all); err != nil {
		c.conn.Close() // part of a message may be gone, so the rest would make no sense. The reader unplugs it
	}
}

// Reconnect does nothing, because a socket survives sleep.
func (c *Controller) Reconnect() {}

// Stop ends Run.
func (c *Controller) Stop() {
	c.mu.Lock()
	defer c.mu.Unlock()
	if c.listener != nil {
		c.listener.Close()
	}
	if c.conn != nil {
		c.conn.Close()
	}
}
