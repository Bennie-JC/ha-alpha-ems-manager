"""Adjacent hold: keep the financial raise through a one-quarter gap (#5387).

Synthetic night fixture of the incident shape: hold rows, one non-hold quarter,
then hold rows again, with a raise in force. Every round runs through the real
coordinator reserve step and the real ``BackupReserveWriter`` with a fixed clock
(``freeze_time``) and the fake register sink of the shared fixture.

Cause shown by the OFF replay: the plan row covering ``now`` is the gap row, so
``financial_reserve_target`` returns ``None`` and the coordinator hands over no
target. The writer then writes ``financial_end`` (back to the base level). The
ledger stamps that write, so the next raise is held with ``pending_interval``
until 15 minutes after the end and goes out as a ``reassert``.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from freezegun import freeze_time

from custom_components.alpha_ems_manager import coordinator as mod
from custom_components.alpha_ems_manager.alphaess_device import (
    BACKUP_RESERVE_WRITE_REGISTER,
)
from custom_components.alpha_ems_manager.coordinator import (
    _financial_keep_for_adjacent_hold,
)
from custom_components.alpha_ems_manager.ems_plan_view import (
    LpPlanView,
    lp_series_rows,
)
from tests.tariff_fixtures import confirmed_tariffs  # noqa: F401

from .test_backup_reserve_startup_path import setup  # noqa: F401
from .test_financial_reserve_handover import _plan_step, _real_step_setup
from .test_financial_reserve_replay import _clean_writer

_ANCHOR = datetime(2026, 12, 19, 10, 0, tzinfo=UTC)
_SOC = 60.4
_BASE = 40  # winter reserve


def _view(
    kinds: str, anchor: datetime = _ANCHOR, export_hi: float = 0.38
) -> LpPlanView:
    """One plan step per letter: h hold, g gap (self_consume), d value discharge."""
    steps, export = [], []
    for i, k in enumerate(kinds):
        steps.append(
            _plan_step(i, discharge=1.0 if k == "d" else 0.1 if k == "g" else 0)
        )
        steps[-1].soc_kwh = 6.0
        export.append(export_hi if k == "d" else 0.05)
    n = len(kinds)
    return LpPlanView(
        anchor=anchor,
        step_h=0.25,
        plan=SimpleNamespace(steps=tuple(steps), simultaneous_steps=()),
        import_price=(0.28,) * n,
        export_price=tuple(export),
        load_kwh=(0.1,) * n,
        pv_kwh=(0.0,) * n,
        soc0_kwh=6.0,
    )


async def _drive(
    s,
    kinds: str,
    *,
    option: bool | None,
    soc: float = _SOC,
    rounds: int | None = None,
    minutes: int = 4,
) -> dict:
    """Run a round every ``minutes`` minutes over the plan; return the evidence."""
    view = _view(kinds)
    box = [soc]
    _real_step_setup(s, view, box, _BASE)
    if option is not None:
        s.coord.config.financial_keep_adjacent_hold = option
    _clean_writer(s, _BASE)
    writes_before = len(s.hub.writes)
    s.coord.backup_reserve._real.write_log = []
    rows = lp_series_rows(view, None, True)
    writer = s.coord.backup_reserve
    total = rounds or (len(kinds) * 15 // minutes)
    skips, levels, hub_writes = [], [], []
    for r in range(total):
        now = _ANCHOR + timedelta(minutes=3 + minutes * r)
        idx = min(int((now - _ANCHOR).total_seconds() // 900), len(rows) - 1)
        s.coord.decision_explanation = SimpleNamespace(
            action=rows[idx]["action"], benefit_eur=0.5
        )
        with freeze_time(now):
            await s.coord._async_backup_reserve_step(now)
        levels.append(
            (now, kinds[idx], s.hub.value, writer.last_decision_reason, writer.reason)
        )
        hub_writes.append(len(s.hub.writes))
        skips.append(getattr(writer, "reason", None))
    log = [dict(e) for e in writer._real.write_log]
    return {
        "log": log,
        "levels": levels,
        "skips": skips,
        "writes": list(s.hub.writes[writes_before:]),
    }


def _kinds(out: dict) -> list[str]:
    return [e["kind"] for e in out["log"]]


def _fin_writes(out: dict) -> int:
    return sum(
        1
        for k in _kinds(out)
        if k in ("financial", "financial_reassert", "financial_end")
    )


_GAP = "hhhhghhhhdd"  # holds, one gap quarter, holds, a value discharge


async def test_off_replay_shows_end_then_interval_held_raise_then_raise(
    setup,  # noqa: F811
) -> None:
    """AC-1/AC-10: end write, raise held by pending_interval, raise 15 min later."""
    out = await _drive(setup, _GAP, option=False)
    log = out["log"]
    kinds = _kinds(out)
    assert kinds[0] == "financial"
    assert kinds[1] == "financial_end"
    assert kinds[2] in ("financial", "financial_reassert")
    end_at = datetime.fromisoformat(log[1]["at"])
    raise_at = datetime.fromisoformat(log[2]["at"])
    assert raise_at - end_at >= timedelta(minutes=15)
    # A hold row is running while the raise is held back at the base level.
    held = [
        (t, lvl, why)
        for (t, k, lvl, _d, why) in out["levels"]
        if end_at < t < raise_at and k == "h"
    ]
    assert held
    assert all(lvl == _BASE and why == "pending_interval" for _t, lvl, why in held)
    assert {a for a, _ in out["writes"]} == {BACKUP_RESERVE_WRITE_REGISTER}


def _summary(out: dict) -> dict:
    """The write list and the register level after every round."""
    return {
        "writes": [(e["kind"], e["level"], e["at"][11:16]) for e in out["log"]],
        "levels": [lvl for (_t, _k, lvl, _d, _r) in out["levels"]],
    }


_OFF_WRITES = [
    ("financial", 60, "10:03"),
    ("financial_end", 40, "11:03"),
    ("financial", 60, "11:19"),
    ("financial_end", 40, "12:15"),
]


@pytest.mark.parametrize("option", [None, False])
async def test_night_default_equals_explicit_off(setup, option) -> None:  # noqa: F811
    """AC-7: option absent and explicitly OFF give one executed plan and write list.

    Both parametrisations are pinned to the same literal write list, so the
    default run equals the explicit-OFF run and the pre-change behaviour.
    """
    rows = lp_series_rows(_view(_GAP), None, True)
    actions = [r["action"] for r in rows]
    assert actions[3:6] == ["hold", "self_consume", "hold"]
    out = await _drive(setup, _GAP, option=option)
    assert _summary(out)["writes"] == _OFF_WRITES
    assert setup.coord.config.financial_keep_adjacent_hold is bool(option)
    assert {a for a, _ in out["writes"]} == {BACKUP_RESERVE_WRITE_REGISTER}


async def test_on_keeps_the_hold_level_through_the_gap(setup) -> None:  # noqa: F811
    """AC-2/AC-3: no end, no reassert, the level stays raised every round."""
    on = await _drive(setup, _GAP, option=True)
    writes = _summary(on)["writes"]
    assert writes == [("financial", 60, "10:03"), ("financial_end", 40, "12:15")]
    assert len(writes) < len(_OFF_WRITES)  # AC-3: strictly fewer financial writes
    through = [lvl for (_t, k, lvl, _d, _r) in on["levels"] if k in "hg"]
    assert through and all(lvl == int(_SOC) for lvl in through)
    assert all(why != "pending_interval" for *_x, why in on["levels"])
    assert {a for a, _ in on["writes"]} == {BACKUP_RESERVE_WRITE_REGISTER}
    assert all(level >= 10 for _a, level in on["writes"])  # never below the cutoff


async def test_adjacent_hold_beyond_one_quarter_still_ends(setup) -> None:  # noqa: F811
    """AC-4: the next hold is two quarters away: the end is written as before."""
    out = await _drive(setup, "hhhhgghhhdd", option=True)
    kinds = _kinds(out)
    assert kinds[:2] == ["financial", "financial_end"]
    assert out["levels"][4 * 4 + 1][2] == _BASE  # base level again in the gap


@pytest.mark.parametrize("option", [False, True])
async def test_non_adjacent_end_is_unchanged_by_the_option(
    setup,  # noqa: F811
    option,
) -> None:
    """AC-5: end write, interval gate and re-raise are the same ON and OFF."""
    out = await _drive(setup, "hhhhgghhhdd", option=option)
    assert _summary(out)["writes"] == [
        ("financial", 60, "10:03"),
        ("financial_end", 40, "11:03"),
        ("financial", 60, "11:31"),
        ("financial_end", 40, "12:15"),
    ]
    # The raise waits for the 15 minute interval after the end write.
    end_at = datetime.fromisoformat(out["log"][1]["at"])
    assert datetime.fromisoformat(out["log"][2]["at"]) - end_at >= timedelta(minutes=15)


async def test_value_discharge_first_still_ends(setup) -> None:  # noqa: F811
    """AC-6: a value-discharge row comes before the next hold: the end is written."""
    out = await _drive(setup, "hhhhgdhhhdd", option=True)
    assert _kinds(out)[:2] == ["financial", "financial_end"]
    assert _summary(out)["writes"][1][2] == "11:03"


def _coord(**kw):
    anchor = _ANCHOR
    defaults = {
        "config": SimpleNamespace(financial_keep_adjacent_hold=True),
        "_financial_anchor": anchor,
        "_financial_last": (60, anchor + timedelta(minutes=90)),
    }
    defaults.update(kw)
    return SimpleNamespace(**defaults)


_NOW = _ANCHOR + timedelta(minutes=63)  # inside the gap quarter of _GAP


def test_keep_helper_guards() -> None:
    """AC-6: each guard of the keep returns nothing and leaves the state alone."""
    rows = lp_series_rows(_view(_GAP), None, True)
    kept = _financial_keep_for_adjacent_hold(_coord(), rows, 60.4, _NOW)
    assert kept["financial_target"] == 60.0
    # option off, no raise in force, SoC below the raise
    assert not _financial_keep_for_adjacent_hold(
        _coord(config=SimpleNamespace(financial_keep_adjacent_hold=False)),
        rows,
        60.4,
        _NOW,
    )
    assert not _financial_keep_for_adjacent_hold(
        _coord(_financial_last=None), rows, 60.4, _NOW
    )
    assert not _financial_keep_for_adjacent_hold(
        _coord(_financial_anchor=None), rows, 60.4, _NOW
    )
    assert not _financial_keep_for_adjacent_hold(_coord(), rows, 59.9, _NOW)
    assert not _financial_keep_for_adjacent_hold(_coord(), rows, None, _NOW)
    # the remembered end passed a full quarter ago (stale raise)
    assert not _financial_keep_for_adjacent_hold(
        _coord(_financial_last=(60, _NOW - timedelta(seconds=900))), rows, 60.4, _NOW
    )
    # the 12 h cap from the anchor is spent
    spent = _coord(
        _financial_anchor=_NOW - timedelta(seconds=mod.FINANCIAL_MAX_RAISE_S)
    )
    assert not _financial_keep_for_adjacent_hold(spent, rows, 60.4, _NOW)
    # a value discharge first, or no hold at all
    assert not _financial_keep_for_adjacent_hold(
        _coord(), lp_series_rows(_view("hhhhgdhhhdd"), None, True), 60.4, _NOW
    )
    assert not _financial_keep_for_adjacent_hold(
        _coord(), lp_series_rows(_view("hhhhgggdd"), None, True), 60.4, _NOW
    )


def test_keep_helper_updates_the_remembered_end_to_the_window_end() -> None:
    rows = lp_series_rows(_view(_GAP), None, True)
    coord = _coord()
    _financial_keep_for_adjacent_hold(coord, rows, 60.4, _NOW)
    assert coord._financial_last == (60, _ANCHOR + timedelta(minutes=135))
