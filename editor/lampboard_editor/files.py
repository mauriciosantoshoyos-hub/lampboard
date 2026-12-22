"""Saving files: timestamped names, atomic writes, and backups with a size cap."""

from __future__ import annotations

import errno
import os
import re
import tempfile
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

BACKUP_CAP = 10 * 1024 * 1024
ROOM_NEEDED = 1024 * 1024


@dataclass(frozen=True, slots=True)
class Failure:
    """A file operation that didn't work. kind is a short name such as ENOSPC."""

    kind: str


def error_kind(error: OSError) -> str:
    """Return an error's short name. The system's own message can hold a path, so it's never used."""
    return errno.errorcode.get(error.errno or 0, "io_error")


def timestamp(now: datetime) -> str:
    """Return local time the way saved file names start."""
    return now.strftime("%Y-%m-%dT%H%M%S")


def stamped_name(now: datetime, name: str, taken: Callable[[str], bool]) -> str:
    """Return a timestamp-first name, with -2, -3 and so on after the timestamp if it's in use."""
    stamp, n = timestamp(now), 1
    while taken(result := f"{stamp}-{name}" if n == 1 else f"{stamp}-{n}-{name}"):
        n += 1
    return result


_STAMP = re.compile(r"^(\d{4}-\d\d-\d\dT\d{6})(?:-(\d+))?-")


def age_order(name: str) -> tuple[str, int, str]:
    """Return a sort key that puts timestamped names in the order they were made."""
    match = _STAMP.match(name)
    return (match[1], int(match[2] or 1), name) if match else ("", 0, name)


@dataclass(frozen=True, slots=True)
class Backup:
    """One backup file."""

    path: Path
    size: int


def backup_pattern(stem: str) -> re.Pattern[str]:
    """Return what the backups of one file are called, for example of "apc-mini-mk2"."""
    return re.compile(rf"^\d{{4}}-\d\d-\d\dT\d{{6}}(-\d+)?-{re.escape(stem)}\.v(\d+|none)\.json\.bak$")


def to_delete(backups: Sequence[Backup], cap: int) -> tuple[Backup, ...]:
    """Return the oldest backups to delete so the rest fit. The newest always stays.

    Args:
        backups: One controller's backups, in any order.
        cap: The most bytes they may take together.
    """
    ordered = sorted(backups, key=lambda b: age_order(b.path.name))
    total, out = sum(b.size for b in ordered), []
    for old in ordered[:-1]:
        if total <= cap:
            break
        out.append(old)
        total -= old.size
    return tuple(out)


def list_backups(folder: Path, stem: str) -> tuple[Backup, ...]:
    """Return a file's backups, newest first."""
    pattern = backup_pattern(stem)
    try:
        found = [Backup(p, p.stat().st_size) for p in folder.iterdir() if pattern.match(p.name)]
    except OSError:
        return ()
    return tuple(sorted(found, key=lambda b: age_order(b.path.name), reverse=True))


def write_atomic(path: Path, data: bytes) -> Failure | None:
    """Write a file so that a reader sees the old one or the new one, never half of it."""
    temporary: str | None = None
    try:
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        handle, temporary = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
        with os.fdopen(handle, "wb") as file:
            file.write(data)
            file.flush()
            os.fsync(file.fileno())
        os.replace(temporary, path)
    except OSError as error:
        if temporary:
            Path(temporary).unlink(missing_ok=True)
        return Failure(error_kind(error))
    return None


def write_new(path: Path, data: bytes) -> Failure | None:
    """Write a file that must not exist yet, so a backup is never overwritten."""
    try:
        with path.open("xb") as file:
            os.fchmod(file.fileno(), 0o600)
            file.write(data)
            file.flush()
            os.fsync(file.fileno())
    except OSError as error:
        if error.errno != errno.EEXIST:
            path.unlink(missing_ok=True)
        return Failure(error_kind(error))
    return None


def back_up(
    path: Path, stem: str, version: int | None, now: datetime, cap: int = BACKUP_CAP, into: Path | None = None
) -> Failure | None:
    """Copy a file to a timestamped backup, then delete the oldest ones over the cap.

    Args:
        path: The file. If it isn't there, there's nothing to back up, and that's fine.
        stem: What the backup is called after its timestamp.
        version: The schema version in the file, or None if it has no valid one.
        now: The local time.
        cap: The most bytes that this file's backups may take together.
        into: The folder for the backup, or None for the file's own.
    """
    folder = into or path.parent
    try:
        data = path.read_bytes()
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    except FileNotFoundError:
        return None
    except OSError as error:
        return Failure(error_kind(error))
    number = "none" if version is None else version
    name = stamped_name(now, f"{stem}.v{number}.json.bak", lambda n: (folder / n).exists())
    failure = write_new(folder / name, data)
    if failure:
        return failure
    for old in to_delete(list_backups(folder, stem), cap):
        try:
            old.path.unlink(missing_ok=True)
        except OSError:
            break  # the backup itself is safe; the next one tries the cap again
    return None


def preflight(folder: Path) -> Failure | None:
    """Check that files can be saved in a folder, before anyone spends time on edits."""
    nearest = next((p for p in (folder, *folder.parents) if p.exists()), folder)
    if not os.access(nearest, os.W_OK | os.X_OK):
        return Failure("EACCES")
    try:
        room = os.statvfs(nearest)
    except OSError as error:
        return Failure(error_kind(error))
    return Failure("ENOSPC") if room.f_bavail * room.f_frsize < ROOM_NEEDED else None
