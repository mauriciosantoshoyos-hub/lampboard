"""The file formats, run on the same samples as the Daemon."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, cast

import jsonschema
import pytest
from hypothesis import given
from hypothesis import strategies as st
from referencing import Registry, Resource

from lampboard_editor import data, model
from lampboard_editor.jsondoc import Node, parse
from lampboard_editor.keys import format_sequence, on_keyboard, parse_sequence

SHARED = data.load(data.find_folder(), "linux")
CASES = cast(list[dict[str, object]], json.loads((SHARED.folder / "samples/cases.json").read_text()))


@pytest.mark.parametrize("case", CASES, ids=lambda c: str(c["name"]))
def test_shared_samples(case: dict[str, object]) -> None:
    text = str(case["text"]).encode()
    read = model.parse_config if case["kind"] == "config" else model.parse_settings
    result = read(text, "f.json", SHARED.book)
    reasons = list(result.reasons) if isinstance(result, model.Rejected) else []
    assert reasons == case["reasons"]


def test_schemas_are_real_json_schemas_and_agree() -> None:
    files = {p.name: json.loads(p.read_text()) for p in (SHARED.folder / "schema").glob("*.json")}
    registry: Registry[Any] = Registry().with_resources((n, Resource.from_contents(s)) for n, s in files.items())
    for case in CASES:
        name = f"{case['kind']}.v1.schema.json"
        jsonschema.Draft202012Validator.check_schema(files[name])
        if not case["reasons"]:
            jsonschema.Draft202012Validator(files[name], registry=registry).validate(json.loads(str(case["text"])))


def test_config_round_trip() -> None:
    first = model.parse_config(str(CASES[0]["text"]).encode(), "f.json", SHARED.book)
    assert isinstance(first, model.Config)
    assert model.parse_config(model.config_bytes(first), "f.json", SHARED.book) == first


def test_settings_round_trip() -> None:
    text = next(str(c["text"]) for c in CASES if c["name"] == "settings example")
    first = model.parse_settings(text.encode(), "f.json", SHARED.book)
    assert isinstance(first, model.Settings)
    assert first.translations["emacs.desktop"]["New Tab"].unavailable
    assert model.parse_settings(model.settings_bytes(first), "f.json", SHARED.book) == first


def test_changes_return_new_values() -> None:
    config = model.Config("apc-mini-mk2")
    lock = model.Mapping_("pad-1-1", model.Action("lock_screen"), "teal")
    one = model.with_mapping(config, "emacs.desktop", lock)
    assert config.layers == (model.Layer("default"),)
    assert one.layers == (model.Layer("default"), model.Layer("emacs.desktop", (lock,)))
    two = model.with_mapping(model.with_layer(config, "emacs.desktop"), "emacs.desktop", lock)
    assert two.layer("emacs.desktop").find("pad-1-1") == lock
    assert model.without_mapping(two, "emacs.desktop", "pad-1-1").layer("emacs.desktop").mappings == ()
    assert model.without_layer(two, "emacs.desktop") == config
    assert model.without_layer(two, "default") == two


def test_use_with_this_version_keeps_what_it_knows() -> None:
    text = b"""{"schema":9,"theme":"x","controller":"apc-mini-mk2","layers":[{"id":"default","glow":1,"mappings":[
        {"control":"pad-1-1","hold":true,"action":{"type":"launch_app","app":"a","twice":1}}]}]}"""
    doc = parse(text)
    assert isinstance(doc, Node)
    kept = model.node_bytes(model.keep_known(doc, SHARED.book.checkers["config", 1]))
    config = model.parse_config(kept, "f.json", SHARED.book)
    assert isinstance(config, model.Config)
    assert config.layer("default").mappings == (model.Mapping_("pad-1-1", model.Action("launch_app", app="a")),)


def test_keys() -> None:
    table = SHARED.keysyms
    combos = parse_sequence(table, "s-S-M-C-a C-/ -")
    assert combos is not None and format_sequence(combos) == "C-M-S-s-a C-slash minus"
    assert parse_sequence(table, "C-C-a") is None and parse_sequence(table, " ") is None
    assert on_keyboard(None, combos) and not on_keyboard({"a"}, combos) and on_keyboard({"a", "slash", "minus"}, combos)


@given(st.binary(max_size=200))
def test_no_input_crashes_the_parser(junk: bytes) -> None:
    for read in (model.parse_config, model.parse_settings, model.parse_profile):
        result = read(junk, "f.json", SHARED.book)
        assert not isinstance(result, model.Rejected) or result.reasons


def test_every_built_in_shortcut_and_translation_is_valid() -> None:
    folder: Path = SHARED.folder
    for system in ("linux", "mac"):
        shared = data.load(folder, system)
        needed = {"Copy", "Cut", "Paste", "Undo", "Redo", "Select All", "Save", "Find", "New Tab", "Close Tab"}
        needed |= {"Close Window", "Switch App", "Screenshot", "Lock Screen", "Volume Up", "Volume Down", "Mute"}
        assert needed <= set(shared.shortcuts)
        for keys in shared.shortcuts.values():
            combos = parse_sequence(shared.keysyms, keys)
            assert combos is not None and format_sequence(combos) == keys
            assert system == "linux" or on_keyboard(shared.mac_keys, combos), keys
        for app, shortcuts in shared.translations.items():
            assert set(shortcuts) <= set(shared.shortcuts), app
            assert all(o.unavailable or parse_sequence(shared.keysyms, o.keys) for o in shortcuts.values())
