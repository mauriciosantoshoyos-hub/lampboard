"""The Editor's windows, against a pretend Daemon."""

from __future__ import annotations

import json
import plistlib
import zipfile
from collections.abc import Callable, Sequence
from dataclasses import replace
from pathlib import Path
from typing import TypeAlias

import pytest
from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QContextMenuEvent, QMouseEvent
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QLabel,
    QLineEdit,
    QPushButton,
    QRadioButton,
    QScrollArea,
    QSlider,
    QSpinBox,
)
from pytestqt.qtbot import QtBot

from lampboard_editor import VERSION, data, login, model, reset, rows, starter, subjects
from lampboard_editor.dialogs import AppPicker, Confirm
from lampboard_editor.files import Failure
from lampboard_editor.keyboard import Keyboard
from lampboard_editor.main_window import MainWindow
from lampboard_editor.model import DEFAULT, PRESS_TYPES, Action, Config, Layer, Mapping_, Settings, with_mapping
from lampboard_editor.profiles import safety_list
from lampboard_editor.recorder import Recorder
from lampboard_editor.scan import App, ScanResult
from lampboard_editor.status import Connection, Light
from lampboard_editor.store import Setup, Store
from lampboard_editor.tabs import Tab
from lampboard_editor.tools import LoginFacts, Tools
from lampboard_editor.widgets import Section

from .conftest import FakeDaemon

Open: TypeAlias = Callable[..., MainWindow]


def saved_config(window: MainWindow) -> Config:
    setup = window.store.load_setup()
    assert isinstance(setup, Setup), setup
    return setup.config


def pick_type(window: MainWindow, kind: str, qtbot: QtBot) -> None:
    box = window.panel.type_box
    box.setCurrentIndex(box.findData(kind))
    box.activated.emit(box.currentIndex())
    qtbot.waitUntil(lambda: window.panel.type_box is not box)


def type_in(window: MainWindow, name: str, text: str, qtbot: QtBot) -> None:
    field = next(f for f in window.panel.findChildren(QLineEdit) if f.accessibleName() == name)
    field.clear()
    qtbot.keyClicks(field, text)


def test_map_save_and_reload(qtbot: QtBot, daemon: FakeDaemon, open_window: Open, tools: Tools) -> None:
    window = open_window()
    spot = window.view.rect_of(tools.shared.layout.by_id["pad-3-4"]).center().toPoint()
    qtbot.mouseClick(window.view, Qt.MouseButton.LeftButton, pos=spot)
    assert window.selected == "pad-3-4"
    pick_type(window, "run_command", qtbot)
    window.save()
    assert window.panel.message.text() == "Add a command to Pad, row 3, column 4 before saving."
    type_in(window, "Command", "make tea", qtbot)
    assert daemon.count("reload_config") == 0 and not (tools.places.config / "apc-mini-mk2").exists()
    qtbot.mouseClick(window.panel.save_button, Qt.MouseButton.LeftButton)
    saved = saved_config(window)
    assert saved.layer(DEFAULT).find("pad-3-4") == Mapping_(
        "pad-3-4", Action("run_command", command="make tea"), "white"
    )
    assert saved.layer(DEFAULT).find("pad-8-1") is not None, "a New Config has the System Row's preset"
    qtbot.waitUntil(lambda: daemon.count("reload_config") == 1)
    assert not window.panel.save_button.isEnabled()


def test_a_rejected_reload_shows_why(qtbot: QtBot, daemon: FakeDaemon, open_window: Open) -> None:
    window = open_window()
    daemon.answers["reload_config"] = {"accepted": False, "reason": "apc-mini-mk2.json: /layers: no"}
    window.save()
    qtbot.waitUntil(lambda: "apc-mini-mk2.json: /layers: no" in window.panel.message.text())


def test_unsaved_changes_are_asked_about(qtbot: QtBot, daemon: FakeDaemon, open_window: Open) -> None:
    window = open_window()
    window.save()
    pick_type(window, "lock_screen", qtbot)
    for leave in (
        lambda: window.pick("pad-5-5"),
        lambda: daemon.send({"type": "control_event", "control_id": "pad-5-5", "kind": "press", "value": 127}),
        window.close,
        window.scan_button.click,
        window.settings_button.click,
    ):
        leave()
        qtbot.waitUntil(lambda: "unsaved changes to Pad, row 1, column 1" in window.notices.text_of("ask"))
        window.notices.press("ask", "Cancel")
        assert window.selected == "pad-1-1" and window.dirty and window.isVisible()
        assert not window.settings_button.isChecked()
    window.pick("pad-5-5")
    window.notices.press("ask", "Discard")
    assert window.selected == "pad-5-5" and not window.dirty
    pick_type(window, "reboot", qtbot)
    window.close()
    window.notices.press("ask", "Save")
    assert not window.isVisible()
    assert saved_config(window).layer(DEFAULT).find("pad-5-5")


def test_mapping_mode_follows_the_window(qtbot: QtBot, daemon: FakeDaemon, open_window: Open) -> None:
    window = open_window()
    assert daemon.count("enter_mapping_mode") == 1
    qtbot.waitUntil(lambda: daemon.count("set_mapping_layer") > 0)
    daemon.send({"type": "control_event", "control_id": "fader-2", "kind": "move", "value": 3})
    qtbot.waitUntil(lambda: window.selected == "fader-2")
    pick_type(window, "scroll", qtbot)
    qtbot.waitUntil(
        lambda: {"control": "fader-2", "action": {"type": "scroll"}} in daemon.asked[-1].get("mappings", [])
    )
    daemon.change(locked=True, mapping_mode=False)
    qtbot.wait(50)
    assert daemon.count("enter_mapping_mode") == 1
    daemon.change(locked=False)
    qtbot.waitUntil(lambda: daemon.count("enter_mapping_mode") == 2)
    window.open_logs()
    qtbot.waitUntil(lambda: daemon.count("leave_mapping_mode") == 1)
    assert window.logs is not None
    window.logs.close()
    window.activateWindow()
    qtbot.waitUntil(lambda: daemon.count("enter_mapping_mode") == 3)


def test_unfinished_edits_are_kept_from_the_daemon(qtbot: QtBot, daemon: FakeDaemon, open_window: Open) -> None:
    window = open_window()
    pick_type(window, "open_url", qtbot)
    qtbot.wait(20)
    assert all(m["control"] != "pad-1-1" for m in daemon.asked[-1]["mappings"])
    type_in(window, "Link", "https://e.org", qtbot)
    qtbot.waitUntil(lambda: any(m["control"] == "pad-1-1" for m in daemon.asked[-1]["mappings"]))


def test_fixed_controls_open_no_panel(daemon: FakeDaemon, open_window: Open) -> None:
    window = open_window()
    for control, title in {
        "side-1": "Clip Stop: switches layers", "side-2": "Solo: open another window", "side-8": "MIDI Mode", "shift": "Opens the Editor", "fader-button-3": "Fader button: mute, or scrolling on and off", "fader-master": "Scroll switch",
    }.items():  # fmt: skip
        window.pick(control)
        assert title in [w.text() for w in window.panel.findChildren(type(window.hint))]


def test_layers(qtbot: QtBot, daemon: FakeDaemon, open_window: Open, monkeypatch: pytest.MonkeyPatch) -> None:
    window = open_window()
    window.save()

    def choose(self: AppPicker) -> int:
        self.chosen = "emacs.desktop"
        return 1

    monkeypatch.setattr(AppPicker, "exec", choose)
    window.add_layer()
    assert window.layer == "emacs.desktop" and window.dirty
    window._select("pad-8-1")
    assert any("Default Layer only" in w.text() for w in window.panel.findChildren(type(window.hint)))
    window._select("pad-1-1")
    pick_type(window, "lock_screen", qtbot)
    assert window.draft.layer("emacs.desktop").find("pad-1-1") == Mapping_("pad-1-1", Action("lock_screen"))
    monkeypatch.setattr(Confirm, "exec", lambda self: 1)
    window.delete_layer()
    assert [layer.id for layer in window.draft.layers] == [DEFAULT]


def test_ready_made_layers(
    qtbot: QtBot, daemon: FakeDaemon, open_window: Open, tools: Tools, monkeypatch: pytest.MonkeyPatch
) -> None:
    window = open_window()
    window.save()
    asked: list[str] = []

    def agree(self: Confirm) -> int:
        asked.append(self.windowTitle())
        return 1

    monkeypatch.setattr(Confirm, "exec", agree)
    window.reset_to_defaults()
    qtbot.waitUntil(lambda: len(window.saved.layers) > 1)
    assert asked and [layer.id for layer in window.saved.layers] == [
        DEFAULT, "emacs.desktop", "firefox.desktop", "kitty.desktop",
    ]  # fmt: skip
    assert list(tools.places.config.glob("apc-mini-mk2/backups/*.bak")), "the old setup is backed up"
    monkeypatch.setattr("lampboard_editor.main_window.window_layer", lambda _: "i3")

    def choose(self: AppPicker) -> int:
        assert self.list.item(0).text() == "i3 (window manager)"
        self.chosen = "i3"
        return 1

    monkeypatch.setattr(AppPicker, "exec", choose)
    window.add_layer()
    assert window.layer == "i3" and window.save()
    tab = next(b for b in window.header.findChildren(QPushButton) if b.text() == "i3")
    qtbot.waitUntil(lambda: tab.visibleRegion().boundingRect().height() >= tab.height() > 20)
    base = window.saved.layer(DEFAULT)
    assert base.find("pad-1-8") == Mapping_("pad-1-8", Action("show_layer", layer="i3"), "white")
    window._switch_layer(DEFAULT)
    window._select("pad-1-8")
    assert window.panel.type_box.currentText() == "Show Layer"
    path = tools.home / "layout.pdf"
    assert window.write_pdf(path) == "Saved layout.pdf."
    data = path.read_bytes()
    assert data.startswith(b"%PDF") and data.count(b"/Type /Page\n") == 5


