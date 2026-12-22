"""Read shortcuts from the i3 config. It's only ever read, never written."""

from __future__ import annotations

import glob
import os
import re
from collections.abc import Callable, Collection, Mapping
from dataclasses import dataclass
from pathlib import Path

from .keys import Combo, format_sequence
from .scan import Shortcut

LONGEST_NAME = 512
_MODIFIERS = {"mod1": "M", "mod4": "s", "ctrl": "C", "control": "C", "shift": "S"}
_FLAGS = ("--release", "--border", "--whole-window", "--exclude-titlebar")


@dataclass(frozen=True, slots=True)
class Bindings:
    """What the config held: the Shortcuts, and how many bindsym lines couldn't be used."""

    shortcuts: tuple[Shortcut, ...]
    skipped: int


def config_candidates(home: Path, env: Mapping[str, str]) -> tuple[Path, ...]:
    """Return where i3 looks for its config, in i3's own order."""
    own = env.get("XDG_CONFIG_HOME") or str(home / ".config")
    shared = (env.get("XDG_CONFIG_DIRS") or "/etc/xdg").split(":")
    return (
        Path(own) / "i3/config",
        *(Path(d) / "i3/config" for d in shared if d),
        home / ".i3/config",
        Path("/etc/i3/config"),
    )


def read_lines(first: Path, read: Callable[[Path], str | None]) -> tuple[str, ...]:
    """Return the config's lines with every include filled in where it stands.

    Args:
        first: The main config file.
        read: Returns a file's text, or None if it can't be read.
    """
    seen: set[str] = set()

    def lines(path: Path) -> list[str]:
        real = os.path.realpath(path)
        text = None if real in seen else read(path)
        seen.add(real)
        out: list[str] = []
        for line in re.sub(r"\\\n", "", text or "").splitlines():
            word, _, rest = line.strip().partition(" ")
            if word != "include":
                out.append(line.strip())
                continue
            wanted = os.path.expandvars(os.path.expanduser(rest.strip().strip("\"'")))
            for match in sorted(glob.glob(os.path.join(path.parent, wanted))):
                out += lines(Path(match))
        return out

    return tuple(lines(first))


def variables(lines: Collection[str]) -> Mapping[str, str]:
    """Return every "set $name value", and set_from_resource's fallback values."""
    out: dict[str, str] = {}
    for line in lines:
        m = re.match(r"set\s+(\$\S+)\s+(.*)", line) or re.match(r"set_from_resource\s+(\$\S+)\s+\S+\s+(.*)", line)
        if m:
            out[m[1]] = m[2].strip()
    return out


def fill_in(line: str, values: Mapping[str, str]) -> str:
    """Replace variables in a line, the longest names first, as i3 does."""
    for name in sorted(values, key=len, reverse=True):
        line = line.replace(name, values[name])
    return line


def parse_bindings(lines: Collection[str], keysyms: Collection[str]) -> Bindings:
    """Turn the bindsym lines outside modes into Shortcuts named "i3: <command>".

    Args:
        lines: The config, with includes filled in.
        keysyms: Every key name there is.
    """
    values = variables(lines)
    found: list[Shortcut] = []
    used: set[str] = set()
    skipped = depth = 0
    for raw in lines:
        line = raw if raw.startswith("#") else fill_in(raw, values)
        if depth or re.match(r"(mode|bar)\b.*\{$", line):
            depth += line.count("{") - line.count("}")
            continue
        if not re.match(r"bindsym\s", line):
            continue
        shortcut = _binding(line, keysyms, used)
        if shortcut is None:
            skipped += 1
            continue
        used.add(shortcut.name)
        found.append(shortcut)
    return Bindings(tuple(found), skipped)


def _binding(line: str, keysyms: Collection[str], used: Collection[str]) -> Shortcut | None:
    words = line.split()[1:]
    while words and (words[0] in _FLAGS or words[0].startswith("--input-device")):
        words = words[1:]
    if len(words) < 2:
        return None
    combo = to_combo(words[0], keysyms)
    command = " ".join(words[1:])
    name, n = f"i3: {command}", 1
    while name in used:
        n += 1
        name = f"i3: {command} ({n})"
    if combo is None or len(name.encode()) > LONGEST_NAME:
        return None
    return Shortcut(name, format_sequence((combo,)))


def to_combo(text: str, keysyms: Collection[str]) -> Combo | None:
    """Turn i3's "Mod4+Shift+q" into a combo, or return None if it has a part Lampboard can't send."""
    *held, key = text.split("+")
    letters = [_MODIFIERS.get(h.lower()) for h in held]
    known = next((k for k in (key, key.lower(), key.capitalize()) if k in keysyms), None)
    if known is None or None in letters:
        return None
    if len(known) == 1 and known.isupper():  # i3 treats Mod4+Q as Mod4+q
        known = known.lower()
    return Combo(frozenset(x for x in letters if x), known)
