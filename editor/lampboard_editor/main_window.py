"""The Editor's main window. It gathers what happens, calls the pure functions, and shows what they return."""

from __future__ import annotations

import json
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from functools import partial
from pathlib import Path

from PySide6.QtCore import QEvent, QObject, QPoint, QRunnable, Qt, QThreadPool, QTimer, QUrl, Signal
from PySide6.QtGui import QAction, QCloseEvent, QDesktopServices, QKeySequence, QShowEvent
from PySide6.QtWidgets import (
    QApplication,
    QFileDialog,
    QHBoxLayout,
    QMenu,
    QSizePolicy,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from . import (
    APP_ID_LINUX,
    APP_ID_MAC,
    PROTOCOL,
    VERSION,
    diagnostics,
    hotkeys,
    login,
    model,
    profiles,
    reset,
    rows,
    starter,
    subjects,
)
from .apps import AppFile
from .clipboard import Clip, ClipboardStrip, copy_row, with_row_pasted
from .controller_view import ControllerView
from .data import Shared
from .dialogs import AppPicker, Confirm
from .files import Failure, preflight, stamped_name, write_atomic
from .header import Header
from .help_window import HelpWindow
from .jsondoc import Node, text_of
from .layout import Control, describe, fixed_job
from .link_client import Link
from .logbook import Logbook
from .logs_panel import LogsPanel
from .mapping_panel import MappingPanel, Subject, missing_part
from .model import (
    BROKEN,
    DEFAULT,
    FROM_DEFAULT,
    MACOS,
    WINDOW_LAYERS,
    Action,
    Config,
    Layer,
    Mapping_,
    Profile,
    Rejected,
    Settings,
    Translations,
)
from .outputs import Output, find_outputs
from .printout import Page, pdf
from .row_panel import RowPanel
from .scan import ScanResult, summary
from .settings_panel import Facts, SettingsPanel
from .setup_screen import SetupScreen, Step, done_by_daemon, make_step, steps_for
from .status import Status, message, status
from .store import Missing, Problem, Store
from .store import Setup as SetupFiles
from .tabs import in_tab_order
from .theme import DARK, LIGHT, style_sheet
from .tools import LoginFacts, Tools, scan_system, window_layer
from .view_rules import Look, World, app_name, look, lookup
from .widgets import Notices, words

TEST_DELAY = 2


class _Job(QRunnable):
    """Runs work on another thread and hands the result over."""

    def __init__(self, work: Callable[[], object], hand_over: Callable[[object], None]) -> None:
        super().__init__()
        self._work, self._hand_over = work, hand_over

    def run(self) -> None:
        self._hand_over(self._work())


def sendable(layer: Layer, shared: Shared) -> Layer:
    """Return a Layer without the Mappings that aren't finished yet, so the Daemon can show the rest.

    Broken ones are red.
    """

    def finished(m: Mapping_) -> bool:
        first = Layer(DEFAULT, (m,))
        data = model.config_bytes(Config(shared.layout.id, (first,)))
        return isinstance(model.parse_config(data, "", shared.book), Config)

    red = tuple(replace(m, action=Action(BROKEN)) for m in layer.mappings if m.action.type == BROKEN)
    return replace(layer, mappings=(*(m for m in layer.mappings if m.action.type != BROKEN and finished(m)), *red))


class MainWindow(QWidget):
    """The Controller View with its tabs, the Mapping panel, and the Settings Panel."""

    # A worker thread emits this, and Qt delivers it to _deliver on the GUI thread.
    _finished = Signal(object, object)

    def __init__(self, tools: Tools) -> None:
        super().__init__()
        self.setWindowTitle(f"Lampboard {VERSION}")
        self.tools = tools
        self.store = Store(tools.places.config, tools.shared.book, tools.now, tools.shared.apps)
        self.files = SetupFiles(Config(tools.shared.layout.id))
        self.shared = tools.shared  # with what the setup's own files add
        self._file_notices: tuple[str, ...] = ()
        self._plain_rows = _read_rows(str(tools.options.value("plainRows", "")))
        self._plain_saved = self._plain_rows  # what Cancel goes back to
        self._stamp = self.store.stamp()
        self.log = Logbook(tools.places.logs, tools.now, self._log_state)
        self.link = Link(tools.places, self)
        self.keyboard = tools.keyboard()
        self.scan = self.store.load_scan()
        self.settings = Settings()
        self.saved = self._new_config()
        self.draft = self.saved
        self.layer = DEFAULT
        self.selected = "pad-1-1"
        self.read_only = False
        self.has_file = False
        self.login: LoginFacts | None = None
        self.outputs: tuple[Output, ...] = ()
        self.trouble: Mapping[str, str] = {}  # see hotkeys.py
        self.clip: Clip | None = None
        self._no_layer: frozenset[str] = frozenset()  # Controls whose app shouldn't get a Layer on the next save
        self._kept: frozenset[str] = frozenset()  # apps whose Layer stays though their Pad is gone
        self._reload_due = False
        self.setup: SetupScreen | None = None
        self.logs: LogsPanel | None = None
        self.others: QObject | None = None  # listens for a second Editor
        self._scanning = False
        self._mapping_on = False  # it was asked for
        self._mapping_seen = False  # the Daemon said it's on
        self._shown_blocked = False
        self._after: Callable[[], object] | None = None
        self._countdown = QTimer(self, interval=1000)
        self._left = 0
        self._testing = Action("nothing")
        self._build()
        self._connect()
        self._apply_theme(str(tools.options.value("theme", "system")))
        self.log.apply(self.settings.log)
        self.load()
        self._look_at_login()
        self._look_at_hotkeys()
        self._offer_macos()
        self.log.write("info", "editor.start", "The Editor started")

    # Building

    def _build(self) -> None:
        shared = self.shared
        self.view = ControllerView(shared.layout)
        self.panel = MappingPanel()
        self.settings_panel = SettingsPanel()
        closed = str(self.tools.options.value("closedSections", ""))
        self.settings_panel.closed = frozenset(closed.split("\n")) - {""}
        self.row_panel = RowPanel()
        self.notices = Notices()
        self.side = QStackedWidget()
        self.side.addWidget(self.panel)
        self.side.addWidget(self.settings_panel)
        self.side.addWidget(self.row_panel)
        self.side.setMinimumWidth(420)
        self.side.setMaximumWidth(560)
        self.side.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Expanding)
        self.mode = words("Mapping Mode: presses select", "mode")
        self.mode.setWordWrap(False)
        self.mode.hide()
        self.hint = words("", "quiet")
        self.clipboard = ClipboardStrip(shared.layout)

        self.header = Header()
        self.help = HelpWindow(self)
        self.start_button, self.pause_button = self.header.start_button, self.header.pause_button
        self.scan_button, self.settings_button = self.header.scan_button, self.header.settings_button

        top = QWidget()
        title = QHBoxLayout(top)
        title.setContentsMargins(0, 0, 0, 0)
        heading = words(shared.layout.name, "heading")
        heading.setWordWrap(False)
        title.addWidget(heading)
        title.addWidget(self.mode)
        title.addStretch(1)
        left = QWidget()
        left_column = QVBoxLayout(left)
        left_column.setContentsMargins(0, 0, 0, 0)
        left_column.setSpacing(12)
        left_column.addWidget(top)
        left_column.addWidget(self.clipboard)
        left_column.addWidget(self.view, 1)
        left_column.addWidget(self.hint)
        main = QWidget()
        main_line = QHBoxLayout(main)
        main_line.setContentsMargins(20, 18, 20, 18)
        main_line.setSpacing(20)
        main_line.addWidget(left, 3)
        main_line.addWidget(self.side, 2)
        whole = QVBoxLayout(self)
        whole.setContentsMargins(0, 0, 0, 0)
        whole.setSpacing(0)
        whole.addWidget(self.header)
        whole.addWidget(self.notices)
        whole.addWidget(main, 1)
        self.resize(1180, 860)

    def _connect(self) -> None:
        self._finished.connect(self._deliver)
        self.header.layer_picked.connect(self.pick_layer)
        self.header.layers_ordered.connect(lambda names: self.tools.options.setValue("tabOrder", "\n".join(names)))
        self.header.add_wanted.connect(lambda: self.ask_first(self.add_layer))
        self.header.delete_wanted.connect(lambda: self.ask_first(self.delete_layer))
        self.header.exit_wanted.connect(self.close)
        self.start_button.clicked.connect(lambda: self.start_daemon())
        self.pause_button.clicked.connect(lambda: self.toggle_pause())
        self.scan_button.clicked.connect(lambda: self.ask_first(self.run_scan))
        self.settings_button.clicked.connect(lambda: self.toggle_settings())
        self.header.help_wanted.connect(self.open_help)
        self.help.logs_button.clicked.connect(self.open_logs)
        self.view.picked.connect(self.pick)
        self.view.moved.connect(self.move_control)
        self.view.menu_wanted.connect(self._show_menu)
        self.view.row_picked.connect(self.pick_row)
        self.row_panel.changed.connect(self._color_row)
        self.row_panel.cleared.connect(self._clear_row)
        self.row_panel.default_wanted.connect(self._show_default_in_row)
        self.row_panel.every_row_wanted.connect(self._color_every_row)
        self.row_panel.save_clicked.connect(self._save_rows)
        self.view.key_wanted.connect(self._edit_by_key)
        self.view.row_menu_wanted.connect(self._show_row_menu)
        self.clipboard.clear_clicked.connect(lambda: self._keep(None))
        self.panel.off_wanted.connect(lambda: self.edit_control("delete", self.selected))
        self.panel.default_wanted.connect(lambda: self.pick_layer(DEFAULT))
        self.panel.layer_wanted.connect(self._layer_wanted)
        self.view.can_move = lambda source, target: (
            not self._locked(self.layer)
            and subjects.can_move(self.draft, self.shared.layout, self.layer, source, target)
        )
        self.panel.changed.connect(self._edited)
        self.panel.save_clicked.connect(self.save)
        for cancel in (self.panel.cancel_clicked, self.row_panel.cancel_clicked):
            cancel.connect(lambda: QTimer.singleShot(0, self.cancel_edits))  # after the click is over
        self.settings_panel.cancel_clicked.connect(lambda: QTimer.singleShot(0, self.cancel_settings))
        self.panel.test_clicked.connect(self.test)
        self.panel.scan_wanted.connect(lambda: self.ask_first(self.run_scan))
        s = self.settings_panel
        s.save_clicked.connect(self.save_settings)
        s.theme_picked.connect(self._apply_theme)
        s.setup_wanted.connect(lambda: self.ask_first(self.open_setup))
        s.logs_wanted.connect(self.open_logs)
        s.export_wanted.connect(lambda: self.ask_first(self.export_profile))
        s.import_wanted.connect(lambda: self.ask_first(self.import_profile))
        s.pdf_wanted.connect(lambda: self.ask_first(self.save_pdf))
        s.folds_changed.connect(
            lambda: self.tools.options.setValue("closedSections", "\n".join(sorted(self.settings_panel.closed)))
        )
        s.reset_wanted.connect(lambda: self.ask_first(self.reset_to_defaults))
        self.link.connection_changed.connect(self._link_changed)
        self.link.state_changed.connect(self._state_changed)
        self.link.control_used.connect(self._control_used)
        self.link.show_requested.connect(self._show_requested)
        self.link.bad_input.connect(
            lambda: self.log.write("error", "link.bad_input", "The Daemon sent something unreadable")
        )
        self._countdown.timeout.connect(self._count_down)
        QApplication.instance().installEventFilter(self)  # type: ignore[union-attr]  # there's always one by now
        hints = QApplication.styleHints()
        hints.colorSchemeChanged.connect(lambda _: self._apply_theme(str(self.tools.options.value("theme", "system"))))

    def _new_config(self) -> Config:
        return starter.new_config(self.shared.layout, self.shared.shortcuts)

    # Loading, and files that can't be used

    def load(self) -> None:
        """Read both files, upgrading older ones, and show what's there."""
        failure = self.store.upgrade()
        if failure:
            self.notices.show_notice("upgrade", f"An older file couldn't be upgraded: {self._why(failure)}")
        settings = self.store.load_settings()
        self._stamp = self.store.stamp()
        setup = self.store.load_setup()
        self.settings = settings if isinstance(settings, Settings) else Settings()
        self.log.apply(self.settings.log)
        self.has_file = not isinstance(setup, Missing)
        self.saved = setup.config if isinstance(setup, SetupFiles) else self._new_config()
        self._plain_saved = self._plain_rows
        self.read_only = isinstance(setup, (Rejected, Failure))
        if isinstance(setup, SetupFiles):
            self._add_missing_layers()
            setup = self.store.load_setup()
        self.draft = self.saved
        self._forget_answers()
        self._use_files(setup)
        self._explain("config", self.store.old_path, setup)
        self._explain("settings", self.store.settings_path, settings)
        self._preflight()
        if self.layer != DEFAULT and all(each.id != self.layer for each in self.draft.layers):
            self.layer = DEFAULT
        self.refresh()

    def _add_missing_layers(self) -> None:
        """Give every app on the Default Layer its Layer, once, for a setup from before that happened by itself."""
        options, before = self.tools.options, self.saved
        if options.value("appLayers", False, bool):
            return
        nothing = Config(before.controller)
        wanted = starter.with_app_layers(before, nothing, self.tools.shared.ready)
        added = [app_name(each.id, self.world) for each in wanted.layers[len(before.layers) :]]
        if added:
            if self.store.save_setup(wanted, before, self._names()):
                return  # it's tried again next time
            self.saved, self._reload_due, self._stamp = wanted, True, self.store.stamp()
            text = f"Every app on your Default Layer has its own layer now. Added: {', '.join(added)}."
            self.notices.show_notice("layers", text, (("Close", lambda: self.notices.clear_notice("layers")),))
        options.setValue("appLayers", True)

    def _forget_answers(self) -> None:
        self._no_layer, self._kept = frozenset(), frozenset()

    def _use_files(self, setup: object) -> None:
        """Take over what the setup's files say about shortcuts, and point out their mistakes."""
        shipped = self.tools.shared
        self.files = setup if isinstance(setup, SetupFiles) else SetupFiles(Config(shipped.layout.id))
        self.shared = replace(
            shipped,
            shortcuts={**shipped.shortcuts, **self.files.shortcuts},
            translations=profiles.combined(shipped.translations, self.files.translations),
        )
        wrong = [f for name, f in self.files.files.items() if f.problems and name not in self.files.ignored]
        for name in self._file_notices:
            self.notices.clear_notice(name)
        self._file_notices = (*(f"file {f.file}" for f in wrong), "ignored")
        for f in wrong:
            self._explain_file(f)
        if self.files.ignored:
            self.notices.show_notice("ignored", "\n".join(self.files.ignored.values()))

    def _explain_file(self, f: AppFile) -> None:
        """Say what's wrong with an app's file, and offer the ways out if none of it can be used."""
        path = self.store.setup_folder / f.file
        pads = sum(m.action.type == BROKEN for m in f.layer.mappings) if f.layer else 0
        what = "so all of its Pads are red" if f.whole and pads else f"so {pads} of its Pads are red"
        what = {0: "so part of it isn't used", 1: "so one of its Pads is red"}.get(pads, what)
        choices: list[tuple[str, Callable[[], object]]] = []
        if f.whole:
            title = "Start fresh" if f.id else "Set It Aside"
            choices = [(title, lambda: self._fix(self.store.start_fresh(path, self._new_config())))]
            if self.store.newest_valid_backup(path) is not None:
                choices = [("Restore last backup", lambda: self._fix(self.store.restore_backup(path))), *choices]
        choices.append(("Open Folder", lambda: _open_folder(str(self.store.setup_folder))))
        self.notices.show_notice(
            f"file {f.file}", f"There's a mistake in {f.file}, {what}.\n{_first(f.problems)}", choices
        )

    def _look_for_changes(self) -> None:
        """Show the setup's files again if they were changed outside the Editor. Unsaved edits go first."""
        if (
            self._stamp != self.store.stamp()
            and not self.dirty
            and not self.settings_panel.dirty
            and not self.read_only
        ):
            self.load()

    def _locked(self, layer: str) -> str:
        """Return why a Layer can't be edited, or ""."""
        if self.read_only:
            return "The Config can't be used as it is, so nothing can be changed. See the message at the top."
        file = self.files.file_for(layer)
        if file and file.whole and self.draft.layer(layer) == file.layer:
            return f"There's a mistake in {file.file}, so these Pads can't be used. See the message at the top."
        return ""

    def _explain(self, what: str, path: Path, result: object) -> None:
        """Offer the ways out of a file that can't be used, or clear the banner."""
        if isinstance(result, Failure):
            self.notices.show_notice(what, f"{path.name} can't be read: {self._plain(result.kind)}")
            return
        if not isinstance(result, Rejected):
            self.notices.clear_notice(what)
            return
        reasons = _first(result.reasons)
        fresh = ("Start fresh", lambda: self._fix(self.store.start_fresh(path, self._new_config())))
        choices = [fresh]
        if self.store.newest_valid_backup(path) is not None:
            choices = [("Restore last backup", lambda: self._fix(self.store.restore_backup(path))), fresh]
        if result.newer:
            choices = [("Use with this version", lambda: self._fix(self.store.use_with_this_version(path))), *choices]
        title = "Config is broken." if what == "config" else "The Settings file is broken."
        if result.newer:
            title = f"{path.name} is from a newer Lampboard."
        self.notices.show_notice(what, f"{title}\n{reasons}", choices)

    def _fix(self, failure: Problem | None) -> None:
        if failure:
            self.notices.show_notice("fix", f"That didn't work: {self._why(failure)}")
            return
        self.notices.clear_notice("fix")
        self.load()
        self.reload_daemon()

    def _preflight(self) -> None:
        problem = preflight(self.store.folder)
        if problem:
            self.notices.show_notice("preflight", f"Changes can't be saved right now: {self._plain(problem.kind)}")
        else:
            self.notices.clear_notice("preflight")

    def _plain(self, kind: str, details: Sequence[tuple[str, str]] = ()) -> str:
        return message(self.shared.errors, kind, details)

    def _why(self, failure: Problem) -> str:
        return self._plain(failure.kind) if isinstance(failure, Failure) else "\n".join(failure.reasons)

    def _log_state(self, kind: str) -> None:
        if kind:
            self.notices.show_notice("log", f"The Editor can't write its log: {self._plain(kind)}")
        else:
            self.notices.clear_notice("log")

    # Showing things

    @property
    def dirty(self) -> bool:
        """Whether there are Mapping edits that aren't saved."""
        return self.draft != self.saved

    @property
    def can_save(self) -> bool:
        """Whether Save does anything. Without a Config file, even the starting Pads are still to be saved."""
        return self.dirty or not self.has_file

    @property
    def no_permission(self) -> bool:
        """Whether macOS keeps the Daemon from sending keys."""
        return self.link.is_connected and self.link.state.permission == "missing"

    @property
    def world(self) -> World:
        """What this computer has, as far as the Editor knows."""
        scan, shared = self.scan, self.shared
        return World(
            apps={a.id: a.name for a in scan.apps} if scan else None,
            imported={s.name for s in scan.shortcuts} if scan else None,
            keyboard=self.keyboard.names,
            builtin_shortcuts=shared.shortcuts.keys(),
            table=shared.keysyms.keys(),
        )

    def refresh(self) -> None:
        """Show everything from scratch."""
        self._show_tabs()
        self._show_view()
        self._show_panel()

    def _show_tabs(self) -> None:
        world = self.world
        names = [each.id for each in self._in_order(self.draft)]
        tabs = [(n, "Default Layer" if n == DEFAULT else app_name(n, world)) for n in names]
        self.header.show_tabs(tabs, self.layer, can_edit=not self.read_only)

    def _in_order(self, config: Config) -> tuple[Layer, ...]:
        """Return a setup's Layers in the order of their tabs.

        The order is the Editor's own, like the theme. The setup's files are the same in any order.
        """
        return in_tab_order(config.layers, str(self.tools.options.value("tabOrder", "")).split("\n"))

    def _looks(self, config: Config, layer: str) -> Mapping[str, Look]:
        """Return how every Control that can be mapped is drawn on a Layer."""
        shared, world, mine = self.shared, self.world, self.settings.translations
        return {
            c.id: subjects.with_permission(
                look(config, shared.layout, layer, c, world, mine, shared.translations),
                config,
                shared.layout,
                layer,
                c.id,
                no_permission=self.no_permission,
                trouble=self.trouble,
            )
            for c in shared.layout.controls
            if c.mappable
        }

    def _show_view(self) -> None:
        shared, world = self.shared, self.world
        looks = self._looks(self.draft, self.layer)
        names = {c.id: subjects.describe_look(c, looks.get(c.id)) for c in shared.layout.controls}
        self.view.show_looks(subjects.fader_button_looks(looks, self.draft, shared.layout, self.layer), names)
        count = max(rows.row_of(shared.layout, c.id) for c in shared.layout.controls)
        last = count if self.layer == DEFAULT else count - 1  # the System Row is set only on the Default Layer
        editable = not self._locked(self.layer)
        colors = {n: self._row_color(n) for n in range(1, last + 1)}
        self.view.show_rows(colors if editable else {})
        if self.side.currentWidget() is self.row_panel and not (editable and self.row_panel.row in colors):
            self.side.setCurrentWidget(self.panel)
            self.view.select_row(0)
        self.view.select("" if self.side.currentWidget() is self.row_panel else self.selected)
        name = app_name(self.layer, world)
        self.hint.setText(
            "Every Pad has its own color. A Pad that launches an app also sets that app's color. "
            "A red Pad always means something's wrong."
            if self.layer == DEFAULT
            else f"Open these Pads with the {name} Pad on the Default Layer. The same Pad, or Clip Stop, goes back. "
            "Faded Pads come from the Default Layer."
            if self.layer in WINDOW_LAYERS
            else f"No Pads are set on {name}'s layer yet, so the controller keeps showing the Default Layer in {name}."
            if not any(shared.layout.by_id[m.control].kind == "pad" for m in self.draft.layer(self.layer).mappings)
            else f"{name}'s layer: its Pads start in {name}'s app color, and any of them can have its own. "
            "Dark Pads do nothing, and faded ones come from the Default Layer."
        )
        if self.layer == MACOS and hotkeys.none_on(self.trouble):
            open_settings = ("Open Keyboard Settings", lambda: _open_url(hotkeys.SETTINGS_PAGE))
            self.notices.show_notice("desktops", hotkeys.HOW, (open_settings,))
        else:
            self.notices.clear_notice("desktops")
        self._send_layer()

    def _show_panel(self) -> None:
        if self.settings_button.isChecked():
            return
        if self.side.currentWidget() is self.row_panel:
            self._show_row_panel(self.row_panel.row)
            return
        shared = self.shared
        control = shared.layout.by_id[self.selected]
        if fixed := fixed_job(control):
            self.panel.show_text(fixed, subjects.FIXED_NOTES[control.role])
            return
        layers = [(each.id, app_name(each.id, self.world)) for each in self._in_order(self.draft) if each.id != DEFAULT]
        mac = self.tools.system == "mac"
        choices = subjects.choices(shared, self.scan, self.keyboard, layers, self.outputs, mac=mac)
        subject, connected = self._subject(control), self.link.is_connected
        if control.kind == "fader" and not mac:
            self._look_for_outputs()
        self.panel.show_subject(subject, choices, dirty=self.can_save, can_test=connected)

    def pick_row(self, row: int) -> None:
        """Open the panel for coloring a row. Unsaved edits stay as they are, so several rows can be done in one go."""
        if self.settings_panel.dirty:
            self.ask_first(lambda: self.pick_row(row))
            return
        self.settings_button.setChecked(False)
        self.side.setCurrentWidget(self.row_panel)
        self.view.select("")
        self.view.select_row(row)
        self._show_row_panel(row)

    def _show_row_panel(self, row: int) -> None:
        layout = self.shared.layout
        way = self.row_panel.way if row == self.row_panel.row else rows.RIGHT
        now = self._row_color(row)
        if now is None and (self.layer, row) not in self._plain_rows:
            now = rows.lone_color(self.draft, layout, self.layer, row, way)
        pads = rows.pads_set(self.draft, layout, self.layer, row)
        shown = rows.shows_default(self.draft, layout, self.layer, row)
        title = "Default Layer" if self.layer == DEFAULT else app_name(self.layer, self.world)
        self.row_panel.show_row(row, title, now, pads, layout.palette, shows_default=shown, dirty=self.can_save)

    def _row_color(self, row: int) -> rows.RowColor | None:
        """Return what a row on this Layer is colored with, or None, also if the person picked None for it."""
        if (self.layer, row) in self._plain_rows:
            return None
        return rows.row_color(self.draft, self.shared.layout, self.layer, row)

    def _fit_in(self, before: Config, control: str) -> None:
        """Color a Pad that's new in its row like the rest of the row, unless the row has no color of its own."""
        layout = self.shared.layout
        if (self.layer, rows.row_of(layout, control)) not in self._plain_rows:
            self.draft = rows.fitted(self.draft, before, layout, self.layer, control)

    def _keep_plain_rows(self, wanted: frozenset[tuple[str, int]]) -> None:
        """Remember which rows have None as their color. Only the Editor needs it, so it isn't in the setup."""
        if wanted != self._plain_rows:
            self._plain_rows = wanted
            self.tools.options.setValue("plainRows", json.dumps(sorted(wanted)))

    def _show_default_in_row(self, on: bool) -> None:
        layout, row = self.shared.layout, self.row_panel.row
        self._recolored(rows.with_default_shown(self.draft, layout, self.layer, row, on=on))

    def _clear_row(self) -> None:
        """Take a row's color away. Its Pads keep the shades they have, and can be colored one by one."""
        self._keep_plain_rows(self._plain_rows | {(self.layer, self.row_panel.row)})
        if not self.dirty:
            self._plain_saved = self._plain_rows
        self._recolored(self.draft)

    def _color_row(self, wanted: rows.RowColor) -> None:
        layout, row = self.shared.layout, self.row_panel.row
        self._keep_plain_rows(self._plain_rows - {(self.layer, row)})
        self._recolored(rows.with_row_color(self.draft, layout, self.layer, row, wanted))

    def _color_every_row(self, way: str) -> None:
        self._keep_plain_rows(frozenset(each for each in self._plain_rows if each[0] != self.layer))
        self._recolored(rows.with_every_row(self.draft, self.shared.layout, self.layer, way))

    def _recolored(self, config: Config) -> None:
        self.draft = config
        self._show_view()
        QTimer.singleShot(0, self._show_panel)  # after the click that caused this is over

    def _save_rows(self) -> None:
        saved = self.save()
        self.row_panel.set_dirty(not saved)
        self.row_panel.say(self.panel.message.text())

    def _look_for_outputs(self) -> None:
        """Ask the sound server which outputs there are, and show the panel again if that changed."""
        runner = self.tools.runner

        def done(found: object) -> None:
            if isinstance(found, tuple) and found != self.outputs:
                self.outputs = found
                self._show_panel()

        self._in_background(lambda: find_outputs(runner), done)

    def _look_at_hotkeys(self) -> None:
        """Ask macOS which of its desktop shortcuts are on, and show it if that changed."""
        if self.tools.system != "mac":
            return
        runner = self.tools.runner

        def done(found: object) -> None:
            if isinstance(found, dict) and found != self.trouble:
                self.trouble = found
                self._show_view()
                if not (self.panel.recorder and self.panel.recorder.recording):
                    self._show_panel()

        self._in_background(lambda: hotkeys.find_trouble(runner), done)

    def _offer_macos(self) -> None:
        """Say once, on a Mac that was set up before there was a macOS Layer, that it can be added."""
        options = self.tools.options
        if self.tools.system != "mac" or not self.has_file or self.read_only:
            return
        if any(each.id == MACOS for each in self.draft.layers):
            options.setValue("macosOffered", True)
        if options.value("macosOffered", False, bool):
            return

        def answer(*, add: bool) -> None:
            options.setValue("macosOffered", True)
            self.notices.clear_notice("offer macos")
            if add:
                self.ask_first(lambda: self._add_layer(MACOS))

        choices = (("Add It", lambda: answer(add=True)), ("No Thanks", lambda: answer(add=False)))
        self.notices.show_notice("offer macos", hotkeys.OFFER, choices)

    def _offer_layer(self, control: str) -> bool | None:
        """Return whether the box for adding the app's Layer is ticked, or None if there's nothing to offer.

        It's ticked for a new Pad. For one that was there already the Layer was deleted or turned down, so it isn't.
        """
        mapping = self.draft.layer(DEFAULT).find(control) if self.layer == DEFAULT else None
        if mapping is None or mapping.action.type != "launch_app":
            return None
        if any(each.id == mapping.action.app for each in self.draft.layers):
            return None
        return mapping.action.app not in starter.launched(self.saved) and control not in self._no_layer

    def _subject(self, control: Control) -> Subject:
        return subjects.subject_for(
            control,
            self.draft,
            self.layer,
            self.shared,
            self.world,
            self.settings.translations,
            no_permission=self.no_permission,
            trouble=self.trouble,
            locked=self._locked(self.layer),
            offer_layer=self._offer_layer(control.id),
        )

    def _apply_theme(self, name: str) -> None:
        self.tools.options.setValue("theme", name)
        scheme = QApplication.styleHints().colorScheme()
        dark = name == "dark" or (name == "system" and scheme != Qt.ColorScheme.Light)
        theme = DARK if dark else LIGHT
        app = QApplication.instance()
        if isinstance(app, QApplication):
            app.setStyleSheet(style_sheet(theme))
        self.view.set_theme(theme)
        self.clipboard.set_theme(theme)

    # Unsaved changes

    def ask_first(self, then: Callable[[], object]) -> None:
        """Do something now, or after asking about unsaved changes."""
        if not self.dirty and not self.settings_panel.dirty:
            then()
            return
        self._after = then
        what = "settings" if self.settings_panel.dirty and not self.dirty else self._title()
        self.notices.show_notice(
            "ask",
            f"You have unsaved changes to {what}.",
            (("Save", self._ask_save), ("Discard", self._ask_discard), ("Cancel", self._ask_cancel)),
        )

    def _title(self) -> str:
        changed = {
            m.control for layer in self.draft.layers for m in {*layer.mappings} ^ {*self.saved.layer(layer.id).mappings}
        }
        return "your Pads" if len(changed) > 1 else describe(self.shared.layout.by_id[self.selected])

    def _ask_save(self) -> None:
        if self.settings_panel.dirty and not self.save_settings():
            self._ask_cancel()
            return
        if self.dirty and not self.save():
            self._ask_cancel()
            return
        self._go_on()

    def _ask_discard(self) -> None:
        if self.settings_panel.dirty:
            self._show_settings()
        self._drop_edits()
        self._go_on()

    def _drop_edits(self) -> None:
        """Go back to what was saved last, on every Layer."""
        if self.panel.recorder:
            self.panel.recorder.stop()
        self.draft = self.saved
        self._keep_plain_rows(self._plain_saved)
        self._forget_answers()
        if self.layer != DEFAULT and all(each.id != self.layer for each in self.draft.layers):
            self.layer = DEFAULT  # it was a new one
        self.refresh()

    def cancel_edits(self) -> None:
        """Undo every change to the Pads since the last save, and stay where you are."""
        self._ask_cancel()
        self._drop_edits()
        where = self.row_panel if self.side.currentWidget() is self.row_panel else self.panel
        where.say("Changes undone.")

    def cancel_settings(self) -> None:
        """Undo every change to the settings since the last save."""
        self._ask_cancel()
        self._show_settings()
        self.settings_panel.say("Changes undone.")

    def _ask_cancel(self) -> None:
        self._after = None
        self.notices.clear_notice("ask")

    def _go_on(self) -> None:
        then, self._after = self._after, None
        self.notices.clear_notice("ask")
        if then:
            then()

    # Picking

    def pick(self, control: str) -> None:
        """Select a Control, by a click or a real press. Both run this same code."""
        if control == self.selected and not self.settings_button.isChecked():
            return
        self.ask_first(lambda: self._select(control))

    def _select(self, control: str) -> None:
        self.settings_button.setChecked(False)
        self.side.setCurrentWidget(self.panel)
        self.view.select_row(0)
        self.selected = control
        self._preflight()
        self.view.select(control)
        self._show_panel()

    def pick_layer(self, name: str) -> None:
        """Switch to a Layer's tab."""
        self._show_tabs()  # the click already moved the check mark, so put it back until this is settled
        if name != self.layer:
            self.ask_first(lambda: self._switch_layer(name))

    def _switch_layer(self, name: str) -> None:
        self.layer = name
        self.refresh()

    def add_layer(self) -> None:
        """Ask for an app and give it a Layer."""
        own = APP_ID_MAC if self.tools.system == "mac" else APP_ID_LINUX
        taken = {own, *(each.id for each in self.draft.layers)}
        apps = [(a.id, a.name) for a in self.scan.apps if a.id not in taken] if self.scan else []
        manager = window_layer(self.tools)
        if manager and manager not in taken:
            title = "macOS (desktops and windows)" if manager == MACOS else "i3 (window manager)"
            apps = [(manager, title), *apps]
        dialog = AppPicker(apps, taken, scanned=self.scan is not None, parent=self)
        if dialog.exec() and dialog.chosen:
            self._add_layer(dialog.chosen)

    def _add_layer(self, layer: str) -> None:
        """Add a Layer, with its ready-made Pads if there are any, and open it."""
        self.draft = starter.add_layer(self.draft, self.shared.ready, layer)
        self._switch_layer(layer)
        opened = any(
            m.action.type == "show_layer" and m.action.layer == layer for m in self.draft.layer(DEFAULT).mappings
        )
        if layer in WINDOW_LAYERS and not opened:
            self.panel.say(
                "Press Save. Then give a Pad on the Default Layer the Action Type Show Layer, to open these."
            )
        elif self.draft.layer(layer).mappings:
            self.panel.say("These Pads are a start. Change any you like, then press Save.")

    def reset_to_defaults(self) -> None:
        """Scan, then ask before putting the Starter Mappings and the usual settings in place of yours."""

        def ask_now() -> None:
            if self.scan is None:
                return
            known = None if self.notices.text_of("settings") else self.settings
            plan = reset.make_plan(self.tools.shared, self.scan, known, manager=window_layer(self.tools))
            go, only = ("Reset Everything", "Only My Pads") if plan.settings else ("Reset", "")
            answer = Confirm(reset.TITLE, plan.lines, go, self, other=only).exec()
            if not answer:
                return
            pads_only = answer == Confirm.OTHER
            if failure := reset.carry_out(self.store, plan, self.scan, pads_only=pads_only):
                self.settings_panel.say(self._why(failure))
                return
            self.log.write("info", "config.saved", "Config reset to the defaults")
            self.settings_button.setChecked(False)
            self.side.setCurrentWidget(self.panel)
            self.layer = DEFAULT
            self._keep_plain_rows(frozenset())
            self.load()
            self.reload_daemon()
            self.panel.say("Reset. Your old files are in the backups folder.")

        self.run_scan(ask_now)

    def delete_layer(self) -> None:
        """Ask, then delete the current App Layer along with its Mappings."""
        name = app_name(self.layer, self.world)
        count = len(self.draft.layer(self.layer).mappings)
        what = f"its {count} mapping{'' if count == 1 else 's'}" if count else "nothing set on it yet"
        if Confirm(f"Delete {name}'s layer?", [f"It has {what}."], "Delete", self).exec():
            self.draft = model.without_layer(self.draft, self.layer)
            self._switch_layer(DEFAULT)

    # Editing and saving

    def _edited(self, mapping: Mapping_ | None) -> None:
        whole = self.draft
        before = whole.layer(self.layer).find(self.selected)
        if mapping is None:
            self.draft = model.without_mapping(self.draft, self.layer, self.selected)
        else:
            self.draft = model.with_mapping(self.draft, self.layer, mapping)
        if before is None and mapping:
            self._fit_in(whole, self.selected)
        self.panel.set_dirty(self.can_save)
        self.panel.say("")
        self._show_view()
        shape = (before.action.type, before.color) if before else None
        if shape != ((mapping.action.type, mapping.color) if mapping else None):
            QTimer.singleShot(0, self._show_panel)  # after the click that caused this is over
        if before and before.action.type == "launch_app" and (mapping is None or mapping.action.type != "launch_app"):
            QTimer.singleShot(0, lambda: self._settle_layers(whole))

    def _settle_layers(self, before: Config) -> bool:
        """Ask about the Layer of every app whose last Pad on the Default Layer is gone. An empty one just goes.

        Args:
            before: What to go back to on Cancel.

        Returns:
            Whether to go on, which is what everything but Cancel means.
        """
        for app in starter.left_behind(self.draft, self.saved):
            name, pads = app_name(app, self.world), len(self.draft.layer(app).mappings)
            if app in self._kept:
                continue
            if pads:
                count = "1 control" if pads == 1 else f"{pads} controls"
                lines = [f"{name} also has its own layer, with {count} set. Remove that too?"]
                title = f"Remove {name} from the Default Layer?"
                answer = Confirm(title, lines, "Remove Both", self, other="Keep Its Layer").exec()
                if not answer:
                    self.draft = before
                    self.refresh()
                    return False
                if answer == Confirm.OTHER:
                    self._kept |= {app}
                    continue
            self.draft = model.without_layer(self.draft, app)
            self._show_tabs()
        return True

    def _layer_added(self, app: str) -> None:
        self.refresh()
        self.panel.say(f"Added {app_name(app, self.world)}'s layer. Press Save to keep it.")

    def _layer_wanted(self, on: bool) -> None:
        """Remember whether the app on this Control should get a Layer, or add it now if the Pad isn't new."""
        mapping = self.draft.layer(DEFAULT).find(self.selected)
        if on and mapping and mapping.action.app in starter.launched(self.saved):
            self.draft = starter.add_layer(self.draft, self.shared.ready, mapping.action.app)
            QTimer.singleShot(0, lambda: self._layer_added(mapping.action.app))  # after the click on the box is over
        elif on:
            self._no_layer -= {self.selected}
        else:
            self._no_layer |= {self.selected}

    def move_control(self, source: str, target: str) -> None:
        """Move what a Control does to another one, or swap the two. Like any edit, it isn't saved until Save."""
        if self.settings_panel.dirty:
            self.ask_first(lambda: self.move_control(source, target))
            return
        there = self.draft.layer(self.layer).find(target)
        swapped = there is not None and there.action.type != FROM_DEFAULT
        before = self.draft
        self.draft = model.with_moved(before, self.layer, source, target)
        for control in (source, target):
            self._fit_in(before, control)
        self._select(target)
        self._show_view()
        self.panel.say(f"{'Swapped' if swapped else 'Moved'}. Move more if you like, then press Save.")

    def _menu_for(self, control: str) -> subjects.Menu:
        locked, connected = bool(self._locked(self.layer)), self.link.is_connected
        layout, copied = self.shared.layout, self.clip.slots[0] if self.clip and not self.clip.row else None
        return subjects.menu_for(self.draft, layout, self.layer, control, copied, locked=locked, connected=connected)

    def menu(self, control: str) -> QMenu:
        """Return the menu for a Control."""
        can, menu, keys = self._menu_for(control), QMenu(self), QKeySequence.StandardKey

        def add(title: str, what: str, enabled: bool) -> QAction:
            action = menu.addAction(title)
            action.setEnabled(enabled)
            action.triggered.connect(lambda: self.edit_control(what, control))
            return action

        add("Copy", "copy", can.copy).setShortcut(keys.Copy)
        add("Paste", "paste", can.paste).setShortcut(keys.Paste)
        add("Test", "test", can.test)
        menu.addSeparator()
        delete = add("Delete", "delete", can.delete)
        delete.setShortcut(keys.Delete)
        menu.setDefaultAction(delete)  # that's how the style sheet can tell it apart, to make it red
        return menu

    def _show_menu(self, control: str, place: QPoint) -> None:
        if self.shared.layout.by_id[control].mappable:
            self.view.select(control)  # to show which one the menu is about
            self.menu(control).exec(place)
            self.view.select(self.selected)

    def _keep(self, clip: Clip | None) -> None:
        self.clip = clip
        self.clipboard.show_clip(clip)

    def _edit_by_key(self, what: str) -> None:
        """Copy, paste or delete what's selected: a Control, or a whole row."""
        if self.side.currentWidget() is self.row_panel:
            self.edit_row(what, self.row_panel.row)
        else:
            self.edit_control(what, self.selected)

    def row_menu(self, row: int) -> QMenu:
        """Return the menu for a row's swatch."""
        menu, keys = QMenu(self), QKeySequence.StandardKey
        here = self._copied_row(row)
        for title, what, key, enabled in (
            ("Copy Row", "copy", keys.Copy, here is not None),
            ("Paste Row", "paste", keys.Paste, self.clip is not None and self.clip.row),
            ("Clear Row", "delete", keys.Delete, rows.is_set(self.draft, self.shared.layout, self.layer, row)),
        ):
            if what == "delete":
                menu.addSeparator()
            action = menu.addAction(title)
            action.setShortcut(key)
            action.setEnabled(enabled)
            action.triggered.connect(partial(self.edit_row, what, row))
            if what == "delete":
                menu.setDefaultAction(action)  # which makes it red, as in menu()
        return menu

    def _show_row_menu(self, row: int, place: QPoint) -> None:
        open_row = self.row_panel.row if self.side.currentWidget() is self.row_panel else 0
        self.view.select_row(row)  # to show which one the menu is about
        chosen = self.row_menu(row).exec(place)
        if chosen is None or chosen.text() == "Copy Row":
            self.view.select_row(open_row)

    def _copied_row(self, row: int) -> Clip | None:
        plain = (self.layer, row) in self._plain_rows
        looks = self._looks(self.draft, self.layer)
        return copy_row(self.draft, self.shared.layout, self.layer, row, looks, plain=plain)

    def edit_row(self, what: str, row: int, _: bool = False) -> None:
        """Copy a row, clear it, or paste one over it. Then the row that was there goes on the clipboard, for swapping.

        Args:
            what: "copy", "paste" or "delete".
            row: The row, counting from the top.
        """
        here = self._copied_row(row)
        if what == "copy":
            if here:
                self._keep(here)
            return
        clear = what == "delete"
        clip = None if clear else self.clip
        useful = (
            rows.is_set(self.draft, self.shared.layout, self.layer, row) if clear else clip is not None and clip.row
        )
        if not useful or self._locked(self.layer):
            return
        if self.settings_panel.dirty:
            self.ask_first(lambda: self.edit_row(what, row))
            return
        place = {(self.layer, row)}
        self.draft = with_row_pasted(self.draft, self.shared.layout, self.layer, row, clip)
        self._keep_plain_rows(self._plain_rows | place if clip and clip.plain else self._plain_rows - place)
        if clip and here:
            self._keep(here)
        self.pick_row(row)
        self._show_view()
        swapped = " The row that was here is on the clipboard now." if clip and here else ""
        self.row_panel.say(f"{'Cleared' if clear else 'Pasted'}.{swapped} Press Save to keep it.")

    def edit_control(self, what: str, control: str) -> None:
        """Copy, paste, test or delete a Control. Like any edit, it isn't saved until Save.

        Args:
            what: "copy", "paste", "test" or "delete".
            control: The Control's ID.
        """
        if not getattr(self._menu_for(control), what):
            return
        if what == "copy":
            mapping, _ = lookup(self.draft, self.shared.layout, self.layer, control)
            self._keep(Clip((mapping,), (self._looks(self.draft, self.layer)[control],)))
            return
        if self.settings_panel.dirty:
            self.ask_first(lambda: self.edit_control(what, control))
            return
        if what == "test":
            self._select(control)
            self.test()
            return
        before = self.draft
        copied = self.clip.slots[0] if self.clip else None
        if what == "paste" and copied:
            pad = self.shared.layout.by_id[control].kind == "pad"
            said = "Pasted"
            self.draft = model.with_pasted(self.draft, self.layer, copied, control, colored=pad)
            self._fit_in(before, control)
        else:
            self.draft, said = subjects.without_control(self.draft, self.shared.layout, self.layer, control)
        if not self._settle_layers(before):
            return
        self._select(control)
        self._show_view()
        self.panel.say(f"{said}. Press Save to keep it.")

    def save(self) -> bool:
        """Check the edits, back up the old Config, write the new one, and have the Daemon reload it."""
        for layer in self.draft.layers:
            for m in layer.mappings:
                if part := missing_part(m.action):
                    where = describe(self.shared.layout.by_id[m.control])
                    self.panel.say(f"Add {part} to {where} before saving.")
                    return False
        if not self._settle_layers(self.draft):
            return False
        base = self.draft.layer(DEFAULT)
        without = [m.action.app for m in base.mappings if m.control in self._no_layer]
        had = len(self.draft.layers)
        self.draft = starter.with_app_layers(self.draft, self.saved, self.shared.ready, without)
        added = [app_name(each.id, self.world) for each in self.draft.layers[had:]]
        failure = self.store.save_setup(self.draft, self.saved, self._names())
        if failure:
            self.log.write("error", "config.save_failed", "A save didn't work", reason=_kind(failure))
            self.panel.say(self._why(failure))
            return False
        self.log.write("info", "config.saved", "Config saved")
        self.saved, self.has_file = self.draft, True
        self._plain_saved = self._plain_rows
        self._stamp = self.store.stamp()
        self._use_files(self.store.load_setup())
        self._forget_answers()
        self.panel.set_dirty(False)
        said = "Saved." if self.link.is_connected else "Saved. The Daemon will use it when it starts."
        if added:
            self.refresh()
            said += f" {' and '.join(added)} now {'has its' if len(added) == 1 else 'have their'} own layer."
        self.panel.say(said)
        self.reload_daemon()
        return True

    def _names(self) -> Mapping[str, str]:
        """Return the names of the apps the Scan found, by App ID."""
        return {a.id: a.name for a in self.scan.apps} if self.scan else {}

    def reload_daemon(self) -> None:
        """Have the Daemon read the files again, and show the reason if it turns them down."""

        def answer(doc: Node) -> None:
            accepted, deferred = doc.get("accepted"), doc.get("deferred")
            if not (accepted and accepted.truth):
                self.panel.say(f"The Daemon turned this down: {text_of(doc, 'reason')}")
            elif deferred and deferred.truth:
                self.panel.say("Saved. It applies once Lampboard is no longer halted.")

        self.link.send("reload_config", answer)

    # Testing

    def test(self) -> None:
        """Run the Action as it stands in the panel. A shortcut waits 2 seconds first."""
        action = self.panel.action
        if part := missing_part(action):
            self.panel.say(f"Add {part} to test this.")
            return
        if action is None:
            return
        layer = Layer(DEFAULT, (Mapping_("pad-1-1", action),))
        checked = model.parse_config(model.config_bytes(Config(self.shared.layout.id, (layer,))), "", self.shared.book)
        if isinstance(checked, Rejected):
            self.panel.say("This can't be tested: " + checked.reasons[0].rsplit(": ", 1)[-1] + ".")
            return
        self._testing = action
        if action.type == "send_shortcut":
            self._left = TEST_DELAY
            self._say_countdown()
            self._countdown.start()
            return
        self._send_test()

    def _count_down(self) -> None:
        self._left -= 1
        if self._left > 0:
            self._say_countdown()
            return
        self._countdown.stop()
        self._send_test()

    def _say_countdown(self) -> None:
        unit = "second" if self._left == 1 else "seconds"
        self.panel.say(f"Sending in {self._left} {unit}. Switch to the app you want.")

    def _send_test(self) -> None:
        action = self._testing

        def answer(doc: Node) -> None:
            ok, kind = doc.get("ok"), text_of(doc, "error_kind")
            app = app_name(self.link.state.active_layer, self.world) if action.type != "launch_app" else action.app
            app = "this app" if app == app_name(DEFAULT, self.world) else app
            details = (
                ("app", app),
                ("shortcut", action.name),
                ("program", "it"),
                ("service", _SERVICES.get(action.type, "it")),
            )
            self.panel.say(
                "It worked." if ok and ok.truth else self._plain(kind, details).replace(" (code {code})", "") + "."
            )

        self.panel.say("Testing\u2026")
        if not self.link.send("test_action", answer, {"action": model.action_json(action)}):
            self.panel.say("The Daemon isn't connected.")

    # The Daemon

    @property
    def status(self) -> Status:
        """What the Status Light shows."""
        limit = self.login is not None and self.login.limit
        link = self.link
        return status(
            link.connection, link.state, restart_limit=limit, daemon_protocol=link.daemon_protocol, protocol=PROTOCOL
        )

    def _link_changed(self) -> None:
        if self.link.is_connected and self._reload_due:
            self._reload_due = False
            self.reload_daemon()
        if not self.link.is_connected:
            self._mapping_on = self._mapping_seen = False
            self._look_at_login()
        self._update_mapping_mode()
        self._state_changed()

    def _state_changed(self) -> None:
        now, state, connected = self.status, self.link.state, self.link.is_connected
        self.header.show_status(now)
        self.pause_button.setText("Resume" if state.paused else "Pause")
        self.pause_button.setEnabled(connected and not state.halted)
        self.view.set_state(
            connected=connected and state.controller, dim=state.paused or state.locked or state.midi_mode
        )
        self.panel.set_can_test(connected)
        if self.no_permission != self._shown_blocked:
            self._shown_blocked = self.no_permission
            self._show_view()
        self.mode.setVisible(connected and state.mapping_mode)
        halted = next((c for c in state.causes if c.code.startswith("halted")), None)
        if halted:
            folder = self.settings.log.folder or str(self.tools.places.logs)
            self.notices.show_notice(
                "halted",
                f"{now.text}\n{folder}",
                (("Retry", lambda: self.link.send("retry_halt")), ("Open Folder", lambda: _open_folder(folder))),
            )
        else:
            self.notices.clear_notice("halted")
        if state.mapping_mode:
            self._mapping_seen = True
        elif self._mapping_seen:  # the Daemon turned it off, which it does when the screen locks
            self._mapping_on = self._mapping_seen = False
        if not self._mapping_on:
            self._update_mapping_mode()
        if self.setup:
            self.setup.refresh()

    def _look_at_login(self) -> None:
        """Find out how the Daemon is started, which means running programs, so not on this thread."""
        tools, saved = self.tools, self.settings.start_at_login

        def work() -> object:
            method = login.choose(tools.system, tools.runner)
            daemon = login.find_daemon(tools.system)
            on = login.is_on(method, daemon, tools.runner, saved)
            return LoginFacts(
                method, daemon, on, login.limit_reached(method, tools.places.config, tools.runner, time.time())
            )

        def done(facts: object) -> None:
            if isinstance(facts, LoginFacts):
                self.login = facts
                self._state_changed()

        self._in_background(work, done)

    def _in_background(self, work: Callable[[], object], then: Callable[[object], None]) -> None:
        """Do slow work on another thread, then call then with the result on this one."""
        QThreadPool.globalInstance().start(_Job(work, lambda value: self._finished.emit(then, value)))

    def _deliver(self, then: Callable[[object], None], value: object) -> None:
        then(value)

    def start_daemon(self) -> None:
        """Start the Daemon, the way it's normally started here."""
        facts = self.login
        if facts is None:
            return

        def done(outcome: object) -> None:
            if isinstance(outcome, login.Outcome) and not outcome.ok:
                self.notices.show_notice(
                    "start", outcome.text, (("Close", lambda: self.notices.clear_notice("start")),)
                )
            else:
                self.notices.clear_notice("start")
            self._look_at_login()
            self.link.connect_now()

        config, runner = self.tools.places.config, self.tools.runner
        self._in_background(lambda: login.start_now(facts.method, facts.daemon, config, runner), done)

    def toggle_pause(self) -> None:
        """Pause or resume Actions."""
        self.link.send("resume" if self.link.state.paused else "pause")

    def _wants_mapping(self) -> bool:
        active = QApplication.activeWindow()
        return self.isVisible() and active is self and self.link.is_connected

    def _update_mapping_mode(self) -> None:
        """Turn Mapping Mode on while this window has focus, and off otherwise."""
        wanted = self._wants_mapping()
        if wanted and not self._mapping_on and not self.link.state.locked:
            self._mapping_on = self.link.send("enter_mapping_mode")
            self._send_layer()
        elif not wanted and self._mapping_on:
            self._mapping_on = False
            self.link.send("leave_mapping_mode")

    def _send_layer(self) -> None:
        if self._mapping_on:
            layer = sendable(self.draft.layer(self.layer), self.shared)
            self.link.send("set_mapping_layer", None, {"layer": layer.id, "mappings": model.mappings_json(layer)})

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        """Notice when a window gains or loses focus."""
        if event.type() in (
            QEvent.Type.WindowActivate,
            QEvent.Type.WindowDeactivate,
            QEvent.Type.ApplicationStateChange,
        ):
            QTimer.singleShot(0, self._update_mapping_mode)
        if event.type() == QEvent.Type.WindowActivate and watched is self:
            QTimer.singleShot(0, self._look_for_changes)
            QTimer.singleShot(0, self._look_at_hotkeys)
        return super().eventFilter(watched, event)

    def _control_used(self, control: str, kind: str, value: int) -> None:
        recorder = self.panel.recorder
        if recorder and recorder.recording:
            recorder.stop()
        if control in self.shared.layout.by_id:
            self.pick(control)

    def _show_requested(self, target: str) -> None:
        self.come_forward()
        if target == "held_key_notice":
            self.ask_first(self._open_notice)

    def _open_notice(self) -> None:
        self.settings_button.setChecked(True)
        self._show_settings()
        self.settings_panel.focus_notice()

    def come_forward(self) -> None:
        """Bring the window to the front."""
        self.setWindowState(self.windowState() & ~Qt.WindowState.WindowMinimized)
        self.show()
        self.raise_()
        self.activateWindow()

    # Settings

    def toggle_settings(self) -> None:
        """Open the Settings Panel, or go back to the Mapping panel."""
        opening = self.settings_button.isChecked()
        self.settings_button.setChecked(not opening)  # until any unsaved changes are settled

        def go() -> None:
            self.settings_button.setChecked(opening)
            if opening:
                self._show_settings()
            else:
                self.side.setCurrentWidget(self.panel)
                self._show_panel()

        self.ask_first(go)

    def _show_settings(self) -> None:
        shared, places, facts = self.shared, self.tools.places, self.login
        broken = self.notices.text_of("settings")
        self.settings_panel.show_settings(
            self.settings,
            Facts(
                socket=places.socket,
                setup=shared.layout.id,
                config=places.config,
                logs=places.logs,
                starts_at_login=facts.on if facts else self.settings.start_at_login,
                login_note=_login_note(facts),
                login_line=login.exec_line(facts.daemon)
                if facts and facts.daemon and facts.method is login.Method.I3
                else "",
                login_fixed=facts is not None and facts.method is login.Method.GUIX,
                lock_detection=self.link.state.lock_detection
                if self.tools.system == "linux" and self.link.is_connected
                else None,
                theme=str(self.tools.options.value("theme", "system")),
                apps=[(a.id, a.name) for a in self.scan.apps] if self.scan else [],
                shortcuts=tuple(shared.shortcuts),
                built_in=shared.translations,
                keysyms=shared.keysyms,
                read_only="The Settings file is broken, so nothing here can be changed. See the message at the top."
                if broken
                else "",
            ),
        )
        self.side.setCurrentWidget(self.settings_panel)

    def save_settings(self) -> bool:
        """Check the settings, back up the old file, write the new one, and have the Daemon reload it."""
        panel = self.settings_panel
        if problem := panel.problem():
            panel.say(problem)
            return False
        wanted, extra = panel.draft, ""
        facts = self.login
        if facts and wanted.start_at_login != facts.on:
            units = login.unit_folder(self.tools.env, self.tools.home)
            outcome = login.turn(wanted.start_at_login, facts.method, facts.daemon, units, self.tools.runner)
            extra = "\n".join(filter(None, (outcome.text, outcome.line)))
            if not outcome.ok:
                wanted = replace(wanted, start_at_login=facts.on)
            else:
                self.login = replace(facts, on=wanted.start_at_login)
        failure = self.store.save_settings(wanted)
        if failure:
            self.log.write("error", "settings.save_failed", "A save didn't work", reason=_kind(failure))
            panel.say(self._why(failure))
            return False
        self.settings = wanted
        self.log.apply(wanted.log)
        self.log.write("info", "settings.saved", "Settings saved")
        self._show_settings()
        panel.say("\n".join(filter(None, ("Saved.", extra))))
        self.reload_daemon()
        self._show_view()
        return True

    # Scanning

    def run_scan(self, then: Callable[[], object] | None = None) -> None:
        """Look for apps and i3 shortcuts. It only ever runs because someone asked."""
        if self._scanning:
            return
        self._scanning = True
        self.scan_button.setText("Scanning\u2026")
        self.scan_button.setEnabled(False)
        tools = self.tools

        def done(found: object) -> None:
            self._scanning = False
            self.scan_button.setText("Scan System")
            self.scan_button.setEnabled(True)
            if not isinstance(found, ScanResult):
                return
            text = summary(self.scan, found)
            self.scan = found
            self.keyboard = tools.keyboard()
            failure = self.store.save_scan(found)
            if failure:
                text += f" The result couldn't be saved: {self._plain(failure.kind)}."
            self.log.write("info", "scan.finished", "A Scan finished")
            self.notices.show_notice("scan", text, (("Close", lambda: self.notices.clear_notice("scan")),))
            self.reload_daemon()
            self.refresh()
            if then:
                then()

        self._in_background(lambda: scan_system(tools), done)

    # Profiles

    def export_profile(self) -> None:
        """Save the saved setup as a Profile."""
        if self.read_only:
            self.settings_panel.say("The Config is broken. Fix it first, with Start fresh or Restore last backup.")
            return
        if not self.has_file:
            self.settings_panel.say("Nothing to export.")
            return
        name = stamped_name(
            self.tools.now(), f"{self.shared.layout.id}.lampboard.json", lambda n: (self.tools.home / n).exists()
        )
        path = QFileDialog.getSaveFileName(
            self, "Export Profile", str(self.tools.home / name), "Lampboard Profile (*.lampboard.json)"
        )[0]
        if path:
            self.settings_panel.say(self.write_profile(Path(path)))

    def write_profile(self, path: Path) -> str:
        """Write a Profile and return what to tell the person."""
        data = model.profile_bytes(
            profiles.export(self.saved, self.settings, self.tools.system, self._own_translations())
        )
        failure = write_atomic(path, data)
        if failure:
            return f"The Profile couldn't be saved: {self._plain(failure.kind)}."
        self.log.write("info", "profile.exported", "A Profile was exported")
        return f"Saved {path.name}."

    def _own_translations(self) -> Translations:
        """Return the Translations that are only in the setup's files, not in the ones that ship with Lampboard."""
        shipped = self.tools.shared.translations
        found = {
            app: {n: o for n, o in mine.items() if shipped.get(app, {}).get(n) != o}
            for app, mine in self.files.translations.items()
        }
        return {app: mine for app, mine in found.items() if mine}

    def save_pdf(self) -> None:
        """Ask where to save the saved setup as a PDF."""
        name = stamped_name(
            self.tools.now(), f"{self.shared.layout.id}-layout.pdf", lambda n: (self.tools.home / n).exists()
        )
        path = QFileDialog.getSaveFileName(self, "Save Layout as PDF", str(self.tools.home / name), "PDF (*.pdf)")[0]
        if path:
            self.settings_panel.say(self.write_pdf(Path(path)))

    def _page_looks(self, layer: str) -> Mapping[str, Look]:
        return subjects.fader_button_looks(self._looks(self.saved, layer), self.saved, self.shared.layout, layer)

    def write_pdf(self, path: Path) -> str:
        """Write the PDF and return what to tell the person."""
        pages = [
            Page("Default Layer", self._page_looks(DEFAULT), "What the Pads do when an app has none of its own.")
            if layer.id == DEFAULT
            else Page(
                app_name(layer.id, self.world),
                self._page_looks(layer.id),
                "Faded Pads do the same as on the Default Layer.",
            )
            for layer in self._in_order(self.saved)
        ]
        failure = write_atomic(path, pdf(pages, self.shared.layout, self.tools.now().date().isoformat()))
        if failure:
            return f"The PDF couldn't be saved: {self._plain(failure.kind)}."
        return f"Saved {path.name}."

    def import_profile(self) -> None:
        """Ask for a Profile, check it, and put it in place of this setup."""
        path = QFileDialog.getOpenFileName(self, "Import Profile", str(self.tools.home), "Lampboard Profile (*.json)")[
            0
        ]
        if path:
            self.read_profile(Path(path))

    def read_profile(self, path: Path, then: Callable[[], object] | None = None) -> None:
        """Import a Profile from a file, after showing what's in it."""
        if self.read_only:
            self.settings_panel.say("The Config is broken. Fix it first, with Start fresh or Restore last backup.")
            return
        try:
            profile = model.parse_profile(path.read_bytes(), path.name, self.shared.book)
        except OSError:
            self.settings_panel.say("That file can't be read.")
            return
        if isinstance(profile, Rejected):
            Confirm("This Profile can't be imported.", list(profile.reasons), "", self).exec()
            return
        layout = self.shared.layout
        plugged = self.link.is_connected and self.link.state.controller
        if wrong := profiles.wrong_controller(profile, layout.id, plugged, {layout.id: layout.name}):
            if Confirm(
                "Made for another controller", [wrong], "Load this controller's config" if plugged else "", self
            ).exec():
                self.load()
                self._select(self.selected)
            return
        lines = list(profiles.safety_list(profile.config)) or ["No commands, files or links."]
        if profile.os != self.tools.system:
            lines.insert(
                0, "This Profile comes from another system, so its apps will be marked Missing until you pick new ones."
            )
        if Confirm("Replace your setup with this Profile?", lines, "Import", self).exec():
            self._finish_import(profile, then)

    def _finish_import(self, profile: Profile, then: Callable[[], object] | None) -> None:
        failure = self.store.save_import(profile, profiles.imported_settings(self.settings, profile))
        if failure:
            self.settings_panel.say(f"Nothing was imported: {self._why(failure)}")
            return
        self.log.write("info", "profile.imported", "A Profile was imported")
        self._keep_plain_rows(frozenset())
        self.load()
        self.settings_button.setChecked(False)
        self.side.setCurrentWidget(self.panel)
        self.reload_daemon()

        def scanned() -> None:
            gone = profiles.not_found(self.draft, self.world)
            if gone:
                self.notices.show_notice(
                    "import",
                    "Not found here, and marked Missing: " + ", ".join(gone),
                    (("Close", lambda: self.notices.clear_notice("import")),),
                )
            if then:
                then()

        self.run_scan(scanned)

    # Logs

    def open_help(self) -> None:
        """Open the Help window, or bring it to the front. It's kept, so it opens on the topic it was closed on."""
        self.help.show()
        self.help.raise_()
        self.help.activateWindow()

    def open_logs(self) -> None:
        """Open the Logs Panel."""
        folder = Path(self.settings.log.folder) if self.settings.log.folder else self.tools.places.logs
        self.logs = LogsPanel(folder, self.save_diagnostics, self)
        self.logs.show()

    def save_diagnostics(self, with_setup: bool) -> str:
        """Ask the Daemon for its state, then save the Diagnostics zip. Return what to tell the person."""
        name = stamped_name(self.tools.now(), "lampboard-diagnostics.zip", lambda n: (self.tools.home / n).exists())
        path = QFileDialog.getSaveFileName(self, "Save Diagnostics", str(self.tools.home / name), "Zip (*.zip)")[0]
        return self.write_diagnostics(Path(path), with_setup) if path else ""

    def write_diagnostics(self, path: Path, with_setup: bool) -> str:
        """Save the Diagnostics zip."""
        self.link.send("get_state")
        folder = Path(self.settings.log.folder) if self.settings.log.folder else self.tools.places.logs
        files = tuple(self.store.setup_folder / name for name in self.files.files)
        setup = (*files, self.store.old_path, self.store.settings_path) if with_setup else ()
        found = diagnostics.contents(self.tools.system, self.status, self.link.is_connected, folder, setup)
        failure = write_atomic(path, diagnostics.make_zip(found))
        return f"That didn't work: {self._plain(failure.kind)}." if failure else f"Saved {path.name}."

    # First-Launch Setup

    def open_setup(self) -> None:
        """Open First-Launch Setup."""
        system = self.tools.system
        keys = steps_for(system, "/Applications/" in str(login.find_daemon(system) or "/Applications/"))
        self.setup = SetupScreen([self._step(key) for key in keys], self._setup_done, self)
        self.setup.ended.connect(self._setup_ended)
        self.setup.open()

    def _setup_done(self) -> frozenset[str]:
        done = done_by_daemon(self.link.state, self.link.is_connected)
        if self.login and self.login.on and self.login.method is not login.Method.I3:
            done |= {"login"}
        return done | {"scan"} if self.scan else done

    def _setup_ended(self) -> None:
        self.tools.options.setValue("setupDone", True)
        self.setup = None

    def _step(self, key: str) -> Step:
        i3_only = self.login is not None and self.login.method is login.Method.I3
        send = self.link.send
        clicks: Mapping[str, tuple[Callable[[], object], ...]] = {
            "move": (self._move_app,),
            "login": (self._setup_login, self.start_daemon),
            "accessibility": (self._setup_accessibility,),
            "notifications": (lambda: send("request_notifications"),),
            "scan": (lambda: self.run_scan(self.make_starters), self._setup_import),
        }
        return make_step(key, clicks.get(key, ()), tick="I've added it" if key == "login" and i3_only else "")

    def _setup_accessibility(self) -> None:
        self.link.send("request_accessibility")
        _open_url(_ACCESSIBILITY)

    def _setup_login(self) -> None:
        facts = self.login
        if facts is None or self.setup is None:
            return
        units = login.unit_folder(self.tools.env, self.tools.home)
        outcome = login.turn(True, facts.method, facts.daemon, units, self.tools.runner)
        self.setup.message.setText("\n".join(filter(None, (outcome.text, outcome.line))))
        if outcome.ok:
            self.login = replace(facts, on=True)
            self.settings = replace(self.settings, start_at_login=True)
            self.store.save_settings(self.settings)
        self.setup.refresh()

    def _setup_import(self) -> None:
        path = QFileDialog.getOpenFileName(self, "Import Profile", str(self.tools.home), "Lampboard Profile (*.json)")[
            0
        ]
        if path:
            self.read_profile(Path(path), self._refresh_setup)

    def _refresh_setup(self) -> None:
        if self.setup:
            self.setup.refresh()

    def _move_app(self) -> None:
        daemon = login.find_daemon("mac")
        app = next((p for p in daemon.parents if p.suffix == ".app"), None) if daemon else None
        if app and self.tools.runner(("/usr/bin/ditto", str(app), "/Applications/Lampboard.app"))[0] == 0:
            self.tools.runner(("/usr/bin/open", "-n", "/Applications/Lampboard.app"))
            QApplication.quit()
        elif self.setup:
            self.setup.message.setText(
                "That didn't work. Drag Lampboard to Applications in the Finder, then open it from there."
            )

    def make_starters(self) -> None:
        """Save the Starter Mappings, but only if there's no Config yet."""
        if self.has_file or self.scan is None:
            if self.setup:
                self.setup.refresh()
            return
        if (
            self.store.save_setup(
                reset.make_plan(self.tools.shared, self.scan, None, manager=window_layer(self.tools)).config,
                names=self._names(),
            )
            is None
        ):
            self.load()
            self.reload_daemon()
        if self.setup:
            self.setup.message.setText("Your first Pads are set up. Close this to see them.")
            self.setup.refresh()

    # The window itself

    def showEvent(self, event: QShowEvent) -> None:
        """Connect to the Daemon once the window is up."""
        super().showEvent(event)
        self.view.setFocus()
        QTimer.singleShot(0, self.link.connect_now)

    def closeEvent(self, event: QCloseEvent) -> None:
        """Close, after asking about unsaved changes."""
        if self.dirty or self.settings_panel.dirty:
            event.ignore()
            self.ask_first(self.close)
            return
        self.tools.options.setValue("geometry", self.saveGeometry())
        self.log.write("info", "editor.stop", "The Editor stopped")
        self.link.close()
        super().closeEvent(event)


