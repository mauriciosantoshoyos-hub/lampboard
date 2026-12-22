"""Check a JSON file against the JSON Schemas in shared/schema.

This is the same checker as the Daemon's, with the same wording. Both run on the
samples in shared/samples, so they can't drift apart unnoticed.
"""

from __future__ import annotations

import json
import re
from collections.abc import Collection, Mapping
from dataclasses import dataclass
from typing import TypeAlias, cast

from .jsondoc import Kind, Node, whole_number
from .keys import parse_sequence

Rules: TypeAlias = Mapping[str, object]


@dataclass(frozen=True, slots=True)
class Problem:
    """One broken rule: where it is, and which one. It never holds the value."""

    index: int
    path: str
    rule: str

    def __str__(self) -> str:
        return f"{self.path}: {self.rule}"


@dataclass(frozen=True, slots=True)
class Checker:
    """A schema, with the other schemas it may point to and the keysym names."""

    name: str
    schemas: Mapping[str, Rules]
    table: Collection[str]


def check(checker: Checker, doc: Node, part: str | None = None) -> tuple[Problem, ...]:
    """Return every problem in a document, in file order.

    Args:
        checker: The schema to check against.
        doc: The parsed document.
        part: A named definition to check against instead of the whole schema, such as "action".
    """
    where = checker.name if part is None else f"{checker.name}#/$defs/{part}"
    problems = _Run(checker, checker.name).value({"$ref": where}, doc, "")
    return in_order(problems)


def in_order(problems: Collection[Problem]) -> tuple[Problem, ...]:
    """Return problems sorted by their place in the file."""
    return tuple(sorted(problems, key=lambda p: p.index))


def join(path: str, step: str) -> str:
    """Add one step to a JSON pointer."""
    return f"{path}/{step.replace('~', '~0').replace('/', '~1')}"


def _section(rules: Rules, name: str) -> Mapping[str, Rules]:
    return cast(Mapping[str, Rules], rules.get(name, {}))


def _number(rules: Rules, name: str, default: int) -> int:
    value = rules.get(name, default)
    return value if isinstance(value, int) else default


@dataclass(frozen=True, slots=True)
class _Run:
    """One check in progress. file is the schema that relative references are about."""

    checker: Checker
    file: str

    def resolve(self, rules: Rules) -> tuple[_Run, Rules]:
        run = self
        while isinstance(ref := rules.get("$ref"), str):
            file, _, path = ref.partition("#/$defs/")
            run = _Run(self.checker, file or run.file)
            whole = self.checker.schemas[run.file]
            rules = _section(whole, "$defs")[path] if path else whole
        return run, rules

    def value(self, rules: Rules, node: Node, path: str) -> list[Problem]:
        run, rules = self.resolve(rules)
        rule = _simple_rule(rules, node)
        if rule:
            return [Problem(node.index, path, rule)]
        if "x-tag" in rules:
            return run.tagged(rules, node, path)
        match node.kind:
            case Kind.STRING:
                rule = _text_rule(rules, node.text, self.checker.table)
            case Kind.NUMBER:
                rule = _range_rule(rules, node)
            case Kind.ARRAY:
                return run.array(rules, node, path)
            case Kind.OBJECT:
                return run.object(rules, node, path)
        return [Problem(node.index, path, rule)] if rule else []

    def array(self, rules: Rules, node: Node, path: str) -> list[Problem]:
        if len(node.items) < _number(rules, "minItems", 0):
            return [Problem(node.index, path, "can't be empty")]
        each = cast(Rules, rules["items"])
        return [p for i, item in enumerate(node.items) for p in self.value(each, item, join(path, str(i)))]

    def object(self, rules: Rules, node: Node, path: str) -> list[Problem]:
        names = [name for name, _ in node.fields]
        required = cast(Collection[str], rules.get("required", ()))
        out = [Problem(node.index, path, f"missing field {n}") for n in required if n not in names]
        if len(names) < _number(rules, "minProperties", 0):
            out.append(Problem(node.index, path, "can't be empty"))
        if len(names) > _number(rules, "maxProperties", len(names)):
            out.append(Problem(node.index, path, "too many fields"))
        for place, (name, value) in enumerate(node.fields):
            out += self.field(rules, name, value, path, repeated=name in names[:place])
        return out

    def field(self, rules: Rules, name: str, value: Node, path: str, *, repeated: bool) -> list[Problem]:
        here = join(path, name)
        known = _section(rules, "properties").get(name)
        others = rules.get("additionalProperties")
        limit = _number(rules, "x-maxKeyBytes", 0)
        if repeated:
            return [Problem(value.index, here, "repeated field")]
        if limit and len(name.encode()) > limit:
            return [Problem(value.index, path, "a name is too long")]
        if known is not None:
            return self.value(known, value, here)
        if others is False:
            return [Problem(value.index, here, "unknown field")]
        return self.value(cast(Rules, others), value, here) if isinstance(others, Mapping) else []

    def tagged(self, rules: Rules, node: Node, path: str) -> list[Problem]:
        """Check against the one variant whose tag matches, not against all of them."""
        name = cast(str, rules["x-tag"])
        if node.kind is not Kind.OBJECT:
            return [Problem(node.index, path, "must be an object")]
        tag = node.get(name)
        if tag is None:
            return [Problem(node.index, path, f"missing field {name}")]
        for option in cast(Collection[Rules], rules["oneOf"]):
            run, variant = self.resolve(option)
            if _is_const(_section(variant, "properties")[name]["const"], tag):
                return run.object(variant, node, path)
        return [Problem(tag.index, join(path, name), "not one of the allowed values")]


