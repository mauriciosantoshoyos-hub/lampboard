"""The audio outputs a Volume Fader can be set to. Only Linux has a choice so far."""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass

from .login import Run

_BLUETOOTH = re.compile(r"^bluez_(?:sink|output)\.([0-9A-Fa-f]{2}(?:[_:][0-9A-Fa-f]{2}){5})")
_LINE = re.compile(r"^\t(Name|Description): (.*)$", re.MULTILINE)


@dataclass(frozen=True, slots=True)
class Output:
    """One audio output: the sound server's name for it, and what it's called."""

    id: str
    name: str


def find_outputs(runner: Run) -> tuple[Output, ...]:
    """Return the outputs that are connected now, or none if the sound server can't be asked.

    Args:
        runner: Runs a program, for asking pactl.
    """
    code, text = runner(("env", "LC_ALL=C", "pactl", "list", "sinks"))
    return parse_outputs(text) if code == 0 else ()


def parse_outputs(text: str) -> tuple[Output, ...]:
    """Read pactl's list of outputs. The one the sound server makes up when there are none is left out."""
    blocks = (dict(_LINE.findall(block)) for block in re.split(r"^Sink #", text, flags=re.MULTILINE)[1:])
    found = (Output(b["Name"], b.get("Description", "").strip() or b["Name"]) for b in blocks if b.get("Name"))
    return tuple(o for o in found if o.id != "auto_null")


def find_saved(saved: str, connected: Sequence[Output]) -> Output | None:
    """Return the output that a saved name means now, or None if it isn't connected.

    A Bluetooth output is known by its address, because the rest of its name changes. The Daemon does the same.
    """

    def address(name: str) -> str:
        found = _BLUETOOTH.match(name)
        return found[1].replace(":", "_").upper() if found else ""

    exact = next((o for o in connected if o.id == saved), None)
    want = address(saved)
    return exact or next((o for o in connected if want and address(o.id) == want), None)
