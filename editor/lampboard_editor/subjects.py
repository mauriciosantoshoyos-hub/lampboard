"""What the Mapping panel says about a Control, worked out from the Config."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace

from .data import Shared
from .hotkeys import trouble_with
from .keyboard import Keyboard
from .layout import Control, Layout, describe, fixed_job
from .mapping_panel import Choices, Subject
from .model import (
    BROKEN,
    DEFAULT,
    FADER_TYPES,
    FROM_DEFAULT,
    PRESS_TYPES,
    Action,
    Config,
    Mapping_,
    Translations,
    with_mapping,
    without_mapping,
)  # fmt: skip
from .outputs import Output
from .scan import ScanResult
from .view_rules import Look, World, app_name, label, look, lookup

NEED_PERMISSION = ("send_shortcut", "media_control", "lock_screen", "scroll", "close_window")
FIXED_NOTES = {
    "clip_stop": "Press it to switch to the Default Layer, and its light comes on. Press it again to go back. "
    "It can't be mapped.",
    "launch_swap": "Press it, and its light comes on. Until you press it again, every Pad that launches an app does "
    "the opposite of its \u201cIf it's already open\u201d setting: one that brings the app to the front opens "
    "another window, and the other way around.\n\n"
    "The Pads keep their settings, and everything else works as usual. It can't be mapped.",
    "midi_mode": "Press it to leave the controller to music software. Its light comes on, the Pads go dark, and "
    "nothing on the controller does anything in Lampboard: not the Pads, the Faders or the other Buttons. Press it "
    "again to go back.\n\nWhile this Editor is in front, a press only selects it here. It can't be mapped, and your "
    "music software sees it too.",
    "shift": "Press it to open this Editor, or bring it to the front, from any app. It can't be mapped.",
    "fader_button": "Over a Volume Fader, it mutes that Fader's output, and its light is on while it's muted.\n\n"
    "Over a Scroll Fader, it turns scrolling on or off. The light blinks while the Fader is scrolling, is solid when "
    "scrolling is turned off, and is off when the Fader is idle.",
    "scroll_switch": "Above halfway, scrolling is on for all 8 Faders. Below halfway, it's off. It can't be mapped.",
}
"""What each Control that can't be mapped does, by role."""


def with_permission(
    shown: Look, config: Config, layout: Layout, layer: str, control: str,
    *, no_permission: bool, trouble: Mapping[str, str],
) -> Look:  # fmt: skip
    """Mark a Control that does nothing on this Mac for now.

    Args:
        shown: How the Control is drawn otherwise.
        config: The Config as it's being edited.
        layout: The controller.
        layer: The Layer whose tab is open.
        control: The Control's ID.
        no_permission: Whether macOS keeps Lampboard from sending keys.
        trouble: The Shortcuts that are turned off in macOS, or have other keys there.
    """
    mapping, _ = lookup(config, layout, layer, control)
    if mapping is None:
        return shown
    kept_out = no_permission and mapping.action.type in NEED_PERMISSION
    return replace(shown, blocked=kept_out or bool(trouble_with(mapping.action, trouble)))


def can_move(config: Config, layout: Layout, layer: str, source: str, target: str) -> bool:
    """Say whether a Control's Mapping can be dragged to another Control, or be picked up at all if they're the same.

    Only what's set on this Layer can be moved, and only to the same kind of Control. The System Row stays out of it
    on an app's Layer, because it's set only on the Default Layer.
    """
    one, two = layout.by_id[source], layout.by_id[target]
    fixed = layer != DEFAULT and (one.system_row or two.system_row)
    alike = one.kind == two.kind and one.mappable and two.mappable
    own = config.layer(layer).find(source)
    return alike and not fixed and own is not None and own.action.type != FROM_DEFAULT


@dataclass(frozen=True, slots=True)
class Menu:
    """Which items of a Control's menu can be used."""

    copy: bool = False
    paste: bool = False
    test: bool = False
    delete: bool = False


