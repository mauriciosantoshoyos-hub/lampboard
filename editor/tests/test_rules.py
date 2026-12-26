"""The Editor's pure rules: colors, scans, i3, backups, Profiles, the Status Light and login."""

from __future__ import annotations

import json
import os
import plistlib
import re
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from lampboard_editor import VERSION, data, find_apps, hotkeys, i3, logbook, login, model, profiles, starter
from lampboard_editor.apps import AppFile
from lampboard_editor.files import Backup, Failure, back_up, list_backups, stamped_name, to_delete, write_atomic
from lampboard_editor.jsondoc import SyntaxProblem, parse, plain, pretty
from lampboard_editor.keyboard import from_table
from lampboard_editor.model import DEFAULT, Action, Config, Layer, LogSettings, Mapping_, Override, Settings
from lampboard_editor.places import make_safe, places
from lampboard_editor.scan import App, ScanResult, Shortcut, parse_scan, scan_bytes, summary
from lampboard_editor.status import Cause, Connection, DaemonState, Light, status
from lampboard_editor.store import Missing, Setup, Store
from lampboard_editor.tabs import in_tab_order, nearest_slot
from lampboard_editor.view_rules import World, look

SHARED = data.load(data.find_folder(), "linux")
NOW = datetime(2026, 12, 21, 12, 39).astimezone()


def launch(control: str, app: str, color: str = "") -> Mapping_:
    return Mapping_(control, Action("launch_app", app=app), color)


def shortcut(control: str, name: str, keys: str, color: str = "") -> Mapping_:
    return Mapping_(control, Action("send_shortcut", name=name, keys=keys), color)


CONFIG = Config(
    "apc-mini-mk2",
    (
        Layer(DEFAULT, (launch("pad-1-2", "emacs.desktop", "purple"), launch("pad-1-3", "gone.desktop", "teal"),
                        shortcut("pad-8-1", "Copy", "C-c", "sky"), shortcut("pad-8-5", "Redo", "C-S-z", "sky"))),
        Layer("emacs.desktop", (shortcut("pad-2-1", "", "C-x b"), shortcut("pad-2-2", "", "C-x g", "orange"),
                                Mapping_("pad-1-2", Action("nothing")))),
    ),
)  # fmt: skip
WORLD = World(
    apps={"emacs.desktop": "Emacs"}, imported=(), builtin_shortcuts=SHARED.shortcuts.keys(), table=SHARED.keysyms.keys()
)


@pytest.mark.parametrize(
    ("order", "want"),
    [
        ([], "default b a c"), (["c", "a"], "default c a b"), (["c", "default", "gone", "b"], "default c b a"),
        ([""], "default b a c"),
    ],
)  # fmt: skip
def test_layers_go_in_the_order_of_their_tabs(order: list[str], want: str) -> None:
    layers = [Layer(name) for name in ("b", DEFAULT, "a", "c")]
    assert " ".join(each.id for each in in_tab_order(layers, order)) == want


def test_a_dragged_tab_goes_to_the_nearest_place() -> None:
    assert [nearest_slot(x, (100, 50), 10) for x in (-500, 0, 54, 56, 139, 141, 900)] == [0, 0, 0, 1, 1, 2, 2]
    assert nearest_slot(300, (), 10) == 0


@pytest.mark.parametrize(
    ("layer", "control", "color"),
    [
        (DEFAULT, "pad-1-2", "purple"), (DEFAULT, "pad-1-3", "red"), (DEFAULT, "pad-5-5", ""),
        ("emacs.desktop", "pad-2-1", "purple"), ("emacs.desktop", "pad-2-2", "orange"), ("emacs.desktop", "pad-1-2", ""),
        ("emacs.desktop", "pad-8-1", "sky"), ("emacs.desktop", "pad-8-5", ""), ("other.desktop", "pad-8-5", "sky"),
    ],
)  # fmt: skip
def test_pad_colors_match_the_daemon(layer: str, control: str, color: str) -> None:
    shown = look(CONFIG, SHARED.layout, layer, SHARED.layout.by_id[control], WORLD, {}, SHARED.translations)
    assert shown.color == color


def test_nothing_is_missing_before_a_scan() -> None:
    before = replace(WORLD, apps=None, imported=None)
    shown = look(CONFIG, SHARED.layout, DEFAULT, SHARED.layout.by_id["pad-1-3"], before, {}, {})
    assert shown.color == "teal" and not shown.missing