def test_resetting_the_settings_too(
    qtbot: QtBot, daemon: FakeDaemon, open_window: Open, tools: Tools, monkeypatch: pytest.MonkeyPatch
) -> None:
    window = open_window()
    mine = Settings(held_key_notice=False, translations={"emacs.desktop": {"Copy": model.Override("C-c")}})
    window.settings_button.click()
    window.settings_panel._set(mine)
    assert window.save_settings() and window.settings == mine
    answers = [0, Confirm.OTHER, 1]
    seen: list[list[str]] = []

    def answer(self: Confirm) -> int:
        seen.append([b.text() for b in self.findChildren(QPushButton)])
        return answers.pop(0)

    monkeypatch.setattr(Confirm, "exec", answer)
    for left, wanted, there in ((2, mine, False), (1, mine, True), (0, Settings(), True)):
        window.settings_button.setChecked(True)
        window._show_settings()
        top = window.settings_panel.findChildren(QPushButton)
        next(b for b in top if b.text().startswith("Reset to Defaults")).click()
        qtbot.waitUntil(lambda left=left: len(answers) == left and not window._scanning)  # type: ignore[misc]
        assert window.settings == wanted and window.store.load_settings() == wanted
        assert (len(window.saved.layers) > 1) == there
    assert seen[0] == ["Cancel", "Only My Pads", "Reset Everything"]
    assert window.side.currentWidget() is window.panel and window.panel.message.text().startswith("Reset.")


def test_resetting_from_a_terminal(tools: Tools) -> None:
    store = Store(tools.places.config, tools.shared.book, tools.now, tools.shared.apps)
    store.save_settings(Settings(held_key_notice=False))
    store.setup_folder.mkdir()
    (store.setup_folder / "mine.json").write_text("{ oops")
    asked: list[str] = []

    def say(answer: str) -> Callable[[str], str]:
        def ask(question: str) -> str:
            asked.append(question)
            if not answer:
                raise EOFError
            return answer

        return ask

    assert reset.from_terminal(tools, store, pads_only=False, yes=False, ask=say("n")) == (
        "Nothing was changed.",
        False,
    )
    assert "--yes" in reset.from_terminal(tools, store, pads_only=False, yes=False, ask=say(""))[0]
    assert "Firefox, kitty, Emacs" in asked[0] and "translations" in asked[0]
    assert (store.setup_folder / "mine.json").exists() and not store.backup_folder.exists()

    text, done = reset.from_terminal(tools, store, pads_only=True, yes=False, ask=say("y"))
    assert done and str(store.backup_folder) in text and "translations" not in asked[2]
    assert store.load_settings() == Settings(held_key_notice=False)
    setup = store.load_setup()
    assert (
        isinstance(setup, Setup) and not any(f.problems for f in setup.files.values()) and len(setup.config.layers) == 4
    )
    assert not (store.setup_folder / "mine.json").exists() and len(list(store.backup_folder.glob("*mine*"))) == 1

    # A Settings file that can't be read is put right as well.
    store.settings_path.write_text("{ oops")
    assert reset.from_terminal(tools, store, pads_only=False, yes=True, ask=say("n"))[1]
    assert store.load_settings() == Settings() and len(asked) == 3
    assert len(list(store.backup_folder.iterdir())) == 1, "files that stay the same aren't backed up again"


def test_the_app_picker(qtbot: QtBot) -> None:
    picker = AppPicker([("a.desktop", "Ann"), ("b.desktop", "Bob")], {"lampboard-editor.desktop"}, scanned=True)
    qtbot.addWidget(picker)
    add = next(b for b in picker.findChildren(QPushButton) if b.text() == "Add")
    qtbot.keyClicks(picker.field, "bo")
    assert picker.list.item(0).isHidden() and not add.isEnabled()
    picker.list.item(1).setSelected(True)
    add.click()
    assert picker.chosen == "b.desktop"
    picker.field.setText("lampboard-editor.desktop")
    assert not add.isEnabled()
    picker.field.setText("new.desktop")
    assert add.isEnabled()


def test_the_test_button(qtbot: QtBot, daemon: FakeDaemon, open_window: Open) -> None:
    window = open_window()
    pick_type(window, "launch_app", qtbot)
    qtbot.mouseClick(window.panel.test_button, Qt.MouseButton.LeftButton)
    assert window.panel.message.text() == "Add an app to test this." and daemon.count("test_action") == 0
    window._edited(Mapping_("pad-1-1", Action("launch_app", app="gone.desktop"), "white"))
    window._show_panel()
    daemon.answers["test_action"] = {"ok": False, "error_kind": "app_not_found"}
    window.test()
    qtbot.waitUntil(lambda: window.panel.message.text() == "Couldn't find the app gone.desktop.")
    daemon.answers.clear()
    window._countdown.setInterval(30)
    window._edited(Mapping_("pad-1-1", Action("send_shortcut", keys="C-c"), "white"))
    window._show_panel()
    window.test()
    assert window.panel.message.text() == "Sending in 2 seconds. Switch to the app you want."
    qtbot.waitUntil(lambda: window.panel.message.text() == "It worked.")
    window._select("fader-1")
    pick_type(window, "volume", qtbot)
    assert not window.panel.test_button.isEnabled()


def test_recording(qtbot: QtBot) -> None:
    field = Recorder(Keyboard(), mac=False)
    qtbot.addWidget(field)
    field.show()
    field.start()
    qtbot.keyClick(field, Qt.Key.Key_X, Qt.KeyboardModifier.ControlModifier)
    qtbot.keyClick(field, Qt.Key.Key_A, Qt.KeyboardModifier.ShiftModifier | Qt.KeyboardModifier.AltModifier)
    qtbot.keyPress(field, Qt.Key.Key_R)
    qtbot.keyPress(field, Qt.Key.Key_E)
    qtbot.keyRelease(field, Qt.Key.Key_R)
    qtbot.keyRelease(field, Qt.Key.Key_E)
    qtbot.keyClick(field, Qt.Key.Key_Tab)
    qtbot.keyClick(field, Qt.Key.Key_Escape)
    qtbot.keyClick(field, Qt.Key.Key_Control)
    assert field.text() == "C-x M-S-a r e Tab Escape C-\u2026"
    field.stop()
    assert field.text() == "C-x M-S-a r e Tab Escape Control_L", "with no key after it, a modifier stands alone"
    qtbot.keyClick(field, Qt.Key.Key_Z)
    assert field.text().endswith("Control_L")


def test_recording_one_key_at_a_time(qtbot: QtBot) -> None:
    field = Recorder(Keyboard(), mac=False)
    qtbot.addWidget(field)
    field.show()
    field.start()
    heard: list[str] = []
    field.recorded.connect(heard.append)
    for key in (Qt.Key.Key_Super_L, Qt.Key.Key_Shift):
        qtbot.keyClick(field, key)
    assert field.text() == "S-s-\u2026" and not heard
    qtbot.keyClick(field, Qt.Key.Key_Q)
    assert field.text() == "S-s-q"
    qtbot.keyClick(field, Qt.Key.Key_G)
    field.stop()
    assert heard == ["S-s-q", "S-s-q g"]


def test_record_button(qtbot: QtBot, daemon: FakeDaemon, open_window: Open) -> None:
    window = open_window()
    pick_type(window, "send_shortcut", qtbot)
    recorder = window.panel.recorder
    assert recorder is not None
    record = next(b for b in window.panel.findChildren(QPushButton) if b.text() == "Record")
    record.click()
    assert record.text() == "Done"
    qtbot.keyClick(recorder, Qt.Key.Key_G, Qt.KeyboardModifier.ControlModifier)
    record.click()
    assert record.text() == "Record" and not recorder.recording
    assert window.panel.action == Action("send_shortcut", keys="C-g")


def test_broken_config(qtbot: QtBot, daemon: FakeDaemon, open_window: Open, tools: Tools) -> None:
    folder = tools.places.config
    folder.mkdir(parents=True)
    good = model.config_bytes(Config("apc-mini-mk2", (Layer(DEFAULT, (Mapping_("pad-1-1", Action("reboot")),)),)))
    (folder / "2026-01-01T000000-apc-mini-mk2.v1.json.bak").write_bytes(good)
    (folder / "apc-mini-mk2.json").write_text("{ nope")
    window = open_window()
    assert window.notices.text_of("config").startswith("Config is broken.\napc-mini-mk2.json: invalid JSON at line 1")
    assert window.read_only and not window.panel.findChildren(QLineEdit)
    window.notices.press("config", "Restore last backup")
    assert not window.read_only and not window.notices.text_of("config")
    assert window.saved.layer(DEFAULT).find("pad-1-1") == Mapping_("pad-1-1", Action("reboot"))
    qtbot.waitUntil(lambda: daemon.count("reload_config") == 1)
    (folder / "apc-mini-mk2.json").write_text('{"schema":1}')
    window.load()
    window.notices.press("config", "Start fresh")
    assert window.saved.layer(DEFAULT).find("pad-8-1") is not None
    (folder / "settings.json").write_text('{"schema":1,"log":5}')
    window.load()
    assert window.notices.text_of("settings").startswith("The Settings file is broken.") and not window.read_only
    window.notices.press("settings", "Start fresh")
    assert window.store.load_settings() == Settings()


