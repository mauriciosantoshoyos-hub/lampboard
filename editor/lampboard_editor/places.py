"""Where Lampboard keeps its files. The Daemon works these out the same way."""

from __future__ import annotations

import os
import stat
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

LONGEST_SOCKET = {"linux": 107, "mac": 103}


@dataclass(frozen=True, slots=True)
class Places:
    """The folders for one user."""

    config: Path
    logs: Path
    runtime: Path

    @property
    def socket(self) -> Path:
        """The Link."""
        return self.runtime / "lampboard.sock"

    @property
    def editor_lock(self) -> Path:
        """Held for as long as the Editor is open."""
        return self.runtime / "editor.lock"

    @property
    def editor_socket(self) -> Path:
        """Where a second Editor asks the first to come to the front."""
        return self.runtime / "editor.sock"


def xdg(env: Mapping[str, str], name: str, home: Path, fallback: str) -> Path:
    """Return an XDG folder: the variable's value if it's a full path, or its default under home."""
    value = env.get(name, "")
    return Path(value) if value.startswith("/") else home / fallback


def places(system: str, home: Path, uid: int, env: Mapping[str, str]) -> Places:
    """Return the folders for a user.

    Args:
        system: "linux" or "mac".
        home: The home folder.
        uid: The user's number, for the fallback socket folder.
        env: The environment variables.
    """
    if system == "mac":
        support = home / "Library/Application Support/Lampboard"
        options = [support / "run", *([Path(env["TMPDIR"]) / "lampboard"] if env.get("TMPDIR") else [])]
        config, logs = support, home / "Library/Logs/Lampboard"
    else:
        options = [Path(env["XDG_RUNTIME_DIR"]) / "lampboard"] if env.get("XDG_RUNTIME_DIR") else []
        config = xdg(env, "XDG_CONFIG_HOME", home, ".config") / "lampboard"
        logs = xdg(env, "XDG_STATE_HOME", home, ".local/state") / "lampboard"
    fits = (o for o in options if len(os.fsencode(o / "lampboard.sock")) <= LONGEST_SOCKET[system])
    return Places(config, logs, next(fits, Path(f"/tmp/lampboard-{uid}")))


def make_safe(folder: Path) -> bool:
    """Create the socket folder if needed, and say whether it's safe to use.

    It has to be a real folder, belong to this user, and be closed to everyone else.
    """
    try:
        folder.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        folder.mkdir(mode=0o700, exist_ok=True)
        info = folder.lstat()
    except OSError:
        return False
    return stat.S_ISDIR(info.st_mode) and info.st_uid == os.getuid() and stat.S_IMODE(info.st_mode) == 0o700
