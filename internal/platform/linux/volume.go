package linux

import (
	"errors"
	"fmt"
	"os"
	"os/exec"
	"regexp"
	"slices"
	"strconv"
	"strings"

	"lampboard/internal/logs"
	"lampboard/internal/platform"
)

const defaultSink = "@DEFAULT_SINK@"

var percentage = regexp.MustCompile(`(\d+)%`)

// loudest returns the highest channel volume in pactl's answer, in percent. ok
// is false if it lists none, which means the output has no volume control.
func loudest(text string) (percent int, ok bool) {
	for _, m := range percentage.FindAllStringSubmatch(text, -1) {
		n, err := strconv.Atoi(m[1])
		if err != nil {
			continue
		}
		percent, ok = max(percent, n), true
	}
	return percent, ok
}

// volumeChange returns how far to move the volume: never past 0% or 100%, and
// never up from a volume that's already above 100%.
func volumeChange(now, steps int) int {
	if steps > 0 {
		return min(steps, max(100-now, 0))
	}
	return max(steps, -now)
}

func pactl(args ...string) (string, error) {
	cmd := exec.Command("pactl", args...)
	cmd.Env = append(os.Environ(), "LC_ALL=C")
	out, err := cmd.Output()
	return string(out), err
}

// bluetooth matches the name of a Bluetooth output. The rest of the name changes
// with the sound server and with what the headset is used for, such as a call.
var bluetooth = regexp.MustCompile(`^bluez_(?:sink|output)\.([0-9A-Fa-f]{2}(?:[_:][0-9A-Fa-f]{2}){5})`)

// findOutput returns the output that a saved name means now. ok is false if it
// isn't connected.
func findOutput(saved string, connected []string) (name string, ok bool) {
	if slices.Contains(connected, saved) {
		return saved, true
	}
	address := func(name string) string {
		if found := bluetooth.FindStringSubmatch(name); found != nil {
			return strings.ToUpper(strings.ReplaceAll(found[1], ":", "_"))
		}
		return ""
	}
	want := address(saved)
	for _, each := range connected {
		if want != "" && address(each) == want {
			return each, true
		}
	}
	return "", false
}

// outputs returns the names in pactl's short list of outputs.
func outputs(list string) []string {
	var names []string
	for _, line := range strings.Split(list, "\n") {
		if parts := strings.Split(line, "\t"); len(parts) > 1 {
			names = append(names, parts[1])
		}
	}
	return names
}

// output returns what pactl calls the output to change: the default one, or the
// one with the saved name.
func output(device string) (sink string, problem platform.Result) {
	if device == "" {
		sink, err := pactl("get-default-sink")
		if err != nil {
			return "", volumeError(err)
		}
		if noSink.MatchString(sink) {
			return "", platform.Fail("no_audio_output")
		}
		return defaultSink, platform.OK
	}
	list, err := pactl("list", "short", "sinks")
	if err != nil {
		return "", volumeError(err)
	}
	if sink, ok := findOutput(device, outputs(list)); ok {
		return sink, platform.OK
	}
	return "", platform.Fail("output_not_found")
}

// changeVolume moves an output's volume. It changes every channel by the same
// amount, so the left and right balance stays, and mute isn't touched.
func changeVolume(device string, steps int) platform.Result {
	sink, problem := output(device)
	if problem != platform.OK {
		return problem
	}
	text, err := pactl("get-sink-volume", sink)
	if err != nil {
		return volumeError(err)
	}
	now, ok := loudest(text)
	if !ok {
		return platform.Fail("no_volume_control")
	}
	change := volumeChange(now, steps)
	if change == 0 {
		return platform.OK
	}
	if _, err := pactl("set-sink-volume", sink, fmt.Sprintf("%+d%%", change)); err != nil {
		return platform.Fail("no_volume_control")
	}
	return platform.OK
}

// noSink matches what pactl prints when there's nothing to play through. The
// sound server makes up auto_null when no device is there.
var noSink = regexp.MustCompile(`^\s*(auto_null|@DEFAULT_SINK@|n/a)?\s*$`)

func volumeError(err error) platform.Result {
	var exit *exec.ExitError
	switch {
	case errors.Is(err, exec.ErrNotFound):
		return platform.Fail("spawn_failed")
	case errors.As(err, &exit):
		return platform.Fail("no_audio_output")
	}
	return platform.Fail(logs.ErrorKind(err))
}