def test_a_mistake_in_an_apps_file(qtbot: QtBot, daemon: FakeDaemon, open_window: Open, tools: Tools) -> None:
    """The rest of the setup works, the Pads in question are red, and a change on disk shows up by itself."""
    folder = tools.places.config / "apc-mini-mk2"
    window = open_window()
    window.save()
    layer = '{"name":"Zed","linux":{"id":"zed.desktop","shortcuts":{"Zed: Go":"C-g"},"layer":[%s]}}'
    file = folder / "zed.json"

    def change(text: str) -> None:
        file.write_text(text)
        window._look_for_changes()

    change(layer % '{"color":"sky","shortcuts":["Zed: Go","Zed: Gone","Copy"]}')
    assert [each.id for each in window.draft.layers] == [DEFAULT, "zed.desktop"]
    said = window.notices.text_of("file zed.json")
    assert said.startswith(
        "There's a mistake in zed.json, so one of its Pads is red.\nzed.json: /linux/layer/0/shortcuts/1"
    )
    window.pick_layer("zed.desktop")
    looks = window._looks(window.draft, "zed.desktop")
    assert [looks[f"pad-2-{x}"].color for x in (1, 2, 3)] == ["sky", "red", "sky"]
    assert looks["pad-2-1"].label == "Go", "a file's own shortcuts are known, so it isn't Missing"
    qtbot.waitUntil(lambda: any(a["type"] == "set_mapping_layer" and a["layer"] == "zed.desktop" for a in daemon.asked))
    sent = [a for a in daemon.asked if a["type"] == "set_mapping_layer"][-1]["mappings"]
    assert {"control": "pad-2-2", "color": "sky", "action": {"type": "broken"}} in sent or {
        "control": "pad-2-2",
        "action": {"type": "broken"},
    } in sent

    # A red Pad can be set again here.
    window.pick("pad-2-2")
    assert any("there's no shortcut with this name" in w.text() for w in window.panel.findChildren(QLabel))
    pick_type(window, "reboot", qtbot)
    assert window.save() and not window.notices.text_of("file zed.json")
    assert '"Zed: Go": "C-g"' in file.read_text()

    # With a mistake that isn't about one Pad, they're all red, and nothing can be edited until it's settled.
    good = file.read_text()
    change(good.replace('"mappings"', '"mapings"'))
    assert "so part of it isn't used" in window.notices.text_of("file zed.json")
    change("{")
    assert "zed.json, so part of it isn't used" in window.notices.text_of("file zed.json"), "nothing says whose it is"
    change(good[:-5])
    assert "zed.json, so all of its Pads are red" in window.notices.text_of("file zed.json")
    window.pick_layer("zed.desktop")
    window.pick("pad-3-3")
    assert window._looks(window.draft, "zed.desktop")["pad-3-3"].color == "red"
    assert not window.panel.findChildren(QLineEdit) and not window.read_only
    daemon.change(paused=True)
    qtbot.waitUntil(lambda: window.pause_button.text() == "Resume")
    window.pick("shift")
    daemon.change(paused=False)
    qtbot.waitUntil(lambda: window.pause_button.text() == "Pause")
    window.pick_layer(DEFAULT)
    window.pick("pad-5-5")
    pick_type(window, "reboot", qtbot)
    assert window.save() and file.read_text() == good[:-5], "other Layers can still be edited"
    window.notices.press("file zed.json", "Start fresh")
    assert not window.notices.text_of("file zed.json") and window.draft.layer("zed.desktop").mappings == ()

    # Unsaved edits come first.
    pick_type(window, "nothing", qtbot)
    file.unlink()
    window._look_for_changes()
    assert window.dirty and len(window.draft.layers) == 2


def test_the_old_single_file_is_converted(daemon: FakeDaemon, open_window: Open, tools: Tools) -> None:
    folder = tools.places.config
    folder.mkdir(parents=True)
    old = Config("apc-mini-mk2", (Layer(DEFAULT, (Mapping_("pad-1-1", Action("reboot")),)), Layer("kitty.desktop")))
    (folder / "apc-mini-mk2.json").write_bytes(model.config_bytes(old))
    window = open_window()
    assert window.saved == old and not window.read_only
    assert sorted(p.name for p in (folder / "apc-mini-mk2").iterdir()) == ["default.json", "kitty.json"]
    assert not (folder / "apc-mini-mk2.json").exists() and len(list(folder.glob("*-apc-mini-mk2.v1.json.bak"))) == 1


def test_scan_and_starter_mappings(qtbot: QtBot, daemon: FakeDaemon, open_window: Open, tools: Tools) -> None:
    window = open_window()
    assert not (tools.places.config / "scan.json").exists(), "a Scan never starts by itself"
    window.open_setup()
    assert window.setup is not None
    window.setup.show_step(2)
    scan = next(b for b in window.setup.findChildren(QPushButton) if b.text() == "Scan System")
    scan.click()
    qtbot.waitUntil(lambda: window.setup is not None and window.setup.is_done("scan") and window.has_file)
    assert window.notices.text_of("scan").startswith("Found 3 apps and ")
    base = window.saved.layer(DEFAULT)
    assert [m.action.app for m in base.mappings if m.action.type == "launch_app"] == [
        "firefox.desktop",
        "kitty.desktop",
        "emacs.desktop",
    ]
    assert base.find("fader-1") == Mapping_("fader-1", Action("volume"))
    qtbot.waitUntil(lambda: daemon.count("reload_config") >= 2)
    window.setup.close()
    assert tools.options.value("setupDone", False, bool)
    (Path(tools.env["XDG_DATA_HOME"]) / "applications/kitty.desktop").unlink()
    window.run_scan()
    qtbot.waitUntil(lambda: "Removed: kitty." in window.notices.text_of("scan"))
    window.pick("pad-1-2")
    assert any(w.text().startswith("Missing: this app") for w in window.panel.findChildren(type(window.hint)))


def test_settings(qtbot: QtBot, daemon: FakeDaemon, open_window: Open, tools: Tools) -> None:
    window = open_window()
    window.save()
    window.settings_button.click()
    panel = window.settings_panel
    panel.notice_box.click()
    apps = next(b for b in panel.findChildren(QComboBox) if b.findData("emacs.desktop") >= 0)
    apps.setCurrentIndex(apps.findData("emacs.desktop"))
    qtbot.wait(1)  # the last app's fields are deleted once the event loop runs
    copy = next(f for f in panel.keys_grid.findChildren(QLineEdit) if f.accessibleName() == "Copy in this app")
    assert copy.text() == "M-w"
    copy.clear()
    qtbot.keyClicks(copy, "C-nokey")
    assert not tools.places.config.joinpath("settings.json").exists()
    assert not window.save_settings() and "isn't a key Lampboard knows" in panel.message.text()
    copy.clear()
    qtbot.keyClicks(copy, "C-/")
    panel._log(max_file_mb=20)
    assert not window.save_settings() and "12 MB at most" in panel.message.text()
    panel._log(max_file_mb=5, level="debug")
    before = tools.places.config.joinpath("apc-mini-mk2/default.json").read_bytes()
    assert window.save_settings()
    saved = window.store.load_settings()
    assert isinstance(saved, Settings) and not saved.held_key_notice and saved.log.level == "debug"
    assert saved.translations == {"emacs.desktop": {"Copy": model.Override("C-slash")}}
    assert tools.places.config.joinpath("apc-mini-mk2/default.json").read_bytes() == before
    qtbot.waitUntil(lambda: daemon.count("reload_config") == 2)
    panel.notice_box.click()
    window.settings_button.click()
    assert "unsaved changes to settings" in window.notices.text_of("ask")
    window.notices.press("ask", "Discard")
    assert not window.settings_button.isChecked()


def test_the_held_key_reminder_opens_its_switch(qtbot: QtBot, daemon: FakeDaemon, open_window: Open) -> None:
    window = open_window()
    daemon.send({"type": "show", "target": "held_key_notice"})
    qtbot.waitUntil(lambda: window.settings_button.isChecked())
    assert window.settings_panel.notice_box.isChecked(), "it only opens the switch, and changes nothing"


def test_shift_brings_the_editor_forward(qtbot: QtBot, daemon: FakeDaemon, open_window: Open) -> None:
    window = open_window()
    window.pick("pad-3-3")
    window.showMinimized()
    daemon.send({"type": "show", "target": "editor"})
    qtbot.waitUntil(lambda: not window.isMinimized())
    assert window.selected == "pad-3-3" and window.layer == DEFAULT, "and changes nothing in it"


def test_profiles(
    qtbot: QtBot, daemon: FakeDaemon, open_window: Open, tools: Tools, monkeypatch: pytest.MonkeyPatch
) -> None:
    window = open_window()
    window.save()
    file = tools.home / "a.lampboard.json"
    assert window.write_profile(file) == "Saved a.lampboard.json."
    raw = json.loads(file.read_text())
    raw["layers"][0]["mappings"] = [{"control": "pad-1-1", "action": {"type": "launch_app", "app": "gone.desktop"}}]
    file.write_text(json.dumps(raw))
    asked: list[str] = []
    answer = 0

    def answered(self: Confirm) -> int:
        asked.append(" ".join(w.text() for w in self.findChildren(type(window.hint))))
        return answer

    monkeypatch.setattr(Confirm, "exec", answered)
    window.read_profile(file)
    assert "No commands, files or links." in asked[0] and window.saved.layer(DEFAULT).find("pad-8-1")
    answer = 1
    window.read_profile(file)
    qtbot.waitUntil(lambda: "gone.desktop" in window.notices.text_of("import"))
    assert window.saved.layer(DEFAULT).find("pad-8-1") is None
    raw["controller"] = "launchpad"
    file.write_text(json.dumps(raw))
    answer = 0
    window.read_profile(file)
    assert "made for launchpad" in asked[-1] and "Load this controller's config" not in asked[-1]


