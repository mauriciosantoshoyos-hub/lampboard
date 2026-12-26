"""The Config, the Settings file and Profiles as typed, immutable values."""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import TypeAlias

from . import SCHEMA
from .jsondoc import Kind, Node, SyntaxProblem, parse, plain, text_of, whole_number
from .layout import Layout
from .schema import Checker, Problem, check, in_order, join

DEFAULT = "default"
I3 = "i3"
"""The Layer for the window manager. It isn't an app, so only a Show Layer Pad opens it."""
MACOS = "macos"
"""The same for macOS, where the system itself manages the windows."""
WINDOW_LAYERS = {I3: "i3", MACOS: "macOS"}
"""The Layers that aren't about an app, and what they're called."""

BROKEN = "broken"
"""Stands in for a Pad with a mistake in its file, so that it lights red. No file can ask for it.

The Action's name is the rule that was broken, and its command is what the file says, so a save can keep it.
"""

FROM_DEFAULT = "default_layer"
"""Has a Pad on an app's Layer do what the Default Layer's does. A Pad that isn't set there is off."""

MAX_VERSION = 2**31 - 1

ONCE_MAPPED = ("new_window", "midi_mode")
"""The roles of Buttons that could be mapped before they got a job of their own."""

PRESS_TYPES = (
    "launch_app", "send_shortcut", "open_url", "open_file", "run_command",
    "media_control", "lock_screen", "shut_down", "reboot", "show_layer", "close_window", "nothing",
)  # fmt: skip
PAD_TYPES = (*PRESS_TYPES, FROM_DEFAULT)
FADER_TYPES = ("volume", "scroll", "range", "nothing")
TYPES = {"pad": PAD_TYPES, "fader": FADER_TYPES}
"""The Action Types each kind of Control can have. Any other kind has PRESS_TYPES."""

RANGE = (0, 255)
"""A new Range's numbers."""
TO_COMMAND = "command"

FIELDS: Mapping[str, tuple[str, ...]] = {
    "launch_app": ("app",), "send_shortcut": ("name", "keys"), "open_url": ("url",),
    "open_file": ("path",), "run_command": ("name", "command"), "media_control": ("media",), "show_layer": ("layer",),
    "volume": ("device", "name", "dead_zone", "max_speed"), "scroll": ("dead_zone", "max_speed"),
    "range": ("min", "max", "decimals", "send_to", "command"),
}  # fmt: skip
"""The fields each Action Type has besides its type."""


@dataclass(frozen=True, slots=True)
class Action:
    """What a Control does. Only the fields its type uses are set."""

    type: str
    app: str = ""
    keys: str = ""
    name: str = ""
    url: str = ""
    path: str = ""
    command: str = ""
    media: str = ""
    layer: str = ""
    device: str = ""
    """For Volume: the sound server's name for an output. Empty is the default output."""
    dead_zone: int = 0
    """For Volume and Scroll: how far from the middle nothing happens, as a percentage. 0 is the usual 13."""
    max_speed: int = 0
    """For Volume and Scroll: how fast it goes at either end, in points or steps a second. 0 is the usual 40."""
    min: int = 0
    max: int = 0
    """For Range: the numbers at the bottom and the top."""
    decimals: int = 0
    """For Range: how many digits come after the point."""
    send_to: str = ""
    """For Range: "command" to run command with the number, or "" to type it wherever the cursor is."""


def sends_keys(action: Action) -> bool:
    """Say whether an Action presses keys, or does something else that a Mac only allows with Accessibility."""
    if action.type == "range":
        return action.send_to != TO_COMMAND
    return action.type in ("send_shortcut", "media_control", "lock_screen", "scroll", "close_window")


@dataclass(frozen=True, slots=True)
class Mapping_:
    """A Control linked to an Action. color is "" when none was picked."""

    control: str
    action: Action
    color: str = ""


@dataclass(frozen=True, slots=True)
class Layer:
    """A set of Mappings. id is "default", an App ID or "i3"."""

    id: str
    mappings: tuple[Mapping_, ...] = ()

    def find(self, control: str) -> Mapping_ | None:
        """Return the Mapping for a Control, if there is one."""
        return next((m for m in self.mappings if m.control == control), None)


@dataclass(frozen=True, slots=True)
class Config:
    """One controller's Layers, the Default Layer first."""

    controller: str
    layers: tuple[Layer, ...] = (Layer(DEFAULT),)

    def layer(self, name: str) -> Layer:
        """Return a Layer, or an empty one if it isn't there."""
        return next((each for each in self.layers if each.id == name), Layer(name))


