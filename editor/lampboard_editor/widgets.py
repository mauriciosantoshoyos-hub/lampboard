"""Small widgets that several screens use."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from functools import partial
from typing import TypeAlias

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPaintEvent
from PySide6.QtWidgets import (
    QComboBox,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)  # fmt: skip

Button: TypeAlias = tuple[str, Callable[[], object]]


def button(text: str, click: Callable[[], object], name: str = "", tip: str = "") -> QPushButton:
    """Return a button. name picks its look from the style sheet."""
    out = QPushButton(text)
    out.setObjectName(name)
    out.setToolTip(tip)
    out.clicked.connect(lambda: click())
    return out


def words(text: str, name: str = "", *, selectable: bool = False) -> QLabel:
    """Return a label that wraps. name picks its look from the style sheet."""
    out = QLabel(text)
    out.setObjectName(name)
    out.setWordWrap(True)
    out.setTextFormat(Qt.TextFormat.PlainText)
    if selectable:
        out.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    return out


def fit(panel: QScrollArea, body: QWidget) -> None:
    """Put a column of widgets in a panel, and keep it as narrow as the panel.

    Long words and long lists would otherwise make the column wider than the panel, and cut off its right side.
    A scroll bar appears if it still doesn't fit, such as with very large type.
    """
    for label in body.findChildren(QLabel):
        if label.wordWrap():
            label.setMinimumWidth(1)
    for box in body.findChildren(QComboBox):
        box.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        box.setMinimumContentsLength(8)
    panel.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
    panel.setWidget(body)


def copyable(text: str, copy: Callable[[], object]) -> QWidget:
    """Return a line of text that can be selected and scrolled, with a button that copies it."""
    field = QLineEdit(text)
    field.setReadOnly(True)
    field.setCursorPosition(0)
    field.setAccessibleName(text)
    field.setToolTip(text)
    return row(field, button("Copy", copy), stretch=0)


def row(*widgets: QWidget, stretch: int = -1, gap: int = 8) -> QWidget:
    """Return widgets side by side. stretch is the one that takes the spare room."""
    out = QWidget()
    line = QHBoxLayout(out)
    line.setContentsMargins(0, 0, 0, 0)
    line.setSpacing(gap)
    for i, widget in enumerate(widgets):
        line.addWidget(widget, 1 if i == stretch else 0)
    if stretch < 0:
        line.addStretch(1)
    return out


class Section(QWidget):
    """A part of a panel under a clear title, with a line above it. Clicking the title folds it away, or opens it."""

    folded = Signal(bool)

    def __init__(self, title: str, *, closed: bool = False) -> None:
        super().__init__()
        self._title = title
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 14, 0, 0)
        column.setSpacing(14)
        line = QWidget()
        line.setObjectName("rule")
        line.setFixedHeight(1)
        line.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        column.addWidget(line)
        self.header = button("", lambda: self.fold(self.is_open), "section")
        self.header.setCursor(Qt.CursorShape.PointingHandCursor)
        column.addWidget(self.header)
        self._body = QWidget()
        self.inside = QVBoxLayout(self._body)
        self.inside.setContentsMargins(0, 0, 0, 0)
        self.inside.setSpacing(14)
        column.addWidget(self._body)
        self.is_open = not closed
        self._show()

    def fold(self, closed: bool) -> None:
        """Fold it away, or open it."""
        if closed == self.is_open:
            self.is_open = not closed
            self._show()
            self.folded.emit(closed)

    def _show(self) -> None:
        self._body.setVisible(self.is_open)
        arrow = "\u25be" if self.is_open else "\u25b8"
        self.header.setText(f"{arrow}  {self._title}")
        self.header.setAccessibleName(f"{self._title}, {'open' if self.is_open else 'closed'}")
        self.header.setToolTip("Hide this section" if self.is_open else "Show this section")


def swatches(
    colors: Sequence[tuple[str, str]], chosen: str, pick: Callable[[str], object], columns: int = 6
) -> QWidget:
    """Return a grid of color buttons.

    Args:
        colors: Each color's name and screen value, which is "" for an empty swatch that stands for no color.
        chosen: The name of the one that's picked, or "".
        pick: What to call with a name when one is clicked.
        columns: How many go side by side.
    """
    out = QWidget()
    grid = QGridLayout(out)
    grid.setContentsMargins(0, 0, 0, 0)
    grid.setSpacing(8)
    for i, (name, rgb) in enumerate(colors):
        title = name.capitalize().replace("-", ", shade ")
        swatch = button("\u2713" if name == chosen else "", partial(pick, name), tip=title)
        swatch.setAccessibleName(title + (", selected" if name == chosen else ""))
        mark = "#0E1013" if rgb else "#F5A524"
        edge = f"3px solid {'#FFFFFF' if rgb else mark}" if name == chosen else "1px solid #3A3E46"
        if not rgb and name != chosen:
            edge = "2px dashed #8B9099"
        swatch.setStyleSheet(
            f"QPushButton {{ background: {rgb or 'transparent'}; color: {mark}; border: {edge}; border-radius: 8px; "
            f"font-weight: 700; padding: 0; min-height: 34px; min-width: 22px; }} "
            f"QPushButton:focus {{ border: 3px solid #F5A524; }}"
        )
        swatch.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        grid.addWidget(swatch, i // columns, i % columns)
    return out


def labelled(text: str, widget: QWidget) -> QWidget:
    """Return a widget with its label above it."""
    out = QWidget()
    column = QVBoxLayout(out)
    column.setContentsMargins(0, 0, 0, 0)
    column.setSpacing(6)
    title = words(text, "soft")
    title.setBuddy(widget)
    widget.setAccessibleName(text)
    column.addWidget(title)
    column.addWidget(widget)
    return out


class Lamp(QWidget):
    """The Status Light's dot."""

    def __init__(self) -> None:
        super().__init__()
        self._color = "#8B9099"
        self.setFixedSize(12, 12)

    def set_color(self, rgb: str) -> None:
        """Change its color."""
        self._color = rgb
        self.update()

    def paintEvent(self, event: QPaintEvent) -> None:
        """Draw the dot."""
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(self._color))
        painter.drawEllipse(self.rect().adjusted(1, 1, -1, -1))
        painter.end()


