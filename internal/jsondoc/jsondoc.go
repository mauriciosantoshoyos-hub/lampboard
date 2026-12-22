// Package jsondoc parses JSON into a tree that keeps the order of fields and
// the exact text of numbers. Validation needs both: problems are reported in
// file order, and 1.0 must not pass for the whole number 1.
package jsondoc

import (
	"bytes"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"strings"
	"unicode/utf8"
)

// Kind says which sort of JSON value a Node holds.
type Kind int

// The JSON value kinds.
const (
	Null Kind = iota
	Bool
	Number
	String
	Array
	Object
)

// Field is one name and value in an object.
type Field struct {
	Name  string
	Value Node
}

// Node is one JSON value. Index is its place in the file, counted from the top,
// so sorting problems by Index puts them in reading order.
type Node struct {
	Kind   Kind
	Index  int
	Text   string // the string's value, or the number exactly as written
	Truth  bool
	Items  []Node
	Fields []Field
}

// SyntaxError says where a file stops being JSON. It never carries file content.
type SyntaxError struct{ Line, Column int }

// Error returns the wording the spec gives for a file that won't parse.
func (e SyntaxError) Error() string {
	return fmt.Sprintf("invalid JSON at line %d, column %d", e.Line, e.Column)
}

// Get returns the named field's value, and whether the object has it.
func (n Node) Get(name string) (Node, bool) {
	for _, f := range n.Fields {
		if f.Name == name {
			return f.Value, true
		}
	}
	return Node{}, false
}

// WholeNumber returns the value of a number written without a fraction or exponent.
func (n Node) WholeNumber() (int64, bool) {
	if n.Kind != Number || strings.ContainsAny(n.Text, ".eE") {
		return 0, false
	}
	v, err := json.Number(n.Text).Int64()
	return v, err == nil
}

// Parse reads one JSON value. The error, if any, is a SyntaxError.
func Parse(data []byte) (Node, error) {
	if at := firstBadUTF8(data); at >= 0 {
		return Node{}, position(data, int64(at)+1)
	}
	var probe json.RawMessage
	if err := json.Unmarshal(data, &probe); err != nil {
		var syntax *json.SyntaxError
		if errors.As(err, &syntax) {
			return Node{}, position(data, syntax.Offset)
		}
		return Node{}, position(data, int64(len(data)))
	}
	decoder := json.NewDecoder(bytes.NewReader(data))
	decoder.UseNumber()
	next := 0
	node, err := readValue(decoder, &next)
	if err != nil {
		return Node{}, position(data, decoder.InputOffset())
	}
	return node, nil
}

// readValue reads the next value. next is the running Index counter; it is the
// one local accumulator shared by the recursion.
func readValue(decoder *json.Decoder, next *int) (Node, error) {
	token, err := decoder.Token()
	if err != nil {
		return Node{}, err
	}
	node := Node{Index: *next}
	*next++
	switch v := token.(type) {
	case nil:
		node.Kind = Null
	case bool:
		node.Kind, node.Truth = Bool, v
	case json.Number:
		node.Kind, node.Text = Number, v.String()
	case string:
		node.Kind, node.Text = String, v
	case json.Delim:
		if v == '[' {
			return readArray(decoder, next, node)
		}
		return readObject(decoder, next, node)
	}
	return node, nil
}

func readArray(decoder *json.Decoder, next *int, node Node) (Node, error) {
	node.Kind = Array
	for decoder.More() {
		item, err := readValue(decoder, next)
		if err != nil {
			return Node{}, err
		}
		node.Items = append(node.Items, item)
	}
	_, err := decoder.Token()
	return node, err
}

func readObject(decoder *json.Decoder, next *int, node Node) (Node, error) {
	node.Kind = Object
	for decoder.More() {
		name, err := decoder.Token()
		if err != nil {
			return Node{}, err
		}
		text, ok := name.(string)
		if !ok {
			return Node{}, io.ErrUnexpectedEOF
		}
		value, err := readValue(decoder, next)
		if err != nil {
			return Node{}, err
		}
		node.Fields = append(node.Fields, Field{Name: text, Value: value})
	}
	_, err := decoder.Token()
	return node, err
}

// firstBadUTF8 returns the offset of the first byte that isn't UTF-8, or -1.
func firstBadUTF8(data []byte) int {
	for at := 0; at < len(data); {
		r, size := utf8.DecodeRune(data[at:])
		if r == utf8.RuneError && size == 1 {
			return at
		}
		at += size
	}
	return -1
}

// position turns a byte offset (the count of bytes read) into a line and column.
func position(data []byte, offset int64) SyntaxError {
	at := min(max(int(offset)-1, 0), len(data))
	before := data[:at]
	line := 1 + bytes.Count(before, []byte("\n"))
	column := at - bytes.LastIndexByte(before, '\n')
	return SyntaxError{Line: line, Column: column}
}
