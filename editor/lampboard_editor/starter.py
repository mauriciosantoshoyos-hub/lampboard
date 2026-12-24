"""The setups Lampboard makes by itself: the System Row's preset and the Starter Mappings."""

from __future__ import annotations

from collections.abc import Collection, Mapping
from functools import reduce
from itertools import chain, zip_longest

from .data import Shared
from .layout import Layout
from .model import DEFAULT, WINDOW_LAYERS, Action, Config, Layer, Mapping_, with_layer, with_mapping


def system_row(shortcuts: Mapping[str, str]) -> tuple[Mapping_, ...]:
    """Return the System Row's default preset. The seventh Pad is left free.

    Args:
        shortcuts: The built-in Shortcuts, by name.
    """

    def named(name: str) -> Action:
        return Action("send_shortcut", name=name, keys=shortcuts[name])

    row = (
        (1, named("Copy"), "sky"),
        (2, named("Cut"), "sky"),
        (3, named("Paste"), "sky"),
        (4, named("Undo"), "yellow"),
        (5, named("Redo"), "yellow"),
        (6, Action("media_control", media="play_pause"), "green"),
        (8, Action("lock_screen"), "white"),
    )
    return tuple(Mapping_(f"pad-8-{place}", action, color) for place, action, color in row)


def new_config(layout: Layout, shortcuts: Mapping[str, str]) -> Config:
    """Return a New Config: the System Row's preset and nothing else."""
    return Config(layout.id, (Layer(DEFAULT, system_row(shortcuts)),))


def pick_apps(starters: Mapping[str, tuple[str, ...]], installed: Collection[str], limit: int = 16) -> tuple[str, ...]:
    """Return up to limit installed apps, with apps of the same kind next to each other.

    If there are too many, every kind keeps its best app before any kind gets a second one.

    Args:
        starters: Common apps by kind, each in order of preference.
        installed: The App IDs on this computer.
        limit: The most apps to return.
    """
    here = [[app for app in apps if app in installed] for apps in starters.values()]
    picked = [app for app in chain.from_iterable(zip_longest(*here)) if app][:limit]
    return tuple(app for apps in here for app in apps if app in picked)


def add_layer(config: Config, ready: Mapping[str, tuple[Mapping_, ...]], layer: str) -> Config:
    """Return the Config with a Layer added, ready-made if there's one for it.

    The i3 and macOS Layers also get a Pad that opens them, on the first free Pad of the top row from the right.
    """
    out = with_layer(config, layer, ready.get(layer, ()))
    base = config.layer(DEFAULT)
    opened = any(m.action.type == "show_layer" and m.action.layer == layer for m in base.mappings)
    free = next((f"pad-1-{x}" for x in range(8, 0, -1) if base.find(f"pad-1-{x}") is None), "")
    if layer not in WINDOW_LAYERS or opened or not free:
        return out
    return with_mapping(out, DEFAULT, Mapping_(free, Action("show_layer", layer=layer), "white"))


def launched(config: Config) -> tuple[str, ...]:
    """Return the App IDs that the Default Layer's Pads and Buttons launch, each once."""
    found = (m.action.app for m in config.layer(DEFAULT).mappings if m.action.type == "launch_app" and m.action.app)
    return tuple(dict.fromkeys(found))


def with_app_layers(
    config: Config, before: Config, ready: Mapping[str, tuple[Mapping_, ...]], without: Collection[str] = ()
) -> Config:
    """Return the Config with a Layer for every app that the Default Layer launches now and didn't before.

    An app that was there before keeps what it has, so a Layer that was deleted doesn't come back.

    Args:
        config: The Config as it's about to be saved.
        before: The Config as it was.
        ready: The ready-made Layers' Mappings. An app without one gets an empty Layer.
        without: The App IDs that shouldn't get a Layer.
    """
    new = (app for app in launched(config) if app not in launched(before) and app not in without)
    return reduce(lambda c, app: add_layer(c, ready, app), new, config)


def left_behind(config: Config, before: Config) -> tuple[str, ...]:
    """Return the App IDs whose last Pad on the Default Layer is gone, though they still have a Layer."""
    layers, now = {layer.id for layer in config.layers}, launched(config)
    return tuple(app for app in launched(before) if app not in now and app in layers)


def starter_config(shared: Shared, installed: Collection[str], *, manager: str) -> Config:
    """Return the Starter Mappings: apps from the top left, Volume on Fader 1, Scroll on Fader 2, and the System Row.

    Every app gets a Layer, ready-made if there's one for it. Apps can take up two rows, but on a ready-made Layer only
    the first shows.

    Args:
        shared: The files that ship with Lampboard.
        installed: The App IDs on this computer.
        manager: The window manager's Layer, which gets the last Pad of the top row, or "" for none.
    """
    spots = [f"pad-{y}-{x}" for y in (1, 2) for x in range(1, 9) if not (manager and (y, x) == (1, 8))]
    picked = pick_apps(shared.starters, installed, len(spots))
    palette = shared.layout.palette
    apps = tuple(
        Mapping_(spot, Action("launch_app", app=app), palette[i % len(palette)].name)
        for i, (spot, app) in enumerate(zip(spots, picked, strict=False))
    )
    faders = (Mapping_("fader-1", Action("volume")), Mapping_("fader-2", Action("scroll")))
    base = Config(shared.layout.id, (Layer(DEFAULT, (*apps, *system_row(shared.shortcuts), *faders)),))
    layers = (*((manager,) if manager else ()), *picked)
    return reduce(lambda config, layer: add_layer(config, shared.ready, layer), layers, base)
