"""The Editor's pure rules: colors, scans, i3, backups, Profiles, the Status Light and login."""

from __future__ import annotations

import os
import plistlib
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from lampboard_editor import data, find_apps, i3, logbook, login, model, profiles, starter
from lampboard_editor.files import Backup, Failure, back_up, list_backups, stamped_name, to_delete, write_atomic
from lampboard_editor.keyboard import from_table
from lampboard_editor.model import DEFAULT, Action, Config, Layer, LogSettings, Mapping_, Override, Settings
from lampboard_editor.places import make_safe, places
from lampboard_editor.scan import App, ScanResult, Shortcut, parse_scan, scan_bytes, summary
from lampboard_editor.status import Cause, Connection, DaemonState, Light, status
from lampboard_editor.store import Missing, Store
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
    return Store(folder, SHARED.book, lambda: NOW)


def test_store_saves_backs_up_and_restores(tmp_path: Path) -> None:
    s = store(tmp_path / "new")
    assert isinstance(s.load_config(), Missing)
    assert s.save_config(CONFIG) is None and s.load_config() == CONFIG
    assert not list_backups(s.folder, "apc-mini-mk2")
    other = model.without_layer(CONFIG, "emacs.desktop")
    assert s.save_config(other) is None and len(list_backups(s.folder, "apc-mini-mk2")) == 1
    s.config_path.write_text("{ broken")
    assert isinstance(s.load_config(), model.Rejected)
    assert s.restore_backup(s.config_path) is None and s.load_config() == CONFIG
    assert any("vnone" in b.path.name for b in list_backups(s.folder, "apc-mini-mk2"))
    s.config_path.write_text('{"schema":5,"controller":"apc-mini-mk2","layers":[{"id":"default","mappings":[],"x":1}]}')
    assert s.use_with_this_version(s.config_path) is None and s.load_config() == Config("apc-mini-mk2")
    bad = Config("apc-mini-mk2", (Layer(DEFAULT, (launch("pad-1-1", ""),)),))
    assert isinstance(s.save_config(bad), model.Rejected) and s.load_config() == Config("apc-mini-mk2")


def test_failed_backup_or_second_write_changes_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    s = store(tmp_path)
    s.save_config(CONFIG)
    before = s.config_path.read_bytes()
    monkeypatch.setattr("lampboard_editor.files.write_new", lambda *_: Failure("ENOSPC"))
    assert s.save_config(Config("apc-mini-mk2")) == Failure("ENOSPC") and s.config_path.read_bytes() == before
    monkeypatch.undo()

    def fails(path: Path, content: bytes) -> Failure | None:
        return Failure("ENOSPC") if path.name == "settings.json" else write_atomic(path, content)

    monkeypatch.setattr("lampboard_editor.store.write_atomic", fails)
    profile = model.Profile("linux", Config("apc-mini-mk2"), {})
    assert s.save_import(profile, Settings()) == Failure("ENOSPC") and s.config_path.read_bytes() == before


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
        "firefox.desktop", "chromium.desktop", "kitty.desktop", "emacs.desktop",
    ), "the same kind next to each other"  # fmt: skip
    assert starter.pick_apps(SHARED.starters, installed, 3) == ("firefox.desktop", "kitty.desktop", "emacs.desktop")
    for system in ("linux", "mac"):
        shared = data.load(SHARED.folder, system)
        everything = {a for apps in shared.starters.values() for a in apps}
        config = starter.starter_config(shared, system, everything, i3=False)
        assert model.parse_config(model.config_bytes(config), "f", shared.book) == config
        base = config.layer(DEFAULT)
        assert sum(m.action.type == "launch_app" for m in base.mappings) == min(len(everything), 16)
        mute = base.find("pad-8-7")
        assert mute and mute.action.type == ("run_command" if system == "linux" else "send_shortcut")


def test_ready_made_layers() -> None:
    known = {a for apps in SHARED.starters.values() for a in apps}
    assert set(SHARED.ready.apps) <= known
    for app in SHARED.ready.apps:
        config = starter.starter_config(SHARED, "linux", {app}, i3=True)
        assert model.parse_config(model.config_bytes(config), "f", SHARED.book) == config
        assert [layer.id for layer in config.layers] == [DEFAULT, "i3", app]
        world = World(apps={app: "X"}, builtin_shortcuts=SHARED.shortcuts, table=SHARED.keysyms)
        for layer in config.layers:
            for m in layer.mappings:
                shown = look(
                    config, SHARED.layout, layer.id, SHARED.layout.by_id[m.control], world, {}, SHARED.translations
                )
                assert shown.label and not shown.missing, m
                if layer.id not in (DEFAULT, "i3"):
                    assert not shown.unavailable, f"{m.action.name} can't be used in {app}"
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
