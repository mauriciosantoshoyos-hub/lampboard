"""The Mapping panel: what one Control does, and its color."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QCompleter,
    QFileDialog,
    QFrame,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSlider,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from .keyboard import Keyboard
from .layout import Color, Control
from .model import FADER_TYPES, FROM_DEFAULT, PRESS_TYPES, RANGE, TO_COMMAND, Action, Mapping_
from .outputs import Output, find_saved
from .recorder import Recorder
from .rows import shade, split
from .widgets import button, fit, labelled, row, swatches, words

TITLES: Mapping[str, str] = {
    "launch_app": "Launch App", "send_shortcut": "Send Shortcut", "open_url": "Open URL", "open_file": "Open File",
    "run_command": "Run Command", "media_control": "Media Control", "lock_screen": "Lock Screen",
    "shut_down": "Shut Down", "reboot": "Reboot", "show_layer": "Show Layer", "close_window": "Close Window",
    "volume": "Volume", "scroll": "Scroll", "range": "Range", "nothing": "Nothing",
    FROM_DEFAULT: "Same as the Default Layer",
}  # fmt: skip
MEDIA: Mapping[str, str] = {"play_pause": "Play/Pause", "next": "Next", "previous": "Previous"}
NEEDS: Mapping[str, tuple[str, str]] = {
    "launch_app": ("app", "an app"), "send_shortcut": ("keys", "a shortcut"), "open_url": ("url", "a link"),
    "open_file": ("path", "a file or folder"), "run_command": ("command", "a command"),
    "media_control": ("media", "a control"), "show_layer": ("layer", "a layer"),
}  # fmt: skip
"""The field each Action Type can't do without, and what to call it."""

FEEL = (("dead_zone", "Dead zone", 2, 50, 13), ("max_speed", "Max speed", 2, 100, 40))
"""What can be set for a Volume or a Scroll: the field, its title, and the lowest, highest and usual value."""

DEFAULT_OUTPUT = "Default output"

HINTS: Mapping[str, str] = {
    "shut_down": "Asks first: a window says \u201cPress again to shut down\u201d.",
    "reboot": "Asks first: a window says \u201cPress again to reboot\u201d.",
    "volume": "Works like a joystick. Push up to raise the volume and down to lower it. The further you push, "
    "the faster it goes.\n\n"
    "Output: Default output is whichever one your computer is using. If you pick one that isn't connected, the Fader "
    "does nothing until it's back.\n\n"
    "Dead zone: how far from the middle you can move it before anything happens.\n\n"
    "Max speed: how fast the volume changes when it's all the way up or down.",
    "scroll": "Works like a joystick. Push up or down to scroll. The further you push, the faster it goes.\n\n"
    "Dead zone: how far from the middle you can move it before anything happens.\n\n"
    "Max speed: how fast it scrolls when it's all the way up or down. One step is one click of a mouse wheel.",
    "range": "Turns where the Fader is into a number: Min at the bottom, Max at the top. The Fader has 128 "
    "positions, so a bigger range skips some numbers.",
    "nothing": "Does nothing. On an app's layer, this stops what it does on the Default Layer.",
    "show_layer": "Shows another layer's Pads, whatever window is in front. Press it again, or Clip Stop, to go back.",
    "close_window": "Closes the window in front, the same as its close button. An app with unsaved work can still ask "
    "first. It can't be tested here, because the window in front is this one.",
    "run_command": "Runs in your home folder and stops after 30 seconds. For a program that keeps running, "
    "use Launch App.",
}

RANGE_HINTS: Mapping[str, str] = {
    "": "In an app, click the box you want and select what's in it. Moving the Fader types the number there, and "
    "leaves it selected so that the next one takes its place. Many apps use it once you press Enter.\n\n"
    "Blender's colors go from 0 to 1, so set Max to 1 and Decimals to 3 for those.",
    TO_COMMAND: "{value} in the command becomes the number, such as: brightnessctl set {value}%",
}
"""What to know about each place a Range can send its number."""


