"""Parse JSON into a tree that keeps the order of fields and the exact text of numbers.

The Daemon has the same parser in Go. Both number the values from the top of the
file, so both report problems in the same order.
"""

from __future__ import annotations

import json
import re
from collections.abc import Sequence
from dataclasses import dataclass
from enum import Enum
from typing import cast


class Kind(Enum):
    """The sort of a JSON value."""

    NULL = "null"
    BOOL = "bool"
    NUMBER = "number"
    STRING = "string"
    ARRAY = "array"
    OBJECT = "object"


@dataclass(frozen=True, slots=True)
class Node:
    """One JSON value. index is its place in the file, counted from the top."""

    kind: Kind
    index: int = 0
    text: str = ""
    truth: bool = False
    items: tuple[Node, ...] = ()
    fields: tuple[tuple[str, Node], ...] = ()

    def get(self, name: str) -> Node | None:
        """Return the named field's value, or None if the object doesn't have it."""
        return next((value for field, value in self.fields if field == name), None)


@dataclass(frozen=True, slots=True)
class SyntaxProblem:
    """Where a file stops being JSON. It never holds what's in the file."""

    line: int
    column: int

    def __str__(self) -> str:
        return f"invalid JSON at line {self.line}, column {self.column}"


@dataclass(frozen=True, slots=True)
class _Number:
    text: str


@dataclass(frozen=True, slots=True)
class _Fields:
    pairs: tuple[tuple[str, object], ...]


def parse(data: bytes) -> Node | SyntaxProblem:
    """Read one JSON value from a file's bytes."""
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as error:
        before = data[: error.start]
        return SyntaxProblem(before.count(b"\n") + 1, error.start - before.rfind(b"\n"))
    try:
        raw: object = json.loads(
            text,
            object_pairs_hook=lambda pairs: _Fields(tuple(pairs)),
            parse_int=_Number,
            parse_float=_Number,
            parse_constant=_refuse,
        )
    except json.JSONDecodeError as error:
        return SyntaxProblem(error.lineno, error.colno)
    except (RecursionError, ValueError):
        return SyntaxProblem(1, 1)
    return _build(raw, 0)[0]


def _refuse(name: str) -> object:
    raise ValueError(name)  # NaN and Infinity aren't JSON, though Python accepts them


def _build(raw: object, index: int) -> tuple[Node, int]:
    """Return the Node for a parsed value, and the next free index."""
    if raw is None:
        return Node(Kind.NULL, index), index + 1
    if isinstance(raw, bool):
        return Node(Kind.BOOL, index, truth=raw), index + 1
    if isinstance(raw, _Number):
        return Node(Kind.NUMBER, index, text=raw.text), index + 1
    if isinstance(raw, str):
        return Node(Kind.STRING, index, text=raw), index + 1
    following = index + 1
    if isinstance(raw, _Fields):
        fields: list[tuple[str, Node]] = []
        for name, value in raw.pairs:
            node, following = _build(value, following)
            fields.append((name, node))
        return Node(Kind.OBJECT, index, fields=tuple(fields)), following
    items: list[Node] = []
    for value in cast(Sequence[object], raw):
        node, following = _build(value, following)
        items.append(node)
    return Node(Kind.ARRAY, index, items=tuple(items)), following


def whole_number(node: Node) -> int | None:
    """Return a number written without a fraction or exponent, or None."""
    if node.kind is not Kind.NUMBER or not re.fullmatch(r"-?\d{1,18}", node.text):
        return None
    return int(node.text)


def text_of(node: Node, name: str) -> str:
    """Return a field's text, or "" if it isn't there."""
    value = node.get(name)
    return value.text if value else ""


def plain(node: Node) -> object:
    """Return a Node as Python's own lists, dicts and values."""
    match node.kind:
        case Kind.OBJECT:
            return {name: plain(value) for name, value in node.fields}
        case Kind.ARRAY:
            return [plain(item) for item in node.items]
        case Kind.NUMBER:
            return json.loads(node.text)
        case Kind.BOOL:
            return node.truth
        case Kind.STRING:
            return node.text
    return None


def pretty(value: object, width: int = 110) -> bytes:
    """Return a value as a file that's easy to edit by hand: whatever fits on one line stays on one.

    Args:
        value: Lists, dicts and plain values. The outermost one always gets a line for each of its parts.
        width: The longest line to put several things on.
    """
    return (_spread(value, 0, width) + "\n").encode()


def _spread(value: object, depth: int, width: int) -> str:
    inner, outer = "  " * (depth + 1), "  " * depth
    if isinstance(value, dict) and value:
        parts = tuple((json.dumps(k, ensure_ascii=False) + ": ", v) for k, v in value.items())
        return "{\n" + _lines(parts, inner, depth, width) + "\n" + outer + "}"
    if isinstance(value, list) and value:
        return "[\n" + _lines(tuple(("", v) for v in value), inner, depth, width) + "\n" + outer + "]"
    return _one_line(value)


def _lines(parts: Sequence[tuple[str, object]], inner: str, depth: int, width: int) -> str:
    def part(name: str, value: object) -> str:
        short = inner + name + _one_line(value)
        # An object in an object is spread out, so that every Shortcut and every system has its own lines.
        nested = isinstance(value, dict) and any(isinstance(v, (dict, list)) for v in value.values()) and bool(name)
        return short if len(short) < width and not nested else inner + name + _spread(value, depth + 1, width)

    return ",\n".join(part(name, value) for name, value in parts)


def _one_line(value: object) -> str:
    if isinstance(value, dict) and value:
        return "{ " + ", ".join(f"{json.dumps(k, ensure_ascii=False)}: {_one_line(v)}" for k, v in value.items()) + " }"
    if isinstance(value, list):
        return "[" + ", ".join(map(_one_line, value)) + "]"
    return json.dumps(value, ensure_ascii=False)
