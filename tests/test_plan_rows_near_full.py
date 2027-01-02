"""Option plan_rows_suppress_charge_near_full: no small grid charge near full (P-2531).

Night fixture: the default (option off) leaves the rows and the published
targets of a night plan unchanged; with the option on a small grid_charge row
becomes a hold row ``grid_charge_below_headroom``, with hysteresis.
"""

from __future__ import annotations

from datetime import UTC, datetime
from itertools import pairwise
from types import SimpleNamespace

import pytest

from custom_components.alpha_ems_manager import ems_runner
from custom_components.alpha_ems_manager.const import (
    CONF_PLAN_ROWS_SUPPRESS_CHARGE_NEAR_FULL,
    DEFAULT_PLAN_ROWS_SUPPRESS_CHARGE_NEAR_FULL,
    GRID_CHARGE_BELOW_HEADROOM,
    NEAR_FULL_RELEASE_HEADROOM_KWH,
    NEAR_FULL_SUPPRESS_HEADROOM_KWH,
    STEERING_EMS_LP,
)
from custom_components.alpha_ems_manager.economic_snapshot import execution_revision
from custom_components.alpha_ems_manager.ems.execution import translate as t
from custom_components.alpha_ems_manager.ems.optimizer.result import (
    ObjectiveBreakdown,
    PlanResult,
    StepPlan,
)
from custom_components.alpha_ems_manager.ems.planner.loop import PlannerOutcome

from .test_ems_live_steering import CONFIRMED, NOW

ANCHOR = datetime(2030, 1, 10, 0, 0, tzinfo=UTC)
CAP = 22.8


def _step(i, ch=0.0, soc=20.0):
    imp = ch + 0.1 if ch else 0.0
    return StepPlan(i, imp, 0.0, ch, 0.0, 0.0, 0.0, 0.0, soc, 0.0)


def _plan(*charges) -> PlanResult:
    return PlanResult(
        "optimal",
        0.0,
        ObjectiveBreakdown(0, 0, 0, 0, 0, 0),
        tuple(_step(i, c) for i, c in enumerate(charges)),
        5.0,
        0.0,
        0.0,
    )


def _soc_for_headroom(headroom_kwh: float) -> float:
    return 100.0 - headroom_kwh / CAP * 100.0


def _rows(plan, soc_pct, *, on=True, previous=False):
    return t.plan_to_quarter_rows(
        plan,
        ANCHOR,
        suppress_charge_near_full=on,
        soc_pct=soc_pct,
        battery_capacity_kwh=CAP,
        previous_suppressed=previous,
    )


def test_option_is_default_off_and_constants():
    assert DEFAULT_PLAN_ROWS_SUPPRESS_CHARGE_NEAR_FULL is False
    assert (
        CONF_PLAN_ROWS_SUPPRESS_CHARGE_NEAR_FULL
        == "plan_rows_suppress_charge_near_full"
    )
    assert (NEAR_FULL_SUPPRESS_HEADROOM_KWH, NEAR_FULL_RELEASE_HEADROOM_KWH) == (
        1.0,
        1.25,
    )


@pytest.mark.parametrize("soc", [98.4, 99.2, 50.0, None])
def test_night_option_off_rows_are_identical(soc):
    """AC-1: the default output does not change, whatever SoC is passed."""
    plan = _plan(0.0, 0.29, 0.387, 0.0)
    base = t.plan_to_quarter_rows(plan, ANCHOR)
    assert _rows(plan, soc, on=False) == base
    assert all(r.not_executable != GRID_CHARGE_BELOW_HEADROOM for r in base)


@pytest.mark.parametrize("charge", [0.29, 0.387])
def test_small_charge_near_full_becomes_hold_with_named_reason(charge):
    """AC-2: SoC 98.4 % of 22.8 kWh (headroom 0.365 kWh)."""
    rows = _rows(_plan(charge), 98.4)
    assert rows[0].action == t.ACTION_HOLD
    assert rows[0].not_executable == GRID_CHARGE_BELOW_HEADROOM
    assert rows[0].battery_kwh == 0.0 and rows[0].grid_authorised_kwh == 0.0
    assert t.row_battery_state(rows[0]) == "hold"


def test_large_charge_or_ample_headroom_is_kept():
    big = _rows(_plan(0.6), _soc_for_headroom(0.9))
    assert big[0].action == t.ACTION_CHARGE and big[0].not_executable is None
    ample = _rows(_plan(0.29), _soc_for_headroom(2.0))
    assert ample[0].action == t.ACTION_CHARGE and ample[0].not_executable is None


@pytest.mark.parametrize("soc", [98.0, 98.4, 98.8])
def test_rows_above_headroom_are_suppressed_night_2_1(soc):
    """Rows of 0.29-0.66 kWh with at most ~0.46 kWh headroom are all holds."""
    charges = (0.29, 0.387, 0.5, 0.55, 0.66)
    rows = _rows(_plan(*charges), soc)
    for r in rows:
        assert r.action == t.ACTION_HOLD
        assert r.not_executable == GRID_CHARGE_BELOW_HEADROOM
        assert r.battery_kwh == 0.0 and r.grid_authorised_kwh == 0.0


def test_row_above_cap_that_fits_headroom_is_kept_and_off_is_unchanged():
    plan = _plan(0.66)
    fits = _rows(plan, _soc_for_headroom(0.9))
    assert fits[0].action == t.ACTION_CHARGE and fits[0].not_executable is None
    assert _rows(plan, 98.8, on=False) == t.plan_to_quarter_rows(plan, ANCHOR)


