"""Layout Files, which describe one controller model each."""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True, slots=True)
class Control:
    """One Pad, Button or Fader. x, y, w and h are in units of one Pad."""

    id: str
    kind: str
    role: str
    led: str
    led_color: str
    fader: str
    system_row: bool
    x: float
    y: float
    w: float
    h: float

    @property
    def mappable(self) -> bool:
        """Whether a Mapping can be put on it."""
        return self.role in ("", "side")


SHADES = 8
"""How many steps there are from a color to its palest shade."""


@dataclass(frozen=True, slots=True)
class Color:
    """One palette color. shades start with the color itself and get paler."""

    name: str
    rgb: str
    shades: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class Layout:
    """One controller model."""

    id: str
    name: str
    palette: tuple[Color, ...]
    problem: Color
    controls: tuple[Control, ...]
    by_id: Mapping[str, Control] = field(repr=False)
    colors: Mapping[str, str] = field(repr=False)
    """Every color a Pad can have and its screen value: the palette's, and their shades, from sky-2 to sky-8."""

    def rgb(self, name: str) -> str:
        """Return a color's screen value. Red is known too, though it can't be picked."""
        return self.colors.get(name) or (self.problem.rgb if name == self.problem.name else "#FFFFFF")


def load_layout(data: bytes) -> Layout:
    """Read a Layout File. It ships with Lampboard, so it's trusted to be well formed."""
    raw: Any = json.loads(data)  # Any stops here: everything below is typed
    controls = tuple(
        Control(
            id=c["id"], kind=c["kind"], role=c.get("role", ""), led=c["led"]["type"],
            led_color=c["led"].get("color", ""), fader=c.get("fader", ""), system_row=c.get("system_row", False),
            x=c["x"], y=c["y"], w=c["w"], h=c["h"],
        )
        for c in raw["controls"]
    )  # fmt: skip
    palette = tuple(Color(c["name"], c["rgb"], tuple(c["shades"])) for c in raw["palette"])
    return Layout(
        id=raw["id"],
        name=raw["name"],
        palette=palette,
        problem=Color(raw["problem_color"]["name"], raw["problem_color"]["rgb"]),
        controls=controls,
        by_id={c.id: c for c in controls},
        colors={
            c.name if step == 1 else f"{c.name}-{step}": rgb for c in palette for step, rgb in enumerate(c.shades, 1)
        },
    )


_FIXED = {
    "clip_stop": "Clip Stop: switches layers",
    "launch_swap": "Solo: bring to the front, or open another",
    "midi_mode": "MIDI Mode",
    "shift": "Opens the Editor",
    "fader_button": "Fader button: mute, or scrolling on and off",
    "scroll_switch": "Scroll switch",
}


def fixed_job(control: Control) -> str:
    """Return what to show for a Control that can't be mapped, or "" for one that can."""
    return _FIXED.get(control.role, "")


def describe(control: Control) -> str:
    """Return where a Control is, in words."""
    kind, _, rest = control.id.partition("-")
    if control.system_row:
        return f"System Row, Pad {control.id[-1]}"
    if kind == "pad":
        row, column = rest.split("-")
        return f"Pad, row {row}, column {column}"
    return {
        "clip_stop": "Clip Stop", "launch_swap": "Solo", "midi_mode": "Stop All Clips",
        "side": f"Side Button {rest}", "shift": "Shift",
        "fader_button": f"Fader Button {control.id[-1]}", "scroll_switch": "Master fader",
    }.get(control.role, f"Fader {rest}")  # fmt: skip