def test_i3_config(tmp_path: Path) -> None:
    (tmp_path / "more").mkdir()
    (tmp_path / "config").write_text(
        """set $mod Mod4
set_from_resource $term i3.terminal kitty
include more/*.conf
bindsym $mod+Return exec $term
bindsym --release $mod+Shift+Q kill
bindsym Control+Mod1+Delete kill
bindsym Mod2+x nop
bindsym $mod+nokey nop
bindcode 38 nop
mode "resize" {
    bindsym h resize shrink
}
bindsym $mod+$left focus left
"""
    )
    (tmp_path / "more/a.conf").write_text("set $left h\ninclude ../config\nbindsym Print exec shot\n")
    text = lambda p: p.read_text() if p.is_file() else None  # noqa: E731
    found = i3.parse_bindings(i3.read_lines(tmp_path / "config", text), SHARED.keysyms)
    assert found.shortcuts == (
        Shortcut("i3: exec shot", "Print"),
        Shortcut("i3: exec kitty", "s-Return"),
        Shortcut("i3: kill", "S-s-q"),
        Shortcut("i3: kill (2)", "C-M-Delete"),
        Shortcut("i3: focus left", "s-h"),
    )
    assert found.skipped == 2
    first = i3.config_candidates(Path("/h"), {"XDG_CONFIG_DIRS": "/a:/b"})
    assert [str(p) for p in first] == [
        "/h/.config/i3/config", "/a/i3/config", "/b/i3/config", "/h/.i3/config", "/etc/i3/config",
    ]  # fmt: skip


def test_linux_apps(tmp_path: Path) -> None:
    def write(path: str, text: str) -> None:
        full = tmp_path / path
        full.parent.mkdir(parents=True, exist_ok=True)
        full.write_text(text)

    entry = "[Desktop Entry]\nType=Application\n"
    write("a/kde/app.desktop", entry + "Name=Kate\nName[de]=Katharina\n[Desktop Action x]\nName=No")
    write("a/hidden.desktop", entry + "Name=H\nHidden=true")
    write("a/quiet.desktop", entry + "Name=Aaa\nNoDisplay=true")
    write("a/link.desktop", "[Desktop Entry]\nType=Link")
    write("a/junk.desktop", "\x00\xff what")
    write("b/hidden.desktop", entry + "Name=Shown?")
    write("b/z.desktop", entry + "Name=Zed")
    (tmp_path / "a/kde/loop").symlink_to(tmp_path / "a")
    apps = find_apps.linux_apps((tmp_path / "a", tmp_path / "b", tmp_path / "none"), "de")
    assert apps == (App("kde-app.desktop", "Katharina"), App("z.desktop", "Zed"), App("quiet.desktop", "Aaa", False))
    folders = find_apps.linux_folders(Path("/h"), {})
    assert str(folders[0]) == "/h/.local/share/applications"
    assert str(folders[-1]) == "/run/current-system/profile/share/applications"


def test_mac_apps(tmp_path: Path) -> None:
    def bundle(path: str, app_id: str | None) -> None:
        folder = tmp_path / path / "Contents"
        folder.mkdir(parents=True)
        if app_id:
            (folder / "Info.plist").write_bytes(plistlib.dumps({"CFBundleIdentifier": app_id, "CFBundleName": path}))

    bundle("one/Zed.app", "org.zed")
    bundle("one/Utilities/Term.app", "org.term")
    bundle("one/Utilities/Deep/No.app", "org.no")
    bundle("one/Zed.app/Contents/Inner.app", "org.inner")
    bundle("one/Broken.app", None)
    bundle("one/Sub/Zed.app", "org.zed")
    bundle("two/Term.app", "org.term")
    apps = find_apps.mac_apps((tmp_path / "one", tmp_path / "two"))
    assert {a.id: a.name for a in apps} == {"org.zed": "one/Zed.app", "org.term": "one/Utilities/Term.app"}


def test_scan_results() -> None:
    first = ScanResult((App("a", "Ann"), App("b", "Bob", False)), (Shortcut("Copy", "C-c"),), 2, False)
    assert summary(None, first).startswith("Found 2 apps and 1 shortcut. No i3 config was found")
    again = parse_scan(scan_bytes(first))
    assert again == replace(first, skipped=0, i3_found=None)
    assert summary(again, replace(first, apps=(App("a", "Ann"), App("c", "Cy")), skipped=0, i3_found=True)) == (
        "Added: Cy. Removed: Bob."
    )
    assert summary(again, replace(first, skipped=0, i3_found=True)) == "Nothing changed since the last Scan."