@dataclass(frozen=True, slots=True)
class Override:
    """One Translation: keys to send, Unavailable, or Use default combo."""

    keys: str = ""
    unavailable: bool = False
    use_default: bool = False


Translations: TypeAlias = Mapping[str, Mapping[str, Override]]
"""App ID, then Shortcut name, then the Translation."""


@dataclass(frozen=True, slots=True)
class LogSettings:
    """The log block of the Settings file. An empty folder means the standard one."""

    level: str = "info"
    folder: str = ""
    max_file_mb: int = 5
    keep_days: int = 10
    max_backups: int = 20
    max_folder_mb: int = 50


@dataclass(frozen=True, slots=True)
class Settings:
    """The Settings file, with defaults filled in."""

    log: LogSettings = LogSettings()
    start_at_login: bool = False
    held_key_notice: bool = True
    translations: Translations = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class Profile:
    """A setup that's on its way to another computer. os is "linux" or "mac"."""

    os: str
    config: Config
    translations: Translations


@dataclass(frozen=True, slots=True)
class Rejected:
    """Why a file was turned down. version is None if it has no valid one."""

    reasons: tuple[str, ...]
    version: int | None = None
    newer: bool = False


Upgrade: TypeAlias = Callable[[Node], Node]


@dataclass(frozen=True, slots=True)
class Rulebook:
    """What's needed to judge a file. checkers and upgrades are keyed by kind and version.

    common has the everyday Shortcuts and their keys, and known the App ID that each file in data/apps is about,
    by file name. Both are for system, which is "linux" or "mac".
    """

    layout: Layout
    checkers: Mapping[tuple[str, int], Checker]
    upgrades: Mapping[tuple[str, int], Upgrade] = field(default_factory=dict)
    newest: int = SCHEMA
    system: str = "linux"
    common: Mapping[str, str] = field(default_factory=dict)
    known: Mapping[str, str] = field(default_factory=dict)


# Reading


def version_of(doc: Node) -> int | None:
    """Return a document's schema version, or None if it has no valid one."""
    value = doc.get("schema")
    number = whole_number(value) if value else None
    return number if number is not None and 1 <= number <= MAX_VERSION else None


def version_problem(doc: Node, newest: int) -> str:
    """Return why a document's version can't be used, or "". Leaving the version out means 1."""
    version = version_of(doc)
    if doc.get("schema") is None:
        return ""
    if version is None:
        return f"schema version missing, expected at most {newest}"
    return f"schema version {version}, expected at most {newest}" if version > newest else ""


def _open(data: bytes, file: str, kind: str, book: Rulebook) -> Node | Rejected:
    """Parse a file, check it against its own version, and bring it up to date in memory."""
    doc = parse(data)
    if isinstance(doc, SyntaxProblem):
        return Rejected((f"{file}: {doc}",))
    version = version_of(doc)
    if version is None:
        return Rejected((f"{file}: schema version missing, expected at most {book.newest}",))
    if version > book.newest:
        reason = f"{file}: schema version {version}, expected at most {book.newest}"
        return Rejected((reason,), version, newer=True)
    problems = check(book.checkers[kind, version], doc)
    if problems:
        return _reject(file, problems, version)
    for step in range(version, book.newest):
        doc = book.upgrades[kind, step](doc)
    return doc


def _reject(file: str, problems: Sequence[Problem], version: int | None) -> Rejected:
    return Rejected(tuple(f"{file}: {p}" for p in in_order(problems)), version)


def parse_config(data: bytes, file: str, book: Rulebook) -> Config | Rejected:
    """Read a Config. file is the name that reasons start with."""
    doc = _open(data, file, "config", book)
    if isinstance(doc, Rejected):
        return doc
    problems = check_layers(doc, book.layout, same_controller=True)
    return _reject(file, problems, version_of(doc)) if problems else decode_config(doc, book.layout)


def check_layers(doc: Node, layout: Layout, *, same_controller: bool) -> tuple[Problem, ...]:
    """Return what's wrong by the rules that JSON Schema can't express."""
    out: list[Problem] = []
    controller = doc.get("controller")
    if same_controller and controller and controller.text != layout.id:
        out.append(Problem(controller.index, "/controller", "doesn't match this controller"))
    layers = doc.get("layers") or Node(Kind.ARRAY)
    seen: list[str] = []
    for i, layer in enumerate(layers.items):
        name = layer.get("id") or Node(Kind.STRING)
        path = f"/layers/{i}"
        if i == 0 and name.text != DEFAULT:
            out.append(Problem(name.index, f"{path}/id", "the first Layer must be default"))
        elif name.text in seen:
            out.append(Problem(name.index, f"{path}/id", "repeated Layer"))
        seen.append(name.text)
        out += check_mappings(layer.get("mappings") or Node(Kind.ARRAY), f"{path}/mappings", i > 0, layout)
    return in_order(out)


