package main

import (
	"bufio"
	"encoding/json"
	"fmt"
	"net"
	"strings"
	"time"

	"lampboard/internal/link"
)

const patience = 10 * time.Second

const (
	notRunning   = "The Daemon isn't running."
	notAnswering = "The Daemon isn't answering."
)

// ask sends the Daemon one request and gives answer every line that comes back,
// until it says it's done. It returns answer's words, or what went wrong.
func ask(socket, request string, answer func(line []byte) (text string, done, ok bool)) (text string, ok bool) {
	conn, err := net.Dial("unix", socket)
	if err != nil {
		return notRunning, false
	}
	defer conn.Close()
	if conn.SetDeadline(time.Now().Add(patience)) != nil {
		return notAnswering, false
	}
	if _, err := fmt.Fprintf(conn, "{\"type\":%q,\"id\":%q}\n", request, request); err != nil {
		return notAnswering, false
	}
	lines := bufio.NewReader(conn)
	for {
		line, err := lines.ReadBytes('\n')
		if err != nil {
			return notAnswering, false
		}
		var hello link.Hello
		if json.Unmarshal(line, &hello) == nil && hello.Type == "hello" && hello.Protocol != link.Protocol {
			return fmt.Sprintf("Daemon protocol %d, lampboard protocol %d: run lampboard restart.", hello.Protocol, link.Protocol), false
		}
		if text, done, ok := answer(line); done {
			return text, ok
		}
	}
}

// reload has the Daemon read the Config and the Settings file again.
func reload(p place) (string, bool) {
	return ask(p.Socket(), link.ReloadConfig, func(line []byte) (string, bool, bool) {
		var result link.ConfigResult
		if json.Unmarshal(line, &result) != nil || result.Type != "config_result" || result.ID != link.ReloadConfig {
			return "", false, false
		}
		switch {
		case !result.Accepted:
			return "Rejected: " + result.Reason, true, false
		case result.Deferred:
			return "Accepted. It applies once Lampboard is no longer halted.", true, true
		case len(result.Problems) > 0:
			return "Accepted, but there are mistakes. The Pads they're about are red:\n  " + strings.Join(result.Problems, "\n  "), true, true
		}
		return "Accepted.", true, true
	})
}

// status returns the words the Status Light shows. It's ok if the Daemon answered.
func status(p place) (string, bool) {
	text, _, ok := state(p)
	return text, ok
}

// state returns the Daemon's status in words, and whether all is well.
func state(p place) (text string, healthy, ok bool) {
	text, ok = ask(p.Socket(), link.GetState, func(line []byte) (string, bool, bool) {
		var s link.State
		if json.Unmarshal(line, &s) != nil || s.Type != "state" || s.ID != link.GetState {
			return "", false, false
		}
		healthy = len(s.Causes) == 0
		return s.StatusText, true, true
	})
	return text, healthy, ok
}
