"""The Logs Panel: both programs' logs, and Copy Diagnostics."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QCheckBox, QComboBox, QDialog, QPlainTextEdit, QVBoxLayout, QWidget

from .logbook import LEVELS, list_logs, readable, tail
from .widgets import button, row, words

REFRESH_MS = 1500


class LogsPanel(QDialog):
    """Lists the Live Files and every Log Backup, newest first, and shows the end of one."""

    def __init__(self, folder: Path, save_diagnostics: Callable[[bool], str], parent: QWidget | None = None) -> None:
        """Open the panel.

        Args:
            folder: The log folder.
            save_diagnostics: Asks where to save the zip and saves it. It's given whether to include the setup, and
                returns what to tell the person.
            parent: The window it belongs to.
        """
        super().__init__(parent)
        self.setWindowTitle("Lampboard Logs")
        self.resize(900, 600)
        self._folder = folder
        self.files = QComboBox()
        self.level = QComboBox()
        for name in LEVELS:
            self.level.addItem(f"{name} and worse" if name != "error" else "errors only", name)
        self.level.setCurrentIndex(LEVELS.index("debug"))
        self.text = QPlainTextEdit(readOnly=True)
        self.text.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.config_box = QCheckBox("Include my setup (it holds your commands, links and file paths)")
        self.outcome = words("", "quiet")
        column = QVBoxLayout(self)
        column.setContentsMargins(18, 18, 18, 18)
        column.setSpacing(12)
        column.addWidget(row(self.files, self.level, button("Refresh", self.refresh), stretch=0))
        column.addWidget(self.text, 1)
        save = button(
            "Copy Diagnostics\u2026", lambda: self.outcome.setText(save_diagnostics(self.config_box.isChecked()))
        )
        column.addWidget(row(self.config_box, save, stretch=0))
        column.addWidget(self.outcome)
        self.files.activated.connect(lambda _: self.show_file())
        self.level.activated.connect(lambda _: self.show_file())
        self._shown = ""
        self._timer = QTimer(self, interval=REFRESH_MS)
        self._timer.timeout.connect(self.show_file)
        self._timer.start()
        self.refresh()

    def refresh(self) -> None:
        """List the files again."""
        before = self.files.currentText()
        self.files.clear()
        self.files.addItems([f.name for f in list_logs(self._folder)])
        self.files.setCurrentIndex(max(self.files.findText(before), 0))
        self.show_file()

    def show_file(self) -> None:
        """Show the end of the chosen file, newest line first."""
        name, level = self.files.currentText(), str(self.level.currentData())
        lines = [r for line in tail(self._folder / name) if (r := readable(line, level))] if name else []
        text = "\n".join(reversed(lines)) or "Nothing here yet."
        if text != self._shown:
            self._shown = text
            self.text.setPlainText(text)