def menu_for(
    config: Config, layout: Layout, layer: str, control: str, copied: Mapping_ | None, *, locked: bool, connected: bool
) -> Menu:
    """Return what a Control's menu offers.

    Args:
        config: The Config as it's being edited.
        layout: The controller.
        layer: The Layer whose tab is open.
        control: The Control's ID.
        copied: What was copied last, if anything.
        locked: Whether nothing can be edited on this Layer.
        connected: Whether the Daemon is there to run a test.
    """
    where = layout.by_id[control]
    mapping, _ = lookup(config, layout, layer, control)
    does = mapping.action.type if mapping else ""
    free = where.mappable and not locked and not (layer != DEFAULT and where.system_row)
    fader = where.kind == "fader"
    return Menu(
        copy=does not in ("", BROKEN),
        paste=free and copied is not None and copied.action.type in (FADER_TYPES if fader else PRESS_TYPES),
        test=connected and not fader and does not in ("", BROKEN, "nothing", "close_window"),
        delete=free and (mapping or config.layer(layer).find(control)) is not None,
    )


def without_control(config: Config, layout: Layout, layer: str, control: str) -> tuple[Config, str]:
    """Return the Config with a Control cleared on a Layer, and what to tell the person.

    On an app's Layer, a Fader or Button that isn't set there does what the Default Layer says. Clearing one of those
    turns it off on this Layer, because there's nothing to delete.
    """
    if config.layer(layer).find(control) is None:
        off = with_mapping(config, layer, Mapping_(control, Action("nothing")))
        return off, "Turned off on this layer. The Default Layer still has it"
    gone = without_mapping(config, layer, control)
    back = layer != DEFAULT and lookup(gone, layout, layer, control)[0] is not None
    return gone, "Deleted. It does the same as on the Default Layer again" if back else "Deleted"


def fader_button_looks(looks: Mapping[str, Look], config: Config, layout: Layout, layer: str) -> Mapping[str, Look]:
    """Return the looks with the Fader Buttons added. Each says what it does for the Fader below it."""
    words = {"volume": "Mute", "scroll": "Scroll"}

    def use(fader: str) -> str:
        mapping, _ = lookup(config, layout, layer, fader)
        return words.get(mapping.action.type, "") if mapping else ""

    return {**looks, **{c.id: Look(use(c.fader), "") for c in layout.controls if c.role == "fader_button"}}


def describe_look(control: Control, shown: Look | None) -> str:
    """Return a Control's full description, for its tooltip and for screen readers.

    Args:
        control: The Control.
        shown: How it's drawn, or None for one that can't be mapped.
    """
    if shown is None:
        return f"{describe(control)}: {fixed_job(control)}"
    extra = (
        " (a mistake in its file)"
        if shown.broken
        else " (Missing)"
        if shown.missing
        else " (not available in this app)"
        if shown.unavailable
        else ""
    )
    name = shown.color.replace("-", ", shade ")
    color = f", {name}" if name and control.kind == "pad" else ""
    return f"{describe(control)}: {shown.label or 'not set'}{extra}{color}"