def check_mappings(mappings: Node, path: str, app_layer: bool, layout: Layout) -> list[Problem]:
    """Return what's wrong with a list of Mappings by the rules that JSON Schema can't express.

    Args:
        mappings: The list.
        path: Its JSON pointer.
        app_layer: Whether it's an app's Layer, which can't set the System Row.
        layout: The controller.
    """
    out: list[Problem] = []
    seen: list[str] = []
    for i, mapping in enumerate(mappings.items):
        here = f"{path}/{i}"
        name = mapping.get("control") or Node(Kind.STRING)
        control = layout.by_id.get(name.text)
        if control is None:
            out.append(Problem(name.index, f"{here}/control", "unknown Control"))
            continue
        if taken_over(mapping, layout):
            continue
        if not control.mappable:
            out.append(Problem(name.index, f"{here}/control", "this Control can't be mapped"))
        elif name.text in seen:
            out.append(Problem(name.index, f"{here}/control", "repeated Control"))
        elif app_layer and control.system_row:
            out.append(Problem(name.index, f"{here}/control", "the System Row is set only on the Default Layer"))
        seen.append(name.text)
        color = mapping.get("color")
        if color and control.kind != "pad":
            out.append(Problem(color.index, f"{here}/color", "only Pads have a color"))
        elif color and color.text not in layout.colors:
            out.append(Problem(color.index, f"{here}/color", "unknown color"))
        kind = (mapping.get("action") or Node(Kind.OBJECT)).get("type") or Node(Kind.STRING)
        if kind.text not in TYPES.get(control.kind, PRESS_TYPES):
            out.append(Problem(kind.index, f"{here}/action/type", "doesn't fit this Control"))
        elif kind.text == FROM_DEFAULT and not app_layer:
            out.append(Problem(kind.index, f"{here}/action/type", "only an app's Layer can use this"))
        action = mapping.get("action") or Node(Kind.OBJECT)
        if kind.text == "range" and text_of(action, "send_to") == TO_COMMAND and not text_of(action, "command"):
            out.append(Problem(action.index, f"{here}/action", "missing field command"))
    return out


def taken_over(mapping: Node, layout: Layout) -> bool:
    """Say whether a Mapping is for a Button that could be mapped once and has its own job now.

    A setup that still does is fine. It's left out, not refused.
    """
    control = layout.by_id.get(text_of(mapping, "control"))
    return control is not None and control.role in ONCE_MAPPED


def decode_config(doc: Node, layout: Layout) -> Config:
    """Turn a checked document into a Config."""
    layers = doc.get("layers") or Node(Kind.ARRAY)
    return Config(text_of(doc, "controller"), tuple(_decode_layer(each, layout) for each in layers.items))


def _decode_layer(doc: Node, layout: Layout) -> Layer:
    mappings = doc.get("mappings") or Node(Kind.ARRAY)
    return Layer(text_of(doc, "id"), tuple(decode_mapping(m) for m in mappings.items if not taken_over(m, layout)))


def decode_mapping(doc: Node) -> Mapping_:
    """Turn a checked document into a Mapping."""
    return Mapping_(
        text_of(doc, "control"), _decode_action(doc.get("action") or Node(Kind.OBJECT)), text_of(doc, "color")
    )


def _decode_action(doc: Node) -> Action:
    def number(name: str) -> int:
        value = doc.get(name)
        return (whole_number(value) if value else None) or 0

    return Action(
        type=text_of(doc, "type"),
        app=text_of(doc, "app"),
        keys=text_of(doc, "keys"),
        name=text_of(doc, "name"),
        url=text_of(doc, "url"),
        path=text_of(doc, "path"),
        command=text_of(doc, "command"),
        media=text_of(doc, "media"),
        layer=text_of(doc, "layer"),
        device=text_of(doc, "device"),
        dead_zone=number("dead_zone"),
        max_speed=number("max_speed"),
        min=number("min"),
        max=number("max") if doc.get("max") or text_of(doc, "type") != "range" else RANGE[1],
        decimals=number("decimals"),
        send_to=TO_COMMAND if text_of(doc, "send_to") == TO_COMMAND else "",
    )


