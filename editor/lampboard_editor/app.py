"""Start the Editor: one window at a time, with every crash logged."""

from __future__ import annotations

import argparse
import fcntl
import locale
import os
import sys
import traceback
from datetime import datetime
from pathlib import Path
from types import TracebackType

from PySide6.QtCore import QSettings
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import QApplication

from . import VERSION, WM_CLASS, data, login, reset
from .keyboard import Keyboard, read_x11
from .main_window import MainWindow
from .places import Places, make_safe, places
from .store import Store
from .tools import Tools


def take_lock(path: Path) -> int | None:
    """Take the lock that keeps the Editor to one window. Return None if another Editor has it.

    The lock lasts until this process ends, even if it crashes.
    """
    handle = os.open(path, os.O_CREAT | os.O_RDWR | os.O_CLOEXEC, 0o600)
    try:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        os.close(handle)
        return None
    return handle


def raise_other(path: Path) -> None:
    """Ask the Editor that's already open to come to the front."""
    socket = QLocalSocket()
    socket.connectToServer(str(path))
    if socket.waitForConnected(1000):
        socket.write(b"show\n")
        socket.waitForBytesWritten(1000)
        socket.disconnectFromServer()


def listen_for_others(path: Path, window: MainWindow) -> QLocalServer:
    """Come to the front whenever a second Editor is started."""
    server = QLocalServer(window)
    server.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)
    path.unlink(missing_ok=True)
    server.listen(str(path))

    def arrived() -> None:
        while other := server.nextPendingConnection():
            other.disconnected.connect(other.deleteLater)
            window.come_forward()

    server.newConnection.connect(arrived)
    return server


def make_tools(where: Places, system: str) -> Tools:
    """Gather everything the window needs from this computer."""
    shared = data.load(data.find_folder(), system)

    def keyboard() -> Keyboard:
        return Keyboard(shared.mac_keys) if system == "mac" else read_x11(shared.keysyms)

    return Tools(
        shared=shared,
        places=where,
        system=system,
        home=Path.home(),
        env=os.environ,
        runner=login.run,
        keyboard=keyboard,
        language=(locale.getlocale()[0] or "en").split("_")[0],
        options=QSettings("lampboard", "editor"),
        now=lambda: datetime.now().astimezone(),
    )


def catch_crashes(window: MainWindow) -> None:
    """Log an exception that nothing caught, and say so, instead of losing it."""

    def hook(kind: type[BaseException], error: BaseException, where: TracebackType | None) -> None:
        traceback.print_exception(kind, error, where)
        frames = traceback.extract_tb(where)
        place = f"{Path(frames[-1].filename).name}:{frames[-1].lineno}" if frames else "unknown"
        window.log.write("error", "editor.crash", "Something in the Editor went wrong", error=kind.__name__, at=place)
        close = ("Close", lambda: window.notices.clear_notice("crash"))
        window.notices.show_notice(
            "crash", "Something went wrong in the Editor. The details are in the logs.", (close,)
        )

    sys.excepthook = hook


def main() -> int:
    """Run the Editor and return its exit code."""
    parser = argparse.ArgumentParser(prog="lampboard-editor", description="Set up Lampboard's controller.")
    parser.add_argument("--version", action="version", version=f"lampboard-editor {VERSION}")
    parser.add_argument(
        "--setup-if-needed", action="store_true", help="open only if First-Launch Setup hasn't been done"
    )
    # These are for lampboard reset, which has the Daemon use the new files afterwards.
    parser.add_argument("--reset", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--pads-only", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--yes", action="store_true", help=argparse.SUPPRESS)
    args, rest = parser.parse_known_args()
    system = "mac" if sys.platform == "darwin" else "linux"
    if args.reset:
        tools = make_tools(places(system, Path.home(), os.getuid(), os.environ), system)
        said, done = reset.from_terminal(
            tools,
            Store(tools.places.config, tools.shared.book, tools.now, tools.shared.apps),
            pads_only=args.pads_only,
            yes=args.yes,
        )
        print(said)
        return 0 if done else 1
    # The Daemon knows the Editor's window by this name. Qt takes WM_CLASS from the program's name.
    app = QApplication([WM_CLASS, *rest])
    app.setApplicationName(WM_CLASS)
    app.setApplicationDisplayName("Lampboard")
    app.setDesktopFileName(WM_CLASS)
    where = places(system, Path.home(), os.getuid(), os.environ)
    safe = make_safe(where.runtime)
    lock = take_lock(where.editor_lock) if safe else None
    options = QSettings("lampboard", "editor")
    setup_done = options.value("setupDone", False, bool)
    if args.setup_if_needed and (setup_done or (safe and lock is None)):
        return 0
    if safe and lock is None:
        raise_other(where.editor_socket)
        return 0
    window = MainWindow(make_tools(where, system))
    catch_crashes(window)
    if safe:
        window.others = listen_for_others(where.editor_socket, window)
    geometry = options.value("geometry")
    if geometry:
        window.restoreGeometry(geometry)
    window.show()
    if not setup_done:
        window.open_setup()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