_SERVICES = {
    "media_control": "the music player",
    "shut_down": "shutdown control",
    "reboot": "shutdown control",
    "lock_screen": "the screen lock",
}
_ACCESSIBILITY = "x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility"


def _read_rows(text: str) -> frozenset[tuple[str, int]]:
    """Read the rows that have None as their color. Anything that isn't one is left out."""
    try:
        listed = json.loads(text)
    except ValueError:
        return frozenset()
    pairs = [each for each in listed if isinstance(each, list) and len(each) == 2] if isinstance(listed, list) else []
    return frozenset((layer, row) for layer, row in pairs if isinstance(layer, str) and isinstance(row, int))


def _first(reasons: Sequence[str], most: int = 6) -> str:
    """Return the first few reasons, one on each line."""
    return "\n".join((*reasons[:most], *(("\u2026",) if len(reasons) > most else ())))


def _kind(failure: Problem) -> str:
    return failure.kind if isinstance(failure, Failure) else "invalid"


def _login_note(facts: LoginFacts | None) -> str:
    if facts is None:
        return ""
    if facts.method is login.Method.GUIX:
        return "Your Guix Home configuration starts Lampboard. To change that, edit it and run guix home reconfigure."
    if facts.method is login.Method.I3 and facts.daemon:
        return "This needs a line in your i3 config:"
    return ""


def _open_folder(folder: str) -> None:
    _open_url(QUrl.fromLocalFile(folder).toString())


def _open_url(url: str) -> None:
    QDesktopServices.openUrl(QUrl(url))
