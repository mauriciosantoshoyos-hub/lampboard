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
	if got := changeVolume("", 5); got != platform.Fail("no_audio_output") {
		t.Errorf("with no sound server: %+v", got)
	}
	server := exec.Command("pulseaudio", "-n", "--daemonize=no", "--exit-idle-time=-1", "--use-pid-file=no",
		"-L", "module-null-sink sink_name=speakers",
		"-L", "module-null-sink sink_name=bluez_sink.AA_BB_CC_DD_EE_FF.a2dp_sink", "-L", "module-native-protocol-unix auth-anonymous=1 socket="+dir+"/native")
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
	level := func(sink string) int {
		text, err := pactl("get-sink-volume", sink)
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
		if got := changeVolume("", c.steps); got != platform.OK || level(defaultSink) != c.want {
			t.Errorf("%s %+d: %+v, now %d%%, want %d%%", c.start, c.steps, got, level(defaultSink), c.want)
		}
	}
	// One output can be changed by itself, and a headset is found again under another name.
	const headset = "bluez_sink.AA_BB_CC_DD_EE_FF.a2dp_sink"
	if _, err := pactl("set-default-sink", "speakers"); err != nil {
		t.Fatal(err)
	}
	set("50%")
	if _, err := pactl("set-sink-volume", headset, "30%"); err != nil {
		t.Fatal(err)
	}
	for i, saved := range []string{headset, "bluez_output.AA_BB_CC_DD_EE_FF.1"} {
		if got := changeVolume(saved, 5); got != platform.OK || level(headset) != 35+5*i || level("speakers") != 50 {
			t.Errorf("%s: %+v, now %d%%, and the speakers %d%%", saved, got, level(headset), level("speakers"))
		}
	}
	if got := changeVolume("gone", 5); got != platform.Fail("output_not_found") {
		t.Errorf("an output that isn't there: %+v", got)
	}
	t.Setenv("PATH", dir)
	if got := changeVolume("", 5); got != platform.Fail("spawn_failed") {
		t.Errorf("without pactl: %+v", got)
	}
}

func TestFindOutput(t *testing.T) {
	connected := outputs("0\tspeakers\tmodule-x\ts16le 2ch 48000Hz\tRUNNING\n7\tbluez_output.11_22_33_44_55_66.1\tPipeWire\tx\tIDLE\n")
	for saved, want := range map[string]string{
		"speakers": "speakers",
		"bluez_sink.11_22_33_44_55_66.handsfree_head_unit": "bluez_output.11_22_33_44_55_66.1",
		"bluez_output.11:22:33:44:55:66":                   "bluez_output.11_22_33_44_55_66.1",
		"bluez_output.99_22_33_44_55_66.1":                 "",
		"speaker":                                          "",
	} {
		if got, ok := findOutput(saved, connected); got != want || ok != (want != "") {
			t.Errorf("%s: got %q %v, want %q", saved, got, ok, want)
		}
	}
}
