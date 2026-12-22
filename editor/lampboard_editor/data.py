"""The files in shared/, which ship with Lampboard and are read once at startup."""

from __future__ import annotations

import json
import os
import sys
from collections.abc import Collection, Mapping
from dataclasses import dataclass, replace
from pathlib import Path
from typing import cast

from . import SCHEMA
from .apps import AppFile, parse_app
from .layout import Layout, load_layout
from .model import Mapping_, Rulebook, Translations
from .schema import Checker, Rules, load_schema

WINDOW_MANAGER = "window_manager"  # this kind has Pads but no app to launch


@dataclass(frozen=True, slots=True)
class Shared:
    """Everything the Editor reads from shared/.

    starters has the common apps by kind, ready the Pads of the ready-made Layers by Layer ID, and apps the files
    in data/apps by App ID.
    """

    folder: Path
    keysyms: Mapping[str, int]
    layout: Layout
    book: Rulebook
    shortcuts: Mapping[str, str]
    translations: Translations
    starters: Mapping[str, tuple[str, ...]]
    ready: Mapping[str, tuple[Mapping_, ...]]
    apps: Mapping[str, AppFile]
    errors: Mapping[str, str]
    mac_keys: Collection[str]


def find_folder() -> Path:
    """Return shared/: beside a packaged Editor, or at the top of the source tree."""
    if named := os.environ.get("LAMPBOARD_SHARED"):
        return Path(named)
    bundle = getattr(sys, "_MEIPASS", None)  # where PyInstaller unpacks the Mac app
    if isinstance(bundle, str):
        return Path(bundle) / "shared"
    here = Path(__file__).resolve()
    options = (here.parents[2] / "shared", here.parent / "shared", Path(sys.prefix) / "share/lampboard")
    return next((o for o in options if (o / "schema").is_dir()), options[0])


def load(folder: Path, system: str, controller: str = "apc-mini-mk2") -> Shared:
    """Read the shared files.

    Args:
        folder: Where shared/ is.
        system: "linux" or "mac".
        controller: The Layout File to use.
    """

    def raw(name: str) -> object:
        return json.loads((folder / "data" / name).read_bytes())

    keysyms = cast(Mapping[str, int], raw("keysyms.json"))
    layout = load_layout((folder / "data/layouts" / f"{controller}.json").read_bytes())
    schemas = _schemas(folder / "schema")
    mac = cast(Mapping[str, Mapping[str, int]], raw("mac-keys.json"))
    common = cast(Mapping[str, str], raw(f"shortcuts-{system}.json"))
    first = Rulebook(layout, _checkers(schemas, keysyms), system=system, common=common)
    apps = known_apps(folder / "data/apps", first)
    return Shared(
        folder=folder,
        keysyms=keysyms,
        layout=layout,
        book=replace(first, known={app.file: app.id for app in apps}),
        shortcuts={**common, **{name: keys for app in apps for name, keys in app.shortcuts.items()}},
        translations={app.id: app.translations for app in apps if app.translations},
        starters=starters_by_kind(apps, _kinds(schemas)),
        ready={app.id: app.layer.mappings for app in apps if app.layer},
        apps={app.id: app for app in apps},
        errors=cast(Mapping[str, str], raw("errors.json")),
        mac_keys=frozenset(mac["keycodes"]) | frozenset(mac["media_keys"]),
    )


def known_apps(folder: Path, book: Rulebook) -> tuple[AppFile, ...]:
    """Read every app's file, and return the apps this system can have, sorted by file name.

    Args:
        folder: Where the files are, one for each app.
        book: The rules, for this system.
    """
    found = (parse_app(file.read_bytes(), file.name, book) for file in sorted(folder.glob("*.json")))
    return tuple(app for app in found if app.id)


def starters_by_kind(apps: Collection[AppFile], kinds: Collection[str]) -> Mapping[str, tuple[str, ...]]:
    """Return the App IDs of each kind: the ones with ready-made Pads first, then by name.

    That order needs nothing but the app's own file, so adding an app never means changing another one.

    Args:
        apps: The apps to sort.
        kinds: The kinds, in the order they go on the Pads.
    """
    best = sorted(apps, key=lambda app: (app.layer is None, app.name.casefold()))
    return {kind: tuple(a.id for a in best if a.kind == kind) for kind in kinds if kind != WINDOW_MANAGER}


def _schemas(folder: Path) -> Mapping[str, Rules]:
    return {file.name: load_schema(file.read_bytes()) for file in folder.glob("*.schema.json")}


def _kinds(schemas: Mapping[str, Rules]) -> tuple[str, ...]:
    properties = cast(Mapping[str, Rules], schemas["app.v1.schema.json"]["properties"])
    return tuple(cast(Collection[str], properties["kind"]["enum"]))


def _checkers(schemas: Mapping[str, Rules], table: Collection[str]) -> Mapping[tuple[str, int], Checker]:
    return {
        (kind, version): Checker(f"{kind}.v{version}.schema.json", schemas, table)
        for kind in ("app", "config", "settings", "profile")
        for version in range(1, SCHEMA + 1)
    }
