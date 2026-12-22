"""The Settings Panel: everything app-wide. Nothing is written until Save, except the theme."""

from __future__ import annotations

import os
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from functools import partial
from pathlib import Path

from PySide6.QtCore import Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QGuiApplication
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFrame,
    QGridLayout,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from .keys import format_sequence, parse_sequence
from .model import LogSettings, Override, Settings, Translations
from .profiles import merged
from .widgets import Section, button, copyable, fit, labelled, row, words

SPINS: Mapping[str, tuple[str, int, int, str]] = {
    "max_file_mb": ("Max log file size", 1, 100, " MB"),
    "keep_days": ("Keep old logs for", 1, 365, " days"),
    "max_backups": ("Most old logs per program", 0, 100, ""),
    "max_folder_mb": ("Max log folder size", 4, 10240, " MB"),
}
SYSTEM_ROW_FIRST = ("Copy", "Cut", "Paste", "Undo", "Redo")


@dataclass(frozen=True, slots=True)
class Facts:
    """What the panel shows besides the settings themselves."""

    socket: Path
    config: Path
    logs: Path
    starts_at_login: bool
    login_note: str
    login_line: str
    setup: str
    login_fixed: bool
    lock_detection: bool | None
    theme: str
    apps: Sequence[tuple[str, str]]
    shortcuts: Sequence[str]
    built_in: Translations
    keysyms: Mapping[str, int]
    read_only: str = ""


def shown_keys(app: str, name: str, mine: Translations, built_in: Translations) -> str:
    """Return what a Translation field shows: your override, the built-in one, or nothing."""
    found = mine.get(app, {}).get(name) or built_in.get(app, {}).get(name)
    return "" if found is None else as_text(found)


def as_text(o: Override) -> str:
    """Return a Translation the way it's typed."""
    return "Unavailable" if o.unavailable else "Default" if o.use_default else o.keys


def log_problem(log: LogSettings) -> str:
    """Return what's wrong with the log settings together, or ""."""
    if log.max_folder_mb < 4 * log.max_file_mb:
        most = log.max_folder_mb // 4
        return (
            f"The log folder's limit is {log.max_folder_mb} MB, so a log file can be {most} MB at most. "
            "The folder has to hold at least 4 of them."
        )
    return ""


def folder_problem(folder: str) -> str:
    """Return why a log folder can't be used, or ""."""
    if not folder:
        return ""
    path = Path(folder)
    if not path.is_absolute():
        return "The log folder has to be a full path."
    try:
        path.mkdir(mode=0o700, parents=True, exist_ok=True)
    except OSError:
        return "The log folder can't be created there."
    return "" if os.access(path, os.W_OK | os.X_OK) else "The log folder can't be written to."


