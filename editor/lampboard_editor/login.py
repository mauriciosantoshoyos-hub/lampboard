"""Starting the Daemon at login, and starting it now. There are four ways, depending on the system."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from pathlib import Path
from typing import TypeAlias

from .files import Failure, write_atomic


class Method(Enum):
    """How the Daemon is started at login."""

    MAC = "SMAppService"
    GUIX = "Guix Home"
    SYSTEMD = "systemd"
    I3 = "i3 exec"


Run: TypeAlias = Callable[[Sequence[str]], tuple[int, str]]
"""Runs a program and returns its exit code and output. The code is 127 if it isn't installed."""

UNIT = "lampboard.service"
TARGET = "lampboard-session.target"
IMPORT_LINE = (
    "exec --no-startup-id systemctl --user import-environment DISPLAY XAUTHORITY"
    " && systemctl --user start lampboard-session.target"
)


@dataclass(frozen=True, slots=True)
class Outcome:
    """What came of a change. line is one to copy into the i3 config, if that's how it's done."""

    ok: bool
    text: str = ""
    line: str = ""


def run(args: Sequence[str]) -> tuple[int, str]:
    """Run a program for real."""
    try:
        done = subprocess.run(args, capture_output=True, text=True, timeout=15, check=False)
    except FileNotFoundError:
        return 127, ""
    except (OSError, subprocess.TimeoutExpired):
        return 1, ""
    return done.returncode, done.stdout


def choose(system: str, runner: Run) -> Method:
    """Return the first way that works here (see spec: Background and Tray)."""
    if system == "mac":
        return Method.MAC
    if runner(("herd", "status", "lampboard"))[0] == 0:
        return Method.GUIX
    if runner(("systemctl", "--user", "show-environment"))[0] == 0:
        return Method.SYSTEMD
    return Method.I3


def find_daemon(system: str) -> Path | None:
    """Return the Daemon's program: on the PATH, where LAMPBOARD_DAEMON says, or next to the Editor.

    The PATH comes first because on Guix it gives the profile's link, which still works after an update.
    """
    here = Path(sys.executable).resolve() if getattr(sys, "frozen", False) else Path(sys.argv[0]).resolve()
    if system == "mac":  # Lampboard.app/Contents/Helpers/Lampboard Editor.app/Contents/MacOS/<this>
        inside = [p / "MacOS/lampboard-daemon" for p in here.parents if p.name == "Contents"]
        return next((p for p in inside if p.exists()), None)
    if found := shutil.which("lampboard-daemon"):
        return Path(found)
    named = Path(os.environ.get("LAMPBOARD_DAEMON") or here.with_name("lampboard-daemon"))
    return named if named.exists() else None


def service_unit(daemon: Path) -> str:
    """Return the systemd user unit."""
    return f"""[Unit]
Description=Lampboard
PartOf=graphical-session.target
StartLimitBurst=5
StartLimitIntervalSec=60

[Service]
ExecStart="{daemon}"
Environment=LAMPBOARD_STARTED_BY=systemd
Restart=on-failure
KillMode=process

[Install]
WantedBy={TARGET}
"""


def session_target() -> str:
    """Return the target that ties Lampboard to the graphical session."""
    return """[Unit]
Description=Lampboard's session
BindsTo=graphical-session.target
"""


def exec_line(daemon: Path) -> str:
    """Return the line that starts the Daemon straight from the i3 config."""
    return f"exec --no-startup-id {daemon}"


def is_on(method: Method, daemon: Path | None, runner: Run, saved: bool) -> bool:
    """Say whether the Daemon really starts at login. i3 can't be asked, so the saved choice stands in."""
    if method is Method.MAC:
        return daemon is not None and runner((str(daemon), "--login-item", "status"))[1].strip() == "enabled"
    if method is Method.SYSTEMD:
        return runner(("systemctl", "--user", "is-enabled", UNIT))[1].strip() == "enabled"
    return method is Method.GUIX or saved


