"""First-Launch Setup: a few steps to get going, each of which can be skipped."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QCloseEvent
from PySide6.QtWidgets import QCheckBox, QDialog, QFrame, QVBoxLayout, QWidget

from .status import DaemonState
from .widgets import Button, Lamp, button, row, words


@dataclass(frozen=True, slots=True)
class Step:
    """One step of setup. buttons do its work, and tick is a box to tick when the Editor can't check it itself."""

    key: str
    title: str
    text: str
    buttons: Sequence[Button] = ()
    tick: str = ""


_TEXT: Mapping[str, tuple[str, str, tuple[str, ...]]] = {
    "move": (
        "Move to Applications",
        "Lampboard has to be in your Applications folder. Permissions you give it before that won't stick.",
        ("Move and Reopen",),
    ),
    "login": (
        "Start at login",
        "Lampboard's Daemon reads the controller in the background, so it should start when you log in.",
        ("Turn On", "Start It Now"),
    ),
    "controller": (
        "Plug in the controller",
        "Plug in your APC mini mk2. Its Pads light up once Lampboard finds it.",
        (),
    ),
    "accessibility": (
        "Allow Accessibility",
        "macOS only lets Lampboard send keys if you allow it. In the list that opens, switch on \u201cLampboard\u201d. "
        "Without it, launching apps still works, but shortcuts, music control, Lock Screen and scrolling don't.",
        ("Open Settings",),
    ),
    "notifications": (
        "Notifications",
        "Optional. Lampboard only sends one when something needs your attention.",
        ("Ask macOS",),
    ),
    "scan": (
        "Scan your system",
        "Lampboard looks for your apps and shortcuts, and sets up a few Pads to start with. You can change all of "
        "them. If you have a Profile from another computer, import it instead.",
        ("Scan System", "Import Profile\u2026"),
    ),
}
"""Each step's title, text and button labels."""


def make_step(key: str, clicks: Sequence[Callable[[], object]], tick: str = "") -> Step:
    """Return a step with its words filled in. clicks go with its buttons, in order."""
    title, text, labels = _TEXT[key]
    return Step(key, title, text, tuple(zip(labels, clicks, strict=True)), tick)


def steps_for(system: str, in_applications: bool) -> tuple[str, ...]:
    """Return the steps that appear on this system, in order."""
    if system == "linux":
        return "login", "controller", "scan"
    first = () if in_applications else ("move",)
    return (*first, "login", "controller", "accessibility", "notifications", "scan")


def done_by_daemon(state: DaemonState, connected: bool) -> frozenset[str]:
    """Return the steps the Daemon says are done."""
    if not connected:
        return frozenset()
    done = {
        "controller": state.controller,
        "accessibility": state.permission == "granted",
        "notifications": state.notifications in ("granted", "denied"),
    }
    return frozenset(key for key, yes in done.items() if yes)


class SetupScreen(QDialog):
    """Shows one step at a time. A step's lamp turns green when it's done."""

    ended = Signal()

    def __init__(
        self, steps: Sequence[Step], done: Callable[[], frozenset[str]], parent: QWidget | None = None
    ) -> None:
        """Open setup.

        Args:
            steps: The steps that apply here.
            done: Returns the keys of the steps that are done now.
            parent: The window it belongs to.
        """
        super().__init__(parent)
        self.setWindowTitle("Set up Lampboard")
        self.setModal(True)
        self.setMinimumSize(560, 420)
        self._steps, self._done = tuple(steps), done
        self._ticked: frozenset[str] = frozenset()
        self.at = 0
        self._column = QVBoxLayout(self)
        self._column.setContentsMargins(28, 24, 28, 24)
        self._page: QWidget | None = None
        self._lamp, self._status = Lamp(), words("")
        self.message = words("", "quiet", selectable=True)
        self.show_step(0)

    def show_step(self, at: int) -> None:
        """Go to a step, or end setup after the last one."""
        if at >= len(self._steps):
            self.close()
            return
        self.at = at
        step = self._steps[at]
        page = QFrame()
        column = QVBoxLayout(page)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(16)
        column.addWidget(words(f"Step {at + 1} of {len(self._steps)}", "quiet"))
        column.addWidget(words(step.title, "title"))
        column.addWidget(words(step.text))
        if step.buttons:
            column.addWidget(row(*(button(text, click) for text, click in step.buttons)))
        if step.tick:
            box = QCheckBox(step.tick)
            box.setChecked(step.key in self._ticked)
            box.toggled.connect(lambda on: self._tick(step.key, on))
            column.addWidget(box)
        self._lamp, self._status = Lamp(), words("")
        column.addWidget(row(self._lamp, self._status, stretch=1))
        self.message = words("", "quiet", selectable=True)
        self.message.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        column.addWidget(self.message)
        column.addStretch(1)
        last = at == len(self._steps) - 1
        self._next = button("Finish" if last else "Next", lambda: self.show_step(at + 1), "primary")
        back = button("Back", lambda: self.show_step(at - 1))
        back.setVisible(at > 0)
        column.addWidget(row(back, words(""), self._next, stretch=1))
        if self._page:
            self._column.removeWidget(self._page)
            self._page.hide()
            self._page.deleteLater()
        self._page = page
        self._column.addWidget(page)
        self.refresh()

    def _tick(self, key: str, on: bool) -> None:
        self._ticked = self._ticked | {key} if on else self._ticked - {key}
        self.refresh()

    def is_done(self, key: str) -> bool:
        """Say whether a step is done."""
        return key in self._ticked or key in self._done()

    def refresh(self) -> None:
        """Bring the current step's lamp up to date."""
        done = self.is_done(self._steps[self.at].key)
        self._lamp.set_color("#3FCF8E" if done else "#8B9099")
        self._status.setText("Done" if done else "Not done yet. You can skip this and come back to it from Settings.")
        last = self.at == len(self._steps) - 1
        self._next.setText("Finish" if last else "Next" if done else "Skip")

    def closeEvent(self, event: QCloseEvent) -> None:
        """Remember that setup was seen, however it's closed."""
        self.ended.emit()
        super().closeEvent(event)
