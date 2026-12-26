// Package link holds the messages that the Daemon and the Editor exchange: one
// JSON object per line. This package is pure; the socket lives in the shell.
package link

import (
	"encoding/json"
	"slices"

	"lampboard/internal/config"
	"lampboard/internal/jsondoc"
	"lampboard/internal/layout"
)

// Protocol is the Link version. Both sides must have the same one.
const Protocol = 1

// MaxLine is the longest line either side accepts, not counting the newline.
const MaxLine = 4 << 20

// Request names.
const (
	GetState             = "get_state"
	ReloadConfig         = "reload_config"
	Pause                = "pause"
	Resume               = "resume"
	TestAction           = "test_action"
	RetryHalt            = "retry_halt"
	EnterMappingMode     = "enter_mapping_mode"
	LeaveMappingMode     = "leave_mapping_mode"
	SetMappingLayer      = "set_mapping_layer"
	RequestNotifications = "request_notifications"
	RequestAccessibility = "request_accessibility"
)

var known = map[string]bool{
	GetState: true, ReloadConfig: true, Pause: true, Resume: true, TestAction: true, RetryHalt: true,
	EnterMappingMode: true, LeaveMappingMode: true, SetMappingLayer: true, RequestNotifications: true, RequestAccessibility: true,
}

// Request is one message from the Editor. Action is set for test_action, and
// Layer for set_mapping_layer.
type Request struct {
	Type   string
	ID     string
	Action config.Action
	Layer  config.Layer
}

// Verdict says what to do with a line from the Editor.
type Verdict int

// The verdicts.
const (
	Accept     Verdict = iota
	Ignore             // an unknown message with no id
	Close              // bad JSON, or a known request with no id
	BadRequest         // a known request with missing or bad fields
	Unknown            // an unknown request that has an id
)

// Hello is the first message on every connection.
type Hello struct {
	Type     string `json:"type"`
	Protocol int    `json:"protocol"`
}

// Cause is one reason the Status Light isn't green.
type Cause struct {
	Code      string `json:"code"`
	ErrorKind string `json:"error_kind,omitempty"`
	Reason    string `json:"reason,omitempty"`
}

// State is everything the Editor shows about the Daemon.
type State struct {
	Type          string         `json:"type"`
	ID            string         `json:"id,omitempty"`
	Paused        bool           `json:"paused"`
	MIDIMode      bool           `json:"midi_mode"`
	Locked        bool           `json:"locked"`
	Halted        bool           `json:"halted"`
	MappingMode   bool           `json:"mapping_mode"`
	Controller    string         `json:"controller"`
	Permission    string         `json:"permission"`
	ActiveLayer   config.LayerID `json:"active_layer"`
	StatusText    string         `json:"status_text"`
	Causes        []Cause        `json:"causes"`
	LockDetection string         `json:"lock_detection"`
	StartedBy     string         `json:"started_by"`
	Notifications string         `json:"notifications"`
}

// ConfigResult answers a reload.
type ConfigResult struct {
	Type     string   `json:"type"`
	ID       string   `json:"id,omitempty"`
	Accepted bool     `json:"accepted"`
	Reason   string   `json:"reason,omitempty"`
	Deferred bool     `json:"deferred,omitempty"`
	Problems []string `json:"problems,omitempty"` // mistakes in files that are used all the same
}

// Result is a test_result or a command_result.
type Result struct {
	Type      string `json:"type"`
	ID        string `json:"id"`
	OK        bool   `json:"ok"`
	ErrorKind string `json:"error_kind,omitempty"`
}

// ControlEvent tells the Editor which Control was used in Mapping Mode.
type ControlEvent struct {
	Type      string           `json:"type"`
	ControlID layout.ControlID `json:"control_id"`
	Kind      string           `json:"kind"`
	Value     int              `json:"value"`
}

// Show asks the Editor to come to the front. Target is "editor" for only that, or
// "held_key_notice" to open that switch.
type Show struct {
	Type   string `json:"type"`
	Target string `json:"target"`
}

// Message is anything the Daemon sends.
type Message interface{ message() }

func (Hello) message()        {}
func (State) message()        {}
func (ConfigResult) message() {}
func (Result) message()       {}
func (ControlEvent) message() {}
func (Show) message()         {}

// NewResult builds the reply to a request. kind is empty when it worked.
func NewResult(messageType, id, kind string) Result {
	return Result{Type: messageType, ID: id, OK: kind == "", ErrorKind: kind}
}

// Encode returns a message as one line, newline included.
func Encode(m Message) []byte {
	line, err := json.Marshal(m)
	if err != nil {
		panic("link: message can't be encoded") // every Message is plain data, so this is a bug
	}
	return append(line, '\n')
}

// ParseRequest reads one line from the Editor. The Request always carries the
// type and id when they could be read, so a reply can be addressed.
func ParseRequest(line []byte, rules config.Rules) (Request, Verdict) {
	doc, err := jsondoc.Parse(line)
	if err != nil || doc.Kind != jsondoc.Object {
		return Request{}, Close
	}
	kind, _ := doc.Get("type")
	id, _ := doc.Get("id")
	req := Request{Type: kind.Text}
	hasID := id.Kind == jsondoc.String && len(id.Text) >= 1 && len(id.Text) <= 64
	if hasID {
		req.ID = id.Text
	}
	switch {
	case !known[req.Type] && hasID:
		return req, Unknown
	case !known[req.Type]:
		return req, Ignore
	case !hasID:
		return req, Close
	}
	return parseFields(req, doc, rules)
}

func parseFields(req Request, doc jsondoc.Node, rules config.Rules) (Request, Verdict) {
	ok := true
	switch req.Type {
	case TestAction:
		action, _ := doc.Get("action")
		req.Action, ok = config.ParseAction(action, rules)
		ok = ok && !slices.Contains([]config.ActionType{config.Volume, config.Scroll, config.Range}, req.Action.Type)
	case SetMappingLayer:
		layer, _ := doc.Get("layer")
		mappings, _ := doc.Get("mappings")
		if layer.Kind != jsondoc.String {
			return req, BadRequest
		}
		req.Layer, ok = config.ParseLayer(config.LayerID(layer.Text), mappings, rules)
	}
	if !ok {
		return req, BadRequest
	}
	return req, Accept
}

// ReplyType returns the message type that answers a request.
func ReplyType(request string) string {
	switch request {
	case TestAction:
		return "test_result"
	case ReloadConfig:
		return "config_result"
	}
	return "command_result"
}
