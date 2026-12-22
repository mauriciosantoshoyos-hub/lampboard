"""The Config folder: reading and saving the Config and the Settings file, with backups."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import TypeAlias

from . import SCHEMA, model
from .files import Failure, back_up, error_kind, list_backups, write_atomic
from .jsondoc import Node, SyntaxProblem, parse
from .model import Config, Profile, Rejected, Rulebook, Settings
from .scan import ScanResult, parse_scan, scan_bytes


@dataclass(frozen=True, slots=True)
class Missing:
    """The file isn't there, which is fine: one is made on the first save."""


Problem: TypeAlias = Failure | Rejected
"""Why something wasn't saved: a file error, or a value that isn't valid."""


@dataclass(frozen=True, slots=True)
class Store:
    """The Config folder for one controller. now gives the local time, for backup names."""

    folder: Path
    book: Rulebook
    now: Callable[[], datetime]

    @property
    def config_path(self) -> Path:
        """The controller's Config."""
        return self.folder / f"{self.book.layout.id}.json"

    @property
    def settings_path(self) -> Path:
        """The Settings file, shared by every controller."""
        return self.folder / "settings.json"

    # Reading

    def load_config(self) -> Config | Missing | Problem:
        """Read the Config. A Rejected one is a Broken Config, or a newer one if its newer flag is set."""
        data = _read(self.config_path)
        return model.parse_config(data, self.config_path.name, self.book) if isinstance(data, bytes) else data

    def load_settings(self) -> Settings | Missing | Problem:
        """Read the Settings file."""
        data = _read(self.settings_path)
        return model.parse_settings(data, self.settings_path.name, self.book) if isinstance(data, bytes) else data

    def load_scan(self) -> ScanResult | None:
        """Return the last Scan, or None before the first one."""
        data = _read(self.folder / "scan.json")
        return parse_scan(data) if isinstance(data, bytes) else None

    # Saving

    def save_config(self, config: Config) -> Problem | None:
        """Check a Config, back up the old one, and write it."""
        data = model.config_bytes(config)
        checked = model.parse_config(data, self.config_path.name, self.book)
        return checked if isinstance(checked, Rejected) else self._replace(self.config_path, data)

    def save_settings(self, settings: Settings) -> Problem | None:
        """Check the settings, back up the old ones, and write them."""
        data = model.settings_bytes(settings)
        checked = model.parse_settings(data, self.settings_path.name, self.book)
        return checked if isinstance(checked, Rejected) else self._replace(self.settings_path, data)

    def save_scan(self, scan: ScanResult) -> Failure | None:
        """Write scan.json."""
        return write_atomic(self.folder / "scan.json", scan_bytes(scan))

    def save_import(self, profile: Profile, settings: Settings) -> Problem | None:
        """Put a Profile in place of the Config and the Translation overrides.

        Both files are checked and backed up first. If the second write fails, the old Config goes back.

        Args:
            profile: What to import.
            settings: The settings to write, already holding the Profile's Translations.
        """
        config = model.config_bytes(profile.config)
        rest = model.settings_bytes(settings)
        for checked in (
            model.parse_config(config, self.config_path.name, self.book),
            model.parse_settings(rest, self.settings_path.name, self.book),
        ):
            if isinstance(checked, Rejected):
                return checked
        before = _read(self.config_path)
        failure = self._back_up(self.config_path) or self._back_up(self.settings_path)
        failure = failure or write_atomic(self.config_path, config)
        if failure:
            return failure
        failure = write_atomic(self.settings_path, rest)
        if failure and isinstance(before, bytes):
            write_atomic(self.config_path, before)
        elif failure:
            self.config_path.unlink(missing_ok=True)
        return failure

    # Fixing

    def upgrade(self) -> Problem | None:
        """Rewrite any file from an older Lampboard in this version's format, saving a backup first."""
        if self._is_old(self.config_path):
            config = self.load_config()
            if isinstance(config, Config) and (failure := self.save_config(config)):
                return failure
        if self._is_old(self.settings_path):
            settings = self.load_settings()
            if isinstance(settings, Settings):
                return self.save_settings(settings)
        return None

    def _is_old(self, path: Path) -> bool:
        data = _read(path)
        return isinstance(data, bytes) and (_version(data) or SCHEMA) < SCHEMA

    def start_fresh(self, path: Path, config: Config) -> Problem | None:
        """Back up a broken file and write a new one: the given Config, or default settings."""
        return self.save_config(config) if path == self.config_path else self.save_settings(Settings())

    def newest_valid_backup(self, path: Path) -> bytes | None:
        """Return what's in the newest backup of a file that this version can read."""
        for backup in list_backups(self.folder, path.stem):
            data = _read(backup.path)
            if isinstance(data, bytes) and not isinstance(self._judge(path, data), Rejected):
                return data
        return None

    def restore_backup(self, path: Path) -> Problem | None:
        """Back up a broken file and put its newest valid backup in its place."""
        data = self.newest_valid_backup(path)
        return Failure("ENOENT") if data is None else self._replace(path, data)

    def use_with_this_version(self, path: Path) -> Problem | None:
        """Back up a newer file and keep only the fields this version knows."""
        data = _read(path)
        if not isinstance(data, bytes):
            return data if isinstance(data, Failure) else None
        doc = parse(data)
        if isinstance(doc, SyntaxProblem):
            return Rejected((f"{path.name}: {doc}",))
        kind = "config" if path == self.config_path else "settings"
        kept = model.node_bytes(model.keep_known(doc, self.book.checkers[kind, SCHEMA]))
        checked = self._judge(path, kept)
        return checked if isinstance(checked, Rejected) else self._replace(path, kept)

    def _judge(self, path: Path, data: bytes) -> Config | Settings | Rejected:
        read = model.parse_config if path == self.config_path else model.parse_settings
        return read(data, path.name, self.book)

    def _back_up(self, path: Path) -> Failure | None:
        data = _read(path)
        return back_up(path, path.stem, _version(data) if isinstance(data, bytes) else None, self.now())

    def _replace(self, path: Path, data: bytes) -> Failure | None:
        """Back up the old file, then write the new one. If the backup fails, nothing is written."""
        return self._back_up(path) or write_atomic(path, data)


def _version(data: bytes) -> int | None:
    doc = parse(data)
    return model.version_of(doc) if isinstance(doc, Node) else None


def _read(path: Path) -> bytes | Missing | Failure:
    try:
        return path.read_bytes()
    except FileNotFoundError:
        return Missing()
    except OSError as error:
        return Failure(error_kind(error))
