"""The Config folder: reading and saving your setup and the Settings file, with backups."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import TypeAlias

from . import SCHEMA, model
from .apps import AppFile, file_name, new_file, parse_app, same_pads, with_pads
from .files import Failure, back_up, error_kind, list_backups, write_atomic
from .jsondoc import Node, SyntaxProblem, parse
from .model import DEFAULT, Config, Layer, Profile, Rejected, Rulebook, Settings, Translations
from .scan import ScanResult, parse_scan, scan_bytes


@dataclass(frozen=True, slots=True)
class Missing:
    """The file isn't there, which is fine: one is made on the first save."""


Problem: TypeAlias = Failure | Rejected
"""Why something wasn't saved: a file error, or a value that isn't valid."""


@dataclass(frozen=True, slots=True)
class Setup:
    """One controller's setup, put together from its files.

    files are the ones in the setup folder, by name. ignored says why a file isn't used, by its name.
    """

    config: Config
    files: Mapping[str, AppFile] = field(default_factory=dict)
    ignored: Mapping[str, str] = field(default_factory=dict)

    @property
    def shortcuts(self) -> Mapping[str, str]:
        """The Shortcuts that the files bring along, and their keys."""
        used = (f for name, f in self.files.items() if name not in self.ignored)
        return {name: keys for f in used for name, keys in f.shortcuts.items()}

    @property
    def translations(self) -> Translations:
        """The keys that the files say their apps use."""
        return {f.id: f.translations for n, f in self.files.items() if f.translations and n not in self.ignored}

    def file_for(self, app: str) -> AppFile | None:
        """Return the file that's about an app."""
        return next((f for name, f in self.files.items() if f.id == app and name not in self.ignored), None)


Changes: TypeAlias = Mapping[Path, bytes | None]
"""What to write to each file. None means delete it."""


