// Package schema checks a JSON file against the JSON Schemas in shared/schema.
//
// It implements the part of JSON Schema that those files use, plus a few "x-"
// keywords for rules that JSON Schema can't express: lengths in bytes, key
// combos, and picking a variant by its "type" field. The Editor has the same
// checker in Python, and both run on the samples in shared/samples.
package schema

import (
	"encoding/json"
	"fmt"
	"io/fs"
	"maps"
	"path"
	"regexp"
	"slices"
	"strings"

	"lampboard/internal/jsondoc"
	"lampboard/internal/keys"
)

// Schema is one schema, or one part of a schema.
type Schema struct {
	Ref                  string             `json:"$ref"`
	Defs                 map[string]*Schema `json:"$defs"`
	Type                 string             `json:"type"`
	Const                json.RawMessage    `json:"const"`
	Enum                 []string           `json:"enum"`
	Required             []string           `json:"required"`
	Properties           map[string]*Schema `json:"properties"`
	AdditionalProperties additional         `json:"additionalProperties"`
	MinProperties        *int               `json:"minProperties"`
	MaxProperties        *int               `json:"maxProperties"`
	Items                *Schema            `json:"items"`
	MinItems             int                `json:"minItems"`
	MinLength            int                `json:"minLength"`
	Minimum              *int64             `json:"minimum"`
	Maximum              *int64             `json:"maximum"`
	Pattern              string             `json:"pattern"`
	OneOf                []*Schema          `json:"oneOf"`
	PatternMessage       string             `json:"x-patternMessage"`
	MaxBytes             int                `json:"x-maxBytes"`
	MaxKeyBytes          int                `json:"x-maxKeyBytes"`
	Keys                 bool               `json:"x-keys"`
	Tag                  string             `json:"x-tag"`
}

// additional is additionalProperties, which is either false or a schema.
type additional struct {
	Forbidden bool
	Schema    *Schema
}

// UnmarshalJSON reads either form of additionalProperties.
func (a *additional) UnmarshalJSON(data []byte) error {
	if string(data) == "false" {
		a.Forbidden = true
		return nil
	}
	return json.Unmarshal(data, &a.Schema)
}

// Problem is one broken rule: where it is, and which rule. It never holds the value.
type Problem struct {
	Index int    // the place in the file, for sorting
	Path  string // a JSON pointer
	Rule  string
}

// String returns the problem as the spec words it: "/path: rule".
func (p Problem) String() string { return p.Path + ": " + p.Rule }

// Checker holds one parsed schema file and what's needed to check against it.
type Checker struct {
	root     *Schema
	named    map[string]*Schema // every definition, by its full reference
	table    keys.Table
	patterns map[string]*regexp.Regexp
}

// Load reads a schema file such as "schema/config.v1.schema.json".
func Load(files fs.FS, name string, table keys.Table) (Checker, error) {
	data, err := fs.ReadFile(files, name)
	if err != nil {
		return Checker{}, fmt.Errorf("read schema: %w", err)
	}
	root := &Schema{}
	if err := json.Unmarshal(data, root); err != nil {
		return Checker{}, fmt.Errorf("parse schema %s: %w", name, err)
	}
	out := Checker{root: root, named: map[string]*Schema{}, table: table, patterns: map[string]*regexp.Regexp{}}
	if err := compilePatterns(root, out.patterns); err != nil {
		return Checker{}, err
	}
	file := path.Base(name)
	for def, s := range root.Defs {
		out.named[file+defs+def] = s
	}
	for _, other := range completeRefs(root, file) {
		more, err := Load(files, path.Join(path.Dir(name), other), table)
		if err != nil {
			return Checker{}, err
		}
		maps.Copy(out.named, more.named)
		maps.Copy(out.patterns, more.patterns)
	}
	return out, nil
}

const defs = "#/$defs/"

