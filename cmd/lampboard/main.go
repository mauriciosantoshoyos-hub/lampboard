// Command lampboard controls the Daemon from a terminal: start, stop, restart,
// status, reload after editing a file by hand, reset to start over, and doctor to
// find out what's wrong.
package main

import (
	"fmt"
	"os"
	"runtime"

	"lampboard/internal/paths"
)

const usage = `usage: lampboard <command>

  start     start the Daemon in the background
  stop      stop it
  restart   stop it and start it again, such as after an update
  status    say how it's doing
  doctor    check everything, from the controller's plug to its lights
  reload    make it read your files again, after you edit them by hand
  reset     start over with the default pads and settings. It asks first, and
            keeps a backup. Add --pads-only to keep your settings, or --yes to
            skip the question

To set up the controller, run lampboard-editor.
`

// commands returns what each command does. Each returns what to print, and
// whether it worked.
func commands() map[string]func(place) (string, bool) {
	return map[string]func(place) (string, bool){
		"start": start, "stop": stop, "restart": restart, "status": status, "reload": reload, "doctor": doctor,
	}
}

// pick returns what the words after "lampboard" ask for, or nil if they make no
// sense.
func pick(words []string) func(place) (string, bool) {
	switch {
	case len(words) == 1 && words[0] != "reset":
		return commands()[words[0]]
	case len(words) == 0 || words[0] != "reset":
		return nil
	}
	for _, word := range words[1:] {
		if word != "--yes" && word != "--pads-only" {
			return nil
		}
	}
	return func(p place) (string, bool) { return reset(p, words[1:]) }
}

func main() {
	if len(os.Args) == 2 && (os.Args[1] == "help" || os.Args[1] == "--help" || os.Args[1] == "-h") {
		fmt.Print(usage)
		return
	}
	command := pick(os.Args[1:])
	if command == nil {
		fmt.Fprint(os.Stderr, usage)
		os.Exit(2)
	}
	home, err := os.UserHomeDir()
	if err != nil {
		fmt.Fprintln(os.Stderr, "There's no home folder.")
		os.Exit(1)
	}
	message, ok := command(place{paths.For(runtime.GOOS == "darwin", home, os.Getuid(), os.Getenv), findProgram("lampboard-daemon")})
	if message != "" {
		fmt.Println(message)
	}
	if !ok {
		os.Exit(1)
	}
}