def test_link_troubles(qtbot: QtBot, daemon: FakeDaemon, open_window: Open, tools: Tools) -> None:
    window = open_window()
    link = window.link
    link._retry.setInterval(50)
    daemon.stop()
    qtbot.waitUntil(lambda: window.status.text == "Daemon not started")
    assert window.start_button.isVisible() and not window.pause_button.isEnabled()
    assert not window.panel.test_button.isEnabled() and window.status.light is Light.RED
    silent = FakeDaemon(tools.places.socket)
    silent.greets = False
    link._hello.setInterval(50)
    qtbot.waitUntil(lambda: link.connection is Connection.NOT_ANSWERING)
    silent.greets = True
    qtbot.waitUntil(lambda: link.is_connected)
    silent.wires[-1].write(b"not json\n")
    qtbot.waitUntil(lambda: not link.is_connected)
    qtbot.waitUntil(lambda: link.is_connected)
    silent.protocol = 9
    silent.wires[-1].abort()
    qtbot.waitUntil(lambda: link.connection is Connection.MISMATCH)
    tries = len(silent.wires)
    qtbot.wait(200)
    assert len(silent.wires) == tries and window.status.text == "Daemon protocol 9, Editor protocol 1"
    silent.stop()


def test_halted_and_paused(qtbot: QtBot, daemon: FakeDaemon, open_window: Open) -> None:
    window = open_window()
    window.pause_button.click()
    qtbot.waitUntil(lambda: daemon.count("pause") == 1)
    daemon.change(paused=True, causes=[{"code": "paused"}])
    qtbot.waitUntil(lambda: window.pause_button.text() == "Resume")
    daemon.change(halted=True, causes=[{"code": "halted_full"}, {"code": "paused"}])
    qtbot.waitUntil(lambda: "logs are full" in window.notices.text_of("halted"))
    assert not window.pause_button.isEnabled() and window.status.light is Light.RED
    window.notices.press("halted", "Retry")
    qtbot.waitUntil(lambda: daemon.count("retry_halt") == 1)
    daemon.change(halted=False, causes=[])
    qtbot.waitUntil(lambda: not window.notices.text_of("halted"))


def test_diagnostics(qtbot: QtBot, daemon: FakeDaemon, open_window: Open, tools: Tools) -> None:
    window = open_window()
    window.save()
    for with_setup in (False, True):
        path = tools.home / f"{with_setup}.zip"
        window.write_diagnostics(path, with_setup)
        with zipfile.ZipFile(path) as z:
            names = set(z.namelist())
        assert names == {"about.json", "daemon.log", "editor.log"} | ({"default.json"} if with_setup else set())
    qtbot.waitUntil(lambda: daemon.count("get_state") == 2)


def test_a_failed_save_keeps_the_edits(
    qtbot: QtBot, daemon: FakeDaemon, open_window: Open, monkeypatch: pytest.MonkeyPatch
) -> None:
    window = open_window()
    window.save()
    pick_type(window, "lock_screen", qtbot)
    monkeypatch.setattr("lampboard_editor.store.back_up", lambda *_, **__: Failure("ENOSPC"))
    assert not window.save() and window.dirty and window.panel.message.text() == "The disk is full"


def test_arrow_keys_move_between_controls(qtbot: QtBot, daemon: FakeDaemon, open_window: Open) -> None:
    window = open_window()
    for key, control in ((Qt.Key.Key_Right, "pad-1-2"), (Qt.Key.Key_Down, "pad-2-2"), (Qt.Key.Key_Left, "pad-2-1")):
        qtbot.keyClick(window.view, key)
        assert window.selected == control


def test_every_control_can_be_clicked(daemon: FakeDaemon, open_window: Open, tools: Tools) -> None:
    window = open_window()
    for c in tools.shared.layout.controls:
        assert window.view.control_at(window.view.rect_of(c).center()) == c.id
    assert window.view.control_at(QPoint(1, 1).toPointF()) == ""


def test_themes(daemon: FakeDaemon, open_window: Open, tools: Tools) -> None:
    window = open_window()
    window._apply_theme("light")
    assert tools.options.value("theme") == "light" and not (tools.places.config / "settings.json").exists()


def test_nothing_is_cut_off_in_the_side_panel(
    qtbot: QtBot, daemon: FakeDaemon, open_window: Open, monkeypatch: pytest.MonkeyPatch
) -> None:
    window = open_window()
    window.login = LoginFacts(login.Method.I3, Path("/home/someone/.guix-profile/bin/lampboard-daemon"), True, False)
    long = tuple(
        App(f"{n}.desktop", f"An app with quite a long name, number {n}, for looking at files") for n in range(3)
    )
    window.scan = ScanResult(long, (), 0, True)

    def fits() -> None:
        for width in (window.minimumSizeHint().width(), 1180, 2576):
            window.resize(width, 900)
            QApplication.processEvents()
            scroll = next(s for s in window.side.findChildren(QScrollArea) if s.isVisible())
            body = scroll.widget()
            assert body is not None and body.width() <= scroll.viewport().width(), f"too wide at {width}"

    for kind in (*PRESS_TYPES, "volume", "scroll", "range"):
        control = "fader-3" if kind in ("volume", "scroll", "range") else "pad-3-3"
        window.draft = with_mapping(window.saved, DEFAULT, Mapping_(control, Action(kind, app="1.desktop"), "sky"))
        window.selected = control
        window.refresh()
        fits()
    window.draft = window.saved
    window.settings_button.click()
    fits()
    line = next(f for f in window.settings_panel.findChildren(QLineEdit) if f.text().startswith("exec "))
    assert line.text() == "exec --no-startup-id /home/someone/.guix-profile/bin/lampboard-daemon"
    holder = line.parentWidget()
    assert holder is not None
    next(b for b in holder.findChildren(QPushButton) if b.text() == "Copy").click()
    assert QApplication.clipboard().text() == line.text()


def test_the_version_is_in_the_title(daemon: FakeDaemon, open_window: Open) -> None:
    window = open_window()
    assert window.windowTitle() == f"Lampboard {VERSION}"
    assert VERSION in [each.text() for each in window.header.findChildren(QLabel)]


def test_exit(qtbot: QtBot, daemon: FakeDaemon, open_window: Open) -> None:
    window = open_window()
    window.pick("pad-1-1")
    pick_type(window, "reboot", qtbot)
    window.header.exit_button.click()
    assert window.isVisible() and "unsaved changes" in window.notices.text_of("ask")
    window.notices.press("ask", "Discard")
    assert not window.isVisible()


def test_a_scroll_faders_feel(qtbot: QtBot, daemon: FakeDaemon, open_window: Open) -> None:
    window = open_window()
    window.pick("fader-3")
    pick_type(window, "scroll", qtbot)

    def field(kind: type[QSpinBox] | type[QSlider], name: str) -> QSpinBox | QSlider:
        return next(w for w in window.panel.findChildren(kind) if w.accessibleName() == name)

    assert (field(QSpinBox, "Dead zone").value(), field(QSpinBox, "Max speed").value()) == (13, 40)
    field(QSlider, "Dead zone").setValue(5)
    field(QSpinBox, "Max speed").setValue(80)
    assert field(QSpinBox, "Dead zone").value() == 5 and field(QSlider, "Max speed").value() == 80
    assert window.save()
    assert saved_config(window).layer(DEFAULT).find("fader-3") == Mapping_(
        "fader-3", Action("scroll", dead_zone=5, max_speed=80)
    )
    window.pick("pad-1-1")
    window.pick("fader-3")
    assert field(QSpinBox, "Dead zone").value() == 5
    field(QSlider, "Dead zone").setValue(13)
    field(QSlider, "Max speed").setValue(40)
    assert window.save()
    text = (window.store.setup_folder / "default.json").read_text()
    assert '{ "control": "fader-3", "action": { "type": "scroll" } }' in text, "the usual values aren't saved"


def test_a_fader_as_a_range(qtbot: QtBot, daemon: FakeDaemon, open_window: Open) -> None:
    window = open_window()
    window.pick("fader-3")
    pick_type(window, "range", qtbot)

    def number(name: str) -> QSpinBox:
        return next(w for w in window.panel.findChildren(QSpinBox) if w.accessibleName() == name)

    def saved() -> Action:
        found = saved_config(window).layer(DEFAULT).find("fader-3")
        assert found is not None
        return found.action

    assert (number("Min").value(), number("Max").value()) == (0, 255)
    assert window.save() and saved() == Action("range", max=255)
    number("Min").setValue(-10)
    number("Max").setValue(0)
    assert window.save() and saved() == Action("range", min=-10, max=0), "0 isn't the same as left out"
    assert window._looks(window.draft, DEFAULT)["fader-3"].label == "-10 to 0"
    number("Decimals").setValue(3)
    assert window.save() and saved() == Action("range", min=-10, max=0, decimals=3)
    number("Decimals").setValue(0)

    to = next(b for b in window.panel.findChildren(QComboBox) if b.findText("A command") >= 0)
    command = next(w for w in window.panel.findChildren(QLineEdit) if w.accessibleName() == "Command")
    assert command.isHidden() or not command.isVisible()
    to.setCurrentIndex(1)
    to.activated.emit(1)
    assert not window.save(), "it needs a command"
    type_in(window, "Command", "light {value}", qtbot)
    assert window.save() and saved() == Action("range", min=-10, max=0, send_to="command", command="light {value}")
    assert safety_list(window.saved) == ("Runs a command: light {value}",), "an import shows it"
    window.pick("pad-1-1")
    window.pick("fader-3")
    to = next(b for b in window.panel.findChildren(QComboBox) if b.findText("A command") >= 0)
    assert to.currentText() == "A command"
    to.setCurrentIndex(0)
    to.activated.emit(0)
    assert window.save() and saved() == Action("range", min=-10, max=0)


def drag(window: MainWindow, source: str, target: str, qtbot: QtBot, *, cancel: bool = False) -> None:
    view, by_id = window.view, window.shared.layout.by_id
    start, end = (view.rect_of(by_id[c]).center().toPoint() for c in (source, target))
    left = Qt.MouseButton.LeftButton
    qtbot.mousePress(view, left, pos=start)
    for at in ((start * 2 + end) / 3, end):
        move = QMouseEvent(
            QEvent.Type.MouseMove, at.toPointF(), view.mapToGlobal(at).toPointF(), left, left, Qt.KeyboardModifier(0)
        )
        QApplication.sendEvent(view, move)
    view.grab()  # draws it while it's being dragged
    if cancel:
        qtbot.keyClick(view, Qt.Key.Key_Escape)
    qtbot.mouseRelease(view, left, pos=end)


