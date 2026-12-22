package audio

import "testing"

const list = `Sink #1
	State: RUNNING
	Name: speakers
	Description: Built-in Audio
	Mute: no
	Volume: front-left: 32768 /  50% / -18.06 dB
	Properties:
		device.description = "Mute: yes"

Sink #7
	Name: bluez_output.11_22_33_44_55_66.1
	Mute: yes
`

func TestOutputs(t *testing.T) {
	o := ParseOutputs(list, "speakers\n")
	for saved, want := range map[string]string{
		"":         "speakers",
		"speakers": "speakers",
		"speaker":  "",
		"bluez_sink.11_22_33_44_55_66.handsfree_head_unit": "bluez_output.11_22_33_44_55_66.1",
		"bluez_output.11:22:33:44:55:66":                   "bluez_output.11_22_33_44_55_66.1",
		"bluez_output.99_22_33_44_55_66.1":                 "",
	} {
		got, ok := o.Find(saved)
		if got != want || ok != (want != "") {
			t.Errorf("%q: got %q %v, want %q", saved, got, ok, want)
		}
		if o.IsMuted(saved) != (want != "" && want != "speakers") {
			t.Errorf("%q: muted %v", saved, o.IsMuted(saved))
		}
	}
	if !o.Equal(ParseOutputs(list, "speakers")) || o.Equal(ParseOutputs(list, "x")) || o.Equal(Outputs{Default: "speakers"}) {
		t.Error("Equal is wrong")
	}
	if none := (Outputs{}); none.IsMuted("") || none.IsMuted("speakers") {
		t.Error("nothing is muted before the first look")
	}
}
