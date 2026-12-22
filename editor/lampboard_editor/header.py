"""The bar across the top: the Layer tabs, the Status Light and the main buttons."""

from __future__ import annotations

from collections.abc import Sequence
from functools import partial

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QButtonGroup, QHBoxLayout, QPushButton, QWidget

from .model import DEFAULT
from .status import Status
from .theme import LIGHTS
from .widgets import Lamp, button, words

LONGEST_STATUS = 48


class Header(QWidget):
    """Shows what it's told, and reports clicks. It decides nothing itself."""

    layer_picked = Signal(str)
    add_wanted = Signal()
    delete_wanted = Signal()

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("bar")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self._tabs = QWidget()
        self._tab_line = QHBoxLayout(self._tabs)
        self._tab_line.setContentsMargins(0, 0, 0, 0)
        self._group = QButtonGroup(self)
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
        brand = words("Lampboard", "brand")
        brand.setWordWrap(False)
        line = QHBoxLayout(self)
        line.setContentsMargins(20, 12, 20, 12)
        line.setSpacing(12)
        line.addWidget(brand)
        line.addWidget(self._tabs)
        line.addStretch(1)
        for widget in (self.scan_button, self._pill, self.start_button, self.pause_button, self.settings_button):
            line.addWidget(widget)

    def show_tabs(self, tabs: Sequence[tuple[str, str]], current: str, *, can_edit: bool) -> None:
        """Show the Layer picker.

        Args:
            tabs: Layer IDs and their titles, the Default Layer first.
            current: The Layer that's open.
            can_edit: Whether Layers can be added and deleted.
        """
        while item := self._tab_line.takeAt(0):
            if widget := item.widget():
                widget.hide()
                widget.deleteLater()
        for name, title in tabs:
            tab = button(title, partial(self.layer_picked.emit, name), "tab", "" if name == DEFAULT else name)
            tab.setCheckable(True)
            tab.setChecked(name == current)
            self._group.addButton(tab)
            self._tab_line.addWidget(tab)
        extra = [button("+ App Layer", self.add_wanted.emit, "add", "Give an app its own Pads")]
        if current != DEFAULT:
            extra.append(button("Delete Layer", self.delete_wanted.emit, "add"))
        for each in extra:
            each.setEnabled(can_edit)
            self._tab_line.addWidget(each)

    def show_status(self, status: Status) -> None:
        """Show the Status Light. Hovering over it lists every cause."""
        self._lamp.set_color(LIGHTS[status.light.value])
        cut = len(status.text) > LONGEST_STATUS
        self._status.setText(status.text[: LONGEST_STATUS - 1] + "\u2026" if cut else status.text)
        self._pill.setToolTip("\n".join(status.causes) or status.text)
        self._pill.setAccessibleName(f"Status: {status.text}")
        self.start_button.setVisible(status.can_start)