def test_dragging_pads(qtbot: QtBot, daemon: FakeDaemon, open_window: Open) -> None:
    window = open_window()
    copy, cut = (window.saved.layer(DEFAULT).find(f"pad-8-{x}") for x in (1, 2))
    assert copy and cut
    drag(window, "pad-8-1", "pad-3-3", qtbot)
    now = window.draft.layer(DEFAULT)
    assert now.find("pad-3-3") == replace(copy, control="pad-3-3") and now.find("pad-8-1") is None
    assert window.selected == "pad-3-3" and window.dirty and window.panel.message.text().startswith("Moved.")

    # The next drag doesn't stop to ask about the first one.
    drag(window, "pad-3-3", "pad-8-2", qtbot)
    now = window.draft.layer(DEFAULT)
    assert now.find("pad-8-2") == replace(copy, control="pad-8-2") and now.find("pad-3-3") == replace(
        cut, control="pad-3-3"
    )
    assert window.panel.message.text().startswith("Swapped.") and not window.notices.text_of("ask")
    window.pick("pad-1-1")
    assert "unsaved changes to your Pads" in window.notices.text_of("ask")
    window.notices.press("ask", "Save")
    assert saved_config(window) == window.draft and window.selected == "pad-1-1"

    # Nothing moves to another kind of Control, from an empty Pad, to nowhere, or after Escape.
    before = window.draft
    for source, target in (("pad-8-2", "side-3"), ("pad-8-2", "shift"), ("pad-5-5", "pad-8-2"), ("pad-8-2", "fader-1")):
        drag(window, source, target, qtbot)
    drag(window, "pad-8-2", "pad-5-5", qtbot, cancel=True)
    assert window.draft == before and window.selected == "pad-1-1"

    # On an app's Layer, its own Pads move, but not the ones that show through, or the System Row.
    window.draft = with_mapping(window.draft, "emacs.desktop", Mapping_("pad-2-1", Action("reboot")))
    window._switch_layer("emacs.desktop")
    window.save()
    before = window.draft
    for source, target in (("pad-3-3", "pad-4-4"), ("pad-2-1", "pad-8-8"), ("pad-8-2", "pad-2-2")):
        drag(window, source, target, qtbot)
    assert window.draft == before
    drag(window, "pad-2-1", "pad-3-3", qtbot)
    assert window.draft.layer("emacs.desktop").mappings == (Mapping_("pad-3-3", Action("reboot")),)
    assert window.draft.layer(DEFAULT) == before.layer(DEFAULT)
    window.draft = window.saved


def test_a_red_pad_can_be_dragged() -> None:
    raw = '{"control": "pad-2-1", "action": {"type": "jump"}}'
    red = Mapping_("pad-2-1", Action("broken", name="why", command=raw))
    moved = model.with_moved(Config("c", (Layer(DEFAULT, (red,)),)), DEFAULT, "pad-2-1", "pad-3-1")
    assert model.mappings_json(moved.layers[0]) == [{"control": "pad-3-1", "action": {"type": "jump"}}]


SINKS = """Sink #1
\tState: RUNNING
\tName: speakers
\tDescription: Built-in Audio
\tDriver: PipeWire

Sink #7
\tName: bluez_output.AA_BB_CC_DD_EE_FF.1
\tDescription: My Headset
\tProperties:
\t\tdevice.description = "Name: not this"
"""


def test_a_volume_fader_for_one_output(qtbot: QtBot, daemon: FakeDaemon, open_window: Open) -> None:
    answers = [SINKS]
    window = open_window(runner=lambda args: (0, answers[0]) if "pactl" in args else (127, ""))
    window.pick("fader-4")
    pick_type(window, "volume", qtbot)

    def box() -> QComboBox:
        return next(b for b in window.panel.findChildren(QComboBox) if b.accessibleName() == "Output")

    qtbot.waitUntil(lambda: box().count() == 3)
    assert [box().itemText(i) for i in range(3)] == ["Default output", "Built-in Audio", "My Headset"]
    assert box().currentIndex() == 0
    box().setCurrentIndex(2)
    box().activated.emit(2)
    assert next(w for w in window.panel.findChildren(QSpinBox)).suffix() == " %"
    assert window.save()
    want = Action("volume", device="bluez_output.AA_BB_CC_DD_EE_FF.1", name="My Headset")
    assert saved_config(window).layer(DEFAULT).find("fader-4") == Mapping_("fader-4", want)
    assert window._looks(window.draft, DEFAULT)["fader-4"].label == "My Headset"

    # It's still the same headset under another name, and it stays in the list while it's away.
    answers[0] = SINKS.replace("bluez_output.AA_BB_CC_DD_EE_FF.1", "bluez_sink.AA_BB_CC_DD_EE_FF.a2dp_sink")
    window.pick("pad-1-1")
    window.pick("fader-4")
    qtbot.waitUntil(lambda: window.outputs[1].id.endswith("a2dp_sink"))
    assert box().currentText() == "My Headset" and box().count() == 3
    answers[0] = ""
    window.pick("pad-1-1")
    window.pick("fader-4")
    qtbot.waitUntil(lambda: window.outputs == ())
    assert [box().itemText(i) for i in range(box().count())] == ["Default output", "My Headset (not connected)"]
    assert box().currentIndex() == 1 and not window.dirty
    box().setCurrentIndex(0)
    box().activated.emit(0)
    assert window.draft.layer(DEFAULT).find("fader-4") == Mapping_("fader-4", Action("volume"))
    window.draft = window.saved


def test_the_menu_on_a_pad(qtbot: QtBot, daemon: FakeDaemon, open_window: Open) -> None:
    window = open_window()

    def menu(control: str) -> dict[str, bool]:
        return {a.text(): a.isEnabled() for a in window.menu(control).actions()}

    def click(control: str, title: str) -> None:
        next(a for a in window.menu(control).actions() if a.text() == title).trigger()

    assert list(menu("pad-8-1")) == ["Copy", "Paste", "Test", "", "Delete"]
    assert menu("pad-8-1") == {"Copy": True, "Paste": False, "Test": True, "": True, "Delete": True}
    assert not any(menu("pad-3-3")[title] for title in ("Copy", "Paste", "Test", "Delete"))
    copy = window.draft.layer(DEFAULT).find("pad-8-1")
    assert copy
    click("pad-8-1", "Copy")
    click("pad-3-3", "Paste")
    click("side-3", "Paste")
    now = window.draft.layer(DEFAULT)
    assert now.find("pad-3-3") == replace(copy, control="pad-3-3")
    assert now.find("side-3") == replace(copy, control="side-3", color=""), "only Pads have a color"
    assert not menu("fader-1")["Paste"], "a Fader can't send a shortcut"
    click("pad-8-1", "Delete")
    assert window.draft.layer(DEFAULT).find("pad-8-1") is None and window.selected == "pad-8-1"
    assert window.save()

    # Right-click opens it, and the keys do the same.
    shown: list[str] = []
    window.view.menu_wanted.disconnect()
    window.view.menu_wanted.connect(lambda control, place: shown.append(control))
    spot = window.view.rect_of(window.shared.layout.by_id["pad-3-3"]).center().toPoint()
    reason = QContextMenuEvent.Reason.Mouse
    QApplication.sendEvent(window.view, QContextMenuEvent(reason, spot, window.view.mapToGlobal(spot)))
    assert shown == ["pad-3-3"]
    window.pick("pad-3-3")
    qtbot.keyClick(window.view, Qt.Key.Key_C, Qt.KeyboardModifier.ControlModifier)
    window.pick("pad-4-4")
    qtbot.keyClick(window.view, Qt.Key.Key_V, Qt.KeyboardModifier.ControlModifier)
    assert window.draft.layer(DEFAULT).find("pad-4-4") == replace(copy, control="pad-4-4")
    qtbot.keyClick(window.view, Qt.Key.Key_Delete)
    assert not window.dirty

    window.draft = with_mapping(window.draft, DEFAULT, Mapping_("pad-5-5", Action("lock_screen"), "sky"))
    click("pad-5-5", "Test")
    qtbot.waitUntil(lambda: daemon.count("test_action") == 1)
    assert window.selected == "pad-5-5"
    window.draft = window.saved


