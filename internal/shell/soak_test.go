package shell

import (
	"math/rand"
	"os"
	"runtime"
	"testing"
	"time"

	"lampboard/internal/core"
)

type reading struct {
	goroutines, files int
	memory            uint64
}

func measure(t *testing.T) reading {
	t.Helper()
	runtime.GC()
	var m runtime.MemStats
	runtime.ReadMemStats(&m)
	files, err := os.ReadDir("/proc/self/fd")
	if err != nil {
		t.Skip("needs /proc")
	}
	return reading{runtime.NumGoroutine(), len(files), m.HeapAlloc}
}

// TestSoak presses Controls 10 times a second for as long as LAMPBOARD_SOAK
// says, such as LAMPBOARD_SOAK=24h go test -timeout 0 -run Soak ./internal/shell.
// The first tenth of the time is for settling in, up to 10 minutes.
func TestSoak(t *testing.T) {
	length, err := time.ParseDuration(os.Getenv("LAMPBOARD_SOAK"))
	if err != nil {
		t.Skip("set LAMPBOARD_SOAK to a duration, such as 24h")
	}
	r := newRig(t, goodConfig, `{"schema":1,"log":{"level":"debug","max_file_mb":1,"max_folder_mb":4}}`)
	random := rand.New(rand.NewSource(1))
	settle := time.Now().Add(min(length/10, 10*time.Minute))
	var first reading
	for i, end := 0, time.Now().Add(length); time.Now().Before(end); i++ {
		if first.goroutines == 0 && time.Now().After(settle) {
			first = measure(t)
		}
		r.press(byte(random.Intn(128)))
		switch i % 40 {
		case 0:
			r.fake.Bytes([]byte{0xB0, byte(48 + random.Intn(9)), byte(random.Intn(128))})
		case 13:
			r.save("apc-mini-mk2.json", []string{goodConfig, "{", goodConfig}[random.Intn(3)])
			c := r.dial()
			c.ask(`{"type":"reload_config","id":"r"}`)
			c.Close()
		case 21:
			r.fake.Pulled()
			r.fake.Plugged(1)
		case 34:
			r.fake.Post(core.Focus{Window: uint32(random.Intn(5)), App: "emacs.desktop"})
		}
		r.fake.change(func(f *fake) { f.did = nil })
		time.Sleep(100 * time.Millisecond)
	}
	last := measure(t)
	t.Logf("after settling %+v, at the end %+v", first, last)
	if last.goroutines > first.goroutines+max(first.goroutines/10, 3) || last.files > first.files+max(first.files/10, 3) ||
		last.memory > first.memory+max(first.memory/10, 4<<20) {
		t.Error("something grew by more than 10%")
	}
	r.stop()
}
