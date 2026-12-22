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


@dataclass(frozen=True, slots=True)
class Color:
    """One palette color."""

    name: str
    rgb: str


@dataclass(frozen=True, slots=True)
class Layout:
    """One controller model."""

    id: str
    name: str
    palette: tuple[Color, ...]
    problem: Color
    controls: tuple[Control, ...]
    by_id: Mapping[str, Control] = field(repr=False)

    def rgb(self, name: str) -> str:
        """Return a color's screen value. Red is known too, though it can't be picked."""
        return next((c.rgb for c in (*self.palette, self.problem) if c.name == name), "#FFFFFF")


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
    return Layout(
        id=raw["id"],
        name=raw["name"],
        palette=tuple(Color(c["name"], c["rgb"]) for c in raw["palette"]),
        problem=Color(raw["problem_color"]["name"], raw["problem_color"]["rgb"]),
        controls=controls,
        by_id={c.id: c for c in controls},
    )


_FIXED = {
    "clip_stop": "Clip Stop: switches layers",
    "shift": "Edit key",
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
        "clip_stop": "Clip Stop", "side": f"Side Button {rest}", "shift": "Shift",
        "fader_button": f"Fader Button {control.id[-1]}", "scroll_switch": "Master fader",
    }.get(control.role, f"Fader {rest}")  # fmt: skip
