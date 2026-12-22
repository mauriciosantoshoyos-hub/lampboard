"""The picture of the controller, drawn from its Layout File."""

from __future__ import annotations

from collections.abc import Callable, Mapping

from PySide6.QtCore import QPoint, QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import (
    QColor,
    QContextMenuEvent,
    QFont,
    QFontMetricsF,
    QKeyEvent,
    QKeySequence,
    QLinearGradient,
    QMouseEvent,
    QPainter,
    QPaintEvent,
    QPen,
)
from PySide6.QtWidgets import QApplication, QSizePolicy, QWidget

from .layout import Control, Layout
from .rows import RowColor, color_at
from .theme import DARK, Theme
from .view_rules import Look

WIDTH, HEIGHT = 9.3, 12.1
"""The drawing's size in Pads, with room for the labels under the Faders."""

NOTES = {
    "clip_stop": "Switches to the Default Layer and back",
    "shift": "Hold it and press any control to edit that one",
    "scroll_switch": "Turns scrolling on or off for all Faders",
}
"""What the Controls that can't be mapped are for, written above the Buttons and under the Fader."""

MARGIN = 0.62
"""The room on the left for the swatches that color whole rows, in Pads."""

LIT_BUTTON = {"green": "#3FCF8E", "red": "#FF6B61"}


def ink_on(rgb: str) -> str:
    """Return black or white, whichever reads better on a color."""
    c = QColor(rgb)
    bright = 0.299 * c.red() + 0.587 * c.green() + 0.114 * c.blue()
    return "#0E1013" if bright > 120 else "#FFFFFF"


