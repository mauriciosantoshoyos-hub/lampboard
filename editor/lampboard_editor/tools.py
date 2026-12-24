"""What the main window needs from the computer it runs on, and looking around it."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QSettings

from . import find_apps, i3, login
from .data import Shared
from .keyboard import Keyboard
from .model import I3, MACOS
from .places import Places
from .scan import ScanResult, Shortcut


@dataclass(frozen=True, slots=True)
class Tools:
    """What the window needs from outside. Tests pass their own."""

    shared: Shared
    places: Places
    system: str
    home: Path
    env: Mapping[str, str]
    runner: login.Run
    keyboard: Callable[[], Keyboard]
    language: str
    options: QSettings
    now: Callable[[], datetime]


@dataclass(frozen=True, slots=True)
class LoginFacts:
    """What's known about starting the Daemon. It comes from running programs, so it's gathered off the GUI thread."""

    method: login.Method
    daemon: Path | None
    on: bool
    limit: bool


def window_layer(tools: Tools) -> str:
    """Return the Layer for managing windows here: i3's if it's running, the Mac's own, or "" for none."""
    if tools.system == "mac":
        return MACOS
    return I3 if tools.runner(("i3-msg", "-t", "get_version"))[0] == 0 else ""


def scan_system(tools: Tools) -> ScanResult:
    """Find the apps, and on Linux the i3 shortcuts too. It reads a lot of files, so it runs off the GUI thread."""
    built_in = tuple(Shortcut(name, keys) for name, keys in tools.shared.shortcuts.items())
    if tools.system == "mac":
        return ScanResult(find_apps.mac_apps(find_apps.mac_folders(tools.home)), built_in)
    apps = find_apps.linux_apps(find_apps.linux_folders(tools.home, tools.env), tools.language)
    first = next((p for p in i3.config_candidates(tools.home, tools.env) if p.is_file()), None)
    if first is None:
        return ScanResult(apps, built_in, i3_found=False)

    def read(path: Path) -> str | None:
        try:
            return path.read_text("utf-8", errors="replace")
        except OSError:
            return None

    found = i3.parse_bindings(i3.read_lines(first, read), tools.shared.keysyms)
    return ScanResult(apps, (*built_in, *found.shortcuts), found.skipped, True)
