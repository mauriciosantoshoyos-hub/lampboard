"""The record field: press keys, and it writes them down as a key sequence."""

from __future__ import annotations

from PySide6.QtCore import QEvent, Qt, Signal
from PySide6.QtGui import QFocusEvent, QKeyEvent
from PySide6.QtWidgets import QLineEdit

from .keyboard import MODIFIER_KEYS, Keyboard, combo_from_press
from .keys import Combo, format_sequence

_NAMED = {
    Qt.Key.Key_Return: "Return", Qt.Key.Key_Enter: "KP_Enter", Qt.Key.Key_Tab: "Tab", Qt.Key.Key_Backtab: "Tab",
    Qt.Key.Key_Escape: "Escape", Qt.Key.Key_Backspace: "BackSpace", Qt.Key.Key_Delete: "Delete",
    Qt.Key.Key_Insert: "Insert", Qt.Key.Key_Home: "Home", Qt.Key.Key_End: "End", Qt.Key.Key_PageUp: "Prior",
    Qt.Key.Key_PageDown: "Next", Qt.Key.Key_Left: "Left", Qt.Key.Key_Right: "Right", Qt.Key.Key_Up: "Up",
    Qt.Key.Key_Down: "Down", Qt.Key.Key_Space: "space", Qt.Key.Key_Print: "Print", Qt.Key.Key_Control: "Control_L",
    Qt.Key.Key_Shift: "Shift_L", Qt.Key.Key_Alt: "Alt_L", Qt.Key.Key_Meta: "Super_L",
    Qt.Key.Key_Super_L: "Super_L", Qt.Key.Key_Super_R: "Super_R",
}  # fmt: skip

LETTERS = {
    "Control_L": "C", "Control_R": "C", "Alt_L": "M", "Alt_R": "M", "Meta_L": "M", "Meta_R": "M",
    "Shift_L": "S", "Shift_R": "S", "Super_L": "s", "Super_R": "s",
}  # fmt: skip
"""How each modifier key is written in a combo."""


def key_name(event: QKeyEvent, keyboard: Keyboard, mac: bool) -> str:
    """Return the key that was pressed, without Shift, or "" if it can't be named."""
    named = _NAMED.get(Qt.Key(event.key()), "") if event.key() in _NAMED else ""
    if named in MODIFIER_KEYS:
        return named
    if mac:
        return f"mac:0x{event.nativeVirtualKey():02X}"
    if keyboard.plain and (found := keyboard.plain.get(event.nativeScanCode())):
        return found
    if named:
        return named
    if Qt.Key.Key_F1 <= event.key() <= Qt.Key.Key_F35:
        return f"F{event.key() - Qt.Key.Key_F1 + 1}"
    if Qt.Key.Key_A <= event.key() <= Qt.Key.Key_Z or Qt.Key.Key_0 <= event.key() <= Qt.Key.Key_9:
        return chr(event.key()).lower()
    return ""


def held_modifiers(event: QKeyEvent, mac: bool) -> frozenset[str]:
    """Return the modifiers that are down. Qt swaps Control and Command on the Mac."""
    control, command = ("s", "C") if mac else ("C", "s")
    state = event.modifiers()
    pairs = (
        (Qt.KeyboardModifier.ControlModifier, control), (Qt.KeyboardModifier.MetaModifier, command),
        (Qt.KeyboardModifier.AltModifier, "M"), (Qt.KeyboardModifier.ShiftModifier, "S"),
    )  # fmt: skip
    return frozenset(letter for flag, letter in pairs if state & flag)


class Recorder(QLineEdit):
    """A field that shows a key sequence. While recording, every key goes into it, Tab and Escape included.

    A combo can be pressed as usual, or one key at a time: a modifier that's pressed and let go waits for the next key.
    """

    recorded = Signal(str)
    stopped = Signal()

    def __init__(self, keyboard: Keyboard, mac: bool, text: str = "") -> None:
        super().__init__(text)
        self._keyboard, self._mac = keyboard, mac
        self._combos: tuple[Combo, ...] = ()
        self._alone = ""  # a modifier that's down with nothing pressed since
        self._waiting: tuple[str, ...] = ()  # modifiers that were pressed and let go, for the next key
        self.recording = False
        self.setReadOnly(True)
        self.setPlaceholderText("Pick a shortcut, or record your own")

    def start(self) -> None:
        """Begin a new recording."""
        self.recording, self._combos, self._alone, self._waiting = True, (), "", ()
        self.setText("")
        self.setPlaceholderText("Press keys together, or one at a time")
        self.setFocus()
        self.grabKeyboard()  # so the window manager can't act on a combo that's being recorded

    def stop(self) -> None:
        """Finish recording."""
        if self.recording:
            self.recording = False
            self.releaseKeyboard()
            waiting, self._waiting = self._waiting, ()
            for name in waiting:  # no key came after them, so they're meant by themselves
                self._add(Combo(frozenset(), name))
            self.stopped.emit()

    def event(self, event: QEvent) -> bool:
        """Take every key while recording, before Qt uses it for moving focus or for shortcuts."""
        if self.recording and isinstance(event, QKeyEvent):
            if event.type() == QEvent.Type.KeyPress:
                self._down(event)
            elif event.type() == QEvent.Type.KeyRelease:
                self._up(event)
            event.accept()
            return True
        return super().event(event)

    def focusOutEvent(self, event: QFocusEvent) -> None:
        """Stop when focus goes elsewhere, so keys never land here by surprise."""
        self.stop()
        super().focusOutEvent(event)

    def _down(self, event: QKeyEvent) -> None:
        name = key_name(event, self._keyboard, self._mac)
        if event.isAutoRepeat() or not name:
            return
        waiting = frozenset(LETTERS[each] for each in self._waiting)
        combo = combo_from_press(name, held_modifiers(event, self._mac) | waiting)
        self._alone = name if combo is None else ""
        if combo:
            self._waiting = ()
            self._add(combo)

    def _up(self, event: QKeyEvent) -> None:
        name = key_name(event, self._keyboard, self._mac)
        if name and name == self._alone and not event.isAutoRepeat():
            self._alone = ""
            if name in LETTERS:
                self._waiting = tuple(dict.fromkeys((*self._waiting, name)))
                self._show()
            else:
                self._add(Combo(frozenset(), name))

    def _show(self) -> None:
        letters = frozenset(LETTERS[each] for each in self._waiting)
        ahead = [format_sequence((Combo(letters, "x"),)).removesuffix("x") + "\u2026"] if letters else []
        self.setText(" ".join([format_sequence(self._combos), *ahead]).strip())

    def _add(self, combo: Combo) -> None:
        self._combos = (*self._combos, combo)
        self._show()
        self.recorded.emit(format_sequence(self._combos))
