"""Shades, and coloring a whole row of Pads with them."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, replace

from .layout import SHADES, Layout
from .model import BROKEN, DEFAULT, FROM_DEFAULT, Action, Config, Layer, Mapping_, with_mapping, without_mapping

RIGHT, LEFT, SAME = "right", "left", "same"
"""Which way a row gets paler: to the right, to the left, or not at all."""

COLORLESS = ("nothing", BROKEN, FROM_DEFAULT)
"""The Actions of a Pad that has no color of its own to change."""

EVERY_ROW = ("pink", "orange", "yellow", "green", "teal", "sky", "purple", "magenta")
"""The colors for coloring every row at once, from the top."""


@dataclass(frozen=True, slots=True)
class RowColor:
    """What a row is colored with: a palette color, and which way it gets paler."""

    color: str
    way: str


def split(color: str) -> tuple[str, int]:
    """Return a color's palette name and which of its shades it is. 1 is the color itself."""
    name, _, step = color.partition("-")
    return name, int(step) if step.isdigit() else 1


def shade(name: str, step: int) -> str:
    """Return the name of one of a palette color's shades."""
    return name if step == 1 else f"{name}-{step}"


def row_of(layout: Layout, control: str) -> int:
    """Return the row a Pad is in, counting from the top, or 0 for any other Control."""
    return int(control.split("-")[1]) if layout.by_id[control].kind == "pad" else 0


def color_at(row: RowColor, control: str) -> str:
    """Return the color that a row's Pad gets, by its column."""
    column = int(control.rsplit("-", 1)[1])
    return shade(row.color, {RIGHT: column, LEFT: SHADES + 1 - column}.get(row.way, 1))


def _colored(layer: Layer, layout: Layout, row: int) -> Sequence[Mapping_]:
    """Return the row's Mappings that show a color."""
    return [m for m in layer.mappings if row_of(layout, m.control) == row and m.action.type not in COLORLESS]


def row_color(config: Config, layout: Layout, layer: str, row: int) -> RowColor | None:
    """Return what a row is colored with, or None if its Pads don't follow one color.

    It isn't stored anywhere: it's worked out from the Pads. One Pad in its plain color says nothing about its row.
    """
    pads = _colored(config.layer(layer), layout, row)
    names = {split(m.color)[0] for m in pads}
    if len(names) != 1 or "" in names:
        return None
    found = (RowColor(next(iter(names)), way) for way in (RIGHT, LEFT, SAME))
    fits = next((each for each in found if all(m.color == color_at(each, m.control) for m in pads)), None)
    return fits if len(pads) > 1 or (pads and split(pads[0].color)[1] > 1) else None


def lone_color(config: Config, layout: Layout, layer: str, row: int, way: str) -> RowColor | None:
    """Return the color of a row's only Pad, for the panel to show, going a given way. None unless there's just one."""
    pads = _colored(config.layer(layer), layout, row)
    return RowColor(split(pads[0].color)[0], way) if len(pads) == 1 and pads[0].color else None


def with_row_color(config: Config, layout: Layout, layer: str, row: int, wanted: RowColor) -> Config:
    """Return the Config with every Pad that's set in a row on this Layer colored by its place in the row."""
    out = config
    for m in _colored(config.layer(layer), layout, row):
        out = with_mapping(out, layer, replace(m, color=color_at(wanted, m.control)))
    return out


def with_every_row(config: Config, layout: Layout, layer: str, way: str) -> Config:
    """Return the Config with a color of its own for every row on a Layer."""
    out = config
    for row, color in enumerate(EVERY_ROW, 1):
        out = with_row_color(out, layout, layer, row, RowColor(color, way))
    return out


def fitted(config: Config, before: Config, layout: Layout, layer: str, control: str) -> Config:
    """Return the Config with a Pad that's new in its row colored like the rest of that row.

    Args:
        config: The Config with the new Pad.
        before: The Config without it, which says how the row is colored.
        layout: The controller.
        layer: The Layer it's on.
        control: The Pad. Any other Control is left alone.
    """
    row, mapping = row_of(layout, control), config.layer(layer).find(control)
    scheme = row_color(before, layout, layer, row) if row else None
    if scheme is None or mapping is None or mapping.action.type in COLORLESS:
        return config
    return with_mapping(config, layer, replace(mapping, color=color_at(scheme, control)))


def pads_set(config: Config, layout: Layout, layer: str, row: int) -> int:
    """Return how many Pads in a row have a color of their own on this Layer."""
    return len(_colored(config.layer(layer), layout, row))


def is_set(config: Config, layout: Layout, layer: str, row: int) -> bool:
    """Say whether a row has anything on this Layer that can be cleared."""
    return any(row_of(layout, m.control) == row for m in config.layer(layer).mappings)


def shows_default(config: Config, layout: Layout, layer: str, row: int) -> bool | None:
    """Say whether the Default Layer shows through in a row of an app's Layer, or None if there's no room for it."""
    if layer == DEFAULT:
        return None
    here = [config.layer(layer).find(c.id) for c in layout.controls if row_of(layout, c.id) == row]
    if any(m and m.action.type == FROM_DEFAULT for m in here):
        return True
    return False if None in here else None


def with_default_shown(config: Config, layout: Layout, layer: str, row: int, *, on: bool) -> Config:
    """Return the Config with every free Pad of a row coming from the Default Layer, or none of them."""
    out = config
    for control in (c.id for c in layout.controls if row_of(layout, c.id) == row):
        now = config.layer(layer).find(control)
        if on and now is None:
            out = with_mapping(out, layer, Mapping_(control, Action(FROM_DEFAULT)))
        elif not on and now and now.action.type == FROM_DEFAULT:
            out = without_mapping(out, layer, control)
    return out
