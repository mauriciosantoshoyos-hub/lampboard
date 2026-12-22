package shell

import (
	"bufio"
	"errors"
	"io"
	"net"
	"os"
	"sync"

	"lampboard/internal/link"
)

// sendQueue is how many messages may wait for one slow connection before it's dropped.
const sendQueue = 256

// server is the Daemon's end of the Link.
type server struct {
	listener net.Listener
	opened   func(conn int)
	line     func(conn int, text []byte)
	closed   func(conn int, badInput bool)

	mu    sync.Mutex
	next  int
	conns map[int]*client
}

type client struct {
	conn net.Conn
	out  chan []byte
	once sync.Once
	// greeted is whether hello was sent. Until then a broadcast skips this client,
	// because hello has to come first. The server's mu guards it.
	greeted bool
}

func (c *client) hangUp() {
	c.once.Do(func() { c.conn.Close() }) // the reader sees the close and tidies up
}

// listen replaces any old socket and starts accepting. Only call it while
// holding the Daemon's lock. opened, line and closed may be called from any goroutine.
func listen(path string, opened func(int), line func(int, []byte), closed func(int, bool)) (*server, error) {
	if err := os.Remove(path); err != nil && !errors.Is(err, os.ErrNotExist) {
		return nil, err
	}
	listener, err := net.Listen("unix", path)
	if err != nil {
		return nil, err
	}
	if err := os.Chmod(path, 0o600); err != nil {
		listener.Close()
		return nil, err
	}
	s := &server{listener: listener, opened: opened, line: line, closed: closed, conns: map[int]*client{}}
	go s.accept()
	return s, nil
}

func (s *server) accept() {
	for {
		conn, err := s.listener.Accept()
		if errors.Is(err, net.ErrClosed) {
			return
		}
		if err != nil {
			continue
		}
		if !sameUser(conn) {
			conn.Close()
			continue
		}
		s.mu.Lock()
		s.next++
		id, c := s.next, &client{conn: conn, out: make(chan []byte, sendQueue)}
		s.conns[id] = c
		s.mu.Unlock()
		go s.write(c)
		s.opened(id)
		go s.read(id, c)
	}
}

func (s *server) write(c *client) {
	for data := range c.out {
		if _, err := c.conn.Write(data); err != nil {
			c.hangUp()
			break
		}
	}
	for range c.out { // drain what was queued, so senders never block
	}
}

func (s *server) read(id int, c *client) {
	reader := bufio.NewReaderSize(c.conn, 64<<10)
	bad := false
	for {
		text, err := readLine(reader)
		if err != nil {
			bad = errors.Is(err, errLongLine)
			break
		}
		s.line(id, text)
	}
	c.hangUp()
	s.mu.Lock()
	delete(s.conns, id)
	close(c.out)
	s.mu.Unlock()
	s.closed(id, bad)
}

var errLongLine = errors.New("the line is too long")

// readLine returns the next line without its newline. A line over the limit is
// an error, and so is one that ends without a newline.
func readLine(r *bufio.Reader) ([]byte, error) {
	var out []byte
	for {
		part, err := r.ReadSlice('\n')
		out = append(out, part...)
		length := len(out)
		if err == nil {
			length--
		}
		if length > link.MaxLine {
			return nil, errLongLine
		}
		if err == nil {
			return out[:length], nil
		}
		if !errors.Is(err, bufio.ErrBufferFull) {
			return nil, io.EOF
		}
	}
}

// send queues a message for one connection. The first one is always hello. A connection that can't keep up is dropped.
func (s *server) send(id int, m link.Message) {
	s.mu.Lock()
	defer s.mu.Unlock()
	if c, ok := s.conns[id]; ok {
		c.greeted = true
		s.queue(c, link.Encode(m))
	}
}

func (s *server) broadcast(m link.Message) {
	data := link.Encode(m)
	s.mu.Lock()
	defer s.mu.Unlock()
	for _, c := range s.conns {
		if c.greeted {
			s.queue(c, data)
		}
	}
}

func (s *server) queue(c *client, data []byte) {
	select {
	case c.out <- data:
	default:
		c.hangUp()
	}
}

func (s *server) hangUp(id int) {
	s.mu.Lock()
	defer s.mu.Unlock()
	if c, ok := s.conns[id]; ok {
		c.hangUp()
	}
}

// count returns how many connections are open, and the newest one's number.
func (s *server) count() (open, newest int) {
	s.mu.Lock()
	defer s.mu.Unlock()
	return len(s.conns), s.next
}

func (s *server) close() {
	s.listener.Close() // this also removes the socket file
	s.mu.Lock()
	defer s.mu.Unlock()
	for _, c := range s.conns {
		c.hangUp()
	}
}
