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
from .jsondoc import Kind, Node, SyntaxProblem, parse
from .layout import Layout, load_layout
from .model import Rulebook, Translations, decode_translations
from .schema import Checker, load_schema


@dataclass(frozen=True, slots=True)
class Shared:
    """Everything the Editor reads from shared/."""

    folder: Path
    keysyms: Mapping[str, int]
    layout: Layout
    book: Rulebook
    shortcuts: Mapping[str, str]
    translations: Translations
    starters: Mapping[str, tuple[str, ...]]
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
    translations = parse((folder / "data/translations.json").read_bytes())
    mine = None if isinstance(translations, SyntaxProblem) else translations.get(system)
    starters = cast(Mapping[str, Mapping[str, list[str]]], raw("starter-apps.json"))[system]
    mac = cast(Mapping[str, Mapping[str, int]], raw("mac-keys.json"))
    return Shared(
        folder=folder,
        keysyms=keysyms,
        layout=layout,
        book=Rulebook(layout, _checkers(folder / "schema", keysyms)),
        shortcuts=cast(Mapping[str, str], raw(f"shortcuts-{system}.json")),
        translations=decode_translations(mine or Node(Kind.OBJECT)),
        starters={kind: tuple(apps) for kind, apps in starters.items()},
        errors=cast(Mapping[str, str], raw("errors.json")),
        mac_keys=frozenset(mac["keycodes"]) | frozenset(mac["media_keys"]),
    )


def _checkers(folder: Path, table: Collection[str]) -> Mapping[tuple[str, int], Checker]:
    schemas = {file.name: load_schema(file.read_bytes()) for file in folder.glob("*.schema.json")}
    return {
        (kind, version): Checker(f"{kind}.v{version}.schema.json", schemas, table)
        for kind in ("config", "settings", "profile")
        for version in range(1, SCHEMA + 1)
    }
