"""Build the generated files in shared/data: the keysym table and the controller's Layout File.

Run it from the repo root: python3 tools/make_data.py /usr/include/X11
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

DATA = Path("shared/data")

# (name, velocity, screen color). Velocities and RGB values come from Akai's
# "APC mini mk2 - Communication Protocol v1.0", velocity-to-RGB table.
PALETTE = (
    ("orange", 9, "#FF5400"),
    ("amber", 96, "#FF7F00"),
    ("yellow", 13, "#FFFF00"),
    ("lime", 73, "#BDFF2D"),
    ("green", 21, "#00FF00"),
    ("teal", 77, "#00FF87"),
    ("sky", 36, "#4CC3FF"),
    ("blue", 45, "#0000FF"),
    ("purple", 81, "#7A00FF"),
    ("magenta", 53, "#FF00FF"),
    ("pink", 56, "#FF4C87"),
    ("white", 3, "#FFFFFF"),
)


SHADES = 8
PALEST = 0.88  # how much of the last shade is white

# White has nothing to lose but light, so its shades get darker instead.
DARKEST_WHITE = 0.22


def shades(rgb: str) -> list[str]:
    """Return a color's shades, from its own to nearly white. The first is the color itself."""
    whole = [int(rgb[i : i + 2], 16) for i in (1, 3, 5)]
    steps = [n / (SHADES - 1) for n in range(SHADES)]
    if min(whole) == 255:
        made = [[255 * (1 - step * (1 - DARKEST_WHITE))] * 3 for step in steps]
    else:
        made = [[part + (255 - part) * step * PALEST for part in whole] for step in steps]
    return ["#" + "".join(f"{round(part):02X}" for part in color) for color in made]


def keysyms(include: Path) -> dict[str, int]:
    """Return every keysym name in the X11 headers with its value."""
    found: dict[str, int] = {}
    for line in (include / "keysymdef.h").read_text().splitlines():
        if m := re.match(r"#define XK_(\w+)\s+0x([0-9a-fA-F]+)", line):
            found[m[1]] = int(m[2], 16)
    for line in (include / "XF86keysym.h").read_text().splitlines():
        if m := re.match(r"#define XF86XK_(\w+)\s+0x([0-9a-fA-F]+)", line):
            found["XF86" + m[1]] = int(m[2], 16)
        elif m := re.match(r"#define XF86XK_(\w+)\s+_EVDEVK\(0x([0-9a-fA-F]+)\)", line):
            found["XF86" + m[1]] = 0x10081000 + int(m[2], 16)
    return found


def layout() -> dict[str, object]:
    """Return the APC mini mk2 Layout File. Positions are in units of one Pad."""
    controls: list[dict[str, object]] = []
    for row in range(1, 9):
        for column in range(1, 9):
            controls.append(
                {
                    "id": f"pad-{row}-{column}",
                    "kind": "pad",
                    "note": (8 - row) * 8 + column - 1,
                    "led": {"type": "rgb"},
                    "x": column - 1,
                    "y": row - 1 + (0.15 if row == 8 else 0),
                    "w": 1,
                    "h": 1,
                    "system_row": row == 8,
                }
            )
    for n in range(1, 9):
        controls.append(
            {
                "id": f"side-{n}",
                "kind": "button",
                "note": 111 + n,
                "led": {"type": "single", "color": "green", "blink": True},
                "x": 8.25,
                "y": n - 1 + (0.15 if n == 8 else 0) + 0.2,
                "w": 0.8,
                "h": 0.6,
                "role": {1: "clip_stop", 2: "launch_swap", 8: "midi_mode"}.get(n, "side"),
            }
        )
    for n in range(1, 9):
        controls.append(
            {
                "id": f"fader-button-{n}",
                "kind": "button",
                "note": 99 + n,
                "led": {"type": "single", "color": "red", "blink": True},
                "x": n - 1 + 0.1,
                "y": 8.45,
                "w": 0.8,
                "h": 0.5,
                "role": "fader_button",
                "fader": f"fader-{n}",
            }
        )
    controls.append(
        {
            "id": "shift",
            "kind": "button",
            "note": 122,
            "led": {"type": "none"},
            "x": 8.25,
            "y": 8.45,
            "w": 0.8,
            "h": 0.5,
            "role": "shift",
        }
    )
    for n in range(1, 9):
        controls.append(
            {
                "id": f"fader-{n}",
                "kind": "fader",
                "cc": 47 + n,
                "led": {"type": "none"},
                "x": n - 1 + 0.25,
                "y": 9.2,
                "w": 0.5,
                "h": 2.2,
            }
        )
    controls.append(
        {
            "id": "fader-master",
            "kind": "fader",
            "cc": 56,
            "led": {"type": "none"},
            "x": 8.4,
            "y": 9.2,
            "w": 0.5,
            "h": 2.2,
            "role": "scroll_switch",
        }
    )
    return {
        "id": "apc-mini-mk2",
        "name": "APC mini mk2",
        "ports": {
            "linux": ["APC mini mk2 Contr", "APC mini mk2 MIDI 1"],
            "mac": ["APC mini mk2 Contr", "APC mini mk2 Port 1"],
        },
        "palette": [{"name": n, "velocity": v, "rgb": rgb, "shades": shades(rgb)} for n, v, rgb in PALETTE],
        "problem_color": {"name": "red", "velocity": 5, "rgb": "#FF0000"},
        "pad_led": {"solid_channel": 6, "dim_channel": 1},
        "button_led": {"channel": 0, "off": 0, "on": 1, "blink": 2},
        "sysex": {
            "grid_mode": "F0 47 7F 4F 62 00 01 00 F7",
            "mode_change_prefix": "F0 47 7F 4F 62 00 01",
            "pad_rgb_prefix": "F0 47 7F 4F 24",
        },
        "controls": controls,
    }


def write(name: str, value: object) -> None:
    """Write value as JSON to a file in shared/data."""
    (DATA / name).write_text(json.dumps(value, indent=1, ensure_ascii=False) + "\n")


if __name__ == "__main__":
    write("keysyms.json", keysyms(Path(sys.argv[1])))
    write("layouts/apc-mini-mk2.json", layout())
