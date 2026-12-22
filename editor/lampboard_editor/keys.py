"""The key combo notation, such as "C-x C-s"."""

from __future__ import annotations

import re
from collections.abc import Collection, Mapping
from dataclasses import dataclass

MODIFIERS = ("C", "M", "S", "s")
"""Control, Meta, Shift and Super, in the order they're stored."""

_PUNCTUATION: Mapping[str, str] = {
    "!": "exclam", '"': "quotedbl", "#": "numbersign", "$": "dollar", "%": "percent", "&": "ampersand",
    "'": "apostrophe", "(": "parenleft", ")": "parenright", "*": "asterisk", "+": "plus", ",": "comma",
    "-": "minus", ".": "period", "/": "slash", ":": "colon", ";": "semicolon", "<": "less", "=": "equal",
    ">": "greater", "?": "question", "@": "at", "[": "bracketleft", "\\": "backslash", "]": "bracketright",
    "^": "asciicircum", "_": "underscore", "`": "grave", "{": "braceleft", "|": "bar", "}": "braceright",
    "~": "asciitilde",
}  # fmt: skip


@dataclass(frozen=True, slots=True)
class Combo:
    """One key and the modifiers held for it. key is a keysym name, or a Mac keycode like mac:0x6A."""

    modifiers: frozenset[str]
    key: str

    def __str__(self) -> str:
        return "".join(f"{m}-" for m in MODIFIERS if m in self.modifiers) + self.key


def parse_sequence(table: Collection[str], text: str) -> tuple[Combo, ...] | None:
    """Return the combos in a sequence, or None if it's empty or any part isn't valid.

    Args:
        table: Every keysym name there is.
        text: Combos separated by spaces.
    """
    combos: list[Combo] = []
    for part in text.split():
        combo = _parse_combo(table, part)
        if combo is None:
            return None
        combos.append(combo)
    return tuple(combos) or None


def _parse_combo(table: Collection[str], text: str) -> Combo | None:
    modifiers: frozenset[str] = frozenset()
    while len(text) > 2 and text[1] == "-":
        if text[0] not in MODIFIERS or text[0] in modifiers:
            return None
        modifiers, text = modifiers | {text[0]}, text[2:]
    if re.fullmatch(r"mac:0x[0-9a-fA-F]{1,4}", text):
        return Combo(modifiers, f"mac:0x{int(text[6:], 16):02X}")
    key = _PUNCTUATION.get(text, text)
    return Combo(modifiers, key) if key in table else None


def format_sequence(combos: Collection[Combo]) -> str:
    """Return a sequence in its stored form."""
    return " ".join(map(str, combos))


def on_keyboard(present: Collection[str] | None, combos: Collection[Combo]) -> bool:
    """Say whether the keyboard has every key in a sequence.

    Args:
        present: The keysym names on the keyboard, or None if they aren't known.
        combos: The sequence to check.
    """
    return present is None or all(c.key.startswith("mac:") or c.key in present for c in combos)