def parse_settings(data: bytes, file: str, book: Rulebook) -> Settings | Rejected:
    """Read the Settings file and fill in the defaults."""
    doc = _open(data, file, "settings", book)
    if isinstance(doc, Rejected):
        return doc
    log = _decode_log(doc.get("log") or Node(Kind.OBJECT))
    if log.max_folder_mb < 4 * log.max_file_mb:
        return Rejected((f"{file}: /log/max_folder_mb: must be at least 4 times max_file_mb",), version_of(doc))
    notice = (doc.get("controller") or Node(Kind.OBJECT)).get("held_key_notice")
    login = doc.get("start_at_login")
    return Settings(
        log=log,
        start_at_login=login.truth if login else False,
        held_key_notice=notice.truth if notice else True,
        translations=decode_translations(doc.get("translations") or Node(Kind.OBJECT)),
    )


def _decode_log(doc: Node) -> LogSettings:
    base = LogSettings()

    def number(name: str, default: int) -> int:
        value = doc.get(name)
        whole = whole_number(value) if value else None
        return default if whole is None else whole

    return LogSettings(
        level=text_of(doc, "level") or base.level,
        folder=text_of(doc, "folder"),
        max_file_mb=number("max_file_mb", base.max_file_mb),
        keep_days=number("keep_days", base.keep_days),
        max_backups=number("max_backups", base.max_backups),
        max_folder_mb=number("max_folder_mb", base.max_folder_mb),
    )


def decode_translations(doc: Node) -> Translations:
    """Turn a checked translations block into Translations."""
    return {app: decode_overrides(shortcuts) for app, shortcuts in doc.fields}


def decode_overrides(doc: Node) -> Mapping[str, Override]:
    """Turn one app's checked translations into Overrides, by Shortcut name."""

    def flag(node: Node, name: str) -> bool:
        value = node.get(name)
        return value.truth if value else False

    return {
        name: Override(text_of(o, "keys"), flag(o, "unavailable"), flag(o, "use_default")) for name, o in doc.fields
    }


def parse_profile(data: bytes, file: str, book: Rulebook) -> Profile | Rejected:
    """Read a Profile. It may be for another controller, which the caller checks."""
    doc = _open(data, file, "profile", book)
    if isinstance(doc, Rejected):
        return doc
    if text_of(doc, "controller") == book.layout.id:
        problems = check_layers(doc, book.layout, same_controller=False)
        if problems:
            return _reject(file, problems, version_of(doc))
    translations = decode_translations(doc.get("translations") or Node(Kind.OBJECT))
    return Profile(text_of(doc, "os"), decode_config(doc, book.layout), translations)


# Writing


def action_json(action: Action) -> dict[str, object]:
    """Return an Action the way the Config writes it."""
    out: dict[str, object] = {"type": action.type}
    for name in FIELDS.get(action.type, ()):
        value: str | int = getattr(action, name)
        optional = name in ("name", "device", "dead_zone", "max_speed", "decimals", "send_to") or (
            action.type == "range" and name == "command"
        )
        if value or not optional:
            out[name] = value
    return out


def mappings_json(layer: Layer) -> list[object]:
    """Return a Layer's Mappings the way the Config writes them. A broken one stays as it was in the file."""
    return [
        json.loads(m.action.command)
        if m.action.type == BROKEN and m.action.command
        else {"control": m.control, **({"color": m.color} if m.color else {}), "action": action_json(m.action)}
        for m in layer.mappings
    ]


def _layers_json(config: Config) -> list[dict[str, object]]:
    return [{"id": layer.id, "mappings": mappings_json(layer)} for layer in config.layers]


def _override_json(o: Override) -> dict[str, object]:
    if o.unavailable:
        return {"unavailable": True}
    return {"use_default": True} if o.use_default else {"keys": o.keys}


def _translations_json(t: Translations) -> dict[str, object]:
    return {app: {n: _override_json(o) for n, o in shortcuts.items()} for app, shortcuts in t.items() if shortcuts}


def _write(value: object) -> bytes:
    return (json.dumps(value, indent=2, ensure_ascii=False) + "\n").encode()


def config_bytes(config: Config) -> bytes:
    """Return a Config as a file."""
    return _write({"schema": SCHEMA, "controller": config.controller, "layers": _layers_json(config)})


