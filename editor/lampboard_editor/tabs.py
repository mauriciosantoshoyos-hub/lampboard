"""The Layer tabs: which order they're in, and dragging them to change it."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from itertools import accumulate

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QKeyEvent, QMouseEvent
from PySide6.QtWidgets import QApplication, QPushButton

from .model import DEFAULT, Layer


def in_tab_order(layers: Sequence[Layer], order: Sequence[str]) -> tuple[Layer, ...]:
    """Return Layers in the order of their tabs.

    Args:
        layers: The Layers, in any order.
        order: The IDs the person has put in order. Layers that aren't in it go last, as they were.

    Returns:
        The same Layers, with the Default Layer always first.
    """
    place = {name: n for n, name in enumerate(order)}
    return tuple(sorted(layers, key=lambda each: (each.id != DEFAULT, place.get(each.id, len(place)))))


def nearest_slot(left: float, widths: Sequence[int], gap: int) -> int:
    """Return which place among the other tabs a dragged one is closest to.

    Args:
        left: The dragged tab's left edge, measured from where the first of the others can start.
        widths: How wide the other tabs are, from left to right.
        gap: The space between two tabs.
    """
    starts = tuple(accumulate((w + gap for w in widths), initial=0))
    return min(range(len(starts)), key=lambda n: abs(starts[n] - left))


class Tab(QPushButton):
    """One Layer's tab. It reports being dragged, and the Header moves it."""

    dragged = Signal(int)  # where its left edge should be on the screen
    dropped = Signal(bool)  # whether to keep the new order

    def __init__(self, layer: str, title: str, picked: Callable[[], object]) -> None:
        super().__init__(title)
        self.layer = layer
        self.setObjectName("tab")
        self.setToolTip("" if layer == DEFAULT else f"{layer}\nDrag to move")
        self.setCheckable(True)
        self.clicked.connect(lambda: picked())
        self._grip: int | None = None  # how far into the tab the button went down
        self._dragging = False

    def mousePressEvent(self, event: QMouseEvent) -> None:
        """Remember where the button went down. It's a click or the start of a drag."""
        super().mousePressEvent(event)
        if event.button() is Qt.MouseButton.LeftButton and self.layer != DEFAULT:
            self._grip = int(event.position().x())

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        """Drag the tab along once the pointer has gone far enough."""
        if self.layer == DEFAULT:
            super().mouseMoveEvent(event)
        if self._grip is None:
            return
        if not self._dragging and abs(event.position().x() - self._grip) >= QApplication.startDragDistance():
            self._dragging = True
            self._lift(True)
            self.setDown(False)  # so that letting go isn't a click
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
        if self._dragging:
            self.dragged.emit(int(event.globalPosition().x()) - self._grip)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        """Drop the tab, or open its Layer if it wasn't dragged."""
        if event.button() is Qt.MouseButton.LeftButton:
            self._stop(keep=True)
        super().mouseReleaseEvent(event)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        """Put the tab back if Escape is pressed during a drag."""
        if self._dragging and event.key() == Qt.Key.Key_Escape:
            self._stop(keep=False)
        else:
            super().keyPressEvent(event)

    def _lift(self, lifted: bool) -> None:
        """Make the tab stand out from the ones it's dragged over."""
        self.setProperty("dragging", lifted)
        self.style().unpolish(self)
        self.style().polish(self)

    def _stop(self, *, keep: bool) -> None:
        dragged, self._dragging, self._grip = self._dragging, False, None
        if dragged:
            self.unsetCursor()
            self._lift(False)
            self.dropped.emit(keep)