@dataclass(frozen=True, slots=True)
class Store:
    """The Config folder for one controller. now gives the local time, for backup names.

    shipped has the files in data/apps, by App ID. A new file for one of those apps starts as a copy of it.
    """

    folder: Path
    book: Rulebook
    now: Callable[[], datetime]
    shipped: Mapping[str, AppFile] = field(default_factory=dict)

    @property
    def setup_folder(self) -> Path:
        """The controller's setup: one file for each app, and default.json."""
        return self.folder / self.book.layout.id

    @property
    def backup_folder(self) -> Path:
        """Where backups of the setup's files go."""
        return self.setup_folder / "backups"

    @property
    def old_path(self) -> Path:
        """The single file that earlier versions kept the whole setup in."""
        return self.folder / f"{self.book.layout.id}.json"

    @property
    def settings_path(self) -> Path:
        """The Settings file, shared by every controller."""
        return self.folder / "settings.json"

    # Reading

    def load_setup(self) -> Setup | Missing | Problem:
        """Read the setup. Rejected is only for an old single file: a mistake in an app's file doesn't stop the rest."""
        old = self._load_old()
        if isinstance(old, (Failure, Rejected)):
            return old
        files = self._load_files()
        if isinstance(files, Failure):
            return files
        if isinstance(old, Missing) and not files:
            return Missing()
        first: dict[str, str] = {}
        ignored: dict[str, str] = {}
        for name, f in files.items():
            if f.id and f.id in first:
                ignored[name] = f"{name}: ignored, because {first[f.id]} is about the same app"
            elif f.id:
                first[f.id] = name
        layers = [f.layer for name, f in files.items() if f.layer and name not in ignored]
        if isinstance(old, Config):
            layers += [layer for layer in old.layers if layer.id not in first]
        base = next((each for each in layers if each.id == DEFAULT), Layer(DEFAULT))
        config = Config(self.book.layout.id, (base, *(each for each in layers if each.id != DEFAULT)))
        return Setup(config, files, ignored)

    def _load_old(self) -> Config | Missing | Problem:
        data = _read(self.old_path)
        return model.parse_config(data, self.old_path.name, self.book) if isinstance(data, bytes) else data

    def _load_files(self) -> Mapping[str, AppFile] | Failure:
        try:
            paths = sorted(p for p in self.setup_folder.glob("*.json") if p.is_file() and not p.name.startswith("."))
        except OSError as error:
            return Failure(error_kind(error))
        return {p.name: self._load_file(p) for p in paths}

    def _load_file(self, path: Path) -> AppFile:
        data = _read(path)
        why = f"can't be read ({data.kind if isinstance(data, Failure) else 'ENOENT'})"
        return parse_app(data if isinstance(data, bytes) else why, path.name, self.book)

    def stamp(self) -> tuple[tuple[str, int, int], ...]:
        """Return something that changes whenever a file of the setup does."""
        try:
            found = [(p.name, p.stat()) for p in sorted(self.setup_folder.glob("*.json"))]
        except OSError:
            return ()
        return tuple((name, info.st_mtime_ns, info.st_size) for name, info in found)

    def load_settings(self) -> Settings | Missing | Problem:
        """Read the Settings file."""
        data = _read(self.settings_path)
        return model.parse_settings(data, self.settings_path.name, self.book) if isinstance(data, bytes) else data

    def load_scan(self) -> ScanResult | None:
        """Return the last Scan, or None before the first one."""
        data = _read(self.folder / "scan.json")
        return parse_scan(data) if isinstance(data, bytes) else None

    # Saving

    def save_setup(
        self, config: Config, before: Config | None = None, names: Mapping[str, str] | None = None
    ) -> Problem | None:
        """Check a setup, back up the files that change, and write those. The others aren't touched.

        Args:
            config: The setup to save.
            before: What was loaded. Only the Layers that differ from it are written. None replaces the whole setup.
            names: App names by App ID, for the files of apps that Lampboard doesn't know.
        """
        changes = self._setup_changes(config, before, names or {})
        return changes if isinstance(changes, (Failure, Rejected)) else self._commit(changes)

    def _setup_changes(self, config: Config, before: Config | None, names: Mapping[str, str]) -> Changes | Problem:
        now = self.load_setup()
        setup = now if isinstance(now, Setup) else Setup(Config(config.controller))
        changes = self._new_files(config, before, names, setup)
        if isinstance(changes, Rejected):
            return changes
        kept = {layer.id for layer in config.layers}
        gone = {layer.id for layer in (before or setup.config).layers} - kept
        changes = {
            **changes,
            **{self.setup_folder / f.file: None for app in gone if (f := setup.file_for(app)) and f.layer},
        }
        return {**changes, self.old_path: None} if self.old_path.exists() else changes

    def _new_files(
        self, config: Config, before: Config | None, names: Mapping[str, str], setup: Setup
    ) -> Changes | Rejected:
        """Return the files to write for a setup, made from the ones that are there."""
        changes: dict[Path, bytes | None] = {}
        taken = list(setup.files)
        for layer in config.layers:
            old = setup.file_for(layer.id)
            if old and old.layer and before and before.layer(layer.id) == layer:
                continue
            name = old.file if old else file_name(layer.id, self.book.known, taken)
            taken.append(name)
            data = with_pads(self._base(old, layer.id, names), layer, self.book.system)
            made = parse_app(data, name, self.book)
            if made.whole or not same_pads(made.layer, layer):
                return Rejected(made.problems or (f"{name}: couldn't be written",))
            if old is None or old.data != data:
                changes[self.setup_folder / name] = data
        return changes

    def _base(self, old: AppFile | None, app: str, names: Mapping[str, str]) -> AppFile:
        """Return the file to start from: the one that's there, the one that ships with Lampboard, or a new one."""
        if old and not old.whole:
            return old
        if app in self.shipped:
            return self.shipped[app]
        name = "Default Layer" if app == DEFAULT else names.get(app, app)
        return parse_app(new_file(name, app, self.book.system), "", self.book)

    def save_settings(self, settings: Settings) -> Problem | None:
        """Check the settings, back up the old ones, and write them."""
        data = self._settings_bytes(settings)
        return data if isinstance(data, Rejected) else self._commit({self.settings_path: data})

    def _settings_bytes(self, settings: Settings) -> bytes | Rejected:
        data = model.settings_bytes(settings)
        checked = model.parse_settings(data, self.settings_path.name, self.book)
        return checked if isinstance(checked, Rejected) else data

    def save_scan(self, scan: ScanResult) -> Failure | None:
        """Write scan.json."""
        return write_atomic(self.folder / "scan.json", scan_bytes(scan))

    def save_import(self, profile: Profile, settings: Settings) -> Problem | None:
        """Put a Profile in place of the setup and the Translation overrides, or change nothing if that fails.

        Args:
            profile: What to import.
            settings: The settings to write, already holding the Profile's Translations.
        """
        changes = self._setup_changes(profile.config, None, {})
        if isinstance(changes, (Failure, Rejected)):
            return changes
        rest = self._settings_bytes(settings)
        return rest if isinstance(rest, Rejected) else self._commit({**changes, self.settings_path: rest})

    def save_reset(self, config: Config, settings: Settings | None, names: Mapping[str, str]) -> Problem | None:
        """Start the setup over, as if nothing had been there, or change nothing if that fails.

        Args:
            config: The new setup. Every app file that it has no use for goes, with a backup.
            settings: The new settings, or None to leave them alone.
            names: What to call each app in its file, by App ID.
        """
        made = self._new_files(config, None, names, Setup(Config(config.controller)))
        if isinstance(made, Rejected):
            return made
        rest = self._settings_bytes(settings) if settings else None
        if isinstance(rest, Rejected):
            return rest
        old = {path: None for path in (*self.setup_folder.glob("*.json"), self.old_path) if path.exists()}
        wanted = {**old, **made, **({self.settings_path: rest} if rest else {})}
        return self._commit({path: data for path, data in wanted.items() if data is None or _read(path) != data})

    # Fixing

    def upgrade(self) -> Problem | None:
        """Bring files from an older Lampboard up to date, saving a backup first.

        The single file that held the whole setup becomes a folder with a file for each app.
        """
        if isinstance(self._load_old(), Config):
            setup = self.load_setup()
            if isinstance(setup, Setup) and (failure := self.save_setup(setup.config, setup.config)):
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
        """Back up a broken file and put a working one in its place.

        Args:
            path: The Settings file, an app's file, or the old single file.
            config: A New Config, which has the Default Layer to start with.
        """
        if path == self.settings_path:
            return self.save_settings(Settings())
        if path == self.old_path:
            return self._commit({path: None}) or self.save_setup(config)
        broken = self._load_file(path)
        if not broken.id:
            return self._commit({path: None})
        base = self._base(None, broken.id, {})
        layer = config.layer(DEFAULT) if broken.id == DEFAULT else base.layer or Layer(broken.id)
        return self._commit({path: with_pads(base, layer, self.book.system)})

    def newest_valid_backup(self, path: Path) -> bytes | None:
        """Return what's in the newest backup of a file that this version can read."""
        for backup in list_backups(self._backups_of(path), path.stem):
            data = _read(backup.path)
            if isinstance(data, bytes) and not self._reasons(path, data):
                return data
        return None

    def restore_backup(self, path: Path) -> Problem | None:
        """Back up a broken file and put its newest valid backup in its place."""
        data = self.newest_valid_backup(path)
        return Failure("ENOENT") if data is None else self._commit({path: data})

    def use_with_this_version(self, path: Path) -> Problem | None:
        """Back up a newer file and keep only the fields this version knows."""
        data = _read(path)
        if not isinstance(data, bytes):
            return data if isinstance(data, Failure) else None
        doc = parse(data)
        if isinstance(doc, SyntaxProblem):
            return Rejected((f"{path.name}: {doc}",))
        kind = {self.old_path: "config", self.settings_path: "settings"}.get(path, "app")
        kept = model.node_bytes(model.keep_known(doc, self.book.checkers[kind, SCHEMA]))
        reasons = self._reasons(path, kept)
        return Rejected(reasons) if reasons else self._commit({path: kept})

    def _reasons(self, path: Path, data: bytes) -> tuple[str, ...]:
        """Return what's wrong with a file, if this is what it held."""
        if path == self.settings_path:
            settings = model.parse_settings(data, path.name, self.book)
            return settings.reasons if isinstance(settings, Rejected) else ()
        if path == self.old_path:
            config = model.parse_config(data, path.name, self.book)
            return config.reasons if isinstance(config, Rejected) else ()
        return parse_app(data, path.name, self.book).problems

    def _backups_of(self, path: Path) -> Path:
        return self.backup_folder if path.parent == self.setup_folder else path.parent

    def _commit(self, changes: Changes) -> Failure | None:
        """Back up every file that changes, then change them. If anything fails, they all go back to what they were."""
        before = {path: _read(path) for path in changes}
        for path, data in before.items():
            version = _version(data) if isinstance(data, bytes) else None
            if failure := back_up(path, path.stem, version, self.now(), into=self._backups_of(path)):
                return failure
        for path, new in changes.items():
            if failure := _put(path, new):
                for each, data in before.items():
                    _put(each, data if isinstance(data, bytes) else None)
                return failure
        return None


def _put(path: Path, data: bytes | None) -> Failure | None:
    if data is not None:
        return write_atomic(path, data)
    try:
        path.unlink(missing_ok=True)
    except OSError as error:
        return Failure(error_kind(error))
    return None


def _version(data: bytes) -> int | None:
    """Return the version a backup is named after. An app's file may leave it out, which means 1."""
    doc = parse(data)
    if not isinstance(doc, Node):
        return None
    return SCHEMA if doc.get("schema") is None and doc.fields else model.version_of(doc)


def _read(path: Path) -> bytes | Missing | Failure:
    try:
        return path.read_bytes()
    except FileNotFoundError:
        return Missing()
    except OSError as error:
        return Failure(error_kind(error))
