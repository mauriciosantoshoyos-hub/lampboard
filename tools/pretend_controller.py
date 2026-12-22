"""A pretend APC mini mk2 in a window, for trying Lampboard without the real one.

It talks MIDI bytes to "lampboard-daemon --simulate <socket>". Click a Pad or Button to press it, hold Shift with the
checkbox, and drag the Faders. The Pads show the colors the Daemon sends.

Usage: python3 tools/pretend_controller.py <socket>
"""

from __future__ import annotations

import socket
import sys
from functools import partial

from PySide6.QtCore import QSocketNotifier, Qt
from PySide6.QtWidgets import QApplication, QCheckBox, QGridLayout, QPushButton, QSlider, QWidget


class Pretend(QWidget):
    """The window. It holds the socket and one button per Pad."""

    def __init__(self, path: str) -> None:
        super().__init__()
        self.setWindowTitle("Pretend APC mini mk2")
        self.wire = socket.socket(socket.AF_UNIX)
        self.wire.connect(path)
        self.colors = {9: "#FF5400", 96: "#FF7F00", 13: "#FFFF00", 73: "#BDFF2D", 21: "#00FF00", 77: "#00FF87",
                       36: "#4CC3FF", 45: "#0000FF", 81: "#7A00FF", 53: "#FF00FF", 56: "#FF4C87", 3: "#FFFFFF",
                       5: "#FF0000"}  # fmt: skip
        self.keys: dict[int, QPushButton] = {}
        grid = QGridLayout(self)
        for row in range(8):
            for column in range(8):
                self.add_key(grid, (7 - row) * 8 + column, row, column)
            self.add_key(grid, 112 + row, row, 8)
        for column in range(8):
            self.add_key(grid, 100 + column, 8, column)
        shift = QCheckBox("Shift")
        shift.toggled.connect(lambda on: self.wire.sendall(bytes((0x90 if on else 0x80, 122, 127 if on else 0))))
        grid.addWidget(shift, 8, 8)
        for column in range(9):
            slider = QSlider(Qt.Orientation.Vertical)
            slider.setRange(0, 127)
            slider.setValue(64)
            slider.setMinimumHeight(120)
            slider.valueChanged.connect(partial(self.move_fader, 48 + column))
            grid.addWidget(slider, 9, column)
        self.watch = QSocketNotifier(self.wire.fileno(), QSocketNotifier.Type.Read, self)
        self.watch.activated.connect(self.read_lights)

    def add_key(self, grid: QGridLayout, note: int, row: int, column: int) -> None:
        """Add one Pad or Button."""
        key = QPushButton()
        key.setFixedSize(46, 46 if note < 64 else 28)
        key.setAccessibleName(f"note {note}")
        key.pressed.connect(lambda: self.wire.sendall(bytes((0x90, note, 127))))
        key.released.connect(lambda: self.wire.sendall(bytes((0x80, note, 0))))
        self.keys[note] = key
        grid.addWidget(key, row, column)

    def move_fader(self, number: int, value: int) -> None:
        """Send a Fader's new value."""
        self.wire.sendall(bytes((0xB0, number, value)))

    def read_lights(self) -> None:
        """Show the lights the Daemon sent. Start-up SysEx messages are skipped."""
        got = self.wire.recv(4096)
        if not got:
            QApplication.quit()
        i = 0
        while i + 2 < len(got):
            if got[i] == 0xF0:
                i = got.index(0xF7, i) + 1
                continue
            channel, note, value = got[i] & 0x0F, got[i + 1], got[i + 2]
            i += 3
            if key := self.keys.get(note):
                lit = self.colors.get(value, "#888") if note < 64 else {1: "#3FCF8E", 2: "#F5A524"}.get(value, "#333")
                key.setStyleSheet(f"background: {lit if value else '#333'}; border-radius: 6px;"
                                  + (" border: 4px solid #333;" if note < 64 and channel < 6 and value else ""))  # fmt: skip


if __name__ == "__main__":
    app = QApplication(sys.argv[:1])
    window = Pretend(sys.argv[1])
    window.show()
    sys.exit(app.exec())