def test_backup_names_and_cap(tmp_path: Path) -> None:
    path = tmp_path / "apc-mini-mk2.json"
    assert back_up(path, path.stem, None, NOW) is None and not list(tmp_path.iterdir())
    path.write_text("{}")
    back_up(path, path.stem, 3, NOW)
    back_up(path, path.stem, None, NOW)
    back_up(path, path.stem, 3, NOW)
    (tmp_path / "2026-12-21T123900-other.v1.json.bak").write_text("x")
    names = [b.path.name for b in list_backups(tmp_path, path.stem)]
    assert names == [
        "2026-12-21T123900-2-apc-mini-mk2.v3.json.bak",
        "2026-12-21T123900-apc-mini-mk2.vnone.json.bak",
        "2026-12-21T123900-apc-mini-mk2.v3.json.bak",
    ]
    sizes = [Backup(Path(f"2026-12-2{i}T000000-a.v1.json.bak"), 4) for i in range(1, 5)]
    assert [b.path.name[:10] for b in to_delete(sizes, 9)] == ["2026-12-21", "2026-12-22"]
    assert to_delete([Backup(Path("2026-12-21T000000-a.v1.json.bak"), 99)], 9) == ()
    back_up(path, path.stem, 1, NOW + timedelta(seconds=1), cap=3)
    assert len(list_backups(tmp_path, path.stem)) == 1 and (tmp_path / "2026-12-21T123900-other.v1.json.bak").exists()
    assert stamped_name(NOW, "x.log", lambda n: "-2-" not in n) == "2026-12-21T123900-2-x.log"


def store(folder: Path) -> Store:
    return Store(folder, SHARED.book, lambda: NOW, SHARED.apps)


def setup(s: Store) -> Setup:
    found = s.load_setup()
    assert isinstance(found, Setup), found
    return found


def files(folder: Path) -> list[str]:
    return sorted(p.name for p in folder.iterdir() if p.is_file())


def test_a_setup_is_a_folder_with_a_file_for_each_app(tmp_path: Path) -> None:
    s = store(tmp_path / "new")
    assert isinstance(s.load_setup(), Missing)
    assert s.save_setup(CONFIG) is None and setup(s).config == CONFIG
    assert files(s.setup_folder) == ["default.json", "emacs.json"] and not s.backup_folder.exists()
    emacs = s.setup_folder / "emacs.json"
    before = emacs.read_bytes()
    assert setup(s).translations == {"emacs.desktop": SHARED.translations["emacs.desktop"]}, "it starts as a copy"

    # Only what changed is written, and only that is backed up.
    changed = model.with_mapping(CONFIG, DEFAULT, launch("pad-3-3", "a.desktop"))
    changed = model.with_layer(changed, "org.x.New App.desktop", (launch("pad-2-1", "b.desktop"),))
    (s.setup_folder / "thunar.json").write_bytes(SHARED.apps["thunar.desktop"].data)
    assert s.save_setup(changed, CONFIG, {"org.x.New App.desktop": "New"}) is None and setup(s).config == changed
    assert files(s.setup_folder) == ["default.json", "emacs.json", "org.x.New-App.json", "thunar.json"]
    assert emacs.read_bytes() == before and files(s.backup_folder) == ["2026-12-21T123900-default.v1.json.bak"]
    assert b'"name": "New"' in (s.setup_folder / "org.x.New-App.json").read_bytes()

    # Deleting a Layer deletes its file, but not one that has no Pads.
    assert s.save_setup(Config("apc-mini-mk2"), changed) is None
    assert files(s.setup_folder) == ["default.json", "thunar.json"] and len(files(s.backup_folder)) == 4

    bad = Config("apc-mini-mk2", (Layer(DEFAULT, (launch("pad-1-1", ""),)),))
    assert isinstance(s.save_setup(bad, Config("apc-mini-mk2")), model.Rejected)
    assert setup(s).config == Config("apc-mini-mk2")


