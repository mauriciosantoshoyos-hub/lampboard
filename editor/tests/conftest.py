"""A pretend Daemon, and a window that talks to it."""

from __future__ import annotations

import json
import os
from collections.abc import Callable, Iterator
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import QSettings
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from pytestqt.qtbot import QtBot

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from lampboard_editor import data
from lampboard_editor.keyboard import Keyboard
from lampboard_editor.main_window import MainWindow
from lampboard_editor.places import make_safe, places
from lampboard_editor.tools import Tools

STATE: dict[str, Any] = {
    "type": "state", "paused": False, "locked": False, "halted": False, "mapping_mode": False,
    "controller": "connected", "permission": "not_needed", "active_layer": "default", "status_text": "Running",
    "causes": [], "lock_detection": "available", "started_by": "none", "notifications": "unknown",
}  # fmt: skip


class FakeDaemon:
    """Answers every request with yes, and keeps what it was asked."""

    def __init__(self, path: Path, protocol: int = 1) -> None:
        self.server = QLocalServer()
        self.server.listen(str(path))
        self.server.newConnection.connect(self._arrived)
        self.protocol = protocol
        self.greets = True
        self.asked: list[dict[str, Any]] = []
        self.answers: dict[str, dict[str, Any]] = {}
        self.state = dict(STATE)
        self.wires: list[QLocalSocket] = []

    def _arrived(self) -> None:
        wire = self.server.nextPendingConnection()
        self.wires.append(wire)
        wire.readyRead.connect(lambda: self._read(wire))
        if self.greets:
            self.send({"type": "hello", "protocol": self.protocol})
            self.send(self.state)

    def _read(self, wire: QLocalSocket) -> None:
        for line in bytes(wire.readAll().data()).splitlines():
            ask = json.loads(line)
            self.asked.append(ask)
            kind = ask["type"]
            if kind in ("enter_mapping_mode", "leave_mapping_mode"):
                self.change(mapping_mode=kind == "enter_mapping_mode")
            reply = {"reload_config": "config_result", "test_action": "test_result", "get_state": "state"}.get(
                kind, "command_result"
            )
            base = {"accepted": True} if reply == "config_result" else self.state if reply == "state" else {"ok": True}
            self.send({**base, "type": reply, **self.answers.get(kind, {}), "id": ask["id"]})

    def send(self, message: dict[str, Any]) -> None:
        """Send a message to whoever is connected."""
        for wire in self.wires:
            wire.write(json.dumps(message).encode() + b"\n")
            wire.flush()

    def change(self, **fields: Any) -> None:
        """Change the state and tell the Editor."""
        self.state = {**self.state, **fields}
        self.send(self.state)

    def count(self, kind: str) -> int:
        """Return how often something was asked."""
        return sum(a["type"] == kind for a in self.asked)

    def stop(self) -> None:
        """Go away, as if the Daemon ended."""
        for wire in self.wires:
            wire.abort()
        self.wires = []
        self.server.close()


APPS = {"firefox": "Firefox", "emacs": "Emacs", "kitty": "kitty"}


@pytest.fixture
def tools(tmp_path: Path) -> Tools:
    """Everything a window needs, in throwaway folders."""
    env = {"XDG_RUNTIME_DIR": str(tmp_path / "run"), "XDG_CONFIG_HOME": str(tmp_path / "config"),
           "XDG_STATE_HOME": str(tmp_path / "state"), "XDG_DATA_HOME": str(tmp_path / "data"), "XDG_DATA_DIRS": "/nowhere"}  # fmt: skip
    folder = tmp_path / "data/applications"
    folder.mkdir(parents=True)
    for name, title in APPS.items():
        (folder / f"{name}.desktop").write_text(f"[Desktop Entry]\nType=Application\nName={title}\nExec={name}\n")
    where = places("linux", tmp_path / "home", os.getuid(), env)
    (tmp_path / "home").mkdir()
    assert make_safe(where.runtime)
    return Tools(
        shared=data.load(data.find_folder(), "linux"), places=where, system="linux", home=tmp_path / "home", env=env,
        runner=lambda _: (127, ""), keyboard=Keyboard, language="en",
        options=QSettings(str(tmp_path / "options.ini"), QSettings.Format.IniFormat),
        now=lambda: datetime.now().astimezone(),
    )  # fmt: skip


@pytest.fixture
def daemon(tools: Tools) -> Iterator[FakeDaemon]:
    """A pretend Daemon, listening where the window looks."""
    fake = FakeDaemon(tools.places.socket)
    yield fake
    fake.stop()


@pytest.fixture
def open_window(qtbot: QtBot, tools: Tools) -> Callable[..., MainWindow]:
    """Return a function that opens the window, connected if there's a Daemon."""

    def make(*, connected: bool = True, **changes: Any) -> MainWindow:
        window = MainWindow(replace(tools, **changes))
        qtbot.addWidget(window, before_close_func=lambda w: setattr(w, "draft", w.saved))
        window.show()
        window.activateWindow()
        if connected:
            qtbot.waitUntil(lambda: window.link.is_connected and window.link.state.mapping_mode)
        return window

    return make
