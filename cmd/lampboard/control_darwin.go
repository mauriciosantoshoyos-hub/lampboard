package main

import "syscall"

// peerPID returns the process at the other end of a Unix socket.
func peerPID(fd int) (int, error) {
	const solLocal, localPeerPID = 0, 2 // from sys/un.h
	return syscall.GetsockoptInt(fd, solLocal, localPeerPID)
}

// launch opens the app, which is the Daemon. It returns what went wrong, or "".
func launch(string) string {
	if !works("/usr/bin/open", "-b", "io.github.lampboard") {
		return "Lampboard.app couldn't be opened."
	}
	return ""
}

// editorProgram returns the Editor's program inside the app that this command is
// part of, or "".
func editorProgram() string {
	return findProgram("../Helpers/Lampboard Editor.app/Contents/MacOS/Lampboard Editor")
}