// completeRefs puts the file's name in front of the references that only have a
// path, and returns the names of the other files that s refers to. Only Load
// calls it, before anything else can see the schema.
func completeRefs(s *Schema, file string) []string {
	if s == nil {
		return nil
	}
	var others []string
	if s.Ref != "" {
		if target, _, _ := strings.Cut(s.Ref, "#"); target == "" {
			s.Ref = file + s.Ref
		} else {
			others = append(others, target)
		}
	}
	for _, child := range s.children() {
		others = append(others, completeRefs(child, file)...)
	}
	slices.Sort(others)
	return slices.Compact(others)
}

func (s *Schema) children() []*Schema {
	out := append(slices.Clone(s.OneOf), s.Items, s.AdditionalProperties.Schema)
	for _, group := range []map[string]*Schema{s.Defs, s.Properties} {
		for _, child := range group {
			out = append(out, child)
		}
	}
	return out
}

// compilePatterns fills into with every pattern under s. Only Load calls it,
// while it builds the Checker, so nothing else can see the map change.
func compilePatterns(s *Schema, into map[string]*regexp.Regexp) error {
	if s == nil {
		return nil
	}
	if s.Pattern != "" {
		compiled, err := regexp.Compile(s.Pattern)
		if err != nil {
			return fmt.Errorf("schema pattern: %w", err)
		}
		into[s.Pattern] = compiled
	}
	for _, child := range s.children() {
		if err := compilePatterns(child, into); err != nil {
			return err
		}
	}
	return nil
}

// Check returns every problem in the document, in file order.
func (c Checker) Check(doc jsondoc.Node) []Problem {
	return Sorted(c.check(c.root, doc, ""))
}

// Sorted returns the problems in file order.
func Sorted(problems []Problem) []Problem {
	out := slices.Clone(problems)
	slices.SortStableFunc(out, func(a, b Problem) int { return a.Index - b.Index })
	return out
}

// Join adds one step to a JSON pointer.
func Join(path, step string) string {
	return path + "/" + strings.NewReplacer("~", "~0", "/", "~1").Replace(step)
}

func (c Checker) resolve(s *Schema) *Schema {
	for s.Ref != "" {
		s = c.named[s.Ref]
	}
	return s
}

func (c Checker) check(s *Schema, n jsondoc.Node, path string) []Problem {
	s = c.resolve(s)
	fail := func(rule string) []Problem { return []Problem{{Index: n.Index, Path: path, Rule: rule}} }
	if rule := typeRule(s.Type, n); rule != "" {
		return fail(rule)
	}
	if s.Const != nil && !matchesConst(s.Const, n) {
		return fail(constRule(s.Const))
	}
	if s.Enum != nil && (n.Kind != jsondoc.String || !slices.Contains(s.Enum, n.Text)) {
		return fail("not one of the allowed values")
	}
	if s.Tag != "" {
		return c.checkTagged(s, n, path)
	}
	switch n.Kind {
	case jsondoc.String:
		if rule := c.textRule(s, n.Text); rule != "" {
			return fail(rule)
		}
	case jsondoc.Number:
		if rule := rangeRule(s, n); rule != "" {
			return fail(rule)
		}
	case jsondoc.Array:
		return c.checkArray(s, n, path)
	case jsondoc.Object:
		return c.checkObject(s, n, path)
	}
	return nil
}

func typeRule(want string, n jsondoc.Node) string {
	_, whole := n.WholeNumber()
	switch {
	case want == "object" && n.Kind != jsondoc.Object:
		return "must be an object"
	case want == "array" && n.Kind != jsondoc.Array:
		return "must be a list"
	case want == "string" && n.Kind != jsondoc.String:
		return "must be text"
	case want == "boolean" && n.Kind != jsondoc.Bool:
		return "must be true or false"
	case want == "integer" && !whole:
		return "must be a whole number"
	}
	return ""
}

func matchesConst(want json.RawMessage, n jsondoc.Node) bool {
	switch n.Kind {
	case jsondoc.Bool:
		return string(want) == fmt.Sprint(n.Truth)
	case jsondoc.Number:
		return string(want) == n.Text
	case jsondoc.String:
		var text string
		return json.Unmarshal(want, &text) == nil && text == n.Text
	}
	return false
}

