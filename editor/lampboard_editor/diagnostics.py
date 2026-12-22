"""Copy Diagnostics: one zip with what's needed to look into a problem."""

from __future__ import annotations

import io
import json
import platform
import zipfile
from collections.abc import Mapping, Sequence
from pathlib import Path

from . import PROTOCOL, VERSION
from .logbook import LIVE, tail
from .status import Status

LAST_LINES = 500


def contents(system: str, status: Status, connected: bool, logs: Path, setup: Sequence[Path]) -> Mapping[str, bytes]:
    """Return the zip's files by name.

    Args:
        system: "linux" or "mac".
        status: What the Status Light shows.
        connected: Whether the Daemon is connected.
        logs: The log folder.
        setup: The Config and the Settings file, or nothing if the box isn't ticked.
    """
    about = {
        "editor_version": VERSION,
        "protocol": PROTOCOL,
        "system": system,
        "os": platform.platform(),
        "python": platform.python_version(),
        "status": {"light": status.light.value, "causes": list(status.causes)} if connected else "not connected",
    }
    files = {"about.json": (json.dumps(about, indent=2) + "\n").encode()}
    for name in LIVE.values():
        files[name] = "\n".join((*tail(logs / name, 4 * 1024 * 1024)[-LAST_LINES:], "")).encode()
    for path in setup:
        if path.exists():
            files[path.name] = path.read_bytes()
    return files


def make_zip(files: Mapping[str, bytes]) -> bytes:
    """Return the files packed into a zip."""
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, data in files.items():
            archive.writestr(name, data)
    return out.getvalue()
