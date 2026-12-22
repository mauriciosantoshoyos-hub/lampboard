"""Small windows that ask one thing."""

from __future__ import annotations

from collections.abc import Collection, Sequence

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QLineEdit, QListWidget, QListWidgetItem, QPlainTextEdit, QVBoxLayout, QWidget

from .widgets import button, row, words


class Confirm(QDialog):
    """Shows a question and some lines, with one or two ways to go ahead. With no action it can only be closed.

    exec returns 0 for Cancel, 1 for the action, and OTHER for the other one.
    """

    OTHER = 2

    def __init__(
        self, title: str, lines: Sequence[str], action: str, parent: QWidget | None = None, *, other: str = ""
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Lampboard")
        self.setMinimumWidth(480)
        column = QVBoxLayout(self)
        column.setContentsMargins(24, 20, 24, 20)
        column.setSpacing(14)
        column.addWidget(words(title, "heading"))
        if len(lines) > 3:
            box = QPlainTextEdit("\n".join(lines), readOnly=True)
            box.setMinimumHeight(180)
            column.addWidget(box)
        else:
            column.addWidget(words("\n".join(lines)))
        close = button("Cancel" if action else "Close", self.reject)
        close.setDefault(True)
        go = [button(other, lambda: self.done(self.OTHER))] if other else []
        go += [button(action, self.accept, "primary")] if action else []
        column.addWidget(row(words(""), close, *go, stretch=0))


class AppPicker(QDialog):
    """Asks which app gets a Layer: one from the last Scan, or an App ID that's typed in."""

    def __init__(
        self, apps: Sequence[tuple[str, str]], taken: Collection[str], *, scanned: bool, parent: QWidget | None = None
    ) -> None:
        """Open the picker.

        Args:
            apps: App IDs and names to offer.
            taken: App IDs that can't be picked: the ones with a Layer, and the Editor's own.
            scanned: Whether there has been a Scan.
            parent: The window it belongs to.
        """
        super().__init__(parent)
        self.setWindowTitle("Add App Layer")
        self.setMinimumSize(420, 460)
        self.chosen = ""
        self._taken = taken
        self.field = QLineEdit()
        self.field.setPlaceholderText("Search, or type an App ID such as firefox.desktop")
        self.list = QListWidget()
        for app_id, name in apps:
            item = QListWidgetItem(name)
            item.setData(Qt.ItemDataRole.UserRole, app_id)
            item.setToolTip(app_id)
            self.list.addItem(item)
        self._add = button("Add", self._accept, "primary")
        self._add.setEnabled(False)
        column = QVBoxLayout(self)
        column.setContentsMargins(20, 18, 20, 18)
        column.setSpacing(12)
        column.addWidget(words("Which app gets its own Pads?", "heading"))
        if not scanned:
            column.addWidget(words("Scan your system first to pick from a list, or type the App ID.", "quiet"))
        column.addWidget(self.field)
        column.addWidget(self.list, 1)
        column.addWidget(row(words(""), button("Cancel", self.reject), self._add, stretch=0))
        self.field.textChanged.connect(self._search)
        self.list.itemSelectionChanged.connect(self._update)
        self.list.itemDoubleClicked.connect(lambda _: self._accept())

    def _search(self, text: str) -> None:
        for i in range(self.list.count()):
            item = self.list.item(i)
            item.setHidden(text.casefold() not in item.text().casefold())
        self._update()

    def _pick(self) -> str:
        items = [i for i in self.list.selectedItems() if not i.isHidden()]
        if items:
            return str(items[0].data(Qt.ItemDataRole.UserRole))
        text = self.field.text().strip()
        return text if "." in text and " " not in text and text not in self._taken else ""

    def _update(self) -> None:
        self._add.setEnabled(bool(self._pick()))

    def _accept(self) -> None:
        self.chosen = self._pick()
        if self.chosen:
            self.accept()
