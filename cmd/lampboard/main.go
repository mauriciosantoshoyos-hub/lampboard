// Command lampboard has one job for now: "lampboard reload" asks the Daemon to
// read the Config and the Settings file again, and prints how that went.
package main

import (
	"bufio"
	"encoding/json"
	"fmt"
	"net"
	"os"
	"runtime"
	"time"

	"lampboard/internal/link"
	"lampboard/internal/paths"
)

const patience = 10 * time.Second

func main() {
	if len(os.Args) != 2 || os.Args[1] != "reload" {
		fmt.Fprintln(os.Stderr, "usage: lampboard reload")
		os.Exit(2)
	}
	home, err := os.UserHomeDir()
	if err != nil {
		fmt.Fprintln(os.Stderr, "There's no home folder.")
		os.Exit(1)
	}
	message, ok := reload(paths.For(runtime.GOOS == "darwin", home, os.Getuid(), os.Getenv).Socket())
	fmt.Println(message)
	if !ok {
		os.Exit(1)
	}
}

// reload sends one reload request and returns the result in words.
func reload(socket string) (message string, ok bool) {
	conn, err := net.Dial("unix", socket)
	if err != nil {
		return "The Daemon isn't running.", false
	}
	defer conn.Close()
	if conn.SetDeadline(time.Now().Add(patience)) != nil {
		return "The Daemon isn't answering.", false
	}
	if _, err := fmt.Fprintln(conn, `{"type":"reload_config","id":"reload"}`); err != nil {
		return "The Daemon isn't answering.", false
	}
	lines := bufio.NewReader(conn)
	for {
		line, err := lines.ReadBytes('\n')
		if err != nil {
			return "The Daemon isn't answering.", false
		}
		if text, done, ok := answer(line); done {
			return text, ok
		}
	}
}

// answer reads one line from the Daemon. done is false if it isn't the result.
func answer(line []byte) (text string, done, ok bool) {
	var hello link.Hello
	if json.Unmarshal(line, &hello) == nil && hello.Type == "hello" && hello.Protocol != link.Protocol {
		return fmt.Sprintf("Daemon protocol %d, lampboard protocol %d: update both to the same version.", hello.Protocol, link.Protocol), true, false
	}
	var result link.ConfigResult
	if json.Unmarshal(line, &result) != nil || result.Type != "config_result" || result.ID != "reload" {
		return "", false, false
	}
	switch {
	case !result.Accepted:
		return "Rejected: " + result.Reason, true, false
	case result.Deferred:
		return "Accepted. It applies once Lampboard is no longer halted.", true, true
	}
	return "Accepted.", true, true
}