class ControllerView(QWidget):
    """Shows every Control. Clicking one, or moving to it with the arrow keys, selects it. Dragging one moves it.

    can_move says whether a Control can be dropped on another one. Until it's set, nothing can be dragged.
    """

    picked = Signal(str)
    moved = Signal(str, str)
    menu_wanted = Signal(str, QPoint)
    key_wanted = Signal(str)
    row_picked = Signal(int)

    def __init__(self, layout: Layout, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._layout = layout
        self._looks: Mapping[str, Look] = {}
        self._labels: Mapping[str, str] = {}
        self._selected = ""
        self._connected = True
        self._dim = False
        self._theme: Theme = DARK
        self.can_move: Callable[[str, str], bool] = lambda source, target: False
        self._pressed = ""  # the Control the mouse button went down on
        self._from, self._at = QPointF(), QPointF()  # where that was, and where the pointer is now
        self._dragging = False
        self._rows: Mapping[int, RowColor | None] = {}
        self._row = 0  # the row whose swatch is selected
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setMinimumSize(420, 540)
        policy = QSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setSizePolicy(policy)
        self.setMouseTracking(True)
        self.setAccessibleName("Controller View")

    def sizeHint(self) -> QSize:
        """Return the size it likes best."""
        return QSize(660, 850)

    def show_looks(self, looks: Mapping[str, Look], labels: Mapping[str, str]) -> None:
        """Change what the Controls look like. labels are the full descriptions, for the tooltips."""
        self._looks, self._labels = looks, labels
        self.update()

    def show_rows(self, rows: Mapping[int, RowColor | None]) -> None:
        """Show a swatch beside each of these rows. None is for a row whose Pads don't follow one color."""
        self._rows = rows
        self.update()

    def select_row(self, row: int) -> None:
        """Mark a row's swatch as selected, or none of them for 0."""
        self._row = row
        self.update()

    def swatch_of(self, row: int) -> QRectF:
        """Return where a row's swatch is drawn."""
        unit, start = self._scale()
        pad = self.rect_of(self._layout.by_id[f"pad-{row}-1"])
        return QRectF(
            start.x() - (0.2 + MARGIN) * unit, pad.top() + 0.18 * unit, 0.4 * unit, pad.height() - 0.36 * unit
        )

    def row_at(self, point: QPointF) -> int:
        """Return the row whose swatch is at a point, or 0."""
        return next((row for row in self._rows if self.swatch_of(row).adjusted(-4, -4, 4, 4).contains(point)), 0)

    def set_state(self, *, connected: bool, dim: bool) -> None:
        """Grey the picture out with no controller, or dim it while Paused or Locked."""
        self._connected, self._dim = connected, dim
        self.update()

    def set_theme(self, theme: Theme) -> None:
        """Use other colors."""
        self._theme = theme
        self.update()

    def select(self, control: str) -> None:
        """Mark a Control as selected, without telling anyone."""
        self._selected = control
        description = self._labels.get(control, control)
        self.setAccessibleDescription(description)
        self.update()

    def _scale(self) -> tuple[float, QPointF]:
        """Return the size of one Pad in pixels, and where the drawing starts."""
        left = MARGIN if self._rows else 0.0
        unit = min(self.width() / (WIDTH + left + 0.6), self.height() / (HEIGHT + 0.6))
        x = (self.width() - (WIDTH - left) * unit) / 2
        return unit, QPointF(x, (self.height() - HEIGHT * unit) / 2)

    def rect_of(self, control: Control) -> QRectF:
        """Return where a Control is drawn."""
        unit, start = self._scale()
        gap = 0.05
        return QRectF(
            start.x() + (control.x + 0.1 + gap) * unit,
            start.y() + (control.y + 0.1 + gap) * unit,
            (control.w - 2 * gap) * unit,
            (control.h - 2 * gap) * unit,
        )

    def control_at(self, point: QPointF) -> str:
        """Return the Control at a point, or ""."""
        unit, _ = self._scale()
        for c in self._layout.controls:
            grow = 0.2 * unit if c.kind == "fader" else 0
            if self.rect_of(c).adjusted(-grow, 0, grow, 0).contains(point):
                return c.id
        return ""

    def mousePressEvent(self, event: QMouseEvent) -> None:
        """Remember what the button went down on. It's a click or the start of a drag."""
        if event.button() is Qt.MouseButton.LeftButton:
            self._pressed, self._from, self._at = self.control_at(event.position()), event.position(), event.position()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        """Select the Control that was clicked, or drop the one that was dragged."""
        if event.button() is not Qt.MouseButton.LeftButton:
            return
        row = self.row_at(self._from) if not self._pressed else 0
        source, target, dragged = self._pressed, self.control_at(event.position()), self._dragging
        self._stop_dragging()
        if dragged and target and self.can_move(source, target):
            self.moved.emit(source, target)
        elif source and source == target:
            self.picked.emit(source)
        elif row and row == self.row_at(event.position()):
            self.row_picked.emit(row)

    def contextMenuEvent(self, event: QContextMenuEvent) -> None:
        """Ask for the menu of the Control under the pointer, or of the selected one if a key asked for it."""
        by_key = event.reason() is QContextMenuEvent.Reason.Keyboard
        control = self._selected if by_key else self.control_at(QPointF(event.pos()))
        if control and not self._dragging:
            place = self.rect_of(self._layout.by_id[control]).center().toPoint()
            self.menu_wanted.emit(control, self.mapToGlobal(place) if by_key else event.globalPos())

    def _stop_dragging(self) -> None:
        self._pressed, self._dragging = "", False
        self.unsetCursor()
        self.update()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        """Say what's under the pointer, or drag a Control along with it."""
        self._at = event.position()
        far = (self._at - self._from).manhattanLength() >= QApplication.startDragDistance()
        if self._pressed and far and not self._dragging and self.can_move(self._pressed, self._pressed):
            self._dragging = True
            self.setToolTip("")
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
        if self._dragging:
            self.update()
            return
        found = self.control_at(event.position())
        row = self.row_at(self._at)
        self.setToolTip(f"Color row {row}" if row else self._labels.get(found, ""))
        self.setCursor(Qt.CursorShape.PointingHandCursor if found or row else Qt.CursorShape.ArrowCursor)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        """Move to the nearest Control in an arrow key's direction, or copy, paste or delete the selected one."""
        edits = {"copy": QKeySequence.StandardKey.Copy, "paste": QKeySequence.StandardKey.Paste}
        edits["delete"] = QKeySequence.StandardKey.Delete
        edit = next((name for name, key in edits.items() if event.matches(key)), "")
        way = {
            Qt.Key.Key_Left: (-1, 0), Qt.Key.Key_Right: (1, 0), Qt.Key.Key_Up: (0, -1), Qt.Key.Key_Down: (0, 1),
        }.get(Qt.Key(event.key()))  # fmt: skip
        if self._dragging:
            if event.key() == Qt.Key.Key_Escape:
                self._stop_dragging()
        elif edit:
            self.key_wanted.emit(edit)
        elif way is None:
            super().keyPressEvent(event)
        elif following := self._neighbor(*way):
            self.picked.emit(following)

    def _neighbor(self, dx: int, dy: int) -> str:
        now = self._layout.by_id.get(self._selected)
        if now is None:
            return self._layout.controls[0].id
        here = self.rect_of(now).center()
        best, best_cost = "", float("inf")
        for c in self._layout.controls:
            away = self.rect_of(c).center() - here
            ahead, aside = away.x() * dx + away.y() * dy, abs(away.x() * dy) + abs(away.y() * dx)
            if c.id != now.id and ahead > 1 and ahead + 3 * aside < best_cost:
                best, best_cost = c.id, ahead + 3 * aside
        return best

    def paintEvent(self, event: QPaintEvent) -> None:
        """Draw the controller."""
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        unit, start = self._scale()
        body = QRectF(start.x() - 0.2 * unit, start.y() - 0.2 * unit, (WIDTH + 0.4) * unit, (HEIGHT + 0.4) * unit)
        painter.setPen(QPen(QColor(self._theme.edge), 1))
        painter.setBrush(QColor(self._theme.body))
        painter.drawRoundedRect(body, 0.25 * unit, 0.25 * unit)
        painter.setOpacity(1.0 if self._connected else 0.35)
        for control in self._layout.controls:
            taken = self._dragging and control.id == self._pressed
            self._draw(painter, control, Look("", "") if taken else self._looks.get(control.id, Look("", "")), unit)
            if note := NOTES.get(control.role):
                self._draw_hint(painter, control, note, unit)
        for row, color in self._rows.items():
            self._draw_swatch(painter, row, color, unit)
        if self._dragging:
            self._draw_dragged(painter, unit)
        if not self._connected:
            painter.setOpacity(1.0)
            self._draw_note(painter, "Controller not connected", unit)
        painter.end()

    def _draw(self, painter: QPainter, control: Control, look: Look, unit: float) -> None:
        if control.kind == "fader":
            self._draw_fader(painter, control, look, unit)
        else:
            self._draw_key(painter, control, look, unit)

    def _draw_swatch(self, painter: QPainter, row: int, color: RowColor | None, unit: float) -> None:
        """Draw a row's swatch: its color, going the way the row goes, or a hollow one if it doesn't follow one."""
        rect = self.swatch_of(row)
        chosen = row == self._row
        painter.setPen(QPen(QColor("#FFFFFF" if chosen else self._theme.edge), 3 if chosen else 1))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        if color:
            ends = [QColor(self._layout.rgb(color_at(color, f"pad-{row}-{x}"))) for x in (1, 8)]
            fill = QLinearGradient(rect.topLeft(), rect.topRight())
            fill.setColorAt(0, ends[0])
            fill.setColorAt(1, ends[1])
            painter.setBrush(fill)
        elif not chosen:
            painter.setPen(QPen(QColor(self._theme.unlit_text), 1, Qt.PenStyle.DashLine))
        painter.drawRoundedRect(rect, 0.09 * unit, 0.09 * unit)

    def _draw_dragged(self, painter: QPainter, unit: float) -> None:
        """Mark where a dragged Control would land, and draw it under the pointer."""
        target = self._layout.by_id.get(self.control_at(self._at))
        if target and target.id != self._pressed and self.can_move(self._pressed, target.id):
            painter.setPen(QPen(QColor(self._theme.accent), 4))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(self.rect_of(target).adjusted(-3, -3, 3, 3), 0.12 * unit, 0.12 * unit)
        painter.save()
        painter.translate(self._at - self._from)
        painter.setOpacity(0.85)
        self._draw(painter, self._layout.by_id[self._pressed], self._looks.get(self._pressed, Look("", "")), unit)
        painter.restore()

    def _edge(self, control: Control) -> QPen:
        chosen = control.id == self._selected
        return QPen(QColor("#FFFFFF" if chosen else self._theme.edge), 3 if chosen else 1)

    def _draw_key(self, painter: QPainter, control: Control, look: Look, unit: float) -> None:
        rect = self.rect_of(control)
        fill = QColor(self._theme.unlit)
        ink = self._theme.unlit_text
        if look.color:
            rgb = (
                self._layout.rgb(look.color) if control.kind == "pad" else LIT_BUTTON.get(control.led_color, "#FFFFFF")
            )
            fill, ink = QColor(rgb), ink_on(rgb)
        before = painter.opacity()
        painter.setPen(self._edge(control))
        if look.color and (self._dim or look.inherited):
            painter.setBrush(QColor(self._theme.unlit))
            painter.drawRoundedRect(rect, 0.1 * unit, 0.1 * unit)
            fill.setAlphaF(0.4 if self._dim else 0.45)
            ink = self._theme.on_faded
        painter.setBrush(fill)
        painter.drawRoundedRect(rect, 0.1 * unit, 0.1 * unit)
        words = {"clip_stop": "CLIP STOP", "shift": "SHIFT"}.get(control.role, look.label)
        self._draw_words(painter, rect, words, ink, unit * (0.17 if control.kind == "pad" else 0.15))
        wrong = look.missing or look.broken
        if wrong or look.blocked:  # a mark as well as a color, for anyone who can't tell red apart
            self._draw_corner(painter, rect, "!" if wrong else "\u26a0", ink, unit)
        painter.setOpacity(before)

    def _draw_hint(self, painter: QPainter, control: Control, words: str, unit: float) -> None:
        """Write a small note just above a Button, or under a Fader's name, over all the width beside the Pads."""
        rect = self.rect_of(control)
        font = QFont(self.font())
        font.setPixelSize(max(round(0.115 * unit), 7))
        painter.setFont(font)
        painter.setPen(QColor(self._theme.on_body))
        under = control.kind == "fader"
        top = rect.bottom() + 0.27 * unit if under else rect.top() - 0.56 * unit
        room = QRectF(rect.center().x() - 0.68 * unit, top, 1.36 * unit, 0.5 * unit)
        side = Qt.AlignmentFlag.AlignTop if under else Qt.AlignmentFlag.AlignBottom
        flags = Qt.AlignmentFlag.AlignHCenter | side | Qt.TextFlag.TextWordWrap
        needed = painter.boundingRect(room, flags, words)
        if needed.height() <= room.height():  # in a very small window there's no room, and the panel says it too
            painter.drawText(room, flags, words)

    def _draw_words(self, painter: QPainter, rect: QRectF, words: str, ink: str, size: float) -> None:
        font = QFont(self.font())
        font.setWeight(QFont.Weight.DemiBold)
        painter.setPen(QColor(ink))
        inner = rect.adjusted(3, 3, -3, -4)
        smallest = max(int(size * 0.7), 8)
        for pixels in range(max(int(size), smallest), smallest - 1, -1):  # a long word gets smaller before it's cut
            font.setPixelSize(pixels)
            fits = QFontMetricsF(font)
            if all(fits.horizontalAdvance(w) <= inner.width() for w in words.split()):
                break
        painter.setFont(font)
        if any(fits.horizontalAdvance(w) > inner.width() for w in words.split()):
            words = fits.elidedText(words, Qt.TextElideMode.ElideRight, inner.width())
        painter.drawText(inner, Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap, words)

    def _draw_corner(self, painter: QPainter, rect: QRectF, mark: str, ink: str, unit: float) -> None:
        font = QFont(self.font())
        font.setPixelSize(max(int(0.24 * unit), 9))
        font.setBold(True)
        painter.setFont(font)
        painter.setPen(QColor(ink))
        painter.drawText(rect.adjusted(0, 1, -0.09 * unit, 0), Qt.AlignmentFlag.AlignRight, mark)

    def _draw_fader(self, painter: QPainter, control: Control, look: Look, unit: float) -> None:
        rect = self.rect_of(control)
        track = QRectF(rect.center().x() - 0.07 * unit, rect.top(), 0.14 * unit, rect.height())
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(self._theme.groove))
        painter.drawRoundedRect(track, 0.07 * unit, 0.07 * unit)
        middle = QRectF(track.left(), rect.center().y() - 0.17 * unit, track.width(), 0.34 * unit)
        painter.setBrush(QColor("#5A5F69"))
        painter.drawRect(middle)
        cap = QRectF(rect.center().x() - 0.24 * unit, rect.center().y() - 0.13 * unit, 0.48 * unit, 0.26 * unit)
        painter.setBrush(QColor(self._theme.cap))
        painter.drawRoundedRect(cap, 3, 3)
        if control.id == self._selected:
            painter.setPen(self._edge(control))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            grow = 0.2 * unit
            painter.drawRoundedRect(rect.adjusted(-grow, -0.05 * unit, grow, 0.45 * unit), 0.1 * unit, 0.1 * unit)
        words = look.label or ("Scroll switch" if control.role == "scroll_switch" else "\u2014")
        with_note = control.role in NOTES
        half, height = (0.68, 0.24) if with_note else (0.5, 0.4)
        top = rect.bottom() + 0.02 * unit
        below = QRectF(rect.center().x() - half * unit, top, 2 * half * unit, max(height * unit, 15))
        self._draw_words(painter, below, words, self._theme.on_body, unit * 0.15)

    def _draw_note(self, painter: QPainter, words: str, unit: float) -> None:
        font = QFont(self.font())
        font.setPixelSize(int(max(0.3 * unit, 14)))
        font.setWeight(QFont.Weight.DemiBold)
        painter.setFont(font)
        size = QFontMetricsF(font).boundingRect(words)
        box = QRectF(0, 0, size.width() + unit, size.height() + 0.5 * unit)
        box.moveCenter(QPointF(self.width() / 2, self.height() / 2.6))
        painter.setPen(QPen(QColor(self._theme.warn_line), 1))
        painter.setBrush(QColor(DARK.warn_back))
        painter.drawRoundedRect(box, 10, 10)
        painter.setPen(QColor("#FFFFFF"))
        painter.drawText(box, Qt.AlignmentFlag.AlignCenter, words)
