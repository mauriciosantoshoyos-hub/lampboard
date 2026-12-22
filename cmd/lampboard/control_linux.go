package main

import (
	"os"
	"os/exec"
	"syscall"
)

// peerPID returns the process at the other end of a Unix socket.
func peerPID(fd int) (int, error) {
	peer, err := syscall.GetsockoptUcred(fd, syscall.SOL_SOCKET, syscall.SO_PEERCRED)
	if err != nil {
		return 0, err
	}
	return int(peer.Pid), nil
}

// launch starts the Daemon in its own session, so closing the terminal doesn't
// stop it. It returns what went wrong, or "".
func launch(daemon string) string {
	if daemon == "" {
		return "lampboard-daemon isn't installed."
	}
	command := exec.Command(daemon)
	command.Dir = "/"
	command.SysProcAttr = &syscall.SysProcAttr{Setsid: true}
	if command.Start() != nil {
		return "The Daemon couldn't be started."
	}
	return ""
}

// editorProgram returns the Editor's program, or "": the one LAMPBOARD_EDITOR
// names, or the one that was installed with this command.
func editorProgram() string {
	if named := os.Getenv("LAMPBOARD_EDITOR"); named != "" {
		return named
	}
	return findProgram("lampboard-editor")
}