def test_ready_made_pads_are_saved_as_the_file_that_ships(tmp_path: Path) -> None:
    s = store(tmp_path)
    config = starter.starter_config(SHARED, {"blender.desktop", "kitty.desktop"}, manager=model.I3)
    assert s.save_setup(config) is None and set(setup(s).config.layers) == set(config.layers)
    for name in ("blender", "kitty", "i3"):
        shipped = (SHARED.folder / f"data/apps/{name}.json").read_bytes()
        assert (s.setup_folder / f"{name}.json").read_bytes() == shipped
    edited = model.with_mapping(config, "blender.desktop", launch("pad-7-8", "kitty.desktop"))
    assert s.save_setup(edited, config) is None and set(setup(s).config.layers) == set(edited.layers)
    text = (s.setup_folder / "blender.json").read_text()
    assert '"Blender: Knife": "k"' in text and '"layer"' not in text and max(map(len, text.splitlines())) < 160


def test_a_mistake_in_one_pad_survives_a_save(tmp_path: Path) -> None:
    s = store(tmp_path)
    s.save_setup(CONFIG)
    path = s.setup_folder / "a.json"
    path.write_text(
        '{"name":"A","linux":{"id":"a.desktop","layer":[{"color":"sky","shortcuts":["Copy","Copyy","Paste"]}]}}'
    )
    found = setup(s)
    assert found.files["a.json"].problems == ("a.json: /linux/layer/0/shortcuts/1: there's no shortcut with this name",)
    edited = model.with_mapping(found.config, "a.desktop", launch("pad-2-1", "b.desktop"))
    assert s.save_setup(edited, found.config) is None
    again = setup(s)
    assert (
        '"Copyy"' in path.read_text() and len(again.files["a.json"].problems) == 1 and not again.files["a.json"].whole
    )
    broken = [m.control for m in again.config.layer("a.desktop").mappings if m.action.type == "broken"]
    assert broken == ["pad-2-2"]
    fixed = model.with_mapping(again.config, "a.desktop", launch("pad-2-2", "b.desktop"))
    assert s.save_setup(fixed, again.config) is None and not setup(s).files["a.json"].problems


def test_a_file_that_cant_be_used_at_all(tmp_path: Path) -> None:
    s = store(tmp_path)
    s.save_setup(CONFIG)
    s.save_setup(model.without_mapping(CONFIG, "emacs.desktop", "pad-2-1"), CONFIG)
    emacs, other = s.setup_folder / "emacs.json", s.setup_folder / "zz.json"
    emacs.write_text("{ oops")
    other.write_text("{ oops")
    found = setup(s)
    assert found.files["emacs.json"].whole and len(found.config.layer("emacs.desktop").mappings) == 56
    changed = model.with_mapping(found.config, DEFAULT, launch("pad-3-3", "a.desktop"))
    assert s.save_setup(changed, found.config) is None and emacs.read_text() == "{ oops", "it's left as it is"
    assert s.restore_backup(emacs) is None and setup(s).config.layer("emacs.desktop") == CONFIG.layer("emacs.desktop")
    emacs.write_text("{ oops")
    assert s.start_fresh(emacs, CONFIG) is None and emacs.read_bytes() == SHARED.apps["emacs.desktop"].data
    assert s.start_fresh(other, CONFIG) is None and not other.exists()
    assert any("vnone-zz" in n or "zz.vnone" in n for n in files(s.backup_folder))
    (s.setup_folder / "default.json").write_text('{"schema":5,"linux":{"id":"default","x":1,"mappings":[]}}')
    assert s.use_with_this_version(s.setup_folder / "default.json") is None and not setup(s).files["default.json"].whole


def test_two_files_about_one_app(tmp_path: Path) -> None:
    s = store(tmp_path)
    s.save_setup(CONFIG)
    (s.setup_folder / "my-emacs.json").write_bytes(SHARED.apps["emacs.desktop"].data)
    found = setup(s)
    assert found.config == CONFIG
    assert found.ignored == {"my-emacs.json": "my-emacs.json: ignored, because emacs.json is about the same app"}


