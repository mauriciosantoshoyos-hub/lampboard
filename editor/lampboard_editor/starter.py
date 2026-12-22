"""The setups Lampboard makes by itself: the System Row's preset and the Starter Mappings."""

from __future__ import annotations

from collections.abc import Collection, Mapping
from itertools import chain, zip_longest

from .layout import Layout
from .model import DEFAULT, Action, Config, Layer, Mapping_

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


def pick_apps(starters: Mapping[str, tuple[str, ...]], installed: Collection[str], limit: int = 8) -> tuple[str, ...]:
    """Return up to limit installed apps: the best of each kind first, then the second best, and so on.

    Args:
        starters: Common apps by kind, each in order of preference.
        installed: The App IDs on this computer.
        limit: The most apps to return.
    """
    here = ([app for app in apps if app in installed] for apps in starters.values())
    return tuple(app for app in chain.from_iterable(zip_longest(*here)) if app)[:limit]


def starter_config(
    layout: Layout,
    system: str,
    shortcuts: Mapping[str, str],
    starters: Mapping[str, tuple[str, ...]],
    installed: Collection[str],
) -> Config:
    """Return the Starter Mappings: apps on the top row, Volume on Fader 1, Scroll on Fader 2, and the System Row."""
    apps = tuple(
        Mapping_(f"pad-1-{i}", Action("launch_app", app=app), layout.palette[(i - 1) % len(layout.palette)].name)
        for i, app in enumerate(pick_apps(starters, installed), 1)
    )
    faders = (Mapping_("fader-1", Action("volume")), Mapping_("fader-2", Action("scroll")))
    return Config(layout.id, (Layer(DEFAULT, (*apps, *system_row(system, shortcuts), *faders)),))