def turn(on: bool, method: Method, daemon: Path | None, units: Path, runner: Run) -> Outcome:
    """Switch start at login on or off.

    Args:
        on: What it should be.
        method: How it's done here.
        daemon: The Daemon's program.
        units: The folder for systemd user units.
        runner: Runs a program.
    """
    if method is Method.GUIX:
        text = "Your Guix Home configuration starts Lampboard. To change that, edit it and run guix home reconfigure."
        return Outcome(on, text)
    if daemon is None:
        return Outcome(False, "The Daemon isn't installed, so it can't start at login.")
    if method is Method.MAC:
        answer = runner((str(daemon), "--login-item", "on" if on else "off"))[1].strip()
        if answer == "needs_approval":
            return Outcome(False, "Allow Lampboard in System Settings, under General, Login Items.")
        return Outcome(answer == "ok", "" if answer == "ok" else "macOS didn't accept the change.")
    if method is Method.I3:
        verb = "Add this line to" if on else "Remove this line from"
        return Outcome(True, f"{verb} your i3 config:", exec_line(daemon))
    return _turn_systemd(on, daemon, units, runner)


def _turn_systemd(on: bool, daemon: Path, units: Path, runner: Run) -> Outcome:
    if not on:
        code = runner(("systemctl", "--user", "disable", UNIT))[0]
        return Outcome(code == 0, "" if code == 0 else "systemd didn't accept the change.")
    failure: Failure | None = write_atomic(units / UNIT, service_unit(daemon).encode())
    failure = failure or write_atomic(units / TARGET, session_target().encode())
    if failure:
        return Outcome(False, f"The systemd unit couldn't be saved ({failure.kind}).")
    done = [runner(("systemctl", "--user", *args))[0] for args in (("daemon-reload",), ("enable", UNIT))]
    if any(done):
        return Outcome(False, "systemd didn't accept the change.")
    return Outcome(True, "Add this line to your i3 config, so systemd knows about your screen:", IMPORT_LINE)


def limit_reached(method: Method, config: Path, runner: Run, now: float) -> bool:
    """Say whether the Daemon stays stopped because it was restarted too often."""
    if method is Method.SYSTEMD:
        return "start-limit-hit" in runner(("systemctl", "--user", "show", UNIT, "--property=Result"))[1]
    if method is Method.GUIX:
        return "disabled" in runner(("herd", "status", "lampboard"))[1]
    if method is not Method.MAC:
        return False
    try:
        starts: Sequence[str] = json.loads((config / "starts.json").read_text())
        recent = [s for s in starts if now - datetime.fromisoformat(s).timestamp() < 60]
    except (OSError, ValueError, TypeError):
        return False
    return len(recent) >= 5


def start_now(method: Method, daemon: Path | None, config: Path, runner: Run) -> Outcome:
    """Start the Daemon, clearing the restart limit first."""
    if method is Method.SYSTEMD and runner(("systemctl", "--user", "cat", UNIT))[0] == 0:
        runner(("systemctl", "--user", "reset-failed", UNIT))
        code = runner(("systemctl", "--user", "start", UNIT))[0]
    elif method is Method.GUIX:
        runner(("herd", "enable", "lampboard"))
        code = runner(("herd", "start", "lampboard"))[0]
    elif daemon is None:
        return Outcome(False, "The Daemon isn't installed.")
    elif method is Method.MAC:
        (config / "starts.json").unlink(missing_ok=True)
        app = next((p for p in daemon.parents if p.suffix == ".app"), daemon)
        code = runner(("/usr/bin/open", str(app)))[0]
    else:
        code = _start_detached(daemon)
    return Outcome(code == 0, "" if code == 0 else "The Daemon couldn't be started.")


def _start_detached(daemon: Path) -> int:
    """Start the Daemon in its own session, so closing the Editor doesn't stop it."""
    try:
        null = subprocess.DEVNULL
        process = subprocess.Popen([daemon], stdin=null, stdout=null, stderr=null, start_new_session=True)
    except OSError:
        return 1
    time.sleep(0.2)
    return process.poll() or 0


def unit_folder(env: Mapping[str, str], home: Path) -> Path:
    """Return where systemd user units go."""
    return Path(env.get("XDG_CONFIG_HOME") or home / ".config") / "systemd/user"
