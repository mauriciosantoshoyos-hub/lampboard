"""The Editor's end of the Link: a Unix socket with one JSON object per line."""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from itertools import count
from typing import TypeAlias

from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtNetwork import QLocalSocket

from . import PROTOCOL
from .jsondoc import Kind, Node, SyntaxProblem, parse, text_of, whole_number
from .places import Places, make_safe
from .status import Connection, DaemonState, parse_state

RETRY_MS = 2000
HELLO_MS = 3000
MAX_LINE = 4 * 1024 * 1024

Answer: TypeAlias = Callable[[Node], None]


def split_lines(buffer: bytes) -> tuple[tuple[bytes, ...], bytes, bool]:
    """Split what has arrived into whole lines, the rest, and whether any line is over the limit."""
    *lines, rest = buffer.split(b"\n")
    return tuple(lines), rest, len(rest) > MAX_LINE or any(len(line) > MAX_LINE for line in lines)


class Link(QObject):
    """Keeps a connection to the Daemon, trying again every 2 seconds while there isn't one."""

    connection_changed = Signal()
    state_changed = Signal()
    control_used = Signal(str, str, int)
    show_requested = Signal(str, str, str)
    reload_finished = Signal(bool, str)
    bad_input = Signal()

    def __init__(self, places: Places, parent: QObject | None = None, protocol: int = PROTOCOL) -> None:
        super().__init__(parent)
        self._places = places
        self._protocol = protocol
        self._buffer = b""
        self._ids = count(1)
        self._waiting: dict[str, Answer] = {}
        self.connection = Connection.CONNECTING
        self.state = DaemonState()
        self.daemon_protocol = protocol
        self._socket = QLocalSocket(self)
        self._socket.connected.connect(self._connected)
        self._socket.disconnected.connect(self._lost)
        self._socket.errorOccurred.connect(self._failed)
        self._socket.readyRead.connect(self._read)
        self._retry = QTimer(self, singleShot=True, interval=RETRY_MS)
        self._retry.timeout.connect(self.connect_now)
        self._hello = QTimer(self, singleShot=True, interval=HELLO_MS)
        self._hello.timeout.connect(self._no_hello)

    @property
    def is_connected(self) -> bool:
        """Whether the Daemon has said hello."""
        return self.connection is Connection.CONNECTED

    def connect_now(self) -> None:
        """Try to connect, unless there's a connection or a reason never to."""
        if self.connection in (Connection.CONNECTED, Connection.MISMATCH, Connection.UNSAFE):
            return
        if not make_safe(self._places.runtime):
            self._become(Connection.UNSAFE)
            return
        if self._socket.state() == QLocalSocket.LocalSocketState.UnconnectedState:
            self._buffer = b""
            self._socket.connectToServer(str(self._places.socket))

    def close(self) -> None:
        """Hang up for good."""
        self._retry.stop()
        self._hello.stop()
        self._socket.blockSignals(True)
        self._socket.abort()

    def send(self, kind: str, answer: Answer | None = None, fields: Mapping[str, object] | None = None) -> bool:
        """Send a request, and say whether it went out.

        Args:
            kind: The request's name.
            answer: Called with the reply. It's never called if the connection is lost first.
            fields: What goes with the request.
        """
        if not self.is_connected:
            return False
        number = str(next(self._ids))
        if answer:
            self._waiting[number] = answer
        self._socket.write(json.dumps({"type": kind, "id": number, **(fields or {})}).encode() + b"\n")
        self._socket.flush()
        return True

    def _become(self, connection: Connection) -> None:
        if connection is not self.connection:
            self.connection = connection
            self.connection_changed.emit()

    def _connected(self) -> None:
        self._hello.start()

    def _no_hello(self) -> None:
        self._become(Connection.NOT_ANSWERING)
        self._socket.abort()
        self._retry.start()

    def _failed(self, error: QLocalSocket.LocalSocketError) -> None:
        if error == QLocalSocket.LocalSocketError.PeerClosedError:
            return  # _lost handles it
        self._hello.stop()
        if self.connection is not Connection.NOT_ANSWERING:
            self._become(Connection.NOT_STARTED)
        self._retry.start()

    def _lost(self) -> None:
        self._hello.stop()
        self._waiting = {}
        self.state = DaemonState()
        if self.connection in (Connection.MISMATCH, Connection.UNSAFE):
            return
        if self.connection is not Connection.NOT_ANSWERING:
            self._become(Connection.NOT_STARTED)
        self._retry.start()

    def _read(self) -> None:
        self._buffer += bytes(self._socket.readAll().data())
        lines, self._buffer, too_long = split_lines(self._buffer)
        for line in lines:
            doc = parse(line)
            if isinstance(doc, SyntaxProblem) or doc.kind is not Kind.OBJECT:
                too_long = True
                break
            self._take(doc)
        if too_long:
            self.bad_input.emit()
            self._socket.abort()

    def _take(self, doc: Node) -> None:
        kind = text_of(doc, "type")
        if kind == "hello":
            self._greet(doc)
            return
        if not self.is_connected:
            return
        answer = self._waiting.pop(text_of(doc, "id"), None)
        if answer:
            answer(doc)
        match kind:
            case "state":
                self.state = parse_state(doc)
                self.state_changed.emit()
            case "control_event":
                value = doc.get("value")
                self.control_used.emit(
                    text_of(doc, "control_id"), text_of(doc, "kind"), (whole_number(value) if value else None) or 0
                )
            case "show":
                self.show_requested.emit(text_of(doc, "target"), text_of(doc, "control_id"), text_of(doc, "layer"))
            case "config_result":
                accepted = doc.get("accepted")
                self.reload_finished.emit(accepted.truth if accepted else False, text_of(doc, "reason"))

    def _greet(self, doc: Node) -> None:
        self._hello.stop()
        version = doc.get("protocol")
        self.daemon_protocol = (whole_number(version) if version else None) or 0
        if self.daemon_protocol != self._protocol:
            self._become(Connection.MISMATCH)
            self._socket.abort()
            return
        self._become(Connection.CONNECTED)