def test_the_old_single_file_becomes_a_folder(tmp_path: Path) -> None:
    s = store(tmp_path)
    old = tmp_path / "apc-mini-mk2.json"
    old.write_bytes(model.config_bytes(CONFIG))
    s.setup_folder.mkdir()
    (s.setup_folder / "kitty.json").write_bytes(SHARED.apps["kitty.desktop"].data)
    assert [each.id for each in setup(s).config.layers] == [DEFAULT, "kitty.desktop", "emacs.desktop"]
    assert s.upgrade() is None and not old.exists()
    assert files(s.setup_folder) == ["default.json", "emacs.json", "kitty.json"]
    assert set(setup(s).config.layers) == {*CONFIG.layers, Layer("kitty.desktop", SHARED.ready["kitty.desktop"])}
    (backup,) = list_backups(tmp_path, "apc-mini-mk2")
    assert backup.path.read_bytes() == model.config_bytes(CONFIG)
    old.write_text("{ broken")
    assert isinstance(s.load_setup(), model.Rejected) and s.upgrade() is None and old.exists()
    assert s.restore_backup(old) is None and setup(s).config.layer(DEFAULT) == CONFIG.layer(DEFAULT)
    old.write_text("{ broken")
    assert s.start_fresh(old, Config("apc-mini-mk2")) is None and setup(s).config == Config("apc-mini-mk2")


def test_failed_backup_or_later_write_changes_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    s = store(tmp_path)
    s.save_setup(CONFIG)
    before = {p.name: p.read_bytes() for p in s.setup_folder.glob("*.json")}

    def unchanged() -> bool:
        return before == {p.name: p.read_bytes() for p in s.setup_folder.glob("*.json")}

    monkeypatch.setattr("lampboard_editor.files.write_new", lambda *_: Failure("ENOSPC"))
    assert s.save_setup(Config("apc-mini-mk2")) == Failure("ENOSPC") and unchanged()
    monkeypatch.undo()

    def fails(path: Path, content: bytes) -> Failure | None:
        return Failure("ENOSPC") if path.name == "settings.json" else write_atomic(path, content)

    monkeypatch.setattr("lampboard_editor.store.write_atomic", fails)
    profile = model.Profile("linux", Config("apc-mini-mk2"), {})
    assert s.save_import(profile, Settings()) == Failure("ENOSPC") and unchanged()


def test_profiles_round_trip_and_checks() -> None:
    settings = Settings(translations={"emacs.desktop": {"Find": Override(use_default=True)}}, held_key_notice=False)
    out = profiles.export(CONFIG, settings, "linux")
    text = model.profile_bytes(out)
    back = model.parse_profile(text, "p", SHARED.book)
    assert back == out and b"held_key" not in text
    risky = Config("x", (Layer(DEFAULT, (Mapping_("a", Action("run_command", command="rm x")),
                                         Mapping_("b", Action("open_url", url="https://e.org")))),))  # fmt: skip
    assert profiles.safety_list(risky) == ("Runs a command: rm x", "Opens a link: https://e.org")
    assert profiles.safety_list(CONFIG) == ()
    assert profiles.not_found(CONFIG, WORLD) == ("gone.desktop",)
    other = replace(out, config=replace(CONFIG, controller="launchpad"))
    said = profiles.wrong_controller(other, "apc-mini-mk2", True, {"apc-mini-mk2": "APC mini mk2"})
    assert said and "launchpad" in said and "APC mini mk2" in said
    assert "No controller is connected" in (profiles.wrong_controller(other, "apc-mini-mk2", False, {}) or "")
    assert isinstance(model.parse_profile(b'{"os":"linux"}', "p", SHARED.book), model.Rejected)


def test_typed_translations() -> None:
    t = profiles.merged({}, "a", "Copy", "C-c")
    t = profiles.merged(profiles.merged(t, "a", "Cut", "unavailable"), "b", "Cut", "Default")
    assert t == {
        "a": {"Copy": Override("C-c"), "Cut": Override(unavailable=True)},
        "b": {"Cut": Override(use_default=True)},
    }
    assert profiles.merged(t, "b", "Cut", " ") == {"a": t["a"]}


def test_starter_mappings() -> None:
    installed = {"kitty.desktop", "firefox.desktop", "chromium.desktop", "emacs.desktop"}
    assert starter.pick_apps(SHARED.starters, installed) == (
        "chromium.desktop", "firefox.desktop", "kitty.desktop", "emacs.desktop",
    ), "the same kind next to each other"  # fmt: skip
    assert starter.pick_apps(SHARED.starters, installed, 3) == ("chromium.desktop", "kitty.desktop", "emacs.desktop")
    for system in ("linux", "mac"):
        shared = data.load(SHARED.folder, system)
        everything = {a for apps in shared.starters.values() for a in apps}
        config = starter.starter_config(shared, everything, manager="")
        assert model.parse_config(model.config_bytes(config), "f", shared.book) == config
        base = config.layer(DEFAULT)
        assert sum(m.action.type == "launch_app" for m in base.mappings) == min(len(everything), 16)
        assert base.find("pad-8-7") is None and base.find("pad-8-8") == Mapping_(
            "pad-8-8", Action("lock_screen"), "white"
        )


