package runner

import (
	"context"
	"encoding/json"
	"os"
	"os/exec"
	"path/filepath"
	"strconv"
	"strings"
	"syscall"
	"testing"
	"time"

	"lampboard/internal/platform"
)

func TestResults(t *testing.T) {
	home := t.TempDir()
	r := New(t.TempDir(), home, 5*time.Second)
	for command, want := range map[string]platform.Result{
		"true":       platform.OK,
		"exit 3":     {Kind: "exit_status", Code: 3},
		"kill -9 $$": {Kind: "exit_status", Code: 137},
		`test "$PWD" = "$(cd "` + home + `" && pwd)"`: platform.OK,
		"cat; echo out; echo err >&2":                 platform.OK, // input is /dev/null, so cat ends at once
	} {
		if got := r.Run(context.Background(), command); got != want {
			t.Errorf("%s: got %+v, want %+v", command, got, want)
		}
	}
	if data, err := os.ReadFile(r.file); err != nil || string(data) != "[]" {
		t.Errorf("commands.json should be empty again: %s %v", data, err)
	}
}

func alive(t *testing.T, file string) bool {
	t.Helper()
	data, err := os.ReadFile(file)
	if err != nil {
		t.Fatal(err)
	}
	return startTime(must(strconv.Atoi(strings.TrimSpace(string(data))))) != ""
}

func must(n int, err error) int {
	if err != nil {
		panic(err)
	}
	return n
}

func TestTimeoutKillsTheWholeGroup(t *testing.T) {
	r := New(t.TempDir(), t.TempDir(), 300*time.Millisecond)
	file := filepath.Join(t.TempDir(), "pid")
	// The child ignores SIGTERM, so it takes the SIGKILL.
	began := time.Now()
	got := r.Run(context.Background(), `(trap "" TERM; sh -c 'echo $$ > `+file+`; while :; do sleep 0.1; done') & wait`)
	if got.Kind != "timeout" {
		t.Fatalf("%+v", got)
	}
	if took := time.Since(began); took > 4*time.Second {
		t.Fatalf("took %v", took)
	}
	time.Sleep(100 * time.Millisecond)
	if alive(t, file) {
		t.Fatal("a grandchild survived")
	}
}

func TestStoppingTheDaemonStopsCommands(t *testing.T) {
	r := New(t.TempDir(), t.TempDir(), time.Minute)
	ctx, cancel := context.WithCancel(context.Background())
	time.AfterFunc(200*time.Millisecond, cancel)
	began := time.Now()
	r.Run(ctx, "sleep 30")
	if time.Since(began) > 2*time.Second {
		t.Fatal("should stop at once")
	}
}

func TestCleanUpAfterACrash(t *testing.T) {
	folder := t.TempDir()
	file := filepath.Join(folder, "pid")
	start := func(script string) *exec.Cmd {
		cmd := exec.Command("/bin/sh", "-c", script)
		cmd.Env = append(os.Environ(), marker+"=1")
		cmd.SysProcAttr = &syscall.SysProcAttr{Setpgid: true}
		if err := cmd.Start(); err != nil {
			t.Fatal(err)
		}
		time.Sleep(200 * time.Millisecond)
		return cmd
	}
	save := func(c record) {
		data, err := json.Marshal([]record{c})
		if err != nil {
			t.Fatal(err)
		}
		if err := os.WriteFile(filepath.Join(folder, "commands.json"), data, 0o600); err != nil {
			t.Fatal(err)
		}
	}
	child := `sh -c 'echo $$ > ` + file + `; exec sleep 30' & `

	whole := start(child + "wait")
	save(record{PGID: whole.Process.Pid, StartTime: startTime(whole.Process.Pid)})
	New(folder, folder, time.Minute).CleanUp()
	_ = whole.Wait()
	if alive(t, file) {
		t.Fatal("the grandchild should be gone")
	}

	orphan := start(child)
	save(record{PGID: orphan.Process.Pid, StartTime: "1"})
	_ = orphan.Wait()
	New(folder, folder, time.Minute).CleanUp()
	if alive(t, file) {
		t.Fatal("a group whose first process is gone should be found by its marker")
	}

	stranger := start("exec sleep 30")
	save(record{PGID: stranger.Process.Pid, StartTime: "1"})
	New(folder, folder, time.Minute).CleanUp()
	if startTime(stranger.Process.Pid) == "" {
		t.Fatal("a reused process ID must be left alone")
	}
	_ = stranger.Process.Kill()
	_ = stranger.Wait()
}
