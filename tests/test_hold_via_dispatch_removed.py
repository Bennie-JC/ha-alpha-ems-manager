"""No hold is sent through the dispatch any more (D-0389 AC 9)."""

from __future__ import annotations

import re
from pathlib import Path

PACKAGE = (
    Path(__file__).resolve().parents[1] / "custom_components" / "alpha_ems_manager"
)

REMOVED = (
    "_floor_hold",
    "_restore_floor_hold",
    "_async_enforce_floor_hold",
    "_async_renew_floor_hold",
    "_async_release_floor_hold",
    "_async_write_floor_hold",
    "_floor_hold_mode",
    "_schedule_early_floor_hold",
    "_handle_soc_change",
    "_async_soc_evaluation",
    "_floor_enforcement_attempt",
    "plan_dispatch_floor_hold",
    "SITUATION_HOLD",
    "SITUATION_HOLD_STORE_PV",
    "floor_hold_report",
)


def test_removed_names_no_longer_exist_in_the_package() -> None:
    patterns = {
        name: re.compile(rf"(?<![A-Za-z0-9_]){name}(?![A-Za-z0-9_])")
        for name in REMOVED
    }
    hits = []
    for path in PACKAGE.rglob("*.py"):
        text = path.read_text()
        rel = path.relative_to(PACKAGE).as_posix()
        for name, pattern in patterns.items():
            if pattern.search(text) and True:
                hits.append((rel, name))
    assert not hits, hits


def test_the_coordinator_no_longer_decides_a_floor_hold() -> None:
    text = (PACKAGE / "coordinator.py").read_text()
    assert "decide_lp_floor_hold" not in text


def test_the_diagnostics_guard_block_has_no_fallback_hold_keys() -> None:
    from custom_components.alpha_ems_manager.diagnostics import backup_reserve_block

    assert not [k for k in backup_reserve_block(None) if k.startswith("fallback_hold")]


def test_the_dispatch_situations_have_no_hold() -> None:
    from custom_components.alpha_ems_manager import dispatch

    assert not [n for n in dir(dispatch) if n.startswith("SITUATION_HOLD")]
    assert dispatch.mode_for_situation("hold", floor_percent=20).mode is None