def test_apps_of_a_kind_are_sorted_by_ready_made_pads_and_name() -> None:
    def app(name: str, kind: str, layer: Layer | None = None) -> AppFile:
        return AppFile("x.json", id=name.lower(), name=name, kind=kind, layer=layer)

    pads = Layer("x")
    apps = (app("Zed", "editor"), app("ardour", "music"), app("Vim", "editor", pads), app("Kate", "editor"))
    assert data.starters_by_kind((*apps, app("i3", "window_manager", pads)), ("music", "editor", "window_manager")) == {
        "music": ("ardour",), "editor": ("vim", "kate", "zed"),
    }  # fmt: skip


def test_the_i3_layer() -> None:
    config = starter.starter_config(SHARED, {"kitty.desktop", "thunar.desktop"}, manager=model.I3)
    assert [layer.id for layer in config.layers] == [DEFAULT, "i3", "kitty.desktop", "thunar.desktop"]
    assert config.layer("thunar.desktop").mappings == (), "an app without ready-made Pads gets an empty Layer"
    base = config.layer(DEFAULT)
    assert base.find("pad-1-8") == Mapping_("pad-1-8", Action("show_layer", layer="i3"), "white")
    assert starter.add_layer(config, SHARED.ready, "i3") == config
    gone = model.without_layer(config, "i3")
    control = SHARED.layout.by_id["pad-1-8"]
    assert look(gone, SHARED.layout, DEFAULT, control, World(), {}, {}).missing
    assert starter.add_layer(gone, SHARED.ready, "i3").layer(DEFAULT) == base, "it keeps the Pad that's there"
    assert starter.add_layer(gone, SHARED.ready, "other.desktop").layers[-1].mappings == ()


def test_status_light() -> None:
    def shown(connection: Connection, *codes: str, halted: bool = False, limit: bool = False) -> tuple[Light, str]:
        state = DaemonState(causes=tuple(Cause(c, "ENOSPC", "why") for c in codes), halted=halted)
        s = status(connection, state, restart_limit=limit, daemon_protocol=2, protocol=1)
        return s.light, s.text

    on = Connection.CONNECTED
    assert shown(on) == (Light.GREEN, "Running")
    assert shown(on, "config_rejected", "locked", "paused") == (Light.AMBER, "Paused")
    assert shown(on, "config_rejected") == (Light.AMBER, "Config rejected: why")
    assert shown(on, "paused", "halted_write", halted=True) == (Light.RED, "Halted: can't write logs (ENOSPC)")
    assert shown(Connection.CONNECTING) == (Light.GREY, "Connecting")
    assert shown(Connection.NOT_STARTED) == (Light.RED, "Daemon not started")
    assert shown(Connection.NOT_STARTED, limit=True) == (Light.RED, "Restart limit reached")
    assert shown(Connection.MISMATCH) == (Light.RED, "Daemon protocol 2, Editor protocol 1")


class Programs:
    """Pretend programs: what each one prints and returns, by the start of its command line."""

    def __init__(self, **answers: tuple[int, str]) -> None:
        self.answers, self.ran = answers, list[str]()

    def __call__(self, args: object) -> tuple[int, str]:
        line = " ".join(map(str, args)) if isinstance(args, (tuple, list)) else ""
        self.ran.append(line)
        return next((a for name, a in self.answers.items() if line.startswith(name)), (127, ""))


