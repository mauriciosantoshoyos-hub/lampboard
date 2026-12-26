"""Exporting, checking and importing Profiles."""

from __future__ import annotations

from dataclasses import replace

from .model import BROKEN, WINDOW_LAYERS, Action, Config, Override, Profile, Settings, Translations
from .view_rules import World, is_missing

_RISKY = {"run_command": "Runs a command", "open_file": "Opens a file", "open_url": "Opens a link"}


def export(config: Config, settings: Settings, system: str, extra: Translations | None = None) -> Profile:
    """Return the saved setup as a Profile. No other setting goes with it.

    Args:
        config: The setup. Pads with a mistake in their file are left out.
        settings: Where your own Translations are.
        system: "linux" or "mac".
        extra: The Translations in the setup's files, which yours go before.
    """
    layers = tuple(
        replace(each, mappings=tuple(m for m in each.mappings if m.action.type != BROKEN)) for each in config.layers
    )
    return Profile(system, replace(config, layers=layers), combined(extra or {}, settings.translations))


def combined(first: Translations, second: Translations) -> Translations:
    """Return two sets of Translations as one. Where both have one, the second counts."""
    return {app: {**first.get(app, {}), **second.get(app, {})} for app in dict.fromkeys((*first, *second))}


def imported_settings(settings: Settings, profile: Profile) -> Settings:
    """Return the settings with the Translation overrides taken from a Profile."""
    return replace(settings, translations=profile.translations)


def safety_list(config: Config) -> tuple[str, ...]:
    """Return every command, file and link in a setup, for checking before an import."""
    return tuple(
        f"{_RISKY.get(m.action.type, _RISKY['run_command'])}: {m.action.command or m.action.path or m.action.url}"
        for layer in config.layers
        for m in layer.mappings
        if m.action.type in _RISKY or (m.action.type == "range" and m.action.command)
    )


def not_found(config: Config, world: World) -> tuple[str, ...]:
    """Return the apps and named Shortcuts in a setup that aren't on this computer. Files and links aren't checked."""
    apps = [layer.id for layer in config.layers[1:] if layer.id not in WINDOW_LAYERS]
    names: list[str] = []
    for layer in config.layers:
        for m in layer.mappings:
            if m.action.type == "launch_app":
                apps.append(m.action.app)
            elif m.action.type == "send_shortcut" and m.action.name and is_missing(m.action, world):
                names.append(m.action.name)
    gone = [a for a in dict.fromkeys(apps) if is_missing(Action("launch_app", app=a), world)]
    return (*gone, *dict.fromkeys(names))


def wrong_controller(profile: Profile, own: str, connected: bool, names: dict[str, str]) -> str | None:
    """Return what to say if a Profile is for another controller, or None if it fits.

    Args:
        profile: The Profile to import.
        own: The id of the controller this setup is for.
        connected: Whether a controller is plugged in.
        names: Controller names by id.
    """
    theirs = profile.config.controller
    if theirs == own:
        return None
    first = f"This Profile was made for {names.get(theirs, theirs)}."
    if not connected:
        return f"{first} No controller is connected, so nothing was imported."
    return f"{first} The connected controller is {names.get(own, own)}, so nothing was imported."


def merged(translations: Translations, app: str, name: str, keys: str) -> Translations:
    """Return overrides with one changed, from what was typed in the Settings Panel.

    Typing nothing removes the override, "Unavailable" marks it so, and "Default" sends the default combo.
    """
    mine = {n: o for n, o in translations.get(app, {}).items() if n != name}
    word = keys.strip()
    if word.casefold() == "unavailable":
        mine[name] = Override(unavailable=True)
    elif word.casefold() == "default":
        mine[name] = Override(use_default=True)
    elif word:
        mine[name] = Override(keys=word)
    rest = {a: s for a, s in translations.items() if a != app}
    return {**rest, app: mine} if mine else rest
