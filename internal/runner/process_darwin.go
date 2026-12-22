package runner

import (
	"os/exec"
	"strconv"
	"strings"
	"syscall"
)

func groupAttributes() *syscall.SysProcAttr { return &syscall.SysProcAttr{Setpgid: true} }

// startTime returns when a process started, or "" if it's gone.
func startTime(pid int) string {
	out, err := exec.Command("/bin/ps", "-o", "lstart=", "-p", strconv.Itoa(pid)).Output()
	if err != nil {
		return ""
	}
	return strings.TrimSpace(string(out))
}

// groupMarked reports whether the group is Lampboard's when its first process is
// gone. The Mac has no way to tell without reading another process's environment,
// so the group is left alone.
func groupMarked(int) bool { return false }

func groupAlive(pgid int) bool { return syscall.Kill(-pgid, 0) == nil }
