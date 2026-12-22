"""Find the installed apps, on Linux and on the Mac."""

from __future__ import annotations

import os
import plistlib
from collections.abc import Iterable, Mapping
from pathlib import Path
from xml.parsers.expat import ExpatError

from .places import xdg
from .scan import App, in_order


def linux_folders(home: Path, env: Mapping[str, str]) -> tuple[Path, ...]:
    """Return where .desktop files are looked for, in order. The Daemon uses the same list."""
    shared = (env.get("XDG_DATA_DIRS") or "/usr/local/share:/usr/share").split(":")
    roots = (
        xdg(env, "XDG_DATA_HOME", home, ".local/share"),
        *(Path(d) for d in shared if d),
        home / ".guix-profile/share",
        home / ".guix-home/profile/share",
        Path("/run/current-system/profile/share"),
    )
    return tuple(r / "applications" for r in roots)


def desktop_files(folders: Iterable[Path]) -> Iterable[tuple[str, Path]]:
    """Yield each .desktop file with its desktop ID. Each real folder is read once, so link loops end."""
    seen: set[str] = set()

    def walk(folder: Path, prefix: str) -> Iterable[tuple[str, Path]]:
        real = os.path.realpath(folder)
        if real in seen:
            return
        seen.add(real)
        try:
            entries = sorted(os.scandir(real), key=lambda e: os.fsencode(e.name))
        except OSError:
            return
        for entry in entries:
            if entry.is_dir():
                yield from walk(Path(entry.path), f"{prefix}{entry.name}-")
            elif entry.name.endswith(".desktop"):
                yield prefix + entry.name, Path(entry.path)

    for folder in folders:
        yield from walk(folder, "")


def parse_desktop(text: str) -> Mapping[str, str]:
    """Return the keys in the [Desktop Entry] group. Lines that make no sense are skipped."""
    out: dict[str, str] = {}
    inside = False
    for raw in text.splitlines():
        line = raw.strip()
        if line.startswith("["):
            inside = line == "[Desktop Entry]"
        elif inside and "=" in line and not line.startswith("#"):
            key, _, value = line.partition("=")
            out.setdefault(key.strip(), value.strip())
    return out


def linux_apps(folders: Iterable[Path], language: str) -> tuple[App, ...]:
    """Return the apps in the folders.

    Args:
        folders: Where to look, in order. The first file for a desktop ID wins, even one that's hidden.
        language: The person's language, such as "de", for translated names.
    """
    found: dict[str, App | None] = {}
    for app_id, path in desktop_files(folders):
        if app_id in found:
            continue
        try:
            entry = parse_desktop(path.read_text("utf-8", errors="replace"))
        except OSError:
            continue
        if not entry:
            continue
        if entry.get("Hidden") == "true" or entry.get("Type") != "Application":
            found[app_id] = None
            continue
        name = entry.get(f"Name[{language}]") or entry.get("Name") or app_id
        found[app_id] = App(app_id, name, entry.get("NoDisplay") != "true")
    return in_order(tuple(a for a in found.values() if a))


def mac_folders(home: Path) -> tuple[Path, ...]:
    """Return where apps are looked for on the Mac, in order."""
    return Path("/Applications"), Path("/System/Applications"), home / "Applications"


def mac_bundles(folder: Path) -> tuple[Path, ...]:
    """Return the .app bundles in a folder and one level below it, never looking inside one.

    The ones at the top come first, then by path.
    """

    def inside(where: Path) -> list[Path]:
        try:
            return sorted(p for p in where.iterdir() if p.is_dir())
        except OSError:
            return []

    top = inside(folder)
    below = [p for d in top if d.suffix != ".app" for p in inside(d)]
    return tuple(p for p in (*top, *below) if p.suffix == ".app")


def mac_apps(folders: Iterable[Path]) -> tuple[App, ...]:
    """Return the apps in the folders, by bundle ID. The first one found for an ID wins."""
    found: dict[str, App] = {}
    for bundle in (b for f in folders for b in mac_bundles(f)):
        try:
            info = plistlib.loads((bundle / "Contents/Info.plist").read_bytes())
        except (OSError, plistlib.InvalidFileException, ExpatError, ValueError):
            continue
        app_id = info.get("CFBundleIdentifier")
        name = info.get("CFBundleDisplayName") or info.get("CFBundleName") or bundle.stem
        if isinstance(app_id, str) and app_id:
            found.setdefault(app_id, App(app_id, str(name)))
    return in_order(tuple(found.values()))
