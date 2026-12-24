"""One app's file: in shared/data/apps, or in your own setup.

A setup is a folder with one file for each app, and one for the Default Layer. A
file with a mistake is still used: a mistake in one Pad turns that Pad red, and
any other mistake turns all of the app's Pads red.

The Daemon reads the files the same way, in apps.go. Both run on the samples in
shared/samples/apps.json.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace

from .jsondoc import Kind, Node, parse, plain, pretty, text_of
from .layout import Layout
from .model import (
    BROKEN,
    DEFAULT,
    Action,
    Layer,
    Mapping_,
    Override,
    Rulebook,
    check_mappings,
    decode_mapping,
    decode_overrides,
    mappings_json,
    taken_over,
    version_problem,
)  # fmt: skip
from .schema import Problem, check, in_order, join

FIRST_ROW, MAX_ROWS, ROW_SIZE = 2, 6, 8
NO_SHORTCUT = "there's no shortcut with this name"
_NOTHING = Node(Kind.OBJECT)


@dataclass(frozen=True, slots=True)
class AppFile:
    """What one file says about an app on this system.

    problems are in file order and hold no values. whole says that every Pad is red. data is the file itself.
    """

    file: str
    data: bytes = field(default=b"", repr=False)
    id: str = ""
    name: str = ""
    kind: str = ""
    shortcuts: Mapping[str, str] = field(default_factory=dict)
    translations: Mapping[str, Override] = field(default_factory=dict)
    layer: Layer | None = None
    problems: tuple[str, ...] = ()
    whole: bool = False


def parse_app(data: bytes | str, file: str, book: Rulebook) -> AppFile:
    """Read one file. It never gives up on one: see AppFile.problems.

    Args:
        data: The file's bytes, or a sentence that says why it couldn't be read.
        file: Its name, which problems start with.
        book: The rules, for this system.
    """
    raw = data if isinstance(data, bytes) else b""
    doc = parse(raw) if isinstance(data, bytes) else data
    why = version_problem(doc, book.newest) if isinstance(doc, Node) else str(doc)
    if why or not isinstance(doc, Node):
        name = _id_in(raw, file, book)
        return AppFile(
            file, raw, name, layer=_all_broken(name, why, book.layout), problems=(f"{file}: {why}",), whole=True
        )
    other = "mac" if book.system == "linux" else "linux"
    problems = [p for p in check(book.checkers["app", book.newest], doc) if not _under(p.path, f"/{other}")]
    if doc.get(book.system) is None and doc.get(other) is None:
        problems.append(Problem(doc.index, "", "has no linux or mac part"))
    return _read(doc, raw, file, problems, book)


def same_pads(one: Layer | None, two: Layer) -> bool:
    """Say whether two Layers do the same, leaving out what's wrong with their broken Pads."""

    def key(layer: Layer) -> set[Mapping_]:
        return {replace(m, action=Action(BROKEN), color="") if m.action.type == BROKEN else m for m in layer.mappings}

    return one is not None and key(one) == key(two)


def with_pads(base: AppFile, layer: Layer, system: str) -> bytes:
    """Return a file with its Pads changed, and the rest of it as it was.

    Args:
        base: The file to change.
        layer: What its Pads should be.
        system: "linux" or "mac", for the part to change.
    """
    if same_pads(base.layer, layer):
        return base.data
    doc = parse(base.data)
    whole = plain(doc) if isinstance(doc, Node) else {}
    whole = whole if isinstance(whole, dict) else {}
    part = whole.get(system)
    kept = {k: v for k, v in part.items() if k not in ("layer", "mappings")} if isinstance(part, dict) else {}
    return pretty({**whole, system: {**kept, "id": layer.id, "mappings": mappings_json(layer)}})


def new_file(name: str, app: str, system: str) -> bytes:
    """Return a file for an app that Lampboard doesn't know. Its Pads are still to be added."""
    return pretty({"name": name, system: {"id": app}})


def file_name(app: str, known: Mapping[str, str], taken: Sequence[str]) -> str:
    """Return what to call an app's file: like the one that ships with Lampboard, or else after its App ID.

    Args:
        app: The App ID, "default" or "i3".
        known: The App ID that each shipped file is about, by file name.
        taken: The names that are in use.
    """
    stem = next((file for file, name in known.items() if name == app), "").removesuffix(".json")
    stem = stem or re.sub(r"[^A-Za-z0-9._-]+", "-", app.removesuffix(".desktop")).strip(".-") or "app"
    names = (f"{stem}{end}.json" for end in ("", *(f"-{n}" for n in range(2, len(taken) + 3))))
    return next(name for name in names if name not in taken)


def _under(path: str, place: str) -> bool:
    """Say whether a JSON pointer is at a place or inside it."""
    return path == place or path.startswith(place + "/")


def _id_in(data: bytes, file: str, book: Rulebook) -> str:
    """Find out which app a file is about when it can't be parsed: from its text, or else from its name."""
    pattern = rf'"{book.system}"\s*:\s*\{{[^{{}}]*?"id"\s*:\s*"([^"\\]+)"'
    found = re.search(pattern.encode(), data)
    if found:
        return found[1].decode(errors="replace")
    return DEFAULT if file == f"{DEFAULT}.json" else book.known.get(file, "")


def _broken(control: str, rule: str, raw: object = None) -> Mapping_:
    """Return a Pad that lights red. raw is what the file says, so that a save can keep it."""
    return Mapping_(control, Action(BROKEN, name=rule, command=json.dumps(raw) if raw is not None else ""))


def _all_broken(app: str, rule: str, layout: Layout) -> Layer | None:
    if not app:
        return None
    pads = (c.id for c in layout.controls if c.kind == "pad" and (app == DEFAULT or not c.system_row))
    return Layer(app, tuple(_broken(pad, rule) for pad in pads))


