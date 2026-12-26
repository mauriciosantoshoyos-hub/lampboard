"""The Editor and the real Daemon together, with a pretend controller. Needs Go, Xvfb, i3 and xterm."""

from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path

import pytest

from lampboard_editor import VERSION

ROOT = Path(__file__).resolve().parents[2]
NEEDED = ("go", "Xvfb", "i3", "xterm", "xdotool", "xprop")
pytestmark = pytest.mark.skipif(not all(map(shutil.which, NEEDED)), reason=f"needs {', '.join(NEEDED)}")


@dataclass
class Desk:
    """A throwaway desktop: an X server, i3, the Daemon, and the wire a controller would be on."""

    home: Path
    env: dict[str, str]
    wire: socket.socket | None = None
    lights: dict[int, tuple[int, int]] = field(default_factory=dict)
    running: list[subprocess.Popen[bytes]] = field(default_factory=list)

    def start(self, *args: str) -> subprocess.Popen[bytes]:
        """Start a program on this desktop."""
        process = subprocess.Popen(args, env=self.env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.running.append(process)
        return process

    def run(self, *args: str) -> str:
        """Run a program on this desktop and return what it prints."""
        return subprocess.run(args, env=self.env, capture_output=True, text=True, check=False).stdout.strip()

    def plug_in(self) -> None:
        """Connect the pretend controller."""
        self.wire = socket.socket(socket.AF_UNIX)
        until("the simulator", lambda: (self.home / "run/controller.sock").exists())
        self.wire.connect(str(self.home / "run/controller.sock"))
        self.wire.setblocking(False)

    def press(self, note: int) -> None:
        """Press a Pad or Button."""
        assert self.wire is not None
        time.sleep(0.2)
        self.wire.send(bytes((0x90, note, 127, 0x80, note, 0)))

    def light(self, note: int) -> tuple[int, int]:
        """Return a light's MIDI channel and velocity."""
        assert self.wire is not None
        try:
            got = self.wire.recv(1 << 16)
        except BlockingIOError:
            got = b""
        i = 0
        while i + 2 < len(got):
            if got[i] == 0xF0:
                i = got.index(0xF7, i) + 1
                continue
            self.lights[got[i + 1]] = (got[i] & 0x0F, got[i + 2])
            i += 3
        return self.lights.get(note, (0, 0))

    def log(self, name: str) -> str:
        """Return a program's log."""
        path = self.home / "state/lampboard" / f"{name}.log"
        return path.read_text() if path.exists() else ""


def until(what: str, ok: Callable[[], object], seconds: float = 10) -> None:
    """Wait for something to be true."""
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if ok():
            return
        time.sleep(0.05)
    pytest.fail(f"timed out waiting for {what}")


@pytest.fixture
def desk(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Desk]:
    """A desktop with the Daemon running and a controller plugged in."""
    home = Path(tmp_path_factory.mktemp("d"))
    for folder in ("run", "config/i3", "data/applications", "home", "bin"):
        (home / folder).mkdir(parents=True)
    (home / "run").chmod(0o700)
    (home / "config/i3/config").write_text("# i3 config file (v4)\nfont pango:monospace 8\nbindsym Mod4+Shift+q kill\n")
    for name in ("Emacs", "Notes"):
        text = f'[Desktop Entry]\nType=Application\nName={name}\nStartupWMClass={name}\nExec=xterm -class {name} -e sh -c "cat > {home}/{name}"\n'
        (home / f"data/applications/{name.lower()}.desktop").write_text(text)
    subprocess.run(["go", "build", "-o", str(home / "bin"), "./cmd/..."], cwd=ROOT, check=True)
    launcher = home / "bin/lampboard-editor"
    launcher.write_text(f'#!/bin/sh\nPYTHONPATH={ROOT}/editor exec python3 -m lampboard_editor "$@"\n')
    launcher.chmod(0o755)
    read, write = os.pipe()
    server = subprocess.Popen(
        ["Xvfb", "-displayfd", str(write), "-screen", "0", "1280x900x24"], pass_fds=[write], stderr=subprocess.DEVNULL
    )
    number = os.read(read, 16).decode().strip()
    env = {**os.environ, "DISPLAY": f":{number}", "HOME": str(home / "home"), "XDG_RUNTIME_DIR": str(home / "run"),
           "XDG_CONFIG_HOME": str(home / "config"), "XDG_STATE_HOME": str(home / "state"), "XDG_DATA_HOME": str(home / "data"),
           "XDG_DATA_DIRS": "/nowhere", "QT_QPA_PLATFORM": "xcb", "PATH": f"{home / 'bin'}:{os.environ['PATH']}",
           "DBUS_SESSION_BUS_ADDRESS": "unix:path=/nowhere", "DBUS_SYSTEM_BUS_ADDRESS": "unix:path=/nowhere"}  # fmt: skip
    env.pop("LAMPBOARD_EDITOR", None)
    made = Desk(home, env)
    made.running.append(server)
    made.start("i3", "-c", str(home / "config/i3/config"))
    time.sleep(1)
    made.start(str(home / "bin/lampboard-daemon"), "--simulate", str(home / "run/controller.sock"))
    made.plug_in()
    yield made
    for process in reversed(made.running):
        process.terminate()
        process.wait(5)


def focused(desk: Desk) -> str:
    """Return the focused window's class."""
    window = desk.run("xdotool", "getactivewindow")
    return desk.run("xprop", "-id", window, "WM_CLASS").rpartition(", ")[2].strip('"') if window else ""


def test_the_whole_thing(desk: Desk) -> None:
    config = desk.home / "config/lampboard/apc-mini-mk2.json"
    config.parent.mkdir(parents=True)
    config.write_text(
        """{"schema":1,"controller":"apc-mini-mk2","layers":[{"id":"default","mappings":[
        {"control":"pad-1-1","color":"orange","action":{"type":"launch_app","app":"emacs.desktop"}},
        {"control":"pad-1-2","color":"teal","action":{"type":"launch_app","app":"notes.desktop"}},
        {"control":"pad-1-3","color":"teal","action":{"type":"launch_app","app":"gone.desktop"}},
        {"control":"pad-8-7","action":{"type":"close_window"}},
        {"control":"pad-8-1","color":"sky","action":{"type":"send_shortcut","keys":"h i Return"}},
        {"control":"pad-8-5","color":"yellow","action":{"type":"send_shortcut","name":"Redo","keys":"C-S-z"}}]},
        {"id":"emacs.desktop","mappings":[{"control":"pad-2-1","action":{"type":"send_shortcut","keys":"e m Return"}},
        {"control":"pad-1-2","action":{"type":"default_layer"}}]}]}"""
    )
    (config.parent / "editor.conf").write_text("[General]\nsetupDone=true\n")
    assert desk.run(str(desk.home / "bin/lampboard"), "reload") == "Accepted."
    until("orange", lambda: desk.light(56) == (6, 9))
    assert desk.light(58) == (6, 5), "a missing app's Pad is red"

    desk.press(57)
    until("Notes to open", lambda: focused(desk) == "Notes")
    desk.press(56)
    until("Emacs to open", lambda: focused(desk) == "Emacs")
    until("the Emacs layer", lambda: desk.light(48) == (6, 9) and desk.light(4) == (6, 0))
    assert desk.light(56) == (6, 0) and desk.light(57)[1], "an empty Pad is off, unless it's set to come through"
    time.sleep(2)
    desk.press(48)
    until("typing in Emacs", lambda: (desk.home / "Emacs").read_text() == "em\n")
    desk.press(57)
    until("Notes to come back, not a second copy", lambda: focused(desk) == "Notes")
    assert len(desk.run("xdotool", "search", "--class", "^Notes$").split()) == 1
    desk.press(0)
    until("typing in Notes", lambda: (desk.home / "Notes").read_text() == "hi\n")

    # Another window opens while Solo is on, and Close Window closes only that one.
    def notes() -> int:
        return len(desk.run("xdotool", "search", "--class", "^Notes$").split())

    desk.press(113)
    until("Solo's light", lambda: desk.light(113) == (0, 1))
    desk.press(57)
    until("a second window", lambda: notes() == 2 and focused(desk) == "Notes")
    desk.press(113)
    time.sleep(0.5)
    desk.press(6)
    until("it closing", lambda: notes() == 1)

    # Shift starts the Editor.
    desk.press(122)
    until("the Editor", lambda: focused(desk) == "lampboard-editor", 20)
    until("Mapping Mode", lambda: '"ev":"mapping_mode.on"' in desk.log("daemon"))
    assert focused(desk) == "lampboard-editor"

    window = desk.run("xdotool", "getactivewindow")
    assert desk.run("xdotool", "getwindowname", window) == f"Lampboard {VERSION}", "Qt adds nothing to it"

    # A second Editor hands over to the first.
    second = desk.start(str(desk.home / "bin/lampboard-editor"))
    assert second.wait(20) == 0

    desk.press(57)
    time.sleep(0.5)
    assert focused(desk) == "lampboard-editor", "in Mapping Mode a press only selects"
    log = desk.log("daemon")
    assert '"ev":"action.failed"' not in log and "panic" not in log and "h i" not in log


RECORD = """
import sys
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication
from lampboard_editor.keyboard import Keyboard
from lampboard_editor.recorder import Recorder
app = QApplication(["recording"])
field = Recorder(Keyboard(), False)
field.recorded.connect(lambda keys: open(sys.argv[1], "w").write(keys))
field.show()
QTimer.singleShot(500, field.start)
app.exec()
"""


def test_recording_a_combo_that_i3_uses(desk: Desk) -> None:
    """Super+Shift+Q closes the window in this i3. While recording, it has to be recorded instead."""
    heard = desk.home / "heard"
    env = {**desk.env, "PYTHONPATH": str(ROOT / "editor")}
    window = subprocess.Popen(["python3", "-c", RECORD, str(heard)], env=env)
    desk.running.append(window)
    until("the window", lambda: desk.run("xdotool", "getactivewindow", "getwindowname") == "recording")
    time.sleep(1)
    desk.run("xdotool", "key", "super+shift+q")
    until("the held combo", lambda: heard.exists() and heard.read_text() == "S-s-q")

    desk.run("xdotool", "key", "--delay", "60", "Super_L", "Shift_L", "q")
    until("the same, one key at a time", lambda: heard.read_text() == "S-s-q S-s-q")
    assert window.poll() is None, "i3 closed the window"


def test_the_i3_layer(desk: Desk) -> None:
    """A Show Layer Pad opens i3's Pads, and they move between workspaces."""
    folder = desk.home / "config/lampboard"
    folder.mkdir(exist_ok=True)
    (folder / "apc-mini-mk2.json").write_text(
        '{"schema":1,"controller":"apc-mini-mk2","layers":['
        '{"id":"default","mappings":[{"control":"pad-1-8","color":"white","action":{"type":"show_layer","layer":"i3"}}]},'
        '{"id":"i3","mappings":[{"control":"pad-2-3","color":"sky",'
        '"action":{"type":"run_command","name":"Workspace 3","command":"i3-msg workspace number 3"}}]}]}'
    )
    assert desk.run("lampboard", "reload") == "Accepted."
    until("the opener", lambda: desk.light(63) == (6, 3))
    assert desk.light(50) == (6, 0)
    desk.press(63)
    until("i3's Pads", lambda: desk.light(50) == (6, 36))
    desk.press(50)
    until("workspace 3", lambda: '"num":3' in desk.run("i3-msg", "-t", "get_workspaces"))
    desk.press(63)
    until("the way back", lambda: desk.light(50) == (6, 0))


def test_dropping_in_an_apps_file(desk: Desk) -> None:
    """A file from data/apps works after a reload, and a mistake in it turns its Pad red."""
    folder = desk.home / "config/lampboard/apc-mini-mk2"
    folder.mkdir(parents=True)
    (folder / "default.json").write_text('{"linux":{"id":"default","mappings":[]}}')
    assert desk.run("lampboard", "reload") == "Accepted."
    text = """{"name":"Notes","linux":{"id":"notes.desktop","shortcuts":{"Notes: Hi":"h i Return"},
        "layer":[{"color":"sky","shortcuts":["Notes: Hi","Notes: Bye"]}]}}"""
    (folder / "notes.json").write_text(text)
    assert desk.run("lampboard", "reload").splitlines() == [
        "Accepted, but there are mistakes. The Pads they're about are red:",
        "  notes.json: /linux/layer/0/shortcuts/1: there's no shortcut with this name",
    ]
    assert "Mistake in notes.json" in desk.run("lampboard", "status")
    desk.start("xterm", "-class", "Notes", "-e", "sh", "-c", f"cat > {desk.home}/Notes")
    until("Notes to open", lambda: focused(desk) == "Notes")
    until("its Pads", lambda: desk.light(48) == (6, 36) and desk.light(49) == (6, 5))
    desk.press(49)
    desk.press(48)
    until("typing in Notes", lambda: (desk.home / "Notes").read_text() == "hi\n")
    until("the red Pad's press in the log", lambda: '"config_mistake"' in desk.log("daemon"))
    (folder / "notes.json").write_text(text.replace(',"Notes: Bye"', ""))
    assert desk.run("lampboard", "reload") == "Accepted."
    until("no red Pad", lambda: desk.light(49) == (6, 0))


def test_reset_from_a_terminal(desk: Desk) -> None:
    config = desk.home / "config/lampboard/apc-mini-mk2.json"
    config.parent.mkdir(parents=True)
    config.write_text(
        '{"schema":1,"controller":"apc-mini-mk2","layers":[{"id":"default","mappings":['
        '{"control":"pad-5-5","color":"sky-3","action":{"type":"reboot"}}]}]}'
    )
    lampboard = str(desk.home / "bin/lampboard")
    assert desk.run(lampboard, "reload") == "Accepted."
    until("the old pad", lambda: desk.light(28) == (6, 36))
    assert "Nothing was changed" in desk.run(lampboard, "reset") and desk.light(28) == (6, 36)
    said = desk.run(lampboard, "reset", "--yes")
    assert said.startswith("Reset. Your old files are in ") and said.endswith("The controller has the new pads now.")
    until("the new pads", lambda: desk.light(28) == (6, 0) and desk.light(56)[1] and desk.light(63)[1])


def test_midi_mode(desk: Desk) -> None:
    folder = desk.home / "config/lampboard/apc-mini-mk2"
    folder.mkdir(parents=True)
    pads = [{"control": "pad-1-2", "action": {"type": "launch_app", "app": "notes.desktop"}},
            {"control": "side-8", "action": {"type": "lock_screen"}}]  # fmt: skip
    (folder / "default.json").write_text(json.dumps({"linux": {"id": "default", "mappings": pads}}))
    lampboard = str(desk.home / "bin/lampboard")
    assert desk.run(lampboard, "reload") == "Accepted."
    until("the Pad", lambda: desk.light(57)[1])
    desk.press(119)
    until("only that button being lit", lambda: desk.light(119) == (0, 1) and not desk.light(57)[1])
    assert "MIDI Mode" in desk.run(lampboard, "status")
    desk.press(57)
    time.sleep(0.5)
    assert not desk.run("xdotool", "search", "--class", "^Notes$")
    desk.press(119)
    until("the Pad coming back", lambda: desk.light(57)[1] and not desk.light(119)[1])
    desk.press(57)
    until("the Notes window", lambda: focused(desk) == "Notes")


def test_solo_opens_another_window(desk: Desk) -> None:
    folder = desk.home / "config/lampboard/apc-mini-mk2"
    folder.mkdir(parents=True)
    pad = {
        "control": "pad-1-2",
        "action": {"type": "launch_app", "app": "notes.desktop", "new_window": True},
    }  # an old setting
    (folder / "default.json").write_text(json.dumps({"linux": {"id": "default", "mappings": [pad]}}))
    assert desk.run(str(desk.home / "bin/lampboard"), "reload") == "Accepted."
    until("the Pad", lambda: desk.light(57)[1])

    def windows() -> int:
        return len(desk.run("xdotool", "search", "--class", "^Notes$").split())

    def press_pad() -> None:
        time.sleep(1.2)  # a second launch right after the first is ignored
        desk.press(57)

    press_pad()
    until("the first window", lambda: windows() == 1)
    press_pad()
    time.sleep(1)
    assert windows() == 1, "the old setting does nothing"
    desk.press(113)
    until("Solo's light", lambda: desk.light(113) == (0, 1))
    press_pad()
    until("another window", lambda: windows() == 2)
    desk.press(113)
    until("Solo's light going off", lambda: not desk.light(113)[1])
    press_pad()
    time.sleep(1)
    assert windows() == 2


BOX = """
import sys
from pathlib import Path
from PySide6.QtWidgets import QApplication, QLineEdit
app = QApplication(["Box"])
box = QLineEdit("mine ")
box.textChanged.connect(lambda text: Path(sys.argv[1]).write_text(text))
box.show()
app.exec()
"""


def test_a_fader_types_numbers_and_runs_a_command(desk: Desk) -> None:
    folder = desk.home / "config/lampboard/apc-mini-mk2"
    folder.mkdir(parents=True)
    ran, typed = desk.home / "ran", desk.home / "typed"
    faders = [
        {"control": "fader-1", "action": {"type": "range"}},
        {
            "control": "fader-2",
            "action": {"type": "range", "max": 100, "send_to": "command", "command": f"echo {{value}} >> {ran}"},
        },
    ]
    (folder / "default.json").write_text(json.dumps({"linux": {"id": "default", "mappings": faders}}))
    assert desk.run(str(desk.home / "bin/lampboard"), "reload") == "Accepted."

    def slide(fader: int, *values: int) -> None:
        assert desk.wire is not None
        for value in values:
            desk.wire.send(bytes((0xB0, 47 + fader, value)))
            time.sleep(0.01)

    def text() -> str:
        return typed.read_text() if typed.exists() else ""

    desk.start("python3", "-c", BOX, str(typed))
    until("the box", lambda: focused(desk) == "Box")
    desk.run("xdotool", "key", "End")
    slide(1, *range(128))
    until("the highest number, once", lambda: text() == "mine 255")
    slide(1, *range(127, 63, -1))
    until("the next one in its place", lambda: text() == "mine 129")
    time.sleep(0.3)  # let it finish selecting the number
    desk.run("xdotool", "key", "End", "space", "a", "b", "c")
    time.sleep(0.3)
    slide(1, 0)
    until("a number that deletes nothing", lambda: text() == "mine 129 abc0")

    slide(2, *range(128))
    until("the command", lambda: ran.exists() and ran.read_text().endswith("100\n"))
    numbers = [int(n) for n in ran.read_text().split()]
    assert numbers == sorted(set(numbers)) and "action.failed" not in desk.log("daemon")
