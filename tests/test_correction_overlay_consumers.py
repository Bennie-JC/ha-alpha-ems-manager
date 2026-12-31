"""Consumers read day values through the correction overlay (#5244).

One test per site; each fails when only that site stops using the overlay.
Raw rows are never changed. Synthetic values only.
"""

from __future__ import annotations

import copy
import dataclasses
from datetime import date, timedelta
from types import SimpleNamespace

from custom_components.alpha_ems_manager import diagnostics
from custom_components.alpha_ems_manager.const import (
    CONF_LEARNING_SKIP_INFEASIBLE_PLAN_DAYS as OPT,
)
from custom_components.alpha_ems_manager.ems.insight import correction_overlay as co
from custom_components.alpha_ems_manager.ems.insight.day_history import FinanceDay
from custom_components.alpha_ems_manager.ems.insight.performance_windows import (
    build_performance_windows,
)
from custom_components.alpha_ems_manager.ems.insight.return_levels import (
    return_levels,
)
from custom_components.alpha_ems_manager.ems.insight.six_figures import six_figures
from custom_components.alpha_ems_manager.ems_runtime import learned as learned_mod

TODAY = date(2026, 6, 20)
D1 = (TODAY - timedelta(days=1)).isoformat()
D2 = (TODAY - timedelta(days=2)).isoformat()


def _regime(_d):
    return "dynamic"


def _day(age: int, net: float = 1.0) -> FinanceDay:
    return FinanceDay(
        date=(TODAY - timedelta(days=age)).isoformat(),
        wear_rate_eur_per_dc_kwh=0.031,
        stored_value_rate_eur_kwh=0.117,
        efficiency_source="measured",
        wear_cpy_known=True,
        missed_eur=0.5,
        missed_execution_eur=0.1,
        net_result_eur=net,
        wear_eur=0.2,
        cash_saving_eur=2.0,
        plain_self_consumption_cost_eur=5.0,
        actual_net_cost_eur=3.0,
        planned_net_cost_eur=3.0,
    )


def _overlay(*entries):
    ov, skipped = co.parse_entries(entries)
    assert skipped == 0
    return ov


def _corr(day, value, **kw):
    return {
        "day": day,
        "field": "net_result_eur",
        "corrected": value,
        "original": 1.0,
        "basis": "calculated",
        "reason": "synthetic",
        **kw,
    }


def _withdrawn(day, field="net_result_eur"):
    return _corr(day, None, basis="withdrawn", field=field)


def _rows():
    return [_day(1, 1.0), _day(2, 1.0), _day(3, 1.0), _day(4, 1.0)]


def _total(out):
    return out["7"]["kpis"]["net_saving_after_wear_eur"]["value"]


# --- site: ems/insight/performance_windows.py -----------------------------
def test_performance_windows_use_overlay_value_and_skip_withdrawn() -> None:
    rows = _rows()
    raw = copy.deepcopy(rows)
    assert _total(build_performance_windows(rows, TODAY)) == 4.0
    ov = _overlay(_corr(D1, 4.0))
    assert _total(build_performance_windows(rows, TODAY, overlay=ov)) == 7.0
    ov = _overlay(_withdrawn(D1))
    out = build_performance_windows(rows, TODAY, overlay=ov)
    assert _total(out) == 3.0  # the withdrawn day never counts
    assert rows == raw  # raw records unchanged


# --- site: ems/insight/return_levels.py -----------------------------------
def test_return_levels_use_overlay_and_leave_raw_rows() -> None:
    rows = _rows()
    raw = copy.deepcopy(rows)
    base = return_levels(rows, regime_of=_regime)
    ov = _overlay(_corr(D1, 9.0, field="actual_net_cost_eur"))
    shifted = return_levels(rows, regime_of=_regime, overlay=ov)
    assert shifted != base
    manual = copy.deepcopy(rows)
    manual[0] = dataclasses.replace(manual[0], actual_net_cost_eur=9.0)
    assert shifted == return_levels(manual, regime_of=_regime)
    withdrawn = return_levels(
        rows, regime_of=_regime, overlay=_overlay(_withdrawn(D1, "actual_net_cost_eur"))
    )
    assert withdrawn != base
    assert rows == raw


