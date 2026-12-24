"""Starting over with the defaults: the same for the button in Settings and for lampboard reset."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from . import starter
from .data import Shared
from .files import Failure
from .model import WINDOW_LAYERS, Config, Rejected, Settings
from .scan import ScanResult
from .store import Problem, Store
from .tools import Tools, scan_system, window_layer

TITLE = "Reset to defaults?"


@dataclass(frozen=True, slots=True)
class Plan:
    """What a reset would do. settings is None if they're the usual ones already."""

    config: Config
    settings: Settings | None
    lines: tuple[str, ...]


def make_plan(shared: Shared, scan: ScanResult, settings: Settings | None, *, manager: str) -> Plan:
    """Return what a reset would do on this computer, with the words to ask about it.

    Start at login stays as it is, because it's part of how the system is set up.

    Args:
        shared: The files that ship with Lampboard.
        scan: The apps that are installed.
        settings: What's set now, or None if the Settings file can't be used.
        manager: The window manager's Layer, or "" for none.
    """
    config = starter.starter_config(shared, {a.id for a in scan.apps}, manager=manager)
    names = {a.id: a.name for a in scan.apps} | WINDOW_LAYERS
    layers = ", ".join(names.get(each.id, each.id) for each in config.layers[1:]) or "none"
    usual = Settings(start_at_login=settings.start_at_login if settings else False)
    changed = usual != settings
    return Plan(
        config,
        usual if changed else None,
        (
            f"Your Pads are replaced with ready-made ones. Layers: {layers}.",
            *(("Shortcut translations, logs and the held-key reminder go back to normal too.",) if changed else ()),
            "Your old files go in the backups folder.",
        ),
    )


def carry_out(store: Store, plan: Plan, scan: ScanResult, *, pads_only: bool) -> Problem | None:
    """Back up the setup and put the defaults in its place, or change nothing if that fails.

    Args:
        store: The Config folder.
        plan: What to do.
        scan: The apps that are installed, for their names.
        pads_only: Whether the settings stay as they are.
    """
    names = {a.id: a.name for a in scan.apps}
    return store.save_reset(plan.config, None if pads_only else plan.settings, names)


def from_terminal(
    tools: Tools, store: Store, *, pads_only: bool, yes: bool, ask: Callable[[str], str] = input
) -> tuple[str, bool]:
    """Ask in the terminal, then reset.

    Args:
        tools: What's needed from this computer.
        store: The Config folder.
        pads_only: Whether the settings stay as they are.
        yes: Whether to go ahead without asking.
        ask: Shows a question and returns the answer.

    Returns:
        What to say at the end, and whether the reset was done.
    """
    now = store.load_settings()
    settings = None if isinstance(now, (Rejected, Failure)) else now if isinstance(now, Settings) else Settings()
    scan = scan_system(tools)
    plan = make_plan(tools.shared, scan, settings, manager=window_layer(tools))
    lines = (plan.lines[0], plan.lines[-1]) if pads_only else plan.lines
    if not yes:
        try:
            answer = ask("\n".join((*lines, f"{TITLE} [y/N] ")))
        except EOFError:
            return "\nNothing was changed. To reset without being asked, add --yes.", False
        if answer.strip().lower() not in ("y", "yes"):
            return "Nothing was changed.", False
    if problem := carry_out(store, plan, scan, pads_only=pads_only):
        why = "; ".join(problem.reasons) if isinstance(problem, Rejected) else problem.kind
        return f"Nothing was changed, because the files couldn't be saved: {why}.", False
    store.save_scan(scan)  # so the Editor knows the apps' names. Another Scan makes up for it if this fails
    return f"Reset. Your old files are in {store.backup_folder}.", True
