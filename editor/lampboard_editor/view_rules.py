"""What the Controller View shows: the same color rules the Daemon lights the Pads with."""

from __future__ import annotations

import re
from collections.abc import Collection, Mapping
from dataclasses import dataclass

from .keys import on_keyboard, parse_sequence
from .layout import Control, Layout
from .model import BROKEN, DEFAULT, FROM_DEFAULT, WINDOW_LAYERS, Action, Config, Layer, Mapping_, Override, Translations

PLAIN = "white"


@dataclass(frozen=True, slots=True)
class World:
    """What this computer has. None means "not known yet", and then nothing counts as missing."""

    apps: Mapping[str, str] | None = None
    """App names by App ID, from the last Scan."""
    imported: Collection[str] | None = None
    """Shortcut names in the last Scan."""
    keyboard: Collection[str] | None = None
    builtin_shortcuts: Collection[str] = ()
    table: Collection[str] = ()
    extra_apps: Collection[str] = ()
    """Apps the Daemon knows are here, though the Scan didn't list them."""


@dataclass(frozen=True, slots=True)
class Look:
    """How one Control is drawn. color is a palette name, "red", or "" for unlit."""

    label: str
    color: str
    inherited: bool = False
    missing: bool = False
    unavailable: bool = False
    broken: bool = False
    """Its file has a mistake."""
    blocked: bool = False
    """macOS won't do it for now: Lampboard isn't allowed under Accessibility, or the shortcut is turned off."""


def translate(action: Action, app: str, overrides: Translations, built_in: Translations) -> Override:
    """Return what a Shortcut sends in an app. A recorded combo is never translated.

    Args:
        action: A Send Shortcut Action.
        app: The App ID in focus, or "" for none.
        overrides: Your own Translations, which win.
        built_in: The Translations that ship with Lampboard.
    """
    stored = Override(keys=action.keys)
    if not action.name:
        return stored
    found = overrides.get(app, {}).get(action.name) or built_in.get(app, {}).get(action.name)
    return stored if found is None or found.use_default else found


def is_missing(action: Action, world: World) -> bool:
    """Say whether an Action points to an app, Shortcut or key that isn't on this computer."""
    if action.type == "launch_app":
        return world.apps is not None and action.app not in world.apps and action.app not in world.extra_apps
    if action.type != "send_shortcut":
        return False
    combos = parse_sequence(world.table, action.keys) or ()
    imported = bool(action.name) and action.name not in world.builtin_shortcuts
    gone = imported and world.imported is not None and action.name not in world.imported
    return gone or not on_keyboard(world.keyboard, combos)


def lookup(config: Config, layout: Layout, layer: str, control: str) -> tuple[Mapping_ | None, str]:
    """Return what a Control does on a Layer, and the Layer that comes from.

    On an app's Layer, Faders, Buttons and the System Row do what the Default Layer says unless they're set there. A Pad
    is off, unless it's set to come from the Default Layer or it's the one that opened this Layer.
    """
    own = config.layer(layer).find(control)
    if layer == DEFAULT or (own and own.action.type != FROM_DEFAULT):
        return own, layer
    below, where = config.layer(DEFAULT).find(control), layout.by_id[control]
    opener = below is not None and below.action.type == "show_layer" and below.action.layer == layer
    if own or where.kind != "pad" or where.system_row or opener:
        return below, DEFAULT
    return None, layer


def app_color(config: Config, layout: Layout, app: str) -> str:
    """Return the color of an app's first Launch App Pad, or white if it has none."""
    base: Layer = config.layer(DEFAULT)
    for control in layout.controls:
        mapping = base.find(control.id) if control.kind == "pad" else None
        if mapping and mapping.action.type == "launch_app" and mapping.action.app == app:
            return mapping.color or PLAIN
    return PLAIN


_NAMES = {
    "lock_screen": "Lock", "shut_down": "Shut Down", "reboot": "Reboot", "close_window": "Close",
    "volume": "Volume", "scroll": "Scroll",
    "nothing": "Nothing", "broken": "Mistake", "run_command": "Command", "play_pause": "Play", "next": "Next",
    "previous": "Prev",
}  # fmt: skip


_PREFIX = re.compile(r"^[^:]{1,64}: ")
"""What a Shortcut's name starts with when only one program has it. A Pad on that program's Layer doesn't need it."""


def app_name(app: str, world: World) -> str:
    """Return an app's name, or a readable form of its App ID if the Scan doesn't have it."""
    if app in WINDOW_LAYERS:
        return WINDOW_LAYERS[app]
    known = (world.apps or {}).get(app)
    if known:
        return known
    stem = app.removesuffix(".desktop").rsplit(".", 1)[-1].rsplit("-", 1)[-1]
    return stem[:1].upper() + stem[1:]


def label(action: Action, world: World) -> str:
    """Return the short text a Control shows."""
    match action.type:
        case "launch_app":
            return app_name(action.app, world)
        case "send_shortcut":
            return _PREFIX.sub("", action.name) or action.keys
        case "open_url":
            return action.url.split("://", 1)[-1].removeprefix("www.").split("/", 1)[0].removeprefix("mailto:")
        case "open_file":
            return action.path.rstrip("/").rsplit("/", 1)[-1] or action.path
        case "media_control":
            return _NAMES.get(action.media, action.media)
        case "run_command":
            if action.name:
                return action.name
            return "Mute" if "set-sink-mute" in action.command else _NAMES["run_command"]
        case "show_layer":
            return app_name(action.layer, world)
        case "range":
            return f"{action.min} to {action.max}"
        case "volume" if action.name:
            return action.name
    return _NAMES.get(action.type, "")


def look(
    config: Config,
    layout: Layout,
    layer: str,
    control: Control,
    world: World,
    overrides: Translations,
    built_in: Translations,
) -> Look:
    """Return how a Control is drawn on a Layer (see spec: Pad Colors)."""
    mapping, source = lookup(config, layout, layer, control.id)
    if mapping is None:
        return Look("", "")
    action, inherited = mapping.action, source != layer and not control.system_row
    words = label(action, world)
    app = "" if layer == DEFAULT else layer
    unavailable = action.type == "send_shortcut" and translate(action, app, overrides, built_in).unavailable
    if action.type == "nothing" or unavailable:
        return Look(words, "", inherited, unavailable=unavailable)
    no_layer = action.type == "show_layer" and all(each.id != action.layer for each in config.layers)
    if action.type == BROKEN:
        return Look(words, "red", inherited, broken=True)
    if no_layer or is_missing(action, world):
        return Look(words, "red", inherited, missing=True)
    fallback = PLAIN if source == DEFAULT else app_color(config, layout, source)
    return Look(words, mapping.color or fallback, inherited)
