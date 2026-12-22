"""What was copied: one Control or a whole row of Pads, and the strip above the controller that shows it."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from PySide6.QtCore import QRectF, Qt, Signal
from PySide6.QtGui import QBrush, QColor, QFont, QPainter, QPaintEvent, QPen, QResizeEvent
from PySide6.QtWidgets import QSizePolicy, QWidget

from .drawing import draw_words, ink_on
from .layout import Layout
from .model import FROM_DEFAULT, Config, Mapping_, put_on, with_mapping, without_mapping
from .rows import row_of
from .theme import DARK, Theme
from .view_rules import Look, lookup
from .widgets import button

HEIGHT, GAP, TITLE = 44, 5, 82


@dataclass(frozen=True, slots=True)
class Clip:
    """What's on the clipboard. A row has all 8 of its places, and None is an empty one."""

    slots: tuple[Mapping_ | None, ...]
    looks: tuple[Look, ...]
    row: bool = False
    plain: bool = False
    """Whether that row has None as its color."""


def _controls(layout: Layout, row: int) -> tuple[str, ...]:
    return tuple(c.id for c in layout.controls if row_of(layout, c.id) == row)


def copy_row(
    config: Config, layout: Layout, layer: str, row: int, looks: Mapping[str, Look], *, plain: bool
) -> Clip | None:
    """Return a row as it is on a Layer, or None if nothing is set there.

    A Pad that comes from the Default Layer is copied as what it does, because it would do something else elsewhere.

    Args:
        config: The Config as it's being edited.
        layout: The controller.
        layer: The Layer the row is on.
        row: The row, counting from the top.
        looks: How each Control is drawn there.
        plain: Whether the row has None as its color.
    """
    controls = _controls(layout, row)
    own = {control: config.layer(layer).find(control) for control in controls}
    slots = tuple(
        lookup(config, layout, layer, control)[0] if m and m.action.type == FROM_DEFAULT else m
        for control, m in own.items()
    )
    if not any(slots):
        return None
    shown = tuple(looks.get(c, Look("", "")) if m else Look("", "") for c, m in zip(controls, slots, strict=True))
    return Clip(slots, shown, row=True, plain=plain)


def with_row_pasted(config: Config, layout: Layout, layer: str, row: int, clip: Clip | None) -> Config:
    """Return the Config with a copied row in place of another one, empty places included. None leaves it all empty."""
    out = config
    controls = _controls(layout, row)
    for control, mapping in zip(controls, clip.slots if clip else (None,) * len(controls), strict=True):
        out = without_mapping(out, layer, control)
        out = with_mapping(out, layer, put_on(mapping, control)) if mapping else out
    return out


class ClipboardStrip(QWidget):
    """Shows what's on the clipboard, drawn like the Pads below it, with a button beside it that empties it."""

    clear_clicked = Signal()

    def __init__(self, layout: Layout) -> None:
        super().__init__()
        self._layout = layout
        self._clip: Clip | None = None
        self._theme = DARK
        self.setFixedHeight(HEIGHT)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.clear_button = button("Clear", self.clear_clicked.emit, tip="Empty the clipboard")
        self.clear_button.setParent(self)
        self.show_clip(None)

    def show_clip(self, clip: Clip | None) -> None:
        """Show something that was copied, or that nothing was."""
        self._clip = clip
        names = ", ".join(look.label or "empty" for look in clip.looks) if clip else "empty"
        self.setAccessibleName(f"Clipboard: {names}")
        self.clear_button.setVisible(clip is not None)
        self._place_button()
        self.setToolTip(f"{'A row' if clip.row else 'One control'}: {names}" if clip else "")
        self.update()

    def set_theme(self, theme: Theme) -> None:
        """Use a theme's colors."""
        self._theme = theme
        self.update()

    def resizeEvent(self, event: QResizeEvent) -> None:
        """Keep the button beside what's shown."""
        super().resizeEvent(event)
        self._place_button()

    def _cells(self) -> list[QRectF]:
        """Return where each Pad is drawn, leaving room for the button."""
        room = self.width() - TITLE - self.clear_button.sizeHint().width() - GAP
        width = min(room / 8 - GAP, 68.0)
        count = len(self._clip.slots) if self._clip else 0
        return [QRectF(TITLE + i * (width + GAP), 3, width, HEIGHT - 6) for i in range(count)]

    def _place_button(self) -> None:
        size, cells = self.clear_button.sizeHint(), self._cells()
        if cells:
            self.clear_button.resize(size)
            self.clear_button.move(int(cells[-1].right()) + 2 * GAP, (HEIGHT - size.height()) // 2)

    def paintEvent(self, event: QPaintEvent) -> None:
        """Draw it."""
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        font = QFont(self.font())
        font.setPixelSize(13)
        painter.setFont(font)
        painter.setPen(QColor(self._theme.faint))
        middle = Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft
        painter.drawText(QRectF(0, 0, TITLE, HEIGHT), middle, "Clipboard")
        rest = QRectF(TITLE, 0, self.width() - TITLE, HEIGHT)
        if self._clip is None:
            wrapped = middle | Qt.TextFlag.TextWordWrap
            painter.drawText(rest, wrapped, "Empty. Right-click a Pad, or the swatch beside a row, and pick Copy.")
            return
        for cell, look, slot in zip(self._cells(), self._clip.looks, self._clip.slots, strict=True):
            self._draw_cell(painter, cell.adjusted(0.5, 0.5, -0.5, -0.5), look, slot is None)

    def _draw_cell(self, painter: QPainter, cell: QRectF, look: Look, empty: bool) -> None:
        rgb = self._layout.rgb(look.color) if look.color else ""
        painter.setPen(QPen(QColor(self._theme.edge), 1, Qt.PenStyle.DashLine if empty else Qt.PenStyle.SolidLine))
        painter.setBrush(Qt.BrushStyle.NoBrush if empty else QBrush(QColor(rgb or self._theme.unlit)))
        painter.drawRoundedRect(cell, 6, 6)
        draw_words(painter, self.font(), cell, look.label, ink_on(rgb) if rgb else self._theme.unlit_text, 11)