class SettingsPanel(QFrame):
    """Edits a copy of the settings and hands it over when Save is pressed."""

    save_clicked = Signal()
    cancel_clicked = Signal()
    dirty_changed = Signal(bool)
    theme_picked = Signal(str)
    setup_wanted = Signal()
    logs_wanted = Signal()
    export_wanted = Signal()
    import_wanted = Signal()
    reset_wanted = Signal()
    pdf_wanted = Signal()
    folds_changed = Signal()

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("panel")
        self._scroll = QScrollArea()
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QFrame.Shape.NoFrame)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(4, 4, 4, 4)
        outer.addWidget(self._scroll)
        self.saved = Settings()
        self.draft = Settings()
        self.login_line = ""
        self._facts: Facts | None = None
        self._app = ""
        self._all_shortcuts = False
        self.closed: frozenset[str] = frozenset()  # the titles of the sections that are folded away
        self._general = Section("General")
        self.save_button = QPushButton()
        self.cancel_button = QPushButton()
        self.message = words("", "quiet")
        self.notice_box = QCheckBox()
        self.keys_grid = QWidget()

    @property
    def dirty(self) -> bool:
        """Whether there are changes to save."""
        return self.draft != self.saved

    def show_settings(self, settings: Settings, facts: Facts) -> None:
        """Show the settings from scratch. Start at login shows what the system really has."""
        real = replace(settings, start_at_login=facts.starts_at_login)
        self.saved, self.draft, self._facts = real, real, facts
        body = QWidget()
        body.setObjectName("panelBody")
        column = QVBoxLayout(body)
        column.setContentsMargins(18, 16, 18, 16)
        column.setSpacing(14)
        column.addWidget(words("Settings", "title"))
        column.addWidget(row(button("Reset to Defaults\u2026", self.reset_wanted.emit)))
        column.addWidget(
            words("Starts over with ready-made Pads for your apps. It asks first, and keeps a backup.", "quiet")
        )
        column.addWidget(row(button("Save Layout as PDF\u2026", self.pdf_wanted.emit)))
        column.addWidget(words("One page per layer, to print and keep next to the controller.", "quiet"))
        if facts.read_only:
            column.addWidget(words(facts.read_only, "note"))
        editable = QWidget()
        inner = QVBoxLayout(editable)
        inner.setContentsMargins(0, 0, 0, 0)
        inner.setSpacing(14)
        self._add_general(inner, facts)
        self._add_translations(inner, facts)
        self._add_logs(inner, facts)
        editable.setEnabled(not facts.read_only)
        column.addWidget(editable)
        self.message = words("", "quiet", selectable=True)
        self.save_button = button("Saved", self.save_clicked.emit, "primary")
        self.save_button.setEnabled(False)
        self.cancel_button = button("Cancel", self.cancel_clicked.emit, tip="Undo every change since the last save")
        self.cancel_button.setEnabled(False)
        column.addWidget(row(self.cancel_button, self.save_button, stretch=1, gap=10))
        column.addWidget(self.message)
        self._add_rest(column, facts)
        column.addStretch(1)
        fit(self._scroll, body)

    def say(self, text: str) -> None:
        """Show how a save went."""
        self.message.setText(text)

    def focus_notice(self) -> None:
        """Bring the held-key reminder's switch into view and focus it."""
        self._general.fold(False)
        self._scroll.ensureWidgetVisible(self.notice_box)
        self.notice_box.setFocus(Qt.FocusReason.OtherFocusReason)

    def problem(self) -> str:
        """Return the first thing wrong with the edits, or ""."""
        bad = next(
            (
                f"{name} in {app}: \u201c{o.keys}\u201d isn't a key Lampboard knows. Write it like C-c or C-x C-s."
                for app, shortcuts in self.draft.translations.items()
                for name, o in shortcuts.items()
                if o.keys and self._facts and parse_sequence(self._facts.keysyms, o.keys) is None
            ),
            "",
        )
        return bad or log_problem(self.draft.log) or folder_problem(self.draft.log.folder)

    def _set(self, draft: Settings) -> None:
        before, self.draft = self.dirty, draft
        self.save_button.setText("Save" if self.dirty else "Saved")
        self.save_button.setEnabled(self.dirty)
        self.cancel_button.setEnabled(self.dirty)
        self.say("")
        if before != self.dirty:
            self.dirty_changed.emit(self.dirty)

    def _section(self, column: QVBoxLayout, title: str) -> Section:
        """Add a section, folded away if that's how it was left."""
        out = Section(title, closed=title in self.closed)
        out.folded.connect(partial(self._folded, title))
        column.addWidget(out)
        return out

    def _folded(self, title: str, closed: bool) -> None:
        self.closed = self.closed | {title} if closed else self.closed - {title}
        self.folds_changed.emit()

    def _add_general(self, column: QVBoxLayout, facts: Facts) -> None:
        self._general = self._section(column, "General")
        column = self._general.inside
        login = QCheckBox("Start at login")
        login.setChecked(self.draft.start_at_login)
        login.setEnabled(not facts.login_fixed)
        login.toggled.connect(lambda on: self._set(replace(self.draft, start_at_login=on)))
        column.addWidget(login)
        if facts.login_note:
            column.addWidget(words(facts.login_note, "quiet", selectable=True))
        if line := facts.login_line:
            column.addWidget(copyable(line, lambda: QGuiApplication.clipboard().setText(line)))
        self.notice_box = QCheckBox("Tell me when a held key blocks the controller")
        self.notice_box.setChecked(self.draft.held_key_notice)
        self.notice_box.toggled.connect(lambda on: self._set(replace(self.draft, held_key_notice=on)))
        column.addWidget(self.notice_box)
        debug = QCheckBox("Debug logging")
        debug.setChecked(self.draft.log.level == "debug")
        debug.toggled.connect(lambda on: self._log(level="debug" if on else "info"))
        column.addWidget(debug)

    def _log(self, **changes: object) -> None:
        self._set(replace(self.draft, log=replace(self.draft.log, **changes)))  # type: ignore[arg-type]  # names are ours

    def _add_translations(self, column: QVBoxLayout, facts: Facts) -> None:
        box = QComboBox()
        names = dict(facts.apps)
        listed = dict.fromkeys([*facts.built_in, *self.draft.translations, *names])
        for app in listed:
            box.addItem(names.get(app, app), app)
        self.keys_grid = QWidget()
        QGridLayout(self.keys_grid).setContentsMargins(0, 0, 0, 0)
        if self._app in listed:
            box.setCurrentIndex(box.findData(self._app))
        box.currentIndexChanged.connect(lambda i: self._show_app(str(box.itemData(i))))
        column = self._section(column, "Shortcut Translations").inside
        column.addWidget(labelled("App", box))
        column.addWidget(
            words(
                "The keys each app uses. Empty sends the usual keys, Unavailable turns the Pad off, and Default "
                "ignores the built-in translation.",
                "quiet",
            )
        )
        column.addWidget(self.keys_grid)
        if box.count():
            self._show_app(str(box.currentData()))

    def _show_app(self, app: str) -> None:
        """List an app's Shortcuts: the everyday ones, then any others that have a Translation."""
        self._app = app
        grid = self.keys_grid.layout()
        if self._facts is None or not isinstance(grid, QGridLayout):
            return
        while item := grid.takeAt(0):
            if widget := item.widget():
                widget.deleteLater()
        mine, built_in = self.draft.translations, self._facts.built_in
        used = [n for n in self._facts.shortcuts if n in mine.get(app, {}) or n in built_in.get(app, {})]
        rest = [n for n in self._facts.shortcuts if n not in used]
        names = tuple(dict.fromkeys((*SYSTEM_ROW_FIRST, *used, *(rest if self._all_shortcuts else ()))))
        for i, name in enumerate(names):
            field = QLineEdit(shown_keys(app, name, mine, built_in))
            field.setAccessibleName(f"{name} in this app")
            field.setPlaceholderText("the usual keys")
            field.textEdited.connect(lambda text, name=name: self._translate(app, name, text))
            grid.addWidget(words(name), i, 0)
            grid.addWidget(field, i, 1)
        if not self._all_shortcuts:
            grid.addWidget(button("Show every shortcut", lambda: self._show_all(app)), len(names), 1)
        grid.setColumnStretch(1, 1)
        grid.setColumnMinimumWidth(0, 88)

    def _show_all(self, app: str) -> None:
        self._all_shortcuts = True
        self._show_app(app)

    def _translate(self, app: str, name: str, text: str) -> None:
        facts = self._facts
        built_in = facts.built_in.get(app, {}).get(name) if facts else None
        if built_in and text.strip() == as_text(built_in):
            text = ""  # the same as the built-in one, so there's nothing to override
        elif built_in and not text.strip():
            text = "Default"
        combos = parse_sequence(facts.keysyms, text) if facts else None
        stored = format_sequence(combos) if combos else text
        self._set(replace(self.draft, translations=merged(self.draft.translations, app, name, stored)))

    def _add_logs(self, column: QVBoxLayout, facts: Facts) -> None:
        column = self._section(column, "Logs").inside
        grid = QWidget()
        lines = QGridLayout(grid)
        lines.setContentsMargins(0, 0, 0, 0)
        for i, (name, (title, low, high, unit)) in enumerate(SPINS.items()):
            spin = QSpinBox()
            spin.setRange(low, high)
            spin.setSuffix(unit)
            spin.setButtonSymbols(QSpinBox.ButtonSymbols.NoButtons)  # the style sheet draws them broken
            spin.setValue(getattr(self.draft.log, name))
            spin.setAccessibleName(title)
            spin.valueChanged.connect(lambda value, name=name: self._log(**{name: value}))
            lines.addWidget(words(title), i, 0)
            lines.addWidget(spin, i, 1)
        column.addWidget(grid)
        field = QLineEdit(self.draft.log.folder or str(facts.logs))

        def use(folder: str) -> None:
            field.setText(folder or str(facts.logs))
            self._log(folder="" if folder in ("", str(facts.logs)) else folder)

        field.textEdited.connect(lambda text: self._log(folder="" if text.strip() == str(facts.logs) else text.strip()))
        column.addWidget(labelled("Log folder", field))

        def pick() -> None:
            if path := QFileDialog.getExistingDirectory(self, "Choose a log folder"):
                use(path)

        choose = button("Choose\u2026", pick)
        column.addWidget(row(choose, button("Default", lambda: use(""))))
        column.addWidget(row(*self._path_buttons(lambda: field.text())))

    def _path_buttons(self, path: object) -> tuple[QPushButton, QPushButton]:
        def now() -> str:
            return str(path()) if callable(path) else str(path)

        return (
            button("Copy", lambda: QGuiApplication.clipboard().setText(now())),
            button("Open Folder", lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(now()))),
        )

    def _add_rest(self, column: QVBoxLayout, facts: Facts) -> None:
        theme = QComboBox()
        for title in ("System", "Light", "Dark"):
            theme.addItem(title, title.lower())
        theme.setCurrentIndex(max(theme.findData(facts.theme), 0))
        theme.activated.connect(lambda i: self.theme_picked.emit(theme.itemData(i)))
        self._section(column, "Appearance").inside.addWidget(labelled("Theme", theme))
        setup = self._section(column, "Your Setup").inside
        setup.addWidget(
            row(
                button("Export Profile\u2026", self.export_wanted.emit),
                button("Import Profile\u2026", self.import_wanted.emit),
            )
        )
        files = self._section(column, "Files").inside
        files.addWidget(
            words(
                f"Your Pads are in the {facts.setup} folder there, with a file for each app. After you change them by "
                "hand or add one, run lampboard reload.",
                "quiet",
            )
        )
        for title, path, folder in (
            ("Config folder", facts.config, facts.config),
            ("Socket", facts.socket, facts.socket.parent),
        ):
            field = QLineEdit(str(path))
            field.setReadOnly(True)
            files.addWidget(labelled(title, field))
            copy, _ = self._path_buttons(path)
            _, opener = self._path_buttons(folder)
            files.addWidget(row(copy, opener))
        trouble = self._section(column, "Troubleshooting").inside
        if facts.lock_detection is not None:
            good = "Lock detection works, as long as you lock with xss-lock -- lampboard-lock."
            bad = "Lock detection unavailable. Actions keep running while the screen is locked."
            trouble.addWidget(words(good if facts.lock_detection else bad, "quiet"))
        trouble.addWidget(
            row(
                button("Logs\u2026", self.logs_wanted.emit),
                button("Open First-Launch Setup again", self.setup_wanted.emit),
            )
        )