def test_login_methods(tmp_path: Path) -> None:
    daemon = Path("/x/bin/lampboard-daemon")
    assert login.choose("mac", Programs()) is login.Method.MAC
    assert login.choose("linux", Programs(herd=(0, ""), systemctl=(0, ""))) is login.Method.GUIX
    assert login.choose("linux", Programs(systemctl=(0, ""))) is login.Method.SYSTEMD
    assert login.choose("linux", Programs()) is login.Method.I3
    programs = Programs(systemctl=(0, ""))
    done = login.turn(True, login.Method.SYSTEMD, daemon, tmp_path, programs)
    unit = (tmp_path / login.UNIT).read_text()
    assert done.ok and done.line == login.IMPORT_LINE and "systemctl --user enable lampboard.service" in programs.ran
    for line in ("PartOf=graphical-session.target", "WantedBy=lampboard-session.target", "Restart=on-failure",
                 "KillMode=process", "StartLimitBurst=5", "StartLimitIntervalSec=60", "LAMPBOARD_STARTED_BY=systemd"):  # fmt: skip
        assert line in unit
    assert "BindsTo=graphical-session.target" in (tmp_path / login.TARGET).read_text()
    assert login.turn(True, login.Method.I3, daemon, tmp_path, Programs()).line == f"exec --no-startup-id {daemon}"
    assert not login.turn(False, login.Method.GUIX, daemon, tmp_path, Programs()).ok
    assert login.limit_reached(login.Method.SYSTEMD, tmp_path, Programs(systemctl=(0, "Result=start-limit-hit")), 0)
    (tmp_path / "starts.json").write_text(
        str([(NOW + timedelta(seconds=i)).isoformat() for i in range(5)]).replace("'", '"')
    )
    assert login.limit_reached(login.Method.MAC, tmp_path, Programs(), NOW.timestamp() + 10)
    assert not login.limit_reached(login.Method.MAC, tmp_path, Programs(), NOW.timestamp() + 100)


def test_places(tmp_path: Path) -> None:
    linux = places("linux", Path("/h"), 7, {"XDG_RUNTIME_DIR": "/run/user/7"})
    assert (
        str(linux.socket) == "/run/user/7/lampboard/lampboard.sock" and str(linux.logs) == "/h/.local/state/lampboard"
    )
    assert str(places("linux", Path("/h"), 7, {"XDG_RUNTIME_DIR": "/" + "a" * 100}).runtime) == "/tmp/lampboard-7"
    assert str(places("mac", Path("/" + "a" * 100), 7, {"TMPDIR": "/t"}).runtime) == "/t/lampboard"
    assert make_safe(tmp_path / "a/b") and make_safe(tmp_path / "a/b")
    (tmp_path / "open").mkdir(mode=0o755)
    os.symlink(tmp_path / "a/b", tmp_path / "link")
    assert not make_safe(tmp_path / "open") and not make_safe(tmp_path / "link")


def test_editor_log(tmp_path: Path) -> None:
    said: list[str] = []
    book = logbook.Logbook(tmp_path / "logs", lambda: NOW, said.append)
    book.apply(LogSettings(max_file_mb=1, max_backups=1, max_folder_mb=4))
    book.write("debug", "x", "hidden")
    for _ in range(5):
        book.write("info", "x", "y" * 700_000)
    names = [f.name for f in logbook.list_logs(tmp_path / "logs")]
    assert len(names) == 2 and names[0] == "editor.log" and names[1].endswith("-editor.log")
    (tmp_path / "file").write_text("")
    book.apply(LogSettings(folder=str(tmp_path / "file/no")))
    assert said[-1] == "ENOTDIR"
    book.write("info", "x", "still works")
    assert said[-1] == "" and "still works" in (tmp_path / "logs/editor.log").read_text()
    line = '{"t":"2026-12-21T12:39:00.000-05:00","lvl":"warn","src":"daemon","ev":"a","msg":"Hello","reason":"b"}'
    assert logbook.readable(line, "info") == "2026-12-21 12:39:00.000  warn   daemon  Hello  (reason=b)"
    assert logbook.readable(line, "error") is None and logbook.readable("junk", "debug") is None


def test_keyboard_table() -> None:
    k = SHARED.keysyms
    board = from_table(10, [[k["a"], 0], [k["minus"], k["underscore"]], [0, 0], [k["Shift_L"]]], k)
    assert (
        board.names is not None
        and {"a", "A", "minus", "underscore", "Shift_L"} <= set(board.names)
        and "b" not in board.names
    )
    assert board.plain == {10: "a", 11: "minus", 13: "Shift_L"}


def test_files_are_written_to_be_read() -> None:
    value = {"name": "\u00e9", "none": [], "linux": {"id": "a", "rows": [{"a": 1, "b": [True, None]}, "x" * 120]}}
    text = pretty(value).decode()
    assert json.loads(text) == value
    assert text.splitlines()[:6] == [
        "{",
        '  "name": "\u00e9",',
        '  "none": [],',
        '  "linux": {',
        '    "id": "a",',
        '    "rows": [',
    ]
    assert '      { "a": 1, "b": [true, null] },' in text
    doc = parse(pretty(value))
    assert not isinstance(doc, SyntaxProblem) and plain(doc) == value


