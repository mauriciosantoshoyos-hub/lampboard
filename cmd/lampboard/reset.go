package main

import (
	"os"
	"os/exec"
)

// reset puts the default pads and settings in place of yours, and has the Daemon
// use them. The Editor's program does the first part, since it knows which apps
// are installed and how to write the files, and asks before it starts.
func reset(p place, options []string) (string, bool) {
	program := editorProgram()
	if program == "" {
		return "lampboard-editor isn't installed, and a reset needs it.", false
	}
	command := exec.Command(program, append([]string{"--reset"}, options...)...)
	command.Stdin, command.Stdout, command.Stderr = os.Stdin, os.Stdout, os.Stderr
	if err := command.Run(); err != nil {
		if _, ended := err.(*exec.ExitError); ended {
			return "", false // it has said why
		}
		return "lampboard-editor couldn't be started.", false
	}
	if stopped(p) {
		return "The Daemon isn't running. It uses the new pads when it starts.", true
	}
	if text, ok := reload(p); !ok {
		return "The Daemon doesn't use the new pads yet. " + text, false
	}
	return "The controller has the new pads now.", true
}
