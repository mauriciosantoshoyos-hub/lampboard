package linux

import (
	"os"
	"os/exec"
	"testing"

	"lampboard/internal/platform"
)

// TestOnARealSoundServer starts a private PulseAudio with a pretend output.
func TestOnARealSoundServer(t *testing.T) {
	if !installed("pulseaudio") || !installed("pactl") {
		t.Skip("pulseaudio isn't installed")
	}
	dir := t.TempDir()
	if err := os.Chmod(dir, 0o700); err != nil {
		t.Fatal(err)
	}
	t.Setenv("PULSE_SERVER", "unix:"+dir+"/native")
	t.Setenv("PULSE_RUNTIME_PATH", dir)
	t.Setenv("PULSE_STATE_PATH", dir)
	t.Setenv("HOME", dir)
	if got := changeVolume(5); got != platform.Fail("no_audio_output") {
		t.Errorf("with no sound server: %+v", got)
	}
	server := exec.Command("pulseaudio", "-n", "--daemonize=no", "--exit-idle-time=-1", "--use-pid-file=no",
		"-L", "module-null-sink sink_name=speakers", "-L", "module-native-protocol-unix auth-anonymous=1 socket="+dir+"/native")
	if err := server.Start(); err != nil {
		t.Fatal(err)
	}
	defer func() { _ = server.Process.Kill(); _ = server.Wait() }()
	eventually(t, "the sound server", func() bool { _, err := pactl("info"); return err == nil })
	set := func(level string) {
		if _, err := pactl("set-sink-volume", defaultSink, level); err != nil {
			t.Fatal(err)
		}
	}
	level := func() int {
		text, err := pactl("get-sink-volume", defaultSink)
		if err != nil {
			t.Fatal(err)
		}
		n, _ := loudest(text)
		return n
	}
	for _, c := range []struct {
		start       string
		steps, want int
	}{{"50%", 5, 55}, {"98%", 5, 100}, {"130%", 5, 130}, {"130%", -5, 125}, {"3%", -5, 0}} {
		set(c.start)
		if got := changeVolume(c.steps); got != platform.OK || level() != c.want {
			t.Errorf("%s %+d: %+v, now %d%%, want %d%%", c.start, c.steps, got, level(), c.want)
		}
	}
	t.Setenv("PATH", dir)
	if got := changeVolume(5); got != platform.Fail("spawn_failed") {
		t.Errorf("without pactl: %+v", got)
	}
}
