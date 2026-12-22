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
from hypothesis import given
from hypothesis import strategies as st
from referencing import Registry, Resource

from lampboard_editor import data, model
from lampboard_editor.apps import AppFile, parse_app
from lampboard_editor.jsondoc import Node, parse
from lampboard_editor.keys import on_keyboard, parse_sequence
from lampboard_editor.layout import load_layout
from lampboard_editor.model import DEFAULT, Config, Layer
from lampboard_editor.schema import Checker, load_schema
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
    assert {"name", "kind"} <= {name for name, _ in doc.fields}, f"{file.name} needs a name and a kind"
    for system in SYSTEMS:
        app = parse_app(file.read_bytes(), file.name, book(system))
        wrong = [*app.problems, *_problems(app, system)]
        assert not wrong, "; ".join(wrong)
        if app.layer:
            _check_pads(app, system)


@cache
def book(system: str) -> model.Rulebook:
    """Return the rules without reading any app's file, so that a mistake in one is reported by its own test."""
    layout = load_layout((FOLDER / "data/layouts/apc-mini-mk2.json").read_bytes())
    checker = Checker("app.v1.schema.json", SCHEMAS, read("keysyms.json"))
    return model.Rulebook(layout, {("app", 1): checker}, system=system, common=read(f"shortcuts-{system}.json"))


def _problems(app: AppFile, system: str) -> Iterator[str]:
    """Yield what's only asked of the files that ship with Lampboard."""
    typed = {**app.shortcuts, **{name: o.keys for name, o in app.translations.items() if not o.unavailable}}
    sent = [m.action.name for m in (app.layer.mappings if app.layer else ()) if m.action.type == "send_shortcut"]
    yield from (f"{n} has to start with {app.name}: " for n in app.shortcuts if not n.startswith(f"{app.name}: "))
    yield from (f"a Mac can't type {n}" for n, keys in typed.items() if system == "mac" and not _typable(keys))
    yield from (
        f"{n} is on a Pad, but it's unavailable"
        for n in sent
        if n in app.translations and app.translations[n].unavailable
    )


def _typable(keys: str) -> bool:
    mac = read("mac-keys.json")
    combos = parse_sequence(read("keysyms.json"), keys)
    return combos is not None and on_keyboard({*mac["keycodes"], *mac["media_keys"]}, combos)


def _check_pads(app: AppFile, system: str) -> None:
    """Check that every ready-made Pad shows something."""
    shared = load(FOLDER, system)
    layer = app.layer or Layer(app.id)
    config = Config(shared.layout.id, (Layer(DEFAULT, ()), layer))
    world = World(apps={app.id: app.name}, builtin_shortcuts=shared.shortcuts, table=shared.keysyms)
    for m in layer.mappings:
        shown = look(config, shared.layout, app.id, shared.layout.by_id[m.control], world, {}, shared.translations)
        assert shown.label and not shown.missing and not shown.unavailable, m


def test_no_two_files_are_about_the_same_app() -> None:
    for system in SYSTEMS:
        apps = data.known_apps(FOLDER / "data/apps", book(system))
        for values in ([a.id for a in apps], [a.name for a in apps]):
            assert [v for v, times in Counter(values).items() if times > 1] == []


SAMPLES = json.loads((FOLDER / "samples/apps.json").read_bytes())


@pytest.mark.parametrize("case", SAMPLES, ids=lambda case: str(case["name"]))
def test_the_samples_the_daemon_also_reads(case: dict[str, Any]) -> None:
    app = parse_app(case["text"].encode(), case["file"], load(FOLDER, case["system"]).book)
    mappings = app.layer.mappings if app.layer else ()
    red = sorted(m.control for m in mappings if m.action.type == "broken")
    whole = 64 if app.id == DEFAULT else 56
    assert (app.id, list(app.problems)) == (case["id"], case["reasons"])
    assert (["all"] if app.whole and len(red) == whole else red) == case["red"]
    assert len(mappings) - len(red) == case["good"]


@given(st.binary(max_size=200))
def test_no_input_crashes_the_reader(junk: bytes) -> None:
    for text in (junk, b'{"linux":{"id":"a","mappings":[' + junk + b"]}}"):
        app = parse_app(text, "f.json", load(FOLDER, "linux").book)
        assert app.layer is None or app.id


def test_the_schema_is_real_json_schema_and_agrees() -> None:
    registry: Registry[Any] = Registry().with_resources((n, Resource.from_contents(s)) for n, s in SCHEMAS.items())
    whole: Any = SCHEMAS["app.v1.schema.json"]
    jsonschema.Draft202012Validator.check_schema(whole)
    for file in FILES:
        jsonschema.Draft202012Validator(whole, registry=registry).validate(json.loads(file.read_bytes()))
