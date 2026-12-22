"""The Editor's own log, and reading both programs' logs for the Logs Panel."""

from __future__ import annotations

import json
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path

from .files import age_order, error_kind, stamped_name
from .model import LogSettings

MB = 1024 * 1024
LEVELS = ("error", "warn", "info", "debug")
LIVE = {"daemon": "daemon.log", "editor": "editor.log"}


@dataclass(frozen=True, slots=True)
class Entry:
    """One log line. extra holds the fields that only some events have."""

    level: str
    event: str
    text: str
    extra: tuple[tuple[str, str], ...] = ()


def shown(level: str, at: str) -> bool:
    """Say whether a line of a level is written when the log is at another."""
    return LEVELS.index(level) <= LEVELS.index(at)


def format_line(entry: Entry, now: datetime) -> bytes:
    """Return an entry as one JSON line."""
    fields = {
        "t": now.isoformat(timespec="milliseconds"),
        "lvl": entry.level,
        "src": "editor",
        "ev": entry.event,
        "msg": entry.text,
        **dict(entry.extra),
    }
    return (json.dumps(fields, ensure_ascii=False) + "\n").encode()


@dataclass(frozen=True, slots=True)
class LogFile:
    """One file in the log folder."""

    name: str
    size: int
    modified: datetime


def expired(files: Sequence[LogFile], limits: LogSettings, now: datetime) -> tuple[str, ...]:
    """Return the Editor's own Log Backups that are too old or too many. The Daemon looks after the folder's size."""
    mine = sorted((f for f in files if f.name.endswith("-editor.log")), key=lambda f: age_order(f.name))
    old = [f for f in mine if now - f.modified > timedelta(days=limits.keep_days)]
    kept = [f for f in mine if f not in old]
    return tuple(f.name for f in (*old, *kept[: max(len(kept) - limits.max_backups, 0)]))


@dataclass(slots=True)
class Logbook:
    """Writes editor.log. A failed write shows a banner and never stops anything.

    This is a shell object: it keeps the settings in effect and whether the last write worked.
    """

    standard: Path
    clock: Callable[[], datetime]
    on_change: Callable[[str], None] = lambda _: None
    settings: LogSettings = field(default_factory=LogSettings)
    folder: Path | None = None
    broken: str = ""

    def apply(self, settings: LogSettings) -> None:
        """Use new settings. If the new folder can't be written, logging stays where it is."""
        self.settings = settings
        wanted = Path(settings.folder) if settings.folder else self.standard
        if wanted != self.folder:
            try:
                wanted.mkdir(mode=0o700, parents=True, exist_ok=True)
                (wanted / LIVE["editor"]).open("ab").close()
                self.folder = wanted
            except OSError as error:
                self.folder = self.folder or self.standard
                self._report(error_kind(error))
                return
        self.clean()

    def write(self, level: str, event: str, text: str, **extra: str) -> None:
        """Add a line, if its level is shown."""
        if self.folder is None or not shown(level, self.settings.level):
            return
        line = format_line(Entry(level, event, text, tuple(extra.items())), self.clock())
        live = self.folder / LIVE["editor"]
        try:
            self.folder.mkdir(mode=0o700, parents=True, exist_ok=True)
            size = live.stat().st_size if live.exists() else 0
            if size and size + len(line) > self.settings.max_file_mb * MB:
                live.rename(self.folder / stamped_name(self.clock(), live.name, lambda n: (live.parent / n).exists()))
                self.clean()
            with live.open("ab") as file:
                file.write(line)
            live.chmod(0o600)
        except OSError as error:
            self._report(error_kind(error))
            return
        self._report("")

    def clean(self) -> None:
        """Delete the Editor's Log Backups that are past their limits."""
        if self.folder is None:
            return
        for name in expired(list_logs(self.folder), self.settings, self.clock()):
            try:
                (self.folder / name).unlink(missing_ok=True)
            except OSError:
                return  # the next Cleanup tries again

    def _report(self, kind: str) -> None:
        if kind != self.broken:
            self.broken = kind
            self.on_change(kind)


def list_logs(folder: Path) -> tuple[LogFile, ...]:
    """Return both programs' Live Files and Log Backups, newest first."""
    out: list[LogFile] = []
    try:
        for path in folder.iterdir():
            if path.name in LIVE.values() or path.name.endswith(("-daemon.log", "-editor.log")):
                info = path.stat()
                out.append(LogFile(path.name, info.st_size, datetime.fromtimestamp(info.st_mtime).astimezone()))
    except OSError:
        return ()
    live = sorted((f for f in out if f.name in LIVE.values()), key=lambda f: f.name)
    backups = sorted((f for f in out if f.name not in LIVE.values()), key=lambda f: age_order(f.name), reverse=True)
    return (*live, *backups)


def tail(path: Path, most: int = 256 * 1024) -> tuple[str, ...]:
    """Return the last lines of a file, reading no more than most bytes from its end."""
    try:
        with path.open("rb") as file:
            size = file.seek(0, 2)
            file.seek(max(size - most, 0))
            data = file.read()
    except OSError:
        return ()
    lines = data.decode("utf-8", errors="replace").splitlines()
    return tuple(lines[1:] if size > most else lines)


def readable(line: str, level: str) -> str | None:
    """Return a log line for the Logs Panel, or None if its level is hidden or it isn't a log line."""
    try:
        entry = json.loads(line)
        if not shown(entry["lvl"], level):
            return None
        extra = "  ".join(f"{k}={v}" for k, v in entry.items() if k not in ("t", "lvl", "src", "ev", "msg"))
        when = str(entry["t"])[:23].replace("T", " ")
        return f"{when}  {entry['lvl']:<5}  {entry['src']:<6}  {entry['msg']}{'  (' + extra + ')' if extra else ''}"
    except (ValueError, KeyError, TypeError, AttributeError):
        return None
