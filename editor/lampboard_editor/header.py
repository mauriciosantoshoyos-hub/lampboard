"""The bar across the top: the Layer tabs, the Status Light and the main buttons."""

from __future__ import annotations

from collections.abc import Sequence
from functools import partial
from itertools import pairwise

from PySide6.QtCore import QPoint, Qt, QTimer, Signal
from PySide6.QtGui import QResizeEvent
from PySide6.QtWidgets import QButtonGroup, QFrame, QHBoxLayout, QPushButton, QScrollArea, QVBoxLayout, QWidget
from shiboken6 import isValid

from . import VERSION
from .model import DEFAULT
from .status import Status
from .tabs import Tab, nearest_slot
from .theme import LIGHTS
from .widgets import Lamp, button, words

LONGEST_STATUS = 48
EDGE, STEP = 40, 10  # how close to the edge a dragged tab scrolls the row, and how far each time


class Header(QWidget):
    """Shows what it's told, and reports clicks. It decides nothing itself."""

    layer_picked = Signal(str)
    layers_ordered = Signal(tuple)  # every Layer ID, in the new order
    add_wanted = Signal()
    delete_wanted = Signal()
    help_wanted = Signal()
    exit_wanted = Signal()

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("bar")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self._tabs = QWidget()
        self._tab_line = QHBoxLayout(self._tabs)
        self._tab_line.setContentsMargins(0, 0, 0, 0)
        self._group = QButtonGroup(self)
        self._shown: tuple[Tab, ...] = ()  # from left to right
        self._before: tuple[Tab, ...] = ()  # the order when a drag started
        self._dragged: Tab | None = None
        self._left = 0  # where the dragged tab's left edge should be on the screen
        self._scroller = QTimer(self, interval=20)  # keeps scrolling while a dragged tab is held at the edge
        self._scroller.timeout.connect(self._scroll)
        self._lamp, self._status = Lamp(), words("Connecting")
        self._status.setWordWrap(False)
        self._pill = QWidget()
        self._pill.setObjectName("pill")
        self._pill.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        inside = QHBoxLayout(self._pill)
        inside.setContentsMargins(12, 7, 14, 7)
        inside.addWidget(self._lamp)
        inside.addWidget(self._status)
        self.start_button = QPushButton("Start")
        self.pause_button = QPushButton("Pause")
        self.scan_button = QPushButton("Scan System")
        self.settings_button = QPushButton("Settings")
        self.settings_button.setCheckable(True)
        self.help_button = button("Help", self.help_wanted.emit, tip="What everything does (F1)")
        self.help_button.setShortcut("F1")
        self.exit_button = button("Exit", self.exit_wanted.emit, tip="Close the Editor. Your Pads keep working.")
        brand = words("Lampboard", "brand")
        brand.setWordWrap(False)
        version = words(VERSION, "quiet")
        version.setWordWrap(False)
        both = QVBoxLayout(self)
        both.setContentsMargins(20, 12, 20, 8)
        both.setSpacing(10)
        line = QHBoxLayout()
        line.setSpacing(12)
        both.addLayout(line)
        line.addWidget(brand)
        line.addWidget(version)
        line.addStretch(1)
        buttons = (self.start_button, self.pause_button, self.settings_button, self.help_button, self.exit_button)
        for widget in (self.scan_button, self._pill, *buttons):
            line.addWidget(widget)
        self._room = QScrollArea()  # with many Layers the tabs scroll, instead of making the window wider
        self._room.setObjectName("tabs")
        self._room.setWidget(self._tabs)
        self._room.setWidgetResizable(True)
        self._room.setFrameShape(QFrame.Shape.NoFrame)
        self._room.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        both.addWidget(self._room)

    def resizeEvent(self, event: QResizeEvent) -> None:
        """Keep the open Layer's tab in sight."""
        super().resizeEvent(event)
        self._follow()

    def _follow(self) -> None:
        chosen = self._group.checkedButton()
        if chosen is not None and isValid(chosen):
            self._room.ensureWidgetVisible(chosen, 80, 0)

    def show_tabs(self, tabs: Sequence[tuple[str, str]], current: str, *, can_edit: bool) -> None:
        """Show the Layer picker.

        Args:
            tabs: Layer IDs and their titles, the Default Layer first.
            current: The Layer that's open.
            can_edit: Whether Layers can be added and deleted.
        """
        self._dragged = None  # its tab is about to go
        self._scroller.stop()
        while item := self._tab_line.takeAt(0):
            if widget := item.widget():
                widget.hide()
                widget.deleteLater()
        shown: list[Tab] = []
        for name, title in tabs:
            tab = Tab(name, title, partial(self.layer_picked.emit, name))
            tab.setChecked(name == current)
            tab.dragged.connect(partial(self._drag, tab))
            tab.dropped.connect(self._drop)
            self._group.addButton(tab)
            self._tab_line.addWidget(tab)
            shown.append(tab)
        self._shown = tuple(shown)
        extra = [button("+ App Layer", self.add_wanted.emit, "add", "Give an app its own Pads")]
        if current != DEFAULT:
            extra.append(button("Delete Layer", self.delete_wanted.emit, "add"))
        for each in extra:
            each.setEnabled(can_edit)
            self._tab_line.addWidget(each)
        self._tab_line.addStretch(1)

        def settle() -> None:
            if isValid(self):
                bar = self._room.horizontalScrollBar().sizeHint().height()
                self._room.setFixedHeight(self._tab_line.sizeHint().height() + bar)
                self._follow()

        QTimer.singleShot(0, settle)  # the new tabs have no size until they're shown

    def _drag(self, tab: Tab, left: int) -> None:
        """Move a tab along with the pointer."""
        if self._dragged is None:
            if tab not in self._shown:
                return
            self._dragged, self._before = tab, self._shown
            self._scroller.start()
        self._left = left
        self._place()

    def _place(self) -> None:
        """Put the dragged tab where the pointer is, and the others around it."""
        tab = self._dragged
        if tab is None:
            return
        first, *others = (each for each in self._shown if each is not tab)
        gap = self._tab_line.spacing()
        start, widths = first.x() + first.width() + gap, [each.width() for each in others]
        left = self._tabs.mapFromGlobal(QPoint(self._left, 0)).x()
        slot = nearest_slot(left - start, widths, gap)
        self._arrange((first, *others[:slot], tab, *others[slot:]))
        tab.move(min(max(left, start), start + sum(widths) + gap * len(widths)), tab.y())
        tab.raise_()

    def _arrange(self, order: Sequence[Tab]) -> None:
        """Put the tabs in this order, each in its place."""
        if tuple(order) != self._shown:
            self._shown = tuple(order)
            for n, tab in enumerate(order):
                self._tab_line.removeWidget(tab)
                self._tab_line.insertWidget(n, tab)
            for one, following in pairwise(order):
                QWidget.setTabOrder(one, following)
        self._tab_line.invalidate()
        self._tab_line.activate()

    def _scroll(self) -> None:
        """Scroll the row while a tab is held at one of its ends."""
        tab, bar, view = self._dragged, self._room.horizontalScrollBar(), self._room.viewport()
        if tab is None:
            return
        left = view.mapFromGlobal(QPoint(self._left, 0)).x()
        way = (left + tab.width() > view.width() - EDGE) - (left < EDGE)
        before = bar.value()
        bar.setValue(before + way * STEP)
        if bar.value() != before:
            self._place()

    def _drop(self, keep: bool) -> None:
        """Let go of the dragged tab, and say what the new order is. Without keep, put it back."""
        if self._dragged is None:
            return
        self._dragged = None
        self._scroller.stop()
        self._arrange(self._shown if keep else self._before)
        if self._shown != self._before:
            self.layers_ordered.emit(tuple(tab.layer for tab in self._shown))

    def show_status(self, status: Status) -> None:
        """Show the Status Light. Hovering over it lists every cause."""
        self._lamp.set_color(LIGHTS[status.light.value])
        cut = len(status.text) > LONGEST_STATUS
        self._status.setText(status.text[: LONGEST_STATUS - 1] + "\u2026" if cut else status.text)
        self._pill.setToolTip("\n".join(status.causes) or status.text)
        self._pill.setAccessibleName(f"Status: {status.text}")
        self.start_button.setVisible(status.can_start)