def settings_bytes(s: Settings) -> bytes:
    """Return the Settings file. The log folder is left out when it's the standard one."""
    log: dict[str, object] = {
        "level": s.log.level,
        **({"folder": s.log.folder} if s.log.folder else {}),
        "max_file_mb": s.log.max_file_mb,
        "keep_days": s.log.keep_days,
        "max_backups": s.log.max_backups,
        "max_folder_mb": s.log.max_folder_mb,
    }
    return _write({
        "schema": SCHEMA, "log": log, "start_at_login": s.start_at_login,
        "controller": {"held_key_notice": s.held_key_notice}, "translations": _translations_json(s.translations),
    })  # fmt: skip


def profile_bytes(p: Profile) -> bytes:
    """Return a Profile as a file."""
    return _write({
        "schema": SCHEMA, "os": p.os, "controller": p.config.controller,
        "layers": _layers_json(p.config), "translations": _translations_json(p.translations),
    })  # fmt: skip


# Changing


def with_mapping(config: Config, layer: str, mapping: Mapping_) -> Config:
    """Return the Config with a Mapping added to a Layer, or replaced there."""
    old = config.layer(layer)
    if old.find(mapping.control):
        mappings = tuple(mapping if m.control == mapping.control else m for m in old.mappings)
    else:
        mappings = (*old.mappings, mapping)
    return _with_layer(config, replace(old, mappings=mappings))


def with_pasted(config: Config, layer: str, copied: Mapping_, control: str, *, colored: bool) -> Config:
    """Return the Config with a copied Mapping put on a Control.

    Args:
        config: The Config to change.
        layer: The Layer to put it on.
        copied: The Mapping that was copied, from any Layer.
        control: Where it goes.
        colored: Whether that Control can have a color, which only Pads can.
    """
    return with_mapping(config, layer, replace(copied, control=control, color=copied.color if colored else ""))


def with_moved(config: Config, layer: str, source: str, target: str) -> Config:
    """Return the Config with a Control's Mapping moved to another Control on the same Layer.

    If the other Control has a Mapping there, the two change places. One that comes from the Default Layer makes room
    instead: somewhere else it would be another Pad.
    """
    places = {source: target, target: source}
    old = config.layer(layer)
    staying = (m for m in old.mappings if not (m.control == target and m.action.type == FROM_DEFAULT))
    return _with_layer(
        config, replace(old, mappings=tuple(put_on(m, places.get(m.control, m.control)) for m in staying))
    )


def put_on(mapping: Mapping_, control: str) -> Mapping_:
    """Return a Mapping for another Control of the same kind."""
    action = mapping.action
    if action.type == BROKEN and action.command:  # what the file says about it has to name its new place
        action = replace(action, command=json.dumps({**json.loads(action.command), "control": control}))
    return replace(mapping, control=control, action=action)


def without_mapping(config: Config, layer: str, control: str) -> Config:
    """Return the Config with a Control not set on a Layer."""
    old = config.layer(layer)
    return _with_layer(config, replace(old, mappings=tuple(m for m in old.mappings if m.control != control)))


def _with_layer(config: Config, layer: Layer) -> Config:
    if all(each.id != layer.id for each in config.layers):
        return replace(config, layers=(*config.layers, layer))
    return replace(config, layers=tuple(layer if each.id == layer.id else each for each in config.layers))


def with_layer(config: Config, app: str, mappings: tuple[Mapping_, ...] = ()) -> Config:
    """Return the Config with a Layer added, unless there's one already. mappings are the ones it starts with."""
    if any(each.id == app for each in config.layers):
        return config
    return replace(config, layers=(*config.layers, Layer(app, mappings)))


def without_layer(config: Config, app: str) -> Config:
    """Return the Config with an App Layer gone. The Default Layer always stays."""
    return replace(config, layers=tuple(each for each in config.layers if each.id == DEFAULT or each.id != app))


def keep_known(doc: Node, checker: Checker) -> Node:
    """Return a newer document cut down to the fields this version knows, for Use with this version."""
    while True:
        extra = {p.path for p in check(checker, doc) if p.rule == "unknown field"}
        smaller = _drop(doc, extra, "")
        if smaller == doc:
            return doc
        doc = smaller


def _drop(node: Node, paths: set[str], here: str) -> Node:
    if node.kind is Kind.ARRAY:
        return replace(node, items=tuple(_drop(item, paths, join(here, str(i))) for i, item in enumerate(node.items)))
    fields = tuple((n, _drop(v, paths, join(here, n))) for n, v in node.fields if join(here, n) not in paths)
    return replace(node, fields=fields)


def node_bytes(node: Node) -> bytes:
    """Return a document as a file, with its version set to this one."""
    raw = plain(node)
    return _write({**raw, "schema": SCHEMA}) if isinstance(raw, dict) else _write(raw)