# --- site: dashboard figures (six_figures feeds the dashboard cards) ------
def test_dashboard_figures_use_overlay_and_skip_withdrawn() -> None:
    rows = _rows()
    raw = copy.deepcopy(rows)
    base = six_figures(rows, _regime, today=TODAY)
    ov = _overlay(_corr(D1, 9.0, field="actual_net_cost_eur"))
    shifted = six_figures(rows, _regime, today=TODAY, overlay=ov)
    assert shifted != base
    manual = copy.deepcopy(rows)
    manual[0] = dataclasses.replace(manual[0], actual_net_cost_eur=9.0)
    assert shifted == six_figures(manual, _regime, today=TODAY)
    withdrawn = six_figures(
        rows,
        _regime,
        today=TODAY,
        overlay=_overlay(_withdrawn(D1, "actual_net_cost_eur")),
    )
    assert withdrawn != base
    assert rows == raw


def test_sensor_provider_passes_overlay_to_six_figures() -> None:
    from pathlib import Path

    src = Path("custom_components/alpha_ems_manager/sensor_provider.py").read_text()
    assert 'overlay=getattr(coordinator, "correction_overlay", None)' in src


# --- site: learner read path (#5200 skip point) ---------------------------
def _coord(option: bool | None, overlay, flag: bool | None):
    options = {} if option is None else {OPT: option}
    row = {"schema": 7, "planned_over_feasible": flag}
    return SimpleNamespace(
        entry=SimpleNamespace(options=options, data={}),
        decision_day_store=SimpleNamespace(get_row=lambda day: dict(row)),
        correction_overlay=overlay,
    )


def _flag_entry(day, corrected, **kw):
    return {
        "day": day,
        "field": "planned_over_feasible",
        "corrected": corrected,
        "original": 1.0,
        "basis": "calculated",
        "reason": "synthetic",
        **kw,
    }


def test_learner_gate_reads_overlay_only_when_option_on() -> None:
    day = TODAY - timedelta(days=1)
    # raw flag True, overlay withdraws it: ON reads the overlay, OFF is unchanged
    ov = _overlay(_flag_entry(D1, None, basis="withdrawn"))
    on = _coord(True, ov, True)
    assert learned_mod.plan_infeasible_day_skipped(on, day) is False
    on_raw = _coord(True, {}, True)
    assert learned_mod.plan_infeasible_day_skipped(on_raw, day) is True
    off = _coord(False, ov, True)
    assert learned_mod.plan_infeasible_day_skipped(off, day) is False
    assert off.learner_overlay_trace == {D1: ["planned_over_feasible"]}


def test_learner_trace_lists_overlaid_days_with_option_off() -> None:
    ov = _overlay(_flag_entry(D1, 0.0), _flag_entry(D2, 0.0))
    coord = _coord(None, ov, True)
    for age in (1, 2, 3):
        learned_mod.plan_infeasible_day_skipped(coord, TODAY - timedelta(days=age))
    assert sorted(coord.learner_overlay_trace) == [D2, D1]


# --- diagnostics -----------------------------------------------------------
def test_diagnostics_lists_overlaid_days() -> None:
    ov = _overlay(_corr(D1, 4.0), _withdrawn(D2), _corr(D2, 2.0, field="wear_eur"))
    coord = SimpleNamespace(correction_overlay=ov, correction_overlay_reasons=[])
    block = diagnostics.correction_overlay_block(coord)
    assert block["overlaid_days"] == [D2, D1]
    assert block["entries"] == 3
    empty = diagnostics.correction_overlay_block(SimpleNamespace())
    assert empty["overlaid_days"] == []
