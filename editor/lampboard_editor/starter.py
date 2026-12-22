"""The setups Lampboard makes by itself: the System Row's preset and the Starter Mappings."""

from __future__ import annotations

from collections.abc import Collection, Mapping
from functools import reduce
from itertools import chain, zip_longest

from .data import ReadyLayers, Shared
from .layout import Layout
from .model import DEFAULT, I3, Action, Config, Layer, Mapping_, with_layer, with_mapping

MUTE_COMMAND = "pactl set-sink-mute @DEFAULT_SINK@ toggle"


def system_row(system: str, shortcuts: Mapping[str, str]) -> tuple[Mapping_, ...]:
    """Return the System Row's default preset.

    Args:
        system: "linux" or "mac". On Linux, Mute runs a command.
        shortcuts: The built-in Shortcuts, by name.
    """

    def named(name: str) -> Action:
        return Action("send_shortcut", name=name, keys=shortcuts[name])

    mute = Action("run_command", command=MUTE_COMMAND) if system == "linux" else named("Mute")
    row = (
        (named("Copy"), "sky"),
        (named("Cut"), "sky"),
        (named("Paste"), "sky"),
        (named("Undo"), "yellow"),
        (named("Redo"), "yellow"),
        (Action("media_control", media="play_pause"), "green"),
        (mute, "amber"),
        (Action("lock_screen"), "white"),
    )
    return tuple(Mapping_(f"pad-8-{i}", action, color) for i, (action, color) in enumerate(row, 1))


def new_config(layout: Layout, system: str, shortcuts: Mapping[str, str]) -> Config:
    """Return a New Config: the System Row's preset and nothing else."""
    return Config(layout.id, (Layer(DEFAULT, system_row(system, shortcuts)),))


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


def ready_mappings(ready: ReadyLayers, layer: str) -> tuple[Mapping_, ...]:
    """Return a ready-made Layer's Mappings, from the second row down, or none if there isn't one for this Layer.

    The top row is left alone, so the Pads that launch apps are always there.
    """
    rows = ready.i3 if layer == I3 else ready.apps.get(layer, ())
    return tuple(
        Mapping_(f"pad-{y}-{x}", action, row.color)
        for y, row in enumerate(rows, 2)
        for x, action in enumerate(row.actions, 1)
    )


def add_layer(config: Config, ready: ReadyLayers, layer: str) -> Config:
    """Return the Config with a Layer added, ready-made if there's one for it.

    i3 also gets a Pad that opens it, on the first free Pad of the top row counting from the right.
    """
    out = with_layer(config, layer, ready_mappings(ready, layer))
    base = config.layer(DEFAULT)
    opened = any(m.action.type == "show_layer" and m.action.layer == layer for m in base.mappings)
    free = next((f"pad-1-{x}" for x in range(8, 0, -1) if base.find(f"pad-1-{x}") is None), "")
    if layer != I3 or opened or not free:
        return out
    return with_mapping(out, DEFAULT, Mapping_(free, Action("show_layer", layer=I3), "white"))


def starter_config(shared: Shared, system: str, installed: Collection[str], *, i3: bool) -> Config:
    """Return the Starter Mappings: apps from the top left, Volume on Fader 1, Scroll on Fader 2, and the System Row.

    Every app that has a ready-made Layer gets it. Apps can take up two rows, but on those Layers only the first shows.

    Args:
        shared: The files that ship with Lampboard.
        system: "linux" or "mac".
        installed: The App IDs on this computer.
        i3: Whether i3 is running, so it gets a Layer and the last Pad of the top row.
    """
    spots = [f"pad-{y}-{x}" for y in (1, 2) for x in range(1, 9) if not (i3 and (y, x) == (1, 8))]
    picked = pick_apps(shared.starters, installed, len(spots))
    palette = shared.layout.palette
    apps = tuple(
        Mapping_(spot, Action("launch_app", app=app), palette[i % len(palette)].name)
        for i, (spot, app) in enumerate(zip(spots, picked, strict=False))
    )
    faders = (Mapping_("fader-1", Action("volume")), Mapping_("fader-2", Action("scroll")))
    base = Config(shared.layout.id, (Layer(DEFAULT, (*apps, *system_row(system, shared.shortcuts), *faders)),))
    layers = (*((I3,) if i3 else ()), *(app for app in picked if app in shared.ready.apps))
    return reduce(lambda config, layer: add_layer(config, shared.ready, layer), layers, base)
