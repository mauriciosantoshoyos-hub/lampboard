"""System Detection's results: the apps and Shortcuts a Scan found, and what changed since the last one."""

from __future__ import annotations

import json
from dataclasses import dataclass

from . import SCHEMA
from .jsondoc import Kind, Node, SyntaxProblem, parse, text_of


@dataclass(frozen=True, slots=True)
class App:
    """One installed app. in_menus is False for one that asks not to be listed."""

    id: str
    name: str
    in_menus: bool = True


@dataclass(frozen=True, slots=True)
class Shortcut:
    """One named Shortcut."""

    name: str
    keys: str


@dataclass(frozen=True, slots=True)
class ScanResult:
    """What a Scan found. skipped and i3_found are only about this run, and aren't saved."""

    apps: tuple[App, ...]
    shortcuts: tuple[Shortcut, ...]
    skipped: int = 0
    i3_found: bool | None = None


def in_order(apps: tuple[App, ...]) -> tuple[App, ...]:
    """Return apps by name, with the ones that aren't in menus last."""
    return tuple(sorted(apps, key=lambda a: (not a.in_menus, a.name.casefold(), a.id)))


def scan_bytes(scan: ScanResult) -> bytes:
    """Return scan.json."""
    value = {
        "schema": SCHEMA,
        "apps": [{"id": a.id, "name": a.name, "in_menus": a.in_menus} for a in scan.apps],
        "shortcuts": [{"name": s.name, "keys": s.keys} for s in scan.shortcuts],
    }
    return (json.dumps(value, indent=1, ensure_ascii=False) + "\n").encode()


def parse_scan(data: bytes) -> ScanResult | None:
    """Read scan.json, or return None if it can't be used. A new Scan replaces it anyway."""
    doc = parse(data)
    if isinstance(doc, SyntaxProblem):
        return None
    apps, shortcuts = doc.get("apps"), doc.get("shortcuts")
    if apps is None or shortcuts is None:
        return None
    return ScanResult(
        tuple(App(text_of(a, "id"), text_of(a, "name"), _true(a, "in_menus")) for a in apps.items),
        tuple(Shortcut(text_of(s, "name"), text_of(s, "keys")) for s in shortcuts.items),
    )


def _true(node: Node, name: str) -> bool:
    value = node.get(name)
    return value.truth if value and value.kind is Kind.BOOL else True


def summary(before: ScanResult | None, now: ScanResult) -> str:
    """Return what to tell the person: counts the first time, and changes after that."""
    lines: list[str] = []
    if before is None:
        lines.append(f"Found {_count(len(now.apps), 'app')} and {_count(len(now.shortcuts), 'shortcut')}.")
    else:
        old = {a.id: a.name for a in before.apps} | {f"\0{s.name}": s.name for s in before.shortcuts}
        new = {a.id: a.name for a in now.apps} | {f"\0{s.name}": s.name for s in now.shortcuts}
        added = [new[k] for k in new if k not in old]
        removed = [old[k] for k in old if k not in new]
        lines += [f"Added: {_list(added)}."] if added else []
        lines += [f"Removed: {_list(removed)}."] if removed else []
        if not lines:
            lines.append("Nothing changed since the last Scan.")
    if now.i3_found is False:
        lines.append("No i3 config was found, so there are no i3 shortcuts.")
    if now.skipped:
        lines.append(f"Skipped {_count(now.skipped, 'i3 line')} that couldn't be used.")
    return " ".join(lines)


def _count(n: int, what: str) -> str:
    return f"{n} {what}{'' if n == 1 else 's'}"


def _list(names: list[str]) -> str:
    shown = ", ".join(names[:8])
    return f"{shown} and {len(names) - 8} more" if len(names) > 8 else shown
