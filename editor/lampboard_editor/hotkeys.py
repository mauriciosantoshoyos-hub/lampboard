"""Which of macOS's own shortcuts for desktops are on. It's only ever asked, never changed.

macOS has no way for an app to switch to a desktop, so the macOS Layer sends the
shortcuts from System Settings. "Switch to Desktop 1" and so on are off until the
person turns them on, and then a Pad would do nothing without saying why.
"""

from __future__ import annotations

import plistlib
from collections.abc import Mapping
from dataclasses import dataclass
from xml.parsers.expat import ExpatError

from .login import Run
from .model import MACOS, Action

SETTINGS_PAGE = "x-apple.systempreferences:com.apple.Keyboard-Settings.extension"
OFF, CHANGED = "off", "changed"
"""What can be wrong with a shortcut: it's turned off, or it has other keys."""

_SHIFT, _CONTROL, _OPTION, _COMMAND = 0x20000, 0x40000, 0x80000, 0x100000
_MODIFIERS = _SHIFT | _CONTROL | _OPTION | _COMMAND


@dataclass(frozen=True, slots=True)
class _Hotkey:
    """One of macOS's shortcuts, as it is until someone changes it."""

    number: int  # what macOS calls it in its settings
    code: int
    modifiers: int = _CONTROL
    on: bool = True


_SWITCH = {
    f"macOS: Desktop {n}": _Hotkey(117 + n, code, on=False)
    for n, code in enumerate((18, 19, 20, 21, 23, 22, 26, 28), 1)
}
_USUAL = {
    **_SWITCH,
    "macOS: Desktop Left": _Hotkey(79, 123),
    "macOS: Desktop Right": _Hotkey(81, 124),
    "Mission Control": _Hotkey(32, 126),
    "macOS: App Expose": _Hotkey(33, 125),
    "macOS: Show Desktop": _Hotkey(36, 103, 0),
}


def find_trouble(runner: Run) -> Mapping[str, str]:
    """Return the Shortcuts that macOS won't act on now, with OFF or CHANGED for each.

    It's empty if macOS can't be asked, because a wrong warning is worse than none.

    Args:
        runner: Runs a program, for asking defaults.
    """
    code, text = runner(("defaults", "export", "com.apple.symbolichotkeys", "-"))
    return parse_trouble(text) if code == 0 else {}


def parse_trouble(text: str) -> Mapping[str, str]:
    """Read macOS's list of shortcuts. It only has the ones that were ever changed."""
    try:
        doc: object = plistlib.loads(text.encode())
    except (ValueError, ExpatError, plistlib.InvalidFileException):
        return {}
    found = doc.get("AppleSymbolicHotKeys", {}) if isinstance(doc, dict) else {}
    listed = found if isinstance(found, dict) else {}
    states = {name: _state(usual, listed.get(str(usual.number))) for name, usual in _USUAL.items()}
    return {name: state for name, state in states.items() if state}


def _state(usual: _Hotkey, entry: object) -> str:
    if not isinstance(entry, dict):
        return "" if usual.on else OFF
    if not entry.get("enabled", usual.on):
        return OFF
    value = entry.get("value")
    numbers = value.get("parameters") if isinstance(value, dict) else None
    if not isinstance(numbers, list) or len(numbers) != 3 or not all(isinstance(n, int) for n in numbers):
        return ""
    return "" if (numbers[1], numbers[2] & _MODIFIERS) == (usual.code, usual.modifiers) else CHANGED


def none_on(trouble: Mapping[str, str]) -> bool:
    """Say whether every Switch to Desktop shortcut is off, so the person hasn't set them up yet."""
    return all(trouble.get(name) == OFF for name in _SWITCH)


def trouble_with(action: Action, trouble: Mapping[str, str]) -> str:
    """Return why a Pad won't do anything on this Mac, or "".

    Args:
        action: What the Pad does.
        trouble: What find_trouble returned.
    """
    if action.type == "show_layer" and action.layer == MACOS and none_on(trouble):
        return "The desktop shortcuts are still turned off in macOS. Click the macOS tab to see how to turn them on."
    state = trouble.get(action.name, "") if action.type == "send_shortcut" else ""
    if state == CHANGED:
        return "This Mac uses other keys for this. Press Record a Shortcut, and then the keys it has now."
    if state != OFF:
        return ""
    if action.name not in _SWITCH:
        return f"This shortcut is turned off in macOS. Turn it on in {WHERE}."
    number = action.name.rsplit(" ", 1)[-1]
    return (
        f"This shortcut is turned off in macOS. Turn on Switch to Desktop {number} in {WHERE}. If it isn't listed, "
        f"add desktop {number} first: press Control and Up, then the + in the corner."
    )


WHERE = "System Settings, under Keyboard > Keyboard Shortcuts > Mission Control"
HOW = (
    "The Desktop Pads need shortcuts that macOS leaves off until you turn them on. Open Keyboard Settings, then click "
    "Keyboard Shortcuts and Mission Control. Tick Switch to Desktop 1, and the others you use. Only desktops you "
    "already have are listed, so add them first: press Control and Up, then the + in the "
    "corner. The warnings here go away once they're on."
)
OFFER = "Lampboard has a ready-made layer for macOS now, with Pads for switching desktops and more. Add it?"