def note_for(
    control: Control, mapping: Mapping_ | None, shown: Look, name: str,
    *, through: bool, no_permission: bool, trouble: Mapping[str, str],
) -> str:  # fmt: skip
    """Return what the panel points out about a Control, or "".

    Args:
        control: The Control.
        mapping: What it does on this Layer, wherever that comes from.
        shown: How it's drawn.
        name: The app whose Layer this is.
        through: Whether it's set to come from the Default Layer.
        no_permission: Whether macOS keeps Lampboard from sending keys.
        trouble: The Shortcuts that are turned off in macOS, or have other keys there.
    """
    if mapping is None:
        return "Nothing is set here on the Default Layer, so this Pad is dark for now." if through else ""
    if shown.broken:
        rule = mapping.action.name
        return f"There's a mistake here in this layer's file: {rule}. Pick an action to replace it, or fix the file."
    if shown.missing:
        what = {"launch_app": "app", "show_layer": "layer"}.get(mapping.action.type, "shortcut or key")
        lit = "so its Pad lights red. " if control.kind == "pad" else "so it can't run. "
        return f"Missing: this {what} wasn't found on this computer, {lit}Pick another, or scan again."
    if shown.inherited and through:
        return "This comes from the Default Layer, and changes along with it. Pick Not set to make it dark here."
    if shown.inherited and control.kind == "pad":
        return "This Pad opens this layer, so it stays here to close it again."
    if shown.inherited:
        return (
            f"This comes from the Default Layer. Nothing is set here on {name}'s layer, so there's nothing to clear. "
            "Turn it off just here, or pick an action for this layer."
        )
    if shown.unavailable:
        return f"This shortcut has no match in {name}, so the Pad goes dark there."
    if no_permission and mapping.action.type in NEED_PERMISSION:
        return "\u26a0 This won't run until Lampboard is allowed under Accessibility."
    if why := trouble_with(mapping.action, trouble):
        return f"\u26a0 {why}"
    return ""


def subject_for(
    control: Control, config: Config, layer: str, shared: Shared, world: World, overrides: Translations,
    *, no_permission: bool, trouble: Mapping[str, str], locked: str, offer_layer: bool | None = None,
) -> Subject:  # fmt: skip
    """Return everything the Mapping panel shows about a Control on a Layer.

    Args:
        control: The Control.
        config: The Config as it's being edited.
        layer: The Layer whose tab is open.
        shared: The files that ship with Lampboard.
        world: What this computer has.
        overrides: Your own Translations.
        no_permission: Whether macOS keeps Lampboard from sending keys.
        trouble: The Shortcuts that are turned off in macOS, or have other keys there.
        locked: Why nothing can be edited on this Layer, or "".
        offer_layer: Whether the box for adding the app's Layer is ticked, or None for no box.
    """
    on_app = layer != DEFAULT
    fixed_row = on_app and control.system_row
    mapping, source = lookup(config, shared.layout, layer, control.id)
    own = config.layer(layer).find(control.id)
    shown = look(config, shared.layout, layer, control, world, overrides, shared.translations)
    name = app_name(layer, world)
    if fixed_row and not locked:
        locked = "Default Layer only. The System Row does the same job in every app."
    if own and own.action.type == BROKEN:
        own = None  # there's nothing to edit, only something to replace
    return Subject(
        control=control,
        place=describe(control),
        layer_title=name if on_app and not fixed_row else "Default Layer",
        title=label(mapping.action, world) if mapping else "",
        mapping=own,
        below=mapping if source != layer else None,
        app_layer=on_app,
        color_now=shown.color if own else "",
        note=note_for(
            control,
            mapping,
            shown,
            name,
            no_permission=no_permission,
            trouble=trouble,
            through=own is not None and own.action.type == FROM_DEFAULT,
        ),
        bad=shown.missing or shown.broken,
        locked=locked,
        offer_layer=offer_layer,
    )


def choices(
    shared: Shared, scan: ScanResult | None, keyboard: Keyboard, layers: Sequence[tuple[str, str]],
    outputs: Sequence[Output], *, mac: bool,
) -> Choices:  # fmt: skip
    """Return what the Mapping panel's drop-downs offer.

    Args:
        shared: The files that ship with Lampboard.
        scan: The last Scan, if there was one.
        keyboard: The keys on this keyboard.
        layers: The IDs and names of the Layers a Show Layer Pad can open.
        outputs: The audio outputs that are connected.
        mac: Whether this is a Mac.
    """
    imported = [(s.name, s.keys) for s in scan.shortcuts if s.name not in shared.shortcuts] if scan else []
    apps = [(a.id, a.name if a.in_menus else f"{a.name} (not in menus)") for a in scan.apps] if scan else None
    return Choices(apps, (*shared.shortcuts.items(), *imported), shared.layout.palette, keyboard, mac, layers, outputs)