class Notices(QWidget):
    """Editor banners: bars across the top, each with its own buttons. The newest question is on top."""

    def __init__(self) -> None:
        super().__init__()
        self._column = QVBoxLayout(self)
        self._column.setContentsMargins(0, 0, 0, 0)
        self._column.setSpacing(0)
        self._bars: dict[str, tuple[str, QWidget]] = {}

    def show_notice(self, key: str, text: str, buttons: Sequence[Button] = ()) -> None:
        """Show a banner, in place of the last one with the same key."""
        if self._bars.get(key, ("", self))[0] == text:
            return
        self.clear_notice(key)
        bar = QWidget()
        bar.setObjectName("banner")
        bar.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        line = QHBoxLayout(bar)
        line.setContentsMargins(24, 10, 24, 10)
        label = words(text)
        label.setAccessibleName(text)
        line.addWidget(label, 1)
        for i, (title, click) in enumerate(buttons):
            line.addWidget(button(title, click, "primary" if i == 0 and len(buttons) > 1 else ""))
        self._bars[key] = (text, bar)
        self._column.insertWidget(0, bar)

    def clear_notice(self, key: str) -> None:
        """Take a banner away, if it's there."""
        _, bar = self._bars.pop(key, ("", None))
        if bar:
            self._column.removeWidget(bar)
            bar.hide()
            bar.deleteLater()

    def text_of(self, key: str) -> str:
        """Return what a banner says, or "" if it isn't shown."""
        return self._bars.get(key, ("", None))[0]

    def press(self, key: str, title: str) -> None:
        """Click a banner's button by its title."""
        _, bar = self._bars[key]
        if bar:
            next(b for b in bar.findChildren(QPushButton) if b.text() == title).click()