def test_empty_pads_on_an_apps_layer(qtbot: QtBot, daemon: FakeDaemon, open_window: Open) -> None:
    window = open_window()
    layout, emacs = window.shared.layout, "emacs.desktop"
    gvim = Mapping_("pad-1-7", Action("launch_app", app="gvim.desktop"), "sky")
    window.draft = with_mapping(window.draft, DEFAULT, Mapping_("fader-1", Action("volume")))
    window.draft = model.with_layer(with_mapping(window.draft, DEFAULT, gvim), emacs)
    assert window.save()
    window._switch_layer(emacs)

    def look(control: str) -> tuple[str, str]:
        shown = window._looks(window.draft, emacs)[control]
        return shown.label, shown.color

    def types() -> list[str]:
        return [window.panel.type_box.itemText(i) for i in range(3)]

    window.pick("pad-1-7")
    assert look("pad-1-7") == ("", "") and types() == ["Not set", "Same as the Default Layer", "Launch App"]
    assert "No Pads are set on" in window.hint.text() and window.panel.type_box.findText("Nothing") < 0

    # It's one of the choices, and then it can be tested, copied and deleted, but not dragged.
    pick_type(window, "default_layer", qtbot)
    assert window.draft.layer(emacs).mappings == (Mapping_("pad-1-7", Action("default_layer")),)
    assert look("pad-1-7") == ("Gvim", "sky") and window.panel.action == gvim.action
    assert "Dark Pads do nothing" in window.hint.text()
    assert not [b for b in window.panel.findChildren(QPushButton) if b.text() == "Turn It Off Here"]
    assert window.save() and saved_config(window) == window.draft
    assert not subjects.can_move(window.draft, layout, emacs, "pad-1-7", "pad-2-2")
    window.edit_control("copy", "pad-1-7")
    window.edit_control("paste", "pad-3-1")
    assert window.draft.layer(emacs).find("pad-3-1") == replace(gvim, control="pad-3-1")
    drag(window, "pad-3-1", "pad-1-7", qtbot)
    assert window.draft.layer(emacs).mappings == (gvim,), "it makes room, and nothing pops up somewhere else"
    window.edit_control("delete", "pad-1-7")
    assert look("pad-1-7") == ("", "") and window.panel.message.text() == "Deleted. Press Save to keep it."
    window.draft = window.saved
    window.refresh()
    next(b for b in window.panel.findChildren(QPushButton) if b.text() == "Edit on Default Layer").click()
    assert window.layer == DEFAULT and window.selected == "pad-1-7"

    # A whole row at once.
    window._switch_layer(emacs)
    window.pick_row(1)
    for name, count in (("Stop Showing the Default Layer", 0), ("Show the Default Layer Here", 8)):
        old = window.row_panel.save_button
        next(b for b in window.row_panel.findChildren(QPushButton) if b.text() == name).click()
        qtbot.waitUntil(lambda old=old: window.row_panel.save_button is not old)  # type: ignore[misc]
        assert len(window.draft.layer(emacs).mappings) == count
    window.save()

    # Faders and Buttons aren't Pads: they keep doing what they do, until they're turned off.
    window.pick("fader-1")
    assert types()[0] == "Same as the Default Layer" and look("fader-1")[0] == "Volume"
    next(b for b in window.panel.findChildren(QPushButton) if b.text() == "Turn It Off Here").click()
    assert window.draft.layer(emacs).find("fader-1") == Mapping_("fader-1", Action("nothing"))
    window.draft = window.saved


def test_the_pad_that_opens_a_layer_stays_on_it(daemon: FakeDaemon, open_window: Open) -> None:
    window = open_window()
    opener = Mapping_("pad-1-8", Action("show_layer", layer="i3"), "white")
    window.draft = model.with_layer(
        with_mapping(window.draft, DEFAULT, opener), "i3", (Mapping_("pad-2-1", Action("reboot")),)
    )
    window.save()
    window._switch_layer("i3")
    window.pick("pad-1-8")
    assert window._looks(window.draft, "i3")["pad-1-8"].color == "white"
    assert any("stays here to close it" in w.text() for w in window.panel.findChildren(QLabel))


def test_the_buttons_over_the_faders_say_what_they_do(daemon: FakeDaemon, open_window: Open) -> None:
    window = open_window()
    draft = with_mapping(window.draft, DEFAULT, Mapping_("fader-1", Action("volume")))
    draft = with_mapping(draft, DEFAULT, Mapping_("fader-2", Action("scroll")))
    looks = subjects.fader_button_looks({}, draft, window.shared.layout, "kitty.desktop")
    assert [looks[f"fader-button-{i}"].label for i in (1, 2, 3)] == ["Mute", "Scroll", ""]


def tabs(window: MainWindow) -> list[str]:
    return [each.id for each in window.draft.layers]


def test_an_app_and_its_layer_come_and_go_together(
    qtbot: QtBot, daemon: FakeDaemon, open_window: Open, monkeypatch: pytest.MonkeyPatch
) -> None:
    window = open_window()
    asked: list[str] = []
    answers: list[int] = []

    def answer(self: Confirm) -> int:
        asked.append(next(w.text() for w in self.findChildren(QLabel) if w.objectName() == "heading"))
        return answers.pop(0)

    monkeypatch.setattr(Confirm, "exec", answer)

    def box() -> QCheckBox | None:
        return next((b for b in window.panel.findChildren(QCheckBox) if "layer" in b.text()), None)

    def add(control: str, app: str, *, layer: bool = True) -> None:
        window.pick(control)
        pick_type(window, "launch_app", qtbot)
        ticked = box()
        assert ticked is not None and ticked.isChecked() and ticked.text() == "Also add a layer for this app"
        window.panel._edit(app=app)
        if not layer:
            ticked.click()
        assert window.save()

    add("pad-1-1", "emacs.desktop")
    assert tabs(window) == [DEFAULT, "emacs.desktop"] and "Emacs now has its own layer" in window.panel.message.text()
    assert window.draft.layer("emacs.desktop").mappings == window.shared.ready["emacs.desktop"]
    assert box() is None, "it has one now"
    add("pad-1-2", "notes.desktop")
    add("pad-1-3", "kitty.desktop", layer=False)
    assert tabs(window) == [DEFAULT, "emacs.desktop", "notes.desktop"]

    # One that was turned down can still be added later.
    later = box()
    assert later is not None and not later.isChecked()
    later.click()
    qtbot.waitUntil(lambda: box() is None)
    assert "kitty.desktop" in tabs(window) and window.dirty and window.save()

    # Cancel puts the Pad back, and nothing is asked about a layer with nothing on it.
    answers += [0]
    window.edit_control("delete", "pad-1-1")
    assert not window.dirty and asked == ["Remove Emacs from the Default Layer?"]
    window.edit_control("delete", "pad-1-2")
    assert len(asked) == 1 and "notes.desktop" not in tabs(window) and window.save()

    # Keep Its Layer is only asked once.
    answers += [Confirm.OTHER]
    window.edit_control("delete", "pad-1-1")
    assert window.save() and "emacs.desktop" in tabs(window) and len(asked) == 2

    # The same goes for picking Not set, and for another app on the same Pad, which is asked about on Save.
    window.pick("pad-1-3")
    answers += [1]
    pick_type(window, "", qtbot)
    qtbot.waitUntil(lambda: "kitty.desktop" not in tabs(window))
    assert window.draft.layer(DEFAULT).find("pad-1-3") is None and window.save()
    add("pad-1-4", "firefox.desktop")
    window.panel._edit(app="chromium.desktop")
    answers += [1]
    assert window.save() and tabs(window) == [DEFAULT, "emacs.desktop", "chromium.desktop"]

    # An app that's on two Pads keeps its layer when one goes, and a deleted layer doesn't come back.
    add_again = Mapping_("pad-1-5", Action("launch_app", app="chromium.desktop"))
    window.draft = with_mapping(window.draft, DEFAULT, add_again)
    assert window.save()
    window.edit_control("delete", "pad-1-4")
    assert "chromium.desktop" in tabs(window) and window.save()
    window.draft = model.without_layer(window.draft, "chromium.desktop")
    assert window.save() and window.save() and "chromium.desktop" not in tabs(window)
    assert not answers and len(asked) == 4


def test_an_older_setup_gets_its_layers_once(qtbot: QtBot, daemon: FakeDaemon, open_window: Open, tools: Tools) -> None:
    pads = tuple(
        Mapping_(f"pad-1-{x}", Action("launch_app", app=f"{app}.desktop"))
        for x, app in enumerate(("emacs", "pcmanfm", "notes"), 1)
    )
    before = Config("apc-mini-mk2", (Layer(DEFAULT, pads),))
    assert Store(tools.places.config, tools.shared.book, tools.now, tools.shared.apps).save_setup(before) is None
    window = open_window()
    assert set(tabs(window)) == {DEFAULT, "emacs.desktop", "notes.desktop", "pcmanfm.desktop"} and not window.dirty
    assert window.notices.text_of("layers").endswith("Added: Emacs, Pcmanfm, Notes.")
    qtbot.waitUntil(lambda: daemon.count("reload_config") >= 1)
    window.draft = model.without_layer(window.draft, "emacs.desktop")
    assert window.save()
    window.load()
    assert "emacs.desktop" not in tabs(window)


def drag_tab(window: MainWindow, layer: str, by: int, qtbot: QtBot, *, cancel: bool = False) -> None:
    tab = next(each for each in window.header._shown if each.layer == layer)
    left, start = Qt.MouseButton.LeftButton, tab.rect().center()
    fixed = tab.mapToGlobal(start)
    qtbot.mousePress(tab, left, pos=start)
    for part in (0.3, 0.7, 1):
        there = fixed + QPoint(int(by * part), 0)
        move = QMouseEvent(
            QEvent.Type.MouseMove, tab.mapFromGlobal(there).toPointF(), there.toPointF(), left, left,
            Qt.KeyboardModifier(0),
        )  # fmt: skip
        QApplication.sendEvent(tab, move)
    if cancel:
        qtbot.keyClick(tab, Qt.Key.Key_Escape)
        QApplication.sendEvent(tab, move)
    qtbot.mouseRelease(tab, left, pos=tab.mapFromGlobal(fixed + QPoint(by, 0)))


