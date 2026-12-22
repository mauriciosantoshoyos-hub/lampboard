"""Check every file in shared/data/apps. Run this after adding or changing one."""

from __future__ import annotations

import json
from collections import Counter
from collections.abc import Iterator
from functools import cache
from pathlib import Path
from typing import Any

import jsonschema
import pytest
from referencing import Registry, Resource

from lampboard_editor import data, model, starter
from lampboard_editor.jsondoc import Node, parse
from lampboard_editor.keys import on_keyboard, parse_sequence
from lampboard_editor.model import DEFAULT, Config, Layer
from lampboard_editor.schema import Checker, check, load_schema
from lampboard_editor.view_rules import World, look

FOLDER = Path(__file__).parents[2] / "shared"
FILES = sorted((FOLDER / "data/apps").glob("*.json"))
SCHEMAS = {file.name: load_schema(file.read_bytes()) for file in (FOLDER / "schema").glob("*.schema.json")}
SYSTEMS = ("linux", "mac")
load = cache(data.load)


def read(name: str) -> Any:
    return json.loads((FOLDER / "data" / name).read_bytes())


@pytest.mark.parametrize("file", FILES, ids=lambda file: file.stem)
def test_app(file: Path) -> None:
    doc = parse(file.read_bytes())
    assert isinstance(doc, Node), f"{file.name}: {doc}"
    problems = check(Checker("app.schema.json", SCHEMAS, read("keysyms.json")), doc)
    assert not problems, f"{file.name}: " + "; ".join(map(str, problems))
    for system in SYSTEMS:
        if app := data.known_app(file, system):
            wrong = list(_problems(app, system))
            assert not wrong, f"{file.name}, {system}: " + "; ".join(wrong)
            _check_pads(app, system)


def _problems(app: data.KnownApp, system: str) -> Iterator[str]:
    """Yield what the schema can't check. A file may only use the everyday Shortcuts and its own."""
    names = {*read(f"shortcuts-{system}.json"), *app.shortcuts}
    colors = {c["name"] for c in read("layouts/apc-mini-mk2.json")["palette"]}
    overrides = model.decode_overrides(app.translations)
    typed = {**app.shortcuts, **{name: o.keys for name, o in overrides.items() if not o.unavailable}}
    yield from (f"{n} has to start with {app.name}: " for n in app.shortcuts if not n.startswith(f"{app.name}: "))
    yield from (f"there's no shortcut called {n}, so it can't be translated" for n in overrides if n not in names)
    yield from (f"a Mac can't type {n}" for n, keys in typed.items() if system == "mac" and not _typable(keys))
    for y, row in enumerate(app.layer, 2):
        shown = [n.text for n in items.items] if (items := row.get("shortcuts")) else []
        color, commands = row.get("color"), row.get("commands")
        if color and color.text not in colors:
            yield f"row {y}: there's no color called {color.text}"
        if len(shown) + len(commands.fields if commands else ()) > 8:
            yield f"row {y} has more than 8 Pads"
        yield from (f"row {y}: there's no shortcut called {n}" for n in shown if n not in names)
        yield from (f"row {y}: {n} is unavailable" for n in shown if n in overrides and overrides[n].unavailable)
    if len(app.layer) > 6:
        yield "a layer has at most 6 rows, because the top and bottom rows are taken"


def _typable(keys: str) -> bool:
    mac = read("mac-keys.json")
    combos = parse_sequence(read("keysyms.json"), keys)
    return combos is not None and on_keyboard({*mac["keycodes"], *mac["media_keys"]}, combos)


def _check_pads(app: data.KnownApp, system: str) -> None:
    """Check that the ready-made Pads make a Config that Lampboard accepts, and that every Pad shows something."""
    shared = load(FOLDER, system)
    mappings = starter.ready_mappings(shared.ready, app.id)
    config = Config(shared.layout.id, (Layer(DEFAULT, ()), Layer(app.id, mappings)))
    assert model.parse_config(model.config_bytes(config), "layer", shared.book) == config
    world = World(apps={app.id: app.name}, builtin_shortcuts=shared.shortcuts, table=shared.keysyms)
    for m in mappings:
        shown = look(config, shared.layout, app.id, shared.layout.by_id[m.control], world, {}, shared.translations)
        assert shown.label and not shown.missing and not shown.unavailable, m


def test_no_two_files_are_about_the_same_app() -> None:
    for system in SYSTEMS:
        apps = data.known_apps(FOLDER / "data/apps", system)
        for values in ([a.id for a in apps], [a.name for a in apps]):
            assert [v for v, times in Counter(values).items() if times > 1] == []


def test_the_schema_is_real_json_schema_and_agrees() -> None:
    registry: Registry[Any] = Registry().with_resources((n, Resource.from_contents(s)) for n, s in SCHEMAS.items())
    whole: Any = SCHEMAS["app.schema.json"]
    jsonschema.Draft202012Validator.check_schema(whole)
    for file in FILES:
        jsonschema.Draft202012Validator(whole, registry=registry).validate(json.loads(file.read_bytes()))
