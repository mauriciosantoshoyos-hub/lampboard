"""The panel for coloring a whole row of Pads."""

from __future__ import annotations

from collections.abc import Sequence
from functools import partial

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QButtonGroup, QFrame, QPushButton, QRadioButton, QScrollArea, QVBoxLayout, QWidget

from .layout import Color
from .rows import LEFT, RIGHT, SAME, RowColor
from .widgets import button, fit, row, swatches, words

NONE = "none"
"""The name of the empty swatch, for a row without a color of its own."""

WAYS = (
    (RIGHT, "Left to right"),
    (LEFT, "Right to left"),
    (SAME, "The same color on every Pad"),
)


class RowPanel(QFrame):
    """Colors one row. Every change is reported at once, and nothing is saved until Save."""

    changed = Signal(object)
    cleared = Signal()
    default_wanted = Signal(bool)
    every_row_wanted = Signal(str)
    save_clicked = Signal()
    cancel_clicked = Signal()

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("panel")
        self._scroll = QScrollArea()
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QFrame.Shape.NoFrame)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(4, 4, 4, 4)
        outer.addWidget(self._scroll)
        self.row = 0
        self.way = RIGHT
        self.save_button = QPushButton()
        self.cancel_button = QPushButton()
        self.message = words("", "quiet")

    def show_row(
        self,
        number: int,
        layer: str,
        now: RowColor | None,
        pads: int,
        palette: Sequence[Color],
        *,
        shows_default: bool | None,
        dirty: bool,
    ) -> None:
        """Show a row from scratch.

        Args:
            number: The row, counting from the top.
            layer: What the open Layer is called.
            now: What the row is colored with, or None if its Pads don't follow one color.
            pads: How many of its Pads are set on this Layer.
            palette: The colors to offer.
            shows_default: Whether the Default Layer shows through in it, or None if that isn't possible.
            dirty: Whether there's anything to save.
        """
        if number != self.row:
            self.way = RIGHT
        if now:
            self.way = now.way
        self.row = number
        body = QWidget()
        body.setObjectName("panelBody")
        column = QVBoxLayout(body)
        column.setContentsMargins(18, 16, 18, 16)
        column.setSpacing(14)
        column.addWidget(words(f"{layer} \u00b7 Row {number}", "quiet"))
        column.addWidget(words("Row Color", "title"))
        if pads:
            self._add_choices(column, now, palette)
        else:
            column.addWidget(words("There's nothing to color in this row yet. Set a Pad on this layer first.", "note"))
        if shows_default is not None:
            title = "Stop Showing the Default Layer" if shows_default else "Show the Default Layer Here"
            column.addWidget(words("Empty Pads in this row", "soft"))
            column.addWidget(row(button(title, lambda: self.default_wanted.emit(not shows_default))))
            text = "They do what they do on the Default Layer." if shows_default else "They're dark and do nothing."
            column.addWidget(words(text, "quiet"))
        self.save_button = button("Save", self.save_clicked.emit, "primary")
        self.message = words("", "quiet")
        self.cancel_button = button("Cancel", self.cancel_clicked.emit, tip="Undo every change since the last save")
        column.addWidget(row(self.cancel_button, self.save_button, stretch=1, gap=10))
        column.addWidget(self.message)
        column.addWidget(words("Every row", "soft"))
        column.addWidget(row(button("Color Every Row", lambda: self.every_row_wanted.emit(self.way))))
        column.addWidget(words("Gives each row on this layer a color of its own, going the way picked above.", "quiet"))
        column.addStretch(1)
        self.set_dirty(dirty)
        fit(self._scroll, body)

    def _add_choices(self, column: QVBoxLayout, now: RowColor | None, palette: Sequence[Color]) -> None:
        column.addWidget(words("Color", "soft"))
        colors = [(NONE, ""), *((c.name, c.rgb) for c in palette)]
        column.addWidget(swatches(colors, now.color if now else NONE, self._pick, columns=7))
        if now is None:
            column.addWidget(words("None: each Pad has its own color. Click a Pad to change it.", "quiet"))
        column.addWidget(words("Which way it goes", "soft"))
        self._ways = QButtonGroup(self)
        for way, title in WAYS:
            choice = QRadioButton(title)
            choice.setChecked(way == self.way)
            choice.toggled.connect(partial(self._turn, way, now))
            self._ways.addButton(choice)
            column.addWidget(choice)
        column.addWidget(
            words("Left to right puts the strongest shade on the left. A Pad added to this row later fits in.", "note")
        )

    def set_dirty(self, dirty: bool) -> None:
        """Say whether there's anything to save."""
        self.save_button.setText("Save" if dirty else "Saved")
        self.save_button.setEnabled(dirty)
        self.cancel_button.setEnabled(dirty)

    def say(self, text: str) -> None:
        """Show how a save went."""
        self.message.setText(text)

    def _pick(self, color: str) -> None:
        if color == NONE:
            self.cleared.emit()
        else:
            self.changed.emit(RowColor(color, self.way))

    def _turn(self, way: str, now: RowColor | None, on: bool) -> None:
        if on:
            self.way = way
            if now:
                self.changed.emit(RowColor(now.color, way))
