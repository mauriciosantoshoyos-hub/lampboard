"""The Help window: what everything does, one topic at a time."""

from __future__ import annotations

from collections.abc import Sequence
from typing import TypeAlias

from PySide6.QtWidgets import (
    QDialog,
    QFrame,
    QHBoxLayout,
    QListWidget,
    QScrollArea,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from . import VERSION
from .widgets import button, fit, row, words

Topic: TypeAlias = tuple[str, Sequence[tuple[str, str]]]
"""A topic's title, then each thing it covers and what to know about it."""

TOPICS: Sequence[Topic] = (
    ("Getting started", (
        ("Get pads for your apps", "Open Settings and press Reset to Defaults. It looks for your apps and gives each "
         "one a Pad and a layer."),
        ("Set a Pad yourself", "Click it here, or press the real one while this window is in front. Pick an Action "
         "Type, then press Save."),
        ("Send a shortcut, such as full screen", "Click a Pad and press Record a Shortcut. Press the keys, then "
         "Done and Save."),
        ("Try it", "Press Test to run a Pad's action without leaving the Editor."),
        ("An app that's already open", "Its Pad brings it to the front. To open another window instead, press Solo "
         "first."),
        ("Close a window with a Pad", "Give a Pad the Action Type Close Window. It closes whichever window is in "
         "front. On the bottom row, it works in every app."),
        ("Close the Editor", "Your Pads keep working. The Daemon does the work in the background."),
    )),
    ("Pads", (
        ("Move or swap", "Drag a Pad to an empty spot, or onto another Pad to swap the two."),
        ("Copy, paste, test, delete", "Right-click a Pad. Ctrl+C, Ctrl+V and Delete work too, also from one layer to "
         "another."),
        ("Copy or swap a whole row", "Right-click the swatch to its left. Paste Row puts the copied row there, and the "
         "row that was there goes on the clipboard, ready to paste somewhere else. Clear Row "
         "empties it."),
        ("The clipboard", "It's above the controller, and shows what you copied last. Clear empties it."),
        ("Get around with the keyboard", "The arrow keys move from one control to the next."),
        ("Nothing is kept until you press Save", "You can make several changes first. Cancel undoes all of them, "
         "back to the last save."),
    )),
    ("Colors", (
        ("One Pad", "Pick one of 12 colors, then one of its 8 shades, from strong to pale."),
        ("A whole row", "Click the swatch to the left of the row. Pick a color, then left to right or right to left."),
        ("Take a row's color away", "Click its swatch and pick the empty one. The Pads keep their colors, and you can "
         "change them one by one."),
        ("Every row", "Click any row's swatch, then Color Every Row. Each row gets its own color."),
        ("A red Pad", "Something's wrong with it, such as an app that isn't installed. Click it to see what."),
    )),
    ("Layers", (
        ("Default Layer", "The Pads you see when no app has taken over."),
        ("App layers", "An app's own Pads. They show by themselves while that app is in front."),
        ("Add one", "Put an app on a Pad and leave \u201cAlso add a layer for this app\u201d ticked, or press "
         "+ App Layer."),
        ("Put them in order", "Drag their tabs. The Default Layer always comes first."),
        ("i3 and macOS", "These layers have Pads for desktops and windows. A Pad on the Default Layer opens them, and "
         "closes them again. If yours doesn't have one, press + App Layer."),
        ("Pads you leave empty", "They're dark and do nothing. If a layer has no Pads at all, the controller keeps "
         "showing the Default Layer."),
        ("Let the Default Layer show through", "For one Pad, pick Same as the Default Layer as its Action Type. For a "
         "row's empty Pads, click the swatch to its left, then Show the Default Layer Here."),
        ("Faders and side buttons", "They do the same as on the Default Layer, until you set them on the app's layer."),
        ("The bottom row", "It stays the same on every layer, so it's set on the Default Layer."),
    )),
    ("Faders", (
        ("Volume", "Changes the default output, or one you pick, such as a headset."),
        ("Scroll", "Push it away from the middle to scroll. The further you push, the faster it goes."),
        ("Range", "Turns the Fader into numbers, 0 to 255 or whichever you set. It types them into the box you clicked "
         "in an app, or runs a command with them."),
        ("Dead zone and max speed", "Click the Fader to set how much of the middle does nothing, and how fast it "
         "gets."),
        ("The button over a Fader", "Mutes a Volume Fader's output, or turns a Scroll Fader off and on."),
        ("The last Fader", "Turns scrolling on or off for all of them. Up is on."),
    )),
    ("Special buttons", (
        ("Clip Stop", "Switches to the Default Layer. Press it again to go back."),
        ("Solo", "While it's lit, Pads that launch apps open another window if the app is already open. Press it "
         "again to go back to bringing it to the front."),
        ("Stop All Clips: MIDI Mode", "Leaves the controller to music software. Its light stays on, the Pads go dark, "
         "and nothing does anything in Lampboard until you press it again."),
        ("Shift", "Opens this Editor, or brings it to the front, from any app."),
    )),
    ("Terminal commands", (
        ("lampboard start, stop, restart", "Controls the Daemon. Restart it after an update."),
        ("lampboard status", "Says how it's doing."),
        ("lampboard doctor", "Checks everything, from the controller's plug to its lights, and says how to fix it."),
        ("lampboard reset", "Starts over with the defaults, the same as the button in Settings."),
        ("lampboard reload", "Reads your files again, after you edit them by hand."),
    )),
    ("If something's wrong", (
        ("Look at the light at the top", "Green is good. Amber and red come with a reason. Hover over it to see "
         "them all."),
        ("The Pads don't light up or don't work", "Run lampboard doctor in a terminal and answer its questions. If "
         "the Pads stay dark, unplug the controller and plug it in again."),
        ("You want your old setup back", "Every save keeps a backup. They're in the backups folder, next to your "
         "setup's files. Settings shows where that is, under Files."),
        ("The logs", "They say what went wrong and when. The button below opens them."),
    )),
)  # fmt: skip


class HelpWindow(QDialog):
    """Lists the topics on the left and shows one on the right. The main window stays usable next to it."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Lampboard Help")
        self.resize(820, 560)
        self.topics = QListWidget()
        self.topics.addItems([title for title, _ in TOPICS])
        self.topics.setFixedWidth(210)
        self.logs_button = button("Logs\u2026", lambda: None)
        self.pages = QStackedWidget()
        for title, entries in TOPICS:
            self.pages.addWidget(_page(title, entries))
        self.topics.currentRowChanged.connect(self.pages.setCurrentIndex)
        self.topics.setCurrentRow(0)
        both = QHBoxLayout()
        both.setSpacing(16)
        both.addWidget(self.topics)
        both.addWidget(self.pages, 1)
        column = QVBoxLayout(self)
        column.setContentsMargins(18, 18, 18, 18)
        column.setSpacing(12)
        column.addLayout(both, 1)
        version = words(f"Lampboard {VERSION}", "quiet")
        column.addWidget(row(version, self.logs_button, button("Close", self.close), stretch=0))


def _page(title: str, entries: Sequence[tuple[str, str]]) -> QScrollArea:
    body = QWidget()
    column = QVBoxLayout(body)
    column.setContentsMargins(4, 0, 12, 0)
    column.setSpacing(4)
    column.addWidget(words(title, "title"))
    for name, text in entries:
        column.addSpacing(12)
        column.addWidget(words(name, "brand", selectable=True))
        column.addWidget(words(text, selectable=True))
    column.addStretch(1)
    out = QScrollArea()
    out.setWidgetResizable(True)
    out.setFrameShape(QFrame.Shape.NoFrame)
    fit(out, body)
    return out