def test_dragging_layer_tabs(qtbot: QtBot, daemon: FakeDaemon, open_window: Open, tmp_path: Path) -> None:
    window = open_window()
    for name in ("a.desktop", "b.desktop", "c.desktop"):
        window.draft = model.with_layer(window.draft, name, (Mapping_("pad-2-1", Action("nothing")),))
    assert window.save()
    window.refresh()
    qtbot.wait(20)

    def shown(which: MainWindow) -> str:
        row = which.header._tab_line
        tabs = [item.widget() for n in range(row.count()) if (item := row.itemAt(n))]
        found = [each for each in tabs if isinstance(each, Tab)]
        assert found == sorted(found, key=lambda each: each.x()) and tuple(found) == which.header._shown
        return " ".join(each.layer.removesuffix(".desktop") for each in found)

    assert shown(window) == "default a b c"
    drag_tab(window, "a.desktop", 5000, qtbot)
    assert shown(window) == "default b c a" and window.layer == DEFAULT and not window.dirty
    drag_tab(window, "c.desktop", -5000, qtbot)
    assert shown(window) == "default c b a", "nothing goes before the Default Layer"
    drag_tab(window, DEFAULT, 5000, qtbot)
    drag_tab(window, "c.desktop", 5000, qtbot, cancel=True)
    assert shown(window) == "default c b a" and window.layer == DEFAULT
    assert not window.header._scroller.isActive()

    # A click still opens one, and the order stays, also for the PDF, a new Layer and the next Editor.
    qtbot.mouseClick(window.header._shown[1], Qt.MouseButton.LeftButton)
    assert window.layer == "c.desktop" and shown(window) == "default c b a"
    assert [each.id for each in window._in_order(window.saved)][1:] == ["c.desktop", "b.desktop", "a.desktop"]
    window.draft = model.with_layer(window.draft, "aa.desktop")
    window.refresh()
    assert shown(window) == "default c b a aa"
    assert shown(open_window()) == "default c b a"

    # Rebuilding the tabs in the middle of a drag ends it.
    tab = window.header._shown[1]
    window.header._drag(tab, 5000)
    window.refresh()
    window.header._drag(tab, 5000)
    window.header._drop(True)
    assert shown(window) == "default c b a aa"


def test_the_mac_layer_says_what_to_turn_on(qtbot: QtBot, daemon: FakeDaemon, open_window: Open, tools: Tools) -> None:
    shared = data.load(data.find_folder(), "mac")
    listed: dict[str, object] = {}

    def runner(args: Sequence[str]) -> tuple[int, str]:
        return (0, plistlib.dumps({"AppleSymbolicHotKeys": listed}).decode()) if args[0] == "defaults" else (127, "")

    before = Config("apc-mini-mk2", (Layer(DEFAULT, starter.system_row(shared.shortcuts)),))
    assert Store(tools.places.config, shared.book, tools.now, shared.apps).save_setup(before) is None
    window = open_window(shared=shared, system="mac", runner=runner)
    qtbot.waitUntil(lambda: bool(window.trouble))

    # A Mac that was set up earlier is told about the layer, once.
    assert "ready-made layer for macOS" in window.notices.text_of("offer macos")
    window.notices.press("offer macos", "Add It")
    assert window.layer == "macos" and not window.notices.text_of("offer macos")
    assert "Switch to Desktop 1" in window.notices.text_of("desktops")
    assert window._looks(window.draft, "macos")["pad-2-1"].blocked
    assert not window._looks(window.draft, "macos")["pad-3-1"].blocked, "this one is on to begin with"
    assert window.save()
    window.pick("pad-2-3")
    assert any("Turn on Switch to Desktop 3" in w.text() for w in window.panel.findChildren(QLabel))
    assert window._looks(window.draft, DEFAULT)["pad-1-8"].blocked, "its Pad leads there"

    # Turning one on in System Settings is noticed when the person comes back.
    listed["118"] = {"enabled": True, "value": {"parameters": [65535, 18, 262144], "type": "standard"}}
    window._look_at_hotkeys()
    qtbot.waitUntil(lambda: not window.notices.text_of("desktops"))
    now = window._looks(window.draft, "macos")
    assert not now["pad-2-1"].blocked and now["pad-2-2"].blocked
    assert not window._looks(window.draft, DEFAULT)["pad-1-8"].blocked
    assert not open_window(shared=shared, system="mac", runner=runner).notices.text_of("offer macos")


def test_coloring_rows(qtbot: QtBot, daemon: FakeDaemon, open_window: Open) -> None:
    window = open_window()
    panel, layout = window.row_panel, window.shared.layout

    def press(name: str) -> None:
        old = panel.save_button
        next(b for b in panel.findChildren(QPushButton) if name in (b.accessibleName(), b.text())).click()
        qtbot.waitUntil(lambda: panel.save_button is not old)

    def turn(way: str) -> None:
        old = panel.save_button
        next(b for b in panel.findChildren(QRadioButton) if b.text() == way).click()
        qtbot.waitUntil(lambda: panel.save_button is not old)

    def colors(row: int) -> dict[int, str]:
        pads = window.draft.layer(window.layer).mappings
        return {int(m.control[-1]): m.color for m in pads if rows.row_of(layout, m.control) == row}

    for x in (1, 2, 3, 8):
        window.draft = with_mapping(window.draft, DEFAULT, Mapping_(f"pad-2-{x}", Action("reboot"), color="green"))
    window.save()
    window.refresh()
    qtbot.mouseClick(window.view, Qt.MouseButton.LeftButton, pos=window.view.swatch_of(2).center().toPoint())
    assert window.side.currentWidget() is panel and panel.row == 2 and not panel.save_button.isEnabled()
    press("Sky")
    turn("Left to right")
    assert colors(2) == {1: "sky", 2: "sky-2", 3: "sky-3", 8: "sky-8"}
    turn("Right to left")
    assert colors(2) == {1: "sky-8", 2: "sky-7", 3: "sky-6", 8: "sky"}
    window.view.grab()
    panel.save_button.click()
    assert saved_config(window) == window.draft and panel.message.text().startswith("Saved")

    # A Pad that's added to the row, or dragged into it, takes the row's color. Its own color can still be picked.
    window.pick("pad-2-5")
    assert window.side.currentWidget() is window.panel
    pick_type(window, "reboot", qtbot)
    assert colors(2)[5] == "sky-4"
    assert any(b.accessibleName() == "Sky, shade 4, selected" for b in window.panel.findChildren(QPushButton))
    next(b for b in window.panel.findChildren(QPushButton) if b.accessibleName() == "Pink").click()
    assert colors(2)[5] == "pink"
    window.draft = window.saved
    window.refresh()
    drag(window, "pad-8-1", "pad-2-4", qtbot)
    assert colors(2)[4] == "sky-5"

    # None takes the row's color away: the Pads keep theirs, and new ones don't fit in any more.
    window.save()
    window.pick_row(2)
    before = colors(2)
    press("None")
    assert colors(2) == before and window._row_color(2) is None
    assert any(b.accessibleName() == "None, selected" for b in panel.findChildren(QPushButton))
    window.pick("pad-2-6")
    pick_type(window, "reboot", qtbot)
    assert colors(2)[6] != "sky-3"
    window.save()
    again = open_window()
    assert again._row_color(2) is None and (DEFAULT, 2) in again._plain_rows
    window.pick_row(2)
    press("Pink")
    assert colors(2)[6] == "pink-3" and window._row_color(2) == rows.RowColor("pink", rows.LEFT)
    window.draft = window.saved
    window.refresh()

    # Every row at once, on this Layer alone.
    window.save()
    window.pick_row(1)
    turn("Left to right") if panel.way != rows.RIGHT else None
    press("Color Every Row")
    assert colors(2)[2] == "orange-2" and colors(8)[2] == "magenta-2"
    assert window.draft.layers[1:] == window.saved.layers[1:]
    window.save()

    # The System Row can't be colored on an app's Layer, so its panel closes there.
    window.draft = with_mapping(window.draft, "emacs.desktop", Mapping_("pad-1-3", Action("reboot"), color="blue"))
    window.save()
    window.pick_row(8)
    window._switch_layer("emacs.desktop")
    assert window.side.currentWidget() is window.panel and not window.view.row_at(
        QPointF(window.view.rect().bottomLeft())
    )
    window.pick_row(1)
    assert panel.way == rows.RIGHT
    turn("Right to left")
    assert colors(1) == {3: "blue-6"}
    window.draft = window.saved


def test_what_a_row_is_colored_with(tools: Tools) -> None:
    layout = tools.shared.layout

    def scheme(*pads: tuple[int, str]) -> rows.RowColor | None:
        pads_set = tuple(Mapping_(f"pad-3-{x}", Action("reboot"), color=c) for x, c in pads)
        return rows.row_color(Config(layout.id, (Layer(DEFAULT, pads_set),)), layout, DEFAULT, 3)

    assert scheme((1, "sky"), (4, "sky-4")) == rows.RowColor("sky", rows.RIGHT)
    assert scheme((5, "sky-4"), (8, "sky")) == rows.RowColor("sky", rows.LEFT)
    assert scheme((1, "sky"), (4, "sky")) == rows.RowColor("sky", rows.SAME)
    assert scheme((4, "sky-4")) == rows.RowColor("sky", rows.RIGHT)
    for none in ((), ((1, "sky"),), ((1, "sky"), (2, "pink-2")), ((1, "sky"), (2, "sky-3")), ((1, ""), (2, ""))):
        assert scheme(*none) is None


def test_help(qtbot: QtBot, daemon: FakeDaemon, open_window: Open) -> None:
    window = open_window()
    page = window.help
    window.header.help_button.click()
    assert window.header.help_button.shortcut().toString() == "F1"
    assert page.isVisible() and not page.isModal() and page.pages.count() == page.topics.count() == 8
    for n in range(page.topics.count()):
        page.topics.setCurrentRow(n)
        QApplication.processEvents()
        shown = page.pages.currentWidget()
        assert isinstance(shown, QScrollArea)
        body = shown.widget()
        assert body is not None and body.width() <= shown.viewport().width()
        assert body.findChildren(QLabel)[0].text() == page.topics.currentItem().text()

    # The buttons it names are really there.
    every = " ".join(label.text() for label in page.findChildren(QLabel))
    window.settings_button.click()
    window.pick_row(8)
    here = {b.text().rstrip("\u2026") for b in window.findChildren(QPushButton)}
    for name in ("Reset to Defaults", "Color Every Row", "+ App Layer"):
        assert name in every and name in here
    page.logs_button.click()
    assert window.logs is not None and window.logs.isVisible()
    window.logs.close()
    page.close()