def test_zoom_is_in_the_same_place_in_every_app() -> None:
    zoom = ("Zoom In", "Zoom Out", "Reset Zoom")
    for app, pads in SHARED.ready.items():
        if app == "i3":  # it isn't an app that shows anything
            continue
        named = {m.action.name: m for m in pads}
        if any(SHARED.translations.get(app, {}).get(name, model.Override()).unavailable for name in zoom):
            assert not named.keys() & set(zoom), app
            continue
        row = [(m.control, m.action.name, m.color) for m in pads if m.control.startswith("pad-4-")]
        assert row == [(f"pad-4-{x}", name, "purple") for x, name in enumerate(zoom, 1)], app


def hotkeys_plist(**changes: dict[str, object]) -> str:
    listed = {number.removeprefix("n"): entry for number, entry in changes.items()}
    return plistlib.dumps({"AppleSymbolicHotKeys": listed}).decode()


def hotkey(on: bool, code: int, modifiers: int) -> dict[str, object]:
    return {"enabled": on, "value": {"parameters": [65535, code, modifiers], "type": "standard"}}


def test_which_mac_shortcuts_are_on() -> None:
    desktops = {f"macOS: Desktop {n}" for n in range(1, 9)}
    untouched = hotkeys.parse_trouble(hotkeys_plist())
    assert untouched == dict.fromkeys(desktops, hotkeys.OFF) and hotkeys.none_on(untouched)
    some = hotkeys.parse_trouble(
        hotkeys_plist(
            n118=hotkey(True, 18, 0x40000), n119=hotkey(False, 19, 0x40000), n120=hotkey(True, 20, 0x80000),
            n79=hotkey(True, 123, 0x840000), n81=hotkey(False, 124, 0x840000), n32=hotkey(True, 126, 0x940000),
            n36=hotkey(True, 103, 0x800000), n33={"enabled": True},
        )
    )  # fmt: skip
    assert "macOS: Desktop 1" not in some and not hotkeys.none_on(some)
    assert some["macOS: Desktop 2"] == hotkeys.OFF and some["macOS: Desktop 3"] == hotkeys.CHANGED
    assert (
        set(some) - desktops == {"macOS: Desktop Right", "Mission Control"}
        and some["Mission Control"] == hotkeys.CHANGED
    )
    for junk in ("", "junk", "<plist>", plistlib.dumps([1]).decode()):
        assert hotkeys.parse_trouble(junk) == {} or hotkeys.none_on(hotkeys.parse_trouble(junk))
    assert hotkeys.find_trouble(lambda _: (127, "")) == {}, "no warning without knowing"


def test_the_mac_shortcuts_it_checks_are_the_ones_it_sends() -> None:
    mac = data.load(data.find_folder(), "mac")
    codes = json.loads((mac.folder / "data/mac-keys.json").read_bytes())["keycodes"]
    bits = {"C": 0x40000, "S": 0x20000, "M": 0x80000, "s": 0x100000}
    for name, usual in hotkeys._USUAL.items():
        *mods, key = mac.shortcuts[name].split("-")
        assert (codes[key], sum(bits[m] for m in mods)) == (usual.code, usual.modifiers), name


def test_the_mac_starts_with_its_own_layer() -> None:
    mac = data.load(data.find_folder(), "mac")
    config = starter.starter_config(mac, {"com.apple.Safari"}, manager=model.MACOS)
    opener = config.layer(DEFAULT).find("pad-1-8")
    assert opener and opener.action == Action("show_layer", layer="macos")
    first = config.layer("macos").find("pad-2-1")
    assert first and first.action.keys == "C-1"


def test_every_part_has_the_same_version() -> None:
    root = Path(__file__).parents[2]
    places = {
        "guix.scm": r'\(name "lampboard"\)\s+\(version "([^"]+)"\)',
        "editor/pyproject.toml": r'(?m)^version = "([^"]+)"',
        "packaging/macos/Info.plist": r"CFBundleShortVersionString</key><string>([^<]+)<",
        "cmd/lampboard-daemon/main.go": r'(?m)^var version = "([^"]+)"',
    }
    found = {file: re.findall(rule, (root / file).read_text()) for file, rule in places.items()}
    assert found == {file: [VERSION] for file in places}
