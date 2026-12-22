"""The files in shared/, which ship with Lampboard and are read once at startup."""

from __future__ import annotations

import json
import os
import sys
from collections.abc import Collection, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import cast

from . import SCHEMA
from .jsondoc import Kind, Node, SyntaxProblem, parse, text_of
from .layout import Layout, load_layout
from .model import Action, Rulebook, Translations, decode_overrides
from .schema import Checker, Rules, load_schema

WINDOW_MANAGER = "window_manager"  # this kind has Pads but no app to launch


@dataclass(frozen=True, slots=True)
class ReadyRow:
    """One row of a ready-made Layer: its color, and its Actions from the left."""

    color: str
    actions: tuple[Action, ...]


@dataclass(frozen=True, slots=True)
class KnownApp:
    """One file of data/apps, with only the part for this system. Every app has its own file."""

    id: str
    name: str
    kind: str
    shortcuts: Mapping[str, str]
    translations: Node
    layer: tuple[Node, ...]


@dataclass(frozen=True, slots=True)
class Shared:
    """Everything the Editor reads from shared/.

    starters has the common apps by kind, and ready has the ready-made Layers by Layer ID.
    """

    folder: Path
    keysyms: Mapping[str, int]
    layout: Layout
    book: Rulebook
    shortcuts: Mapping[str, str]
    translations: Translations
    starters: Mapping[str, tuple[str, ...]]
    ready: Mapping[str, tuple[ReadyRow, ...]]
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
    apps = known_apps(folder / "data/apps", system)
    mac = cast(Mapping[str, Mapping[str, int]], raw("mac-keys.json"))
    common = cast(Mapping[str, str], raw(f"shortcuts-{system}.json"))
    shortcuts = {**common, **{name: keys for app in apps for name, keys in app.shortcuts.items()}}
    return Shared(
        folder=folder,
        keysyms=keysyms,
        layout=layout,
        book=Rulebook(layout, _checkers(schemas, keysyms)),
        shortcuts=shortcuts,
        translations={app.id: decode_overrides(app.translations) for app in apps if app.translations.fields},
        starters=starters_by_kind(apps, _kinds(schemas)),
        ready={app.id: _ready_rows(app, common) for app in apps if app.layer},
        errors=cast(Mapping[str, str], raw("errors.json")),
        mac_keys=frozenset(mac["keycodes"]) | frozenset(mac["media_keys"]),
    )


def known_apps(folder: Path, system: str) -> tuple[KnownApp, ...]:
    """Read every app's file, and return the apps this system can have, sorted by file name.

    Args:
        folder: Where the files are, one for each app.
        system: "linux" or "mac". Apps without a part for it are left out.
    """
    found = (known_app(file, system) for file in sorted(folder.glob("*.json")))
    return tuple(app for app in found if app)


def starters_by_kind(apps: Collection[KnownApp], kinds: Collection[str]) -> Mapping[str, tuple[str, ...]]:
    """Return the App IDs of each kind: the ones with ready-made Pads first, then by name.

    That order needs nothing but the app's own file, so adding an app never means changing another one.

    Args:
        apps: The apps to sort.
        kinds: The kinds, in the order they go on the Pads.
    """
    best = sorted(apps, key=lambda app: (not app.layer, app.name.casefold()))
    return {kind: tuple(a.id for a in best if a.kind == kind) for kind in kinds if kind != WINDOW_MANAGER}


def known_app(file: Path, system: str) -> KnownApp | None:
    """Read one app's file, or return None if the app isn't for this system.

    Args:
        file: The app's file. The tests check it against app.schema.json, so this doesn't.
        system: "linux" or "mac".
    """
    doc = parse(file.read_bytes())
    if isinstance(doc, SyntaxProblem):
        raise ValueError(f"{file} isn't valid JSON")
    mine = doc.get(system)
    if mine is None:
        return None
    nothing = Node(Kind.OBJECT)
    own, layer = mine.get("shortcuts") or nothing, mine.get("layer")
    return KnownApp(
        id=text_of(mine, "id"),
        name=text_of(doc, "name"),
        kind=text_of(doc, "kind"),
        shortcuts={name: keys.text for name, keys in own.fields},
        translations=mine.get("translations") or nothing,
        layer=layer.items if layer else (),
    )


def _ready_rows(app: KnownApp, common: Mapping[str, str]) -> tuple[ReadyRow, ...]:
    """Return an app's ready-made rows. Its Pads can only use the everyday Shortcuts and the app's own."""
    keys, nothing = {**common, **app.shortcuts}, Node(Kind.OBJECT)

    def row(doc: Node) -> ReadyRow:
        names = (doc.get("shortcuts") or nothing).items
        sent = (Action("send_shortcut", name=n.text, keys=keys[n.text]) for n in names)
        ran = (Action("run_command", name=n, command=c.text) for n, c in (doc.get("commands") or nothing).fields)
        return ReadyRow(text_of(doc, "color"), (*sent, *ran))

    return tuple(map(row, app.layer))


def _schemas(folder: Path) -> Mapping[str, Rules]:
    return {file.name: load_schema(file.read_bytes()) for file in folder.glob("*.schema.json")}


def _kinds(schemas: Mapping[str, Rules]) -> tuple[str, ...]:
    properties = cast(Mapping[str, Rules], schemas["app.schema.json"]["properties"])
    return tuple(cast(Collection[str], properties["kind"]["enum"]))


def _checkers(schemas: Mapping[str, Rules], table: Collection[str]) -> Mapping[tuple[str, int], Checker]:
    return {
        (kind, version): Checker(f"{kind}.v{version}.schema.json", schemas, table)
        for kind in ("config", "settings", "profile")
        for version in range(1, SCHEMA + 1)
    }