def test_a_pad_that_closes_the_window_in_front(qtbot: QtBot, daemon: FakeDaemon, open_window: Open) -> None:
    window = open_window()
    window.pick("pad-8-7")
    pick_type(window, "close_window", qtbot)
    assert window._looks(window.draft, DEFAULT)["pad-8-7"].label == "Close"
    assert not window.panel.test_button.isEnabled() and not window._menu_for("pad-8-7").test
    assert window.save()
    assert saved_config(window).layer(DEFAULT).find("pad-8-7") == Mapping_("pad-8-7", Action("close_window"), "white")


def test_an_old_setting_for_open_apps_is_dropped(qtbot: QtBot, daemon: FakeDaemon, open_window: Open) -> None:
    window = open_window()
    pad = Mapping_("pad-1-1", Action("launch_app", app="kitty.desktop"), "sky")
    window.draft = with_mapping(window.draft, DEFAULT, pad)
    assert window.save()
    file = window.store.setup_folder / "default.json"
    old = file.read_text().replace('"app": "kitty.desktop"', '"app": "kitty.desktop", "new_window": true')
    assert "new_window" in old
    file.write_text(old)

    window = open_window()
    assert window.draft.layer(DEFAULT).find("pad-1-1") == pad and not window.dirty, "it isn't a mistake"
    window.draft = with_mapping(window.draft, DEFAULT, Mapping_("pad-1-2", Action("nothing")))
    assert window.save() and "new_window" not in file.read_text()


def test_recording_from_an_empty_pad_or_a_command(qtbot: QtBot, daemon: FakeDaemon, open_window: Open) -> None:
    window = open_window()
    command = Mapping_("pad-4-2", Action("run_command", command="date"), "sky")
    window.draft = with_mapping(window.draft, DEFAULT, command)
    window.save()

    def buttons() -> dict[str, QPushButton]:
        return {b.text(): b for b in window.panel.findChildren(QPushButton)}

    for control, color in (("pad-4-1", "white"), ("pad-4-2", "sky")):
        window.pick(control)
        buttons()["Record a Shortcut"].click()
        qtbot.waitUntil(lambda: window.panel.recorder is not None and window.panel.recorder.recording)
        recorder = window.panel.recorder
        assert recorder is not None and "Done" in buttons() and "Record a Shortcut" not in buttons()
        qtbot.keyClick(recorder, Qt.Key.Key_F, Qt.KeyboardModifier.MetaModifier)
        buttons()["Done"].click()
        assert not recorder.recording and window.save()
        assert saved_config(window).layer(DEFAULT).find(control) == Mapping_(
            control, Action("send_shortcut", keys="s-f"), color
        )
    window.pick("fader-3")
    assert "Record a Shortcut" not in buttons()


def test_cancel(qtbot: QtBot, daemon: FakeDaemon, open_window: Open) -> None:
    window = open_window()
    window.save()
    before = window.saved
    assert not window.panel.cancel_button.isEnabled()

    # Every unsaved change goes, also ones on other Pads, and the same Pad stays open.
    drag(window, "pad-8-8", "pad-3-3", qtbot)
    pick_type(window, "send_shortcut", qtbot)
    assert window.panel.recorder is not None
    window.panel.recorder.start()  # even in the middle of a recording
    window.panel.cancel_button.click()
    qtbot.waitUntil(lambda: window.draft == before)
    assert window.selected == "pad-3-3" and window.panel.type_box.currentText() == "Not set"
    assert window.panel.message.text() == "Changes undone." and not window.panel.cancel_button.isEnabled()

    # A row's color, with None coming back too.
    window.pick_row(8)
    window._clear_row()
    window._color_row(rows.RowColor("pink", rows.LEFT))
    qtbot.waitUntil(lambda: window.row_panel.cancel_button.isEnabled())
    window.row_panel.cancel_button.click()
    qtbot.waitUntil(lambda: window.draft == before)
    assert (DEFAULT, 8) in window._plain_rows and window.side.currentWidget() is window.row_panel

    # A Layer that was only just added isn't there any more.
    window.pick("pad-1-1")
    window.draft = model.with_layer(window.draft, "emacs.desktop", (Mapping_("pad-2-1", Action("reboot")),))
    window._switch_layer("emacs.desktop")
    window.panel.cancel_button.click()
    qtbot.waitUntil(lambda: window.layer == DEFAULT)
    assert window.draft == before

    window.settings_button.click()
    window.settings_panel.notice_box.click()
    window.settings_panel.cancel_button.click()
    qtbot.waitUntil(lambda: not window.settings_panel.dirty)
    assert window.settings_panel.notice_box.isChecked() and window.settings_button.isChecked()


def test_settings_sections_fold(qtbot: QtBot, daemon: FakeDaemon, open_window: Open) -> None:
    def sections(window: MainWindow) -> dict[str, Section]:
        return {s.header.accessibleName().split(",")[0]: s for s in window.settings_panel.findChildren(Section)}

    window = open_window()
    window.settings_button.click()
    assert list(sections(window)) == [
        "General", "Shortcut Translations", "Logs", "Appearance", "Your Setup", "Files", "Troubleshooting",
    ]  # fmt: skip
    assert window.settings_panel.notice_box.isVisible()
    for name in ("General", "Logs"):
        sections(window)[name].header.click()
    assert not window.settings_panel.notice_box.isVisible() and not window.settings_panel.dirty

    # They stay that way, also in the next Editor, until one is needed.
    again = open_window()
    again.settings_button.click()
    assert [name for name, s in sections(again).items() if not s.is_open] == ["General", "Logs"]
    daemon.send({"type": "show", "target": "held_key_notice"})
    qtbot.waitUntil(lambda: again.settings_panel.notice_box.isVisible())
    assert [name for name, s in sections(again).items() if not s.is_open] == ["Logs"]


def test_copying_and_pasting_rows(qtbot: QtBot, daemon: FakeDaemon, open_window: Open) -> None:
    window = open_window()
    layout, emacs = window.shared.layout, "emacs.desktop"
    broken = Mapping_(
        "pad-4-2", Action("broken", name="why", command='{"control": "pad-4-2", "action": {"type": "jump"}}')
    )
    config = with_mapping(window.draft, DEFAULT, Mapping_("pad-3-1", Action("reboot"), "pink"))
    config = with_mapping(config, DEFAULT, Mapping_("pad-3-4", Action("launch_app", app="kitty.desktop"), "pink-4"))
    config = with_mapping(
        with_mapping(config, DEFAULT, broken), DEFAULT, Mapping_("pad-4-3", Action("shut_down"), "sky")
    )
    through = (Mapping_("pad-3-4", Action("default_layer")), Mapping_("pad-3-5", Action("reboot")))
    window.draft = window.saved = model.with_layer(config, emacs, through)
    window.has_file = True
    window.refresh()

    def row(number: int) -> dict[int, tuple[str, str]]:
        pads = window.draft.layer(window.layer).mappings
        return {int(m.control[-1]): (m.action.type, m.color) for m in pads if rows.row_of(layout, m.control) == number}

    def choose(number: int, title: str) -> None:
        next(a for a in window.row_menu(number).actions() if a.text() == title).trigger()

    def can(number: int) -> list[bool]:
        return [a.isEnabled() for a in window.row_menu(number).actions() if not a.isSeparator()]

    three, four = row(3), row(4)
    assert can(3) == [True, False, True] and can(5) == [False, False, False]
    assert window.clipboard.accessibleName() == "Clipboard: empty"
    choose(3, "Copy Row")
    assert window.clipboard.accessibleName().startswith("Clipboard: Reboot, empty, empty, Kitty") and not window.dirty
    assert not window._menu_for("pad-1-1").paste, "a row doesn't go on one Pad"

    # The row that was there takes its place on the clipboard, so two pastes swap them. The red Pad goes along.
    choose(4, "Paste Row")
    assert row(4) == three and row(3) == three and window.view._row == 4
    assert window.clipboard.accessibleName().startswith("Clipboard: empty, Mistake, Shut Down")
    assert "on the clipboard now" in window.row_panel.message.text()
    choose(3, "Paste Row")
    assert row(3) == four and row(4) == three
    moved = window.draft.layer(DEFAULT).find("pad-3-2")
    assert moved is not None and '"pad-3-2"' in moved.action.command

    # An empty row isn't worth keeping, so the copied one can be pasted again. The keys work as well.
    choose(4, "Copy Row")
    window.pick_row(5)
    qtbot.keyClick(window.view, Qt.Key.Key_V, Qt.KeyboardModifier.ControlModifier)
    choose(6, "Paste Row")
    assert row(5) == row(6) == three
    window.clipboard.grab()

    # On another Layer too. What comes from the Default Layer is copied as what it does.
    window.draft = window.saved
    window._switch_layer(emacs)
    choose(3, "Copy Row")
    choose(6, "Paste Row")
    assert row(6) == {4: ("launch_app", "pink-4"), 5: ("reboot", "")}
    assert window.save()

    # Clearing takes what comes from the Default Layer too, and leaves the clipboard alone.
    kept = window.clip
    window._show_default_in_row(True)
    assert len(row(6)) == 8
    choose(6, "Clear Row")
    assert row(6) == {} and window.clip is kept and window.row_panel.message.text() == "Cleared. Press Save to keep it."
    window.cancel_edits()
    assert len(row(6)) == 2
    window.pick_row(6)
    qtbot.keyClick(window.view, Qt.Key.Key_Delete)
    assert row(6) == {}
    window.cancel_edits()

    # One Pad on the clipboard takes the place of the row.
    window.edit_control("copy", "pad-6-5")
    assert window.clipboard.accessibleName() == "Clipboard: Reboot" and can(6) == [True, False, True]
    window.clipboard.grab()
    assert window.clipboard.clear_button.isVisible()
    window.clipboard.clear_button.click()
    assert window.clip is None and window.clipboard.accessibleName() == "Clipboard: empty"
    assert not window.clipboard.clear_button.isVisible() and not window._menu_for("pad-1-1").paste