@dataclass(frozen=True, slots=True)
class Choices:
    """What the drop-downs offer. apps is None before the first Scan."""

    apps: Sequence[tuple[str, str]] | None
    shortcuts: Sequence[tuple[str, str]]
    palette: Sequence[Color]
    keyboard: Keyboard
    mac: bool
    layers: Sequence[tuple[str, str]] = ()
    outputs: Sequence[Output] = ()


@dataclass(frozen=True, slots=True)
class Subject:
    """The Control being edited.

    mapping is its own Mapping on this Layer, and below is the Default Layer's, if that's what runs now. locked is why
    it can't be edited, or "".
    """

    control: Control
    place: str
    layer_title: str
    title: str
    mapping: Mapping_ | None = None
    below: Mapping_ | None = None
    app_layer: bool = False
    color_now: str = ""
    note: str = ""
    bad: bool = False
    locked: str = ""
    offer_layer: bool | None = None
    """Whether the box for adding a layer for the app is ticked, or None for no box."""


def missing_part(action: Action | None) -> str:
    """Return what's missing before an Action can be tested or saved, such as "a command", or ""."""
    if action is None:
        return "an action"
    kind = "run_command" if action.type == "range" and action.send_to == TO_COMMAND else action.type
    field, name = NEEDS.get(kind, ("", ""))
    return name if field and not getattr(action, field).strip() else ""


