package runner

import (
	"bytes"
	"os"
	"strconv"
	"strings"
	"syscall"
)

func groupAttributes() *syscall.SysProcAttr {
	return &syscall.SysProcAttr{Setpgid: true, Pdeathsig: syscall.SIGTERM}
}

// statFields returns the fields of /proc/<pid>/stat that follow the program
// name, which is in brackets and can hold spaces. nil means there's no such process.
func statFields(pid string) []string {
	data, err := os.ReadFile("/proc/" + pid + "/stat")
	if err != nil {
		return nil
	}
	return strings.Fields(string(data[bytes.LastIndexByte(data, ')')+1:]))
}

// startTime returns when a process started, in clock ticks since boot, or "" if
// it's gone.
func startTime(pid int) string {
	fields := statFields(strconv.Itoa(pid))
	if len(fields) < 20 || fields[0] == "Z" {
		return ""
	}
	return fields[19]
}

// members returns the process IDs in a group, leaving out zombies: they've
// stopped already, and only their parent can clear them away.
func members(pgid int) []string {
	entries, err := os.ReadDir("/proc")
	if err != nil {
		return nil
	}
	var out []string
	for _, e := range entries {
		if fields := statFields(e.Name()); len(fields) > 2 && fields[0] != "Z" && fields[2] == strconv.Itoa(pgid) {
			out = append(out, e.Name())
		}
	}
	return out
}

func groupAlive(pgid int) bool { return syscall.Kill(-pgid, 0) == nil && len(members(pgid)) > 0 }

// groupMarked reports whether any process in the group was started by Lampboard.
func groupMarked(pgid int) bool {
	for _, pid := range members(pgid) {
		environment, err := os.ReadFile("/proc/" + pid + "/environ")
		if err == nil && bytes.Contains(append([]byte{0}, environment...), []byte("\x00"+marker+"=1")) {
			return true
		}
	}
	return false
}
