// Command lampboard controls the Daemon from a terminal: start, stop, restart,
// status, reload after editing a file by hand, and doctor to find out what's wrong.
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

To set up the controller, run lampboard-editor.
`

// commands returns what each command does. Each returns what to print, and
// whether it worked.
func commands() map[string]func(place) (string, bool) {
	return map[string]func(place) (string, bool){
		"start": start, "stop": stop, "restart": restart, "status": status, "reload": reload, "doctor": doctor,
	}
}

func main() {
	if len(os.Args) == 2 && (os.Args[1] == "help" || os.Args[1] == "--help" || os.Args[1] == "-h") {
		fmt.Print(usage)
		return
	}
	var command func(place) (string, bool)
	if len(os.Args) == 2 {
		command = commands()[os.Args[1]]
	}
	if command == nil {
		fmt.Fprint(os.Stderr, usage)
		os.Exit(2)
	}
	home, err := os.UserHomeDir()
	if err != nil {
		fmt.Fprintln(os.Stderr, "There's no home folder.")
		os.Exit(1)
	}
	message, ok := command(place{paths.For(runtime.GOOS == "darwin", home, os.Getuid(), os.Getenv), findDaemon()})
	fmt.Println(message)
	if !ok {
		os.Exit(1)
	}
}