func constRule(want json.RawMessage) string {
	if string(want) == "true" {
		return "can only be true"
	}
	return "not one of the allowed values"
}

func (c Checker) textRule(s *Schema, text string) string {
	switch {
	case s.MinLength > 0 && text == "":
		return "can't be empty"
	case s.MaxBytes > 0 && len(text) > s.MaxBytes:
		return "too long"
	case s.Pattern != "" && !c.patterns[s.Pattern].MatchString(text):
		return s.PatternMessage
	case s.Keys:
		if _, ok := keys.ParseSequence(c.table, text); !ok {
			return "unknown key"
		}
	}
	return ""
}

func rangeRule(s *Schema, n jsondoc.Node) string {
	v, _ := n.WholeNumber()
	switch {
	case s.Minimum != nil && v < *s.Minimum:
		return "too small"
	case s.Maximum != nil && v > *s.Maximum:
		return "too big"
	}
	return ""
}

func (c Checker) checkArray(s *Schema, n jsondoc.Node, path string) []Problem {
	if len(n.Items) < s.MinItems {
		return []Problem{{Index: n.Index, Path: path, Rule: "can't be empty"}}
	}
	var out []Problem
	for i, item := range n.Items {
		out = append(out, c.check(s.Items, item, Join(path, fmt.Sprint(i)))...)
	}
	return out
}

func (c Checker) checkObject(s *Schema, n jsondoc.Node, path string) []Problem {
	var out []Problem
	at := func(index int, path, rule string) { out = append(out, Problem{Index: index, Path: path, Rule: rule}) }
	for _, name := range s.Required {
		if _, ok := n.Get(name); !ok {
			at(n.Index, path, "missing field "+name)
		}
	}
	if s.MinProperties != nil && len(n.Fields) < *s.MinProperties {
		at(n.Index, path, "can't be empty")
	}
	if s.MaxProperties != nil && len(n.Fields) > *s.MaxProperties {
		at(n.Index, path, "too many fields")
	}
	seen := map[string]bool{}
	for _, f := range n.Fields {
		here := Join(path, f.Name)
		child, known := s.Properties[f.Name]
		switch {
		case seen[f.Name]:
			at(f.Value.Index, here, "repeated field")
		case s.MaxKeyBytes > 0 && len(f.Name) > s.MaxKeyBytes:
			at(f.Value.Index, path, "a name is too long")
		case known:
			out = append(out, c.check(child, f.Value, here)...)
		case s.AdditionalProperties.Forbidden:
			at(f.Value.Index, here, "unknown field")
		case s.AdditionalProperties.Schema != nil:
			out = append(out, c.check(s.AdditionalProperties.Schema, f.Value, here)...)
		}
		seen[f.Name] = true
	}
	return out
}

// checkTagged picks the variant whose tag field matches, so a problem is
// reported against the Action Type the person meant, not against all of them.
func (c Checker) checkTagged(s *Schema, n jsondoc.Node, path string) []Problem {
	if n.Kind != jsondoc.Object {
		return []Problem{{Index: n.Index, Path: path, Rule: "must be an object"}}
	}
	tag, ok := n.Get(s.Tag)
	if !ok {
		return []Problem{{Index: n.Index, Path: path, Rule: "missing field " + s.Tag}}
	}
	for _, option := range s.OneOf {
		variant := c.resolve(option)
		if matchesConst(variant.Properties[s.Tag].Const, tag) {
			return c.checkObject(variant, n, path)
		}
	}
	return []Problem{{Index: tag.Index, Path: Join(path, s.Tag), Rule: "not one of the allowed values"}}
}

// CheckPart checks a value against one of the schema's named definitions, such
// as "action". It's for values that arrive on their own, over the Link.
func (c Checker) CheckPart(name string, n jsondoc.Node) []Problem {
	return Sorted(c.check(c.root.Defs[name], n, ""))
}