class MappingPanel(QFrame):
    """Edits one Control. Every change is reported at once, and nothing is saved until Save."""

    changed = Signal(object)
    save_clicked = Signal()
    cancel_clicked = Signal()
    test_clicked = Signal()
    scan_wanted = Signal()
    off_wanted = Signal()
    default_wanted = Signal()
    layer_wanted = Signal(bool)

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("panel")
        self._scroll = QScrollArea()
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QFrame.Shape.NoFrame)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(4, 4, 4, 4)
        outer.addWidget(self._scroll)
        self._subject: Subject | None = None
        self._choices: Choices | None = None
        self._draft: Mapping_ | None = None
        self._can_test = True
        self.recorder: Recorder | None = None
        self._record_next = False  # start recording as soon as the shortcut's fields are there
        self.type_box = QComboBox()
        self.save_button = QPushButton()
        self.cancel_button = QPushButton()
        self.test_button = QPushButton()
        self.message = words("", "quiet")

    def show_subject(self, subject: Subject, choices: Choices, *, dirty: bool, can_test: bool) -> None:
        """Show a Control from scratch."""
        self._subject, self._choices, self._can_test = subject, choices, can_test
        self._draft = subject.mapping
        body = QWidget()
        body.setObjectName("panelBody")
        column = QVBoxLayout(body)
        column.setContentsMargins(18, 16, 18, 16)
        column.setSpacing(14)
        column.addWidget(words(f"{subject.layer_title} \u00b7 {subject.place}", "quiet"))
        column.addWidget(words(subject.title or "Not set", "title"))
        self.recorder = None
        self._start_over()
        if subject.note or subject.locked:
            note = words(subject.locked or subject.note, "note")
            note.setProperty("bad", subject.bad)
            column.addWidget(note)
        if not subject.locked:
            self._add_editor(column, subject, choices, dirty)
        column.addWidget(self._line())
        column.addWidget(
            words(
                "Click a control here, or press the real one, to select it. Drag one to move it, or to swap two.",
                "quiet",
            )
        )
        column.addStretch(1)
        fit(self._scroll, body)

    def show_text(self, title: str, text: str) -> None:
        """Show a title and a note, for a Control that can't be mapped."""
        body = QWidget()
        body.setObjectName("panelBody")
        column = QVBoxLayout(body)
        column.setContentsMargins(18, 16, 18, 16)
        column.setSpacing(14)
        column.addWidget(words(title, "title"))
        column.addWidget(words(text, "note"))
        column.addStretch(1)
        self._subject, self.recorder = None, None
        self._start_over()
        fit(self._scroll, body)

    def _start_over(self) -> None:
        """Replace the widgets that Qt deletes along with the old contents, so they can always be used."""
        self.message = words("", "quiet")
        self.save_button, self.cancel_button, self.test_button = QPushButton(), QPushButton(), QPushButton()

    def set_dirty(self, dirty: bool) -> None:
        """Say whether there's anything to save."""
        self.save_button.setText("Save" if dirty else "Saved")
        self.save_button.setEnabled(dirty)
        self.cancel_button.setEnabled(dirty)

    def set_can_test(self, can: bool) -> None:
        """Turn the Test button on or off, such as when the Daemon goes away."""
        self._can_test = can
        fader = self._subject is not None and self._subject.control.kind == "fader"
        closes = self.action is not None and self.action.type == "close_window"
        self.test_button.setEnabled(can and not fader and not closes)

    def say(self, text: str) -> None:
        """Show how a save or a test went."""
        self.message.setText(text)

    @property
    def action(self) -> Action | None:
        """The Action as it stands in the panel, unsaved edits included, or the Default Layer's if that's what runs."""
        below = self._subject.below if self._subject else None
        shown = below if self._draft is None or self._draft.action.type == FROM_DEFAULT else self._draft
        return shown.action if shown else None

    def _line(self) -> QWidget:
        line = QFrame()
        line.setObjectName("rule")
        line.setFixedHeight(1)
        line.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        return line

    def _add_editor(self, column: QVBoxLayout, subject: Subject, choices: Choices, dirty: bool) -> None:
        self.type_box = QComboBox()
        action = self._draft.action if self._draft else None
        types: Sequence[str] = FADER_TYPES if subject.control.kind == "fader" else PRESS_TYPES
        pad = subject.control.kind == "pad"
        through = subject.app_layer and (not pad or (subject.below is not None and action is None))
        if pad and subject.app_layer:  # Not set does the same there as Nothing, so that's only offered if it's picked
            types = [kind for kind in types if kind != "nothing" or (action and action.type == kind)]
            types = types if through else [FROM_DEFAULT, *types]
        self.type_box.addItem(TITLES[FROM_DEFAULT] if through else "Not set", "")
        for kind in types:
            self.type_box.addItem(TITLES[kind], kind)
        self.type_box.setCurrentIndex(self.type_box.findData(action.type if action else ""))
        self.type_box.activated.connect(self._pick_type)
        column.addWidget(labelled("Action Type", self.type_box))
        if subject.below:
            off = [] if action else [button("Turn It Off Here", self.off_wanted.emit)]
            column.addWidget(row(*off, button("Edit on Default Layer", self.default_wanted.emit)))
        if subject.control.kind != "fader" and (action is None or action.type == "run_command"):
            record = button("Record a Shortcut", self._record_new, tip="Press the keys this should send")
            column.addWidget(row(record, words("to have it send keys.", "quiet"), stretch=1))
        if action:
            for widget in self._fields(action, choices):
                column.addWidget(widget)
            if subject.offer_layer is not None:
                box = QCheckBox("Also add a layer for this app")
                box.setToolTip("A layer is the app's own set of Pads. It shows while that app is in front.")
                box.setChecked(subject.offer_layer)
                box.toggled.connect(self.layer_wanted.emit)
                column.addWidget(box)
            if hint := HINTS.get(action.type):
                column.addWidget(words(hint, "note"))
            if pad and action.type not in ("nothing", FROM_DEFAULT):
                column.addWidget(self._colors(subject, choices))
        self.test_button = button("Test", self.test_clicked.emit)
        self.save_button = button("Save", self.save_clicked.emit, "primary")
        self.cancel_button = button("Cancel", self.cancel_clicked.emit, tip="Undo every change since the last save")
        column.addWidget(row(self.test_button, self.cancel_button, self.save_button, stretch=2, gap=10))
        column.addWidget(self.message)
        self.set_dirty(dirty)
        self.set_can_test(self._can_test)

    def _fields(self, action: Action, choices: Choices) -> list[QWidget]:
        match action.type:
            case "launch_app":
                return self._app_field(action, choices)
            case "send_shortcut":
                return self._shortcut_field(action, choices)
            case "open_url":
                return [labelled("Link", self._text(action.url, "https://", lambda t: self._edit(url=t)))]
            case "open_file":
                field = self._text(action.path, "~/notes or /full/path", lambda t: self._edit(path=t))
                browse = row(
                    button("Choose File\u2026", lambda: self._browse(field, folder=False)),
                    button("Choose Folder\u2026", lambda: self._browse(field, folder=True)),
                )
                return [labelled("File or folder", field), browse]
            case "run_command":
                return [
                    labelled("Command", self._text(action.command, "", lambda t: self._edit(command=t))),
                    labelled("Name on the Pad", self._text(action.name, "Optional", lambda t: self._edit(name=t))),
                ]
            case "show_layer":
                layers = QComboBox()
                for name, title in choices.layers:
                    layers.addItem(title, name)
                layers.setCurrentIndex(layers.findData(action.layer))
                layers.setPlaceholderText(
                    "Pick a layer. + App Layer makes new ones"
                    if choices.layers
                    else "Make a layer first, with + App Layer"
                )
                layers.activated.connect(lambda i: self._edit(layer=layers.itemData(i)))
                return [labelled("Layer", layers)]
            case "volume":
                return [*self._output_field(action, choices), *self._feel_fields(action)]
            case "scroll":
                return self._feel_fields(action)
            case "range":
                return self._range_fields(action)
            case "media_control":
                box = QComboBox()
                for value, title in MEDIA.items():
                    box.addItem(title, value)
                box.setCurrentIndex(box.findData(action.media))
                box.activated.connect(lambda i: self._edit(media=box.itemData(i)))
                return [labelled("Control", box)]
        return []

    def _text(self, value: str, hint: str, change: Callable[[str], None]) -> QLineEdit:
        field = QLineEdit(value)
        field.setPlaceholderText(hint)
        field.textEdited.connect(change)
        return field

    def _output_field(self, action: Action, choices: Choices) -> list[QWidget]:
        """Return the list of audio outputs. A saved one stays in it while it isn't connected."""
        if choices.mac:
            return []
        box = QComboBox()
        box.addItem(DEFAULT_OUTPUT, None)
        for output in choices.outputs:
            box.addItem(output.name, output)
        now = find_saved(action.device, choices.outputs) if action.device else None
        if now:
            box.setCurrentIndex(1 + choices.outputs.index(now))
        elif action.device:
            box.addItem(f"{action.name or action.device} (not connected)", Output(action.device, action.name))
            box.setCurrentIndex(box.count() - 1)

        def pick(i: int) -> None:
            chosen = box.itemData(i) or Output("", "")
            self._edit(device=chosen.id, name=chosen.name)

        box.activated.connect(pick)
        return [labelled("Output", box)]

    def _feel_fields(self, action: Action) -> list[QWidget]:
        """Return a slider and a number for each thing that can be set. The usual value isn't saved."""
        out: list[QWidget] = []
        speed = " % a second" if action.type == "volume" else " steps a second"
        for name, title, low, high, usual in FEEL:
            number, slider = QSpinBox(), QSlider(Qt.Orientation.Horizontal)
            for each in (number, slider):
                each.setRange(low, high)
                each.setValue(getattr(action, name) or usual)
                each.setAccessibleName(title)
            number.setPrefix("\u00b1 " if name == "dead_zone" else "")
            number.setSuffix(" %" if name == "dead_zone" else speed)
            number.setButtonSymbols(QSpinBox.ButtonSymbols.NoButtons)
            slider.valueChanged.connect(number.setValue)
            number.valueChanged.connect(slider.setValue)
            number.valueChanged.connect(
                lambda value, name=name, usual=usual: self._edit(**{name: 0 if value == usual else value})
            )
            line = row(slider, number, stretch=0)
            out.append(labelled(title, line))
        return out

    def _range_fields(self, action: Action) -> list[QWidget]:
        """Return the two numbers, and where they go."""

        def number(title: str, name: str, value: int, low: int = -1_000_000, high: int = 1_000_000) -> QWidget:
            box = QSpinBox()
            box.setRange(low, high)
            box.setValue(value)
            box.setButtonSymbols(QSpinBox.ButtonSymbols.NoButtons)
            box.setAccessibleName(title)
            box.valueChanged.connect(lambda n: self._edit(**{name: n}))
            return labelled(title, box)

        to = QComboBox()
        to.addItem("The box you clicked in an app", "")
        to.addItem("A command", TO_COMMAND)
        to.setCurrentIndex(to.findData(action.send_to))
        command = labelled("Command", self._text(action.command, "", lambda t: self._edit(command=t)))
        how = words("", "quiet")

        def show(where: str) -> None:
            command.setVisible(where == TO_COMMAND)
            how.setText(RANGE_HINTS[where])

        def pick(i: int) -> None:
            show(to.itemData(i))
            self._edit(send_to=to.itemData(i), **({} if to.itemData(i) else {"command": ""}))

        to.activated.connect(pick)
        show(action.send_to)
        numbers = row(
            number("Min", "min", action.min),
            number("Max", "max", action.max),
            number("Decimals", "decimals", action.decimals, 0, 4),
        )
        return [numbers, labelled("Send it to", to), command, how]

    def _browse(self, field: QLineEdit, *, folder: bool) -> None:
        if folder:
            path = QFileDialog.getExistingDirectory(self, "Choose a folder")
        else:
            path = QFileDialog.getOpenFileName(self, "Choose a file")[0]
        if path:
            field.setText(path)
            self._edit(path=path)

    def _app_field(self, action: Action, choices: Choices) -> list[QWidget]:
        box = QComboBox()
        box.setEditable(True)
        box.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        for app_id, name in choices.apps or ():
            box.addItem(name, app_id)
        at = box.findData(action.app)
        box.setCurrentIndex(at)
        if at < 0:
            box.setEditText(action.app)
        editor = box.lineEdit()
        if editor:
            kind = "a bundle ID" if choices.mac else "a desktop ID, such as firefox.desktop"
            editor.setPlaceholderText(f"Pick an app, or type {kind}")
            editor.textEdited.connect(lambda t: self._edit(app=_app_from_text(box, t)))
        completer = box.completer()
        if completer:
            completer.setCompletionMode(QCompleter.CompletionMode.PopupCompletion)
            completer.setFilterMode(Qt.MatchFlag.MatchContains)
            completer.activated.connect(lambda: self._edit(app=_app_from_text(box, box.currentText())))
        box.activated.connect(lambda i: self._edit(app=box.itemData(i)))
        out = [labelled("App", box)]
        if choices.apps is None:
            out.append(
                row(button("Scan System", self.scan_wanted.emit), words("to list your apps.", "quiet"), stretch=1)
            )
        note = "If it's already open, it comes to the front. While Solo is lit, another window opens instead."
        return [*out, words(note, "quiet")]

    def _shortcut_field(self, action: Action, choices: Choices) -> list[QWidget]:
        box = QComboBox()
        box.addItem("Recorded keys", None)
        for name, keys in choices.shortcuts:
            box.addItem(name, (name, keys))
        at = next((i for i in range(1, box.count()) if box.itemData(i)[0] == action.name), 0)
        if action.name and not at:
            box.addItem(action.name, (action.name, action.keys))
            at = box.count() - 1
        box.setCurrentIndex(at)
        recorder = Recorder(choices.keyboard, choices.mac, action.keys)
        self.recorder = recorder
        record = button("Record", lambda: recorder.stop() if recorder.recording else begin())
        # Without this, clicking Done would take focus, which stops the recording, and then start another.
        record.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        clear = button("Clear", lambda: finish(""))
        clear.setFocusPolicy(Qt.FocusPolicy.NoFocus)

        def show(recording: bool) -> None:
            record.setText("Done" if recording else "Record")
            record.setProperty("recording", recording)
            record.style().polish(record)

        def begin() -> None:
            box.setCurrentIndex(0)
            self._edit(name="", keys="")
            recorder.start()
            show(True)

        def finish(keys: str) -> None:
            recorder.setText(keys)
            box.setCurrentIndex(0)
            if recorder.recording:
                recorder.start()
            self._edit(name="", keys=keys)

        def pick(i: int) -> None:
            picked = box.itemData(i)
            if picked:
                recorder.setText(picked[1])
                self._edit(name=picked[0], keys=picked[1])
            else:
                self._edit(name="")

        box.activated.connect(pick)
        recorder.recorded.connect(lambda keys: self._edit(name="", keys=keys))
        recorder.stopped.connect(lambda: show(False))
        if self._record_next:
            self._record_next = False
            QTimer.singleShot(0, recorder, begin)  # it needs to be on screen to take the keyboard
        out = [labelled("Shortcut", box), labelled("Keys", recorder), row(record, clear)]
        if choices.apps is None and not choices.mac:
            out.append(
                row(
                    button("Scan System", self.scan_wanted.emit), words("to add your i3 shortcuts.", "quiet"), stretch=1
                )
            )
        return out

    def _colors(self, subject: Subject, choices: Choices) -> QWidget:
        own = bool(subject.mapping and subject.mapping.color)
        out = QWidget()
        column = QVBoxLayout(out)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(8)
        kind = " (its own)" if own else " (the app's color)"
        column.addWidget(words("Pad color" + (kind if subject.app_layer and subject.mapping else ""), "soft"))
        name, step = split(subject.color_now)
        column.addWidget(swatches([(c.name, c.rgb) for c in choices.palette], name, self._pick_color))
        base = next((c for c in choices.palette if c.name == name), None)
        if base:
            column.addWidget(words("Shade, from strong to pale", "soft"))
            shades = [(shade(name, n), rgb) for n, rgb in enumerate(base.shades, 1)]
            column.addWidget(swatches(shades, shade(name, step), self._pick_color, columns=len(shades)))
        if subject.app_layer and own:
            column.addWidget(row(button("Use app color", lambda: self._pick_color(""))))
        launches = self.action is not None and self.action.type == "launch_app" and not subject.app_layer
        hint = (
            "This is also the app's color: the Pads on its layer start in it."
            if launches
            else "Red isn't offered, because red means something's wrong."
        )
        column.addWidget(words(hint, "quiet"))
        return out

    def _pick_type(self, index: int) -> None:
        self._use_type(self.type_box.itemData(index))

    def _record_new(self) -> None:
        """Turn this into a Send Shortcut, and start recording without another click."""
        self._record_next = True
        self._use_type("send_shortcut")

    def _use_type(self, kind: str) -> None:
        if self._subject is None or kind == (self._draft.action.type if self._draft else ""):
            return
        if not kind:
            self._draft = None
        elif self._subject.below and self._subject.below.action.type == kind:
            self._draft = replace(self._subject.below, color="")  # start from what it does now
        else:
            media = "play_pause" if kind == "media_control" else ""
            color = self._draft.color if self._draft and self._subject.mapping else ""
            if not color and self._subject.control.kind == "pad" and not self._subject.app_layer and kind != "nothing":
                color = "white"
            if kind == FROM_DEFAULT:
                color = ""
            self._draft = Mapping_(
                self._subject.control.id, Action(kind, media=media, max=RANGE[1] if kind == "range" else 0), color
            )
        self._report()

    def _pick_color(self, name: str) -> None:
        if self._draft:
            self._draft = replace(self._draft, color=name)
            self._report()

    def _edit(self, **fields: str | int) -> None:
        if self._draft:
            action = replace(self._draft.action, **fields)  # type: ignore[arg-type]  # the names are ours
            self._draft = replace(self._draft, action=action)
            self._report()

    def _report(self) -> None:
        self.changed.emit(self._draft)


def _app_from_text(box: QComboBox, text: str) -> str:
    """Return the App ID for what's typed: a listed app's name, or the text itself as an ID."""
    at = box.findText(text, Qt.MatchFlag.MatchFixedString)
    return str(box.itemData(at)) if at >= 0 else text.strip()
