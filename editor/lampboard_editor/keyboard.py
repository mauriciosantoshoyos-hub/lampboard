"""Which keys the keyboard has, and turning a key press into a combo."""

from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass

from .keys import Combo

MODIFIER_KEYS = frozenset({
    "Shift_L", "Shift_R", "Control_L", "Control_R", "Alt_L", "Alt_R", "Meta_L", "Meta_R", "Super_L", "Super_R",
    "ISO_Level3_Shift", "Hyper_L", "Hyper_R",
})  # fmt: skip


@dataclass(frozen=True, slots=True)
class Keyboard:
    """The current layout: every keysym name on it, and each keycode's name without Shift.

    names is None if the keyboard couldn't be read. Then nothing counts as missing.
    """

    names: Collection[str] | None = None
    plain: Mapping[int, str] | None = None


def from_table(first: int, rows: Sequence[Sequence[int]], keysyms: Mapping[str, int]) -> Keyboard:
    """Build a Keyboard from the X server's table.

    Args:
        first: The keycode the first row is for.
        rows: For each keycode, its keysym values: by itself, then with Shift, and so on.
        keysyms: Keysym values by name.
    """
    by_value: dict[int, str] = {}
    for name, value in keysyms.items():
        by_value.setdefault(value, name)
    present = {value for row in rows for value in row[:2] if value}
    capitals = {row[0] - 32 for row in rows if row and 97 <= row[0] <= 122}
    names = frozenset(n for n, v in keysyms.items() if v in present or v in capitals)
    plain = {first + i: by_value[row[0]] for i, row in enumerate(rows) if row and row[0] in by_value}
    return Keyboard(names, plain)


def read_x11(keysyms: Mapping[str, int]) -> Keyboard:
    """Ask the X server for the keyboard. Without one, nothing is known."""
    try:
        from Xlib import display
        from Xlib.error import DisplayError
    except ImportError:
        return Keyboard()
    try:
        server = display.Display()
        info = server.display.info
        first, count = info.min_keycode, info.max_keycode - info.min_keycode + 1
        rows = [list(row) for row in server.get_keyboard_mapping(first, count)]
        server.close()
    except (DisplayError, OSError):
        return Keyboard()
    return from_table(first, rows, keysyms)


def combo_from_press(key: str, held: Collection[str]) -> Combo | None:
    """Return the combo for a main key going down, or None if the key is a modifier.

    Args:
        key: The key's name without Shift, or a Mac keycode such as mac:0x6A.
        held: The modifiers that are down, as C, M, S and s.
    """
    return None if key in MODIFIER_KEYS else Combo(frozenset(held), key)