def test_unknown_soc_or_capacity_suppresses_nothing():
    plan = _plan(0.29)
    base = t.plan_to_quarter_rows(plan, ANCHOR)
    assert _rows(plan, None) == base
    assert (
        t.plan_to_quarter_rows(
            plan,
            ANCHOR,
            suppress_charge_near_full=True,
            soc_pct=98.4,
            battery_capacity_kwh=None,
        )
        == base
    )
    assert t.suppress_charge_rows_near_full(base, 98.4, None, True) == (base, True)


def test_sweep_toggles_at_most_once_each_way():
    """AC-3: SoC moves in 0.4 % steps around both thresholds."""
    rows = t.plan_to_quarter_rows(_plan(0.29), ANCHOR)
    states = []
    state = False
    up = [90.0 + 0.4 * i for i in range(26)]  # 90.0 .. 100.0
    for soc in [*up, *reversed(up)]:
        _, state = t.suppress_charge_rows_near_full(rows, soc, CAP, state)
        states.append(state)
    toggles = sum(a != b for a, b in pairwise(states))
    assert toggles == 2  # on once while rising, off once while falling
    assert states[0] is False and states[len(up) - 1] is True
    # Rising alone: exactly one toggle.
    rising = states[: len(up)]
    assert sum(a != b for a, b in pairwise(rising)) == 1


def test_jitter_between_thresholds_does_not_flap():
    rows = t.plan_to_quarter_rows(_plan(0.29), ANCHOR)
    state = False
    seen = []
    # headroom 0.365 / 0.456 kWh (98.4 / 98.0 %) alternate; both are < 1.25.
    for soc in [98.4, 98.0] * 6:
        out, state = t.suppress_charge_rows_near_full(rows, soc, CAP, state)
        seen.append(out[0].not_executable)
    assert set(seen) == {GRID_CHARGE_BELOW_HEADROOM}
    # Between 1.0 and 1.25 kWh: stays on when on, stays off when off.
    mid = _soc_for_headroom(1.1)
    assert t.suppress_charge_rows_near_full(rows, mid, CAP, True)[1] is True
    assert t.suppress_charge_rows_near_full(rows, mid, CAP, False)[1] is False
    released = _soc_for_headroom(1.25)
    assert t.suppress_charge_rows_near_full(rows, released, CAP, True)[1] is False


def _selector(capacity=CAP):
    sel = ems_runner.LiveSelector()
    sel.problem = SimpleNamespace(battery=SimpleNamespace(capacity_kwh=capacity))
    return sel


def _select(sel, soc_kwh, **kw):
    outcome = PlannerOutcome(
        plan=_plan(0.29, 0.387, 0.0), status="ok", solve_ms=5.0, trigger="x"
    )
    return sel.select(
        STEERING_EMS_LP,
        outcome,
        NOW,
        revision=execution_revision,
        previous={},
        tariffs=CONFIRMED,
        measured_soc_kwh=soc_kwh,
        **kw,
    )


def _charged(targets) -> float:
    return sum(
        r["battery_kwh"] for tg in targets for r in tg.get("quarter_schedule", [])
    )


def test_night_selector_option_off_matches_default_and_on_drops_the_charge():
    """Real call site: LiveSelector.select publishes the suppressed rows."""
    soc_kwh = 0.984 * CAP
    default = _select(_selector(), soc_kwh)
    off = _select(_selector(), soc_kwh, suppress_charge_near_full=False)
    assert off == default
    assert _charged(default) > 0.0
    sel = _selector()
    on = _select(sel, soc_kwh, suppress_charge_near_full=True)
    assert _charged(on) == 0.0
    assert sel.near_full_suppressed is True
    # Ample headroom: the option on changes nothing and the state is off.
    sel2 = _selector()
    assert _select(sel2, 0.5 * CAP, suppress_charge_near_full=True) == default
    assert sel2.near_full_suppressed is False
    # Hysteresis across publications: still suppressed at headroom 1.1 kWh.
    sel.near_full_suppressed = True
    assert _charged(_select(sel, CAP - 1.1, suppress_charge_near_full=True)) == 0.0
    assert sel.near_full_suppressed is True
    # Unknown capacity: nothing is suppressed.
    assert _select(_selector(None), soc_kwh, suppress_charge_near_full=True) == default


def test_diagnostics_series_shows_the_named_reason():
    """AC-4: the plan series (diagnostics) carries the reason key; off shows none."""
    from custom_components.alpha_ems_manager.ems_plan_view import (
        LpPlanView,
        lp_series_rows,
    )

    plan = _plan(0.29, 0.0)
    view = LpPlanView(
        anchor=ANCHOR,
        step_h=0.25,
        plan=plan,
        import_price=(0.25,) * 2,
        export_price=(0.05,) * 2,
        load_kwh=(0.1,) * 2,
        pv_kwh=(0.0,) * 2,
        soc0_kwh=0.984 * CAP,
    )
    on = lp_series_rows(
        view,
        None,
        suppress_charge_near_full=True,
        battery_capacity_kwh=CAP,
    )
    assert on[0]["reason"] == GRID_CHARGE_BELOW_HEADROOM
    assert on[0]["action"] == "hold" and on[0]["battery_kw"] == 0.0
    off = lp_series_rows(view, None)
    assert off[0]["reason"] is None and off[0]["action"] == "charge"
