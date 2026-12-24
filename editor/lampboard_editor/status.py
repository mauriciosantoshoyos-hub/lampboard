"""The Status Light: which color it is, and why."""

from __future__ import annotations

from collections.abc import Collection, Mapping
from dataclasses import dataclass
from enum import Enum

from .jsondoc import Kind, Node, text_of


class Light(Enum):
    """The Status Light's colors, most urgent first."""

    RED = "red"
    AMBER = "amber"
    GREEN = "green"
    GREY = "grey"


class Connection(Enum):
    """How the Link is doing."""

    CONNECTING = "connecting"
    CONNECTED = "connected"
    NOT_STARTED = "not started"
    NOT_ANSWERING = "not answering"
    MISMATCH = "protocol mismatch"
    UNSAFE = "socket folder unsafe"


@dataclass(frozen=True, slots=True)
class Cause:
    """One reason the Daemon gives for not being fully well."""

    code: str
    error_kind: str = ""
    reason: str = ""


@dataclass(frozen=True, slots=True)
class DaemonState:
    """The Daemon's last state message."""

    paused: bool = False
    midi_mode: bool = False
    locked: bool = False
    halted: bool = False
    mapping_mode: bool = False
    controller: bool = False
    permission: str = "not_needed"
    active_layer: str = "default"
    causes: tuple[Cause, ...] = ()
    lock_detection: bool = True
    started_by: str = "none"
    notifications: str = "unknown"


@dataclass(frozen=True, slots=True)
class Status:
    """What the Status Light shows. causes holds every reason, the most important first."""

    light: Light
    text: str
    causes: tuple[str, ...] = ()
    can_start: bool = False


def parse_state(doc: Node) -> DaemonState:
    """Read a state message. Fields it doesn't know are ignored."""

    def flag(name: str) -> bool:
        value = doc.get(name)
        return value.truth if value else False

    causes = doc.get("causes") or Node(Kind.ARRAY)
    return DaemonState(
        paused=flag("paused"),
        midi_mode=flag("midi_mode"),
        locked=flag("locked"),
        halted=flag("halted"),
        mapping_mode=flag("mapping_mode"),
        controller=text_of(doc, "controller") == "connected",
        permission=text_of(doc, "permission"),
        active_layer=text_of(doc, "active_layer"),
        causes=tuple(Cause(text_of(c, "code"), text_of(c, "error_kind"), text_of(c, "reason")) for c in causes.items),
        lock_detection=text_of(doc, "lock_detection") == "available",
        started_by=text_of(doc, "started_by"),
        notifications=text_of(doc, "notifications"),
    )


_RANK = (
    "halted_full", "halted_write", "midi_mode", "paused", "locked", "controller_not_connected",
    "permission_missing", "config_rejected", "config_problem", "no_x_display",
)  # fmt: skip
_WORDS = {
    "halted_full": "Halted: logs are full",
    "midi_mode": "MIDI Mode",
    "paused": "Paused",
    "locked": "Locked",
    "controller_not_connected": "Controller not connected",
    "permission_missing": "Accessibility permission missing",
    "no_x_display": "No X display",
}


def cause_text(cause: Cause) -> str:
    """Return a cause in words."""
    if cause.code == "halted_write":
        return f"Halted: can't write logs ({cause.error_kind})"
    if cause.code == "config_rejected":
        return f"Config rejected: {cause.reason}"
    if cause.code == "config_problem":
        return f"Mistake in {cause.reason}"
    return _WORDS.get(cause.code, cause.code)


def status(
    connection: Connection, state: DaemonState, *, restart_limit: bool, daemon_protocol: int, protocol: int
) -> Status:
    """Return what the Status Light shows (see spec: Status Light).

    Args:
        connection: How the Link is doing.
        state: The Daemon's last state. It only counts while connected.
        restart_limit: Whether the Daemon was stopped for restarting too often.
        daemon_protocol: The Link version the Daemon has, for a mismatch.
        protocol: The Link version the Editor has.
    """
    red = {
        Connection.UNSAFE: "Socket folder unsafe",
        Connection.MISMATCH: f"Daemon protocol {daemon_protocol}, Editor protocol {protocol}",
        Connection.NOT_ANSWERING: "Daemon not answering",
        Connection.NOT_STARTED: "Restart limit reached" if restart_limit else "Daemon not started",
    }.get(connection)
    if red:
        return Status(Light.RED, red, (red,), can_start=connection is Connection.NOT_STARTED)
    if connection is Connection.CONNECTING:
        return Status(Light.GREY, "Connecting")
    ordered = sorted(state.causes, key=lambda c: _RANK.index(c.code) if c.code in _RANK else len(_RANK))
    words = tuple(map(cause_text, ordered))
    if not words:
        return Status(Light.GREEN, "Running")
    return Status(Light.RED if state.halted else Light.AMBER, words[0], words)


def message(errors: Mapping[str, str], kind: str, details: Collection[tuple[str, str]] = ()) -> str:
    """Return the plain message for an error kind.

    Args:
        errors: The messages in shared/data/errors.json, by kind.
        kind: The error kind.
        details: What to fill in, such as ("app", "firefox.desktop").
    """
    filled = errors.get(kind, f"Something went wrong ({kind})")
    for name, value in details:
        filled = filled.replace("{" + name + "}", value)
    return filled