_TYPES: Mapping[str, tuple[Kind, str]] = {
    "object": (Kind.OBJECT, "must be an object"),
    "array": (Kind.ARRAY, "must be a list"),
    "string": (Kind.STRING, "must be text"),
    "boolean": (Kind.BOOL, "must be true or false"),
}


def _simple_rule(rules: Rules, node: Node) -> str:
    """Return the broken type, const or enum rule, or ""."""
    wanted = rules.get("type")
    if isinstance(wanted, str) and wanted in _TYPES and node.kind is not _TYPES[wanted][0]:
        return _TYPES[wanted][1]
    if wanted == "integer" and whole_number(node) is None:
        return "must be a whole number"
    if "const" in rules and not _is_const(rules["const"], node):
        return "can only be true" if rules["const"] is True else "not one of the allowed values"
    allowed = cast(Collection[str] | None, rules.get("enum"))
    if allowed is not None and (node.kind is not Kind.STRING or node.text not in allowed):
        return "not one of the allowed values"
    return ""


def _is_const(want: object, node: Node) -> bool:
    if isinstance(want, bool):
        return node.kind is Kind.BOOL and node.truth is want
    if isinstance(want, int):
        return node.kind is Kind.NUMBER and node.text == str(want)
    return node.kind is Kind.STRING and node.text == want


def _text_rule(rules: Rules, text: str, table: Collection[str]) -> str:
    limit = _number(rules, "x-maxBytes", 0)
    pattern = rules.get("pattern")
    if _number(rules, "minLength", 0) and not text:
        return "can't be empty"
    if limit and len(text.encode("utf-8", "surrogatepass")) > limit:
        return "too long"
    if isinstance(pattern, str) and not re.search(pattern.replace("$|", r"\Z|"), text):
        return cast(str, rules["x-patternMessage"])
    if rules.get("x-keys") and parse_sequence(table, text) is None:
        return "unknown key"
    return ""


def _range_rule(rules: Rules, node: Node) -> str:
    value = whole_number(node)
    if value is None:
        return ""
    if value < _number(rules, "minimum", value):
        return "too small"
    return "too big" if value > _number(rules, "maximum", value) else ""


def load_schema(data: bytes) -> Rules:
    """Read a schema file."""
    return cast(Rules, json.loads(data))