@dataclass(frozen=True, slots=True)
class _Pads:
    """The Pads one of the two forms gives. shown are the places whose problems a Pad shows by itself."""

    mappings: tuple[Mapping_, ...] = ()
    problems: tuple[Problem, ...] = ()
    shown: tuple[str, ...] = ()


def _rule_at(problems: Sequence[Problem], place: str) -> str:
    return next((p.rule for p in in_order(problems) if _under(p.path, place)), "")


def _read(doc: Node, data: bytes, file: str, problems: list[Problem], book: Rulebook) -> AppFile:
    root, mine = f"/{book.system}", doc.get(book.system) or _NOTHING
    app = text_of(mine, "id")
    own = {name: keys.text for name, keys in (mine.get("shortcuts") or _NOTHING).fields}
    keys = {**book.common, **own}
    translations = mine.get("translations") or _NOTHING
    problems = [
        *problems,
        *(
            Problem(o.index, join(f"{root}/translations", n), NO_SHORTCUT)
            for n, o in translations.fields
            if n not in keys
        ),
    ]
    rows, mappings = mine.get("layer"), mine.get("mappings")
    if rows and mappings:
        problems.append(Problem(mappings.index, f"{root}/mappings", "use either layer or mappings, not both"))
    short = _from_rows(rows or _NOTHING, root, keys, problems, book.layout)
    problems = [*problems, *short.problems]
    long = _from_mappings(mappings or _NOTHING, root, app != DEFAULT, problems, book.layout)
    problems = [*problems, *long.problems]
    if problems and not app:
        app = _id_in(data, file, book)
    shown = (*short.shown, *long.shown)
    whole = next((p.rule for p in in_order(problems) if not any(_under(p.path, s) for s in shown)), "")
    has_pads = bool(rows or mappings) and bool(app)
    pads = _all_broken(app, whole, book.layout) if whole else Layer(app, (*short.mappings, *long.mappings))
    return AppFile(
        file=file,
        data=data,
        id=app,
        name=text_of(doc, "name") or app,
        kind=text_of(doc, "kind"),
        shortcuts=own,
        translations=decode_overrides(translations),
        layer=pads if has_pads else None,
        problems=tuple(f"{file}: {p}" for p in in_order(problems)),
        whole=bool(whole),
    )


def _from_rows(rows: Node, root: str, keys: Mapping[str, str], known: Sequence[Problem], layout: Layout) -> _Pads:
    """Turn the short form, a row of Shortcuts or commands at a time, into Mappings."""
    out: list[Mapping_] = []
    found: list[Problem] = []
    shown: list[str] = []
    for y, row in enumerate(rows.items):
        here = f"{root}/layer/{y}"
        if y >= MAX_ROWS:
            found.append(Problem(row.index, here, f"only {MAX_ROWS} rows fit"))
            break
        color, sent = row.get("color"), (row.get("shortcuts") or _NOTHING).items
        ran = (row.get("commands") or _NOTHING).fields
        if color and color.kind is Kind.STRING and color.text and color.text not in layout.colors:
            found.append(Problem(color.index, f"{here}/color", "unknown color"))
        if len(sent) + len(ran) > ROW_SIZE:
            found.append(Problem(row.index, here, f"only {ROW_SIZE} Pads fit in a row"))
        pads: list[tuple[str, Action]] = []
        for x, name in enumerate(sent):
            if name.kind is Kind.STRING and name.text and name.text not in keys:
                found.append(Problem(name.index, f"{here}/shortcuts/{x}", NO_SHORTCUT))
            action = Action("send_shortcut", name=name.text, keys=keys.get(name.text, ""))
            pads.append((f"{here}/shortcuts/{x}", action))
        pads += [(join(f"{here}/commands", n), Action("run_command", name=n, command=c.text)) for n, c in ran]
        shown.append(here)
        now = in_order([*known, *found])
        parts = (f"{here}/shortcuts/", f"{here}/commands/")
        wrong = next((p.rule for p in now if _under(p.path, here) and not p.path.startswith(parts)), "")
        for x in range(1, ROW_SIZE + 1):
            control = f"pad-{FIRST_ROW + y}-{x}"
            if wrong:
                out.append(_broken(control, wrong))
            elif x <= len(pads):
                place, action = pads[x - 1]
                mapping = Mapping_(control, action, text_of(row, "color"))
                rule = _rule_at(now, place)
                raw = mappings_json(Layer("", (mapping,)))[0]
                out.append(_broken(control, rule, raw) if rule else mapping)
    return _Pads(tuple(out), tuple(found), tuple(shown))


def _from_mappings(mappings: Node, root: str, app_layer: bool, known: Sequence[Problem], layout: Layout) -> _Pads:
    """Read the long form, where every Control is on its own."""
    out: list[Mapping_] = []
    found: list[Problem] = []
    shown: list[str] = []
    for p in check_mappings(mappings, f"{root}/mappings", app_layer, layout):
        if not _rule_at([*known, *found], "/".join(p.path.split("/")[:4])):
            found.append(p)
    now = in_order([*known, *found])
    for i, m in enumerate(mappings.items):
        here = f"{root}/mappings/{i}"
        rule = _rule_at(now, here)
        if not rule:
            out += [] if taken_over(m, layout) else [decode_mapping(m)]
            continue
        control = layout.by_id.get(text_of(m, "control"))
        if control is None or not control.mappable:
            continue  # it can't be shown on a Control, so it counts for the whole file
        shown.append(here)
        out = [*(other for other in out if other.control != control.id), _broken(control.id, rule, plain(m))]
    return _Pads(tuple(out), tuple(found), tuple(shown))
