"""``ems_lp`` does not steer on modelled prices or on stale price/PV inputs."""

from __future__ import annotations

import asyncio
import json
from dataclasses import replace
from datetime import UTC, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from custom_components.alpha_ems_manager import const, ems_runner
from custom_components.alpha_ems_manager.const import (
    EMS_MAX_PRICE_AGE_MINUTES,
    EMS_MAX_PV_FORECAST_AGE_MINUTES,
    NG_FALLBACK_REASON_OPTIONS,
    STEERING_EMS_LP,
)
from custom_components.alpha_ems_manager.ems.forecast.types import ForecastSeries
from custom_components.alpha_ems_manager.ems_bridge import (
    MIN_STEPS,
    BridgeSnapshot,
    snapshot_from_coordinator,
)
from tests.tariff_fixtures import confirmed_tariffs  # noqa: F401
from tests.test_ems_live_steering import (
    CHARGING,
    CONFIRMED,
    NOW,
    _export_step,
    _gate_coord,
    _outcome,
    _step,
)

pytestmark = pytest.mark.usefixtures("confirmed_tariffs")

FIRST = ems_runner._quarter_floor(NOW.astimezone(UTC))
NEW_REASONS = ("stale_prices", "stale_pv_forecast", "modelled_prices_only")


def _guard(
    modelled_steps=(), prices_age=None, pv_age=None, prices_start=None, prices_count=0
):
    return ems_runner.InputGuard(
        None if prices_age is None else NOW - timedelta(minutes=prices_age),
        None if pv_age is None else NOW - timedelta(minutes=pv_age),
        frozenset(FIRST + i * timedelta(minutes=15) for i in modelled_steps),
        prices_start,
        prices_count,
    )


def _select(guard, outcome=CHARGING, steering=STEERING_EMS_LP, **kw):
    selector = ems_runner.LiveSelector()
    out = selector.select(steering, outcome, NOW, guard=guard, **kw)
    return selector, out


def _charged(target):
    return [
        r["battery_kwh"]
        for r in target["quarter_schedule"]
        if r["not_executable"] is None and r["battery_kwh"] > 0
    ]


def test_modelled_charge_rows_are_not_steered_and_are_counted():
    # CHARGING charges in steps 0, 1 and 4; step 4 is a modelled-price quarter.
    selector, out = _select(_guard(modelled_steps=(4,)))
    assert selector.source == "lp" and len(out) == 1
    assert [round(x, 3) for x in _charged(out[0])] == [0.5, 0.5]
    assert selector.skipped_modelled_quarters == 1
    # The plan itself (the shadow plan) still holds the charge in that quarter.
    assert CHARGING.plan.steps[4].charge_ac_kwh == 0.4


def test_published_quarters_are_steered_as_before():
    selector, out = _select(_guard(modelled_steps=()))
    assert [round(x, 3) for x in _charged(out[0])] == [0.5, 0.5, 0.4]
    assert selector.skipped_modelled_quarters == 0
    selector, out = _select(None)
    assert selector.source == "lp" and len(out[0]["quarter_schedule"]) == 5


def test_only_modelled_charge_rows_means_no_lp_target():
    selector, out = _select(_guard(modelled_steps=(0, 1, 4)))
    assert out == () and selector.source == "alphaess_own"
    assert selector.own_mode_active
    assert selector.reason == "modelled_prices_only"
    assert selector.skipped_modelled_quarters == 3


def _far_only_outcome():
    return _outcome([_step(0), _step(1), _step(2), _step(3), _step(4, 0.4)])


_MOD = {"not_executable": "modelled_price"}


def test_guard_ok_when_a_near_blocked_row_engages_own_mode():
    selector, _ = _select(_guard(modelled_steps=(0, 1, 4)))
    assert selector.reason == "modelled_prices_only"
    assert selector.last_own_mode_guard == {
        "engaged": True,
        "reason": "modelled_prices_only",
        "nearest_blocked_offset_quarters": 0,
        "status": "ok",
    }


def test_far_only_blocked_row_does_not_engage_own_mode():
    selector, _ = _select(_guard(modelled_steps=(4,)), outcome=_far_only_outcome())
    assert not selector.own_mode_active
    assert selector.last_own_mode_guard["engaged"] is False
    assert selector.last_own_mode_guard["nearest_blocked_offset_quarters"] == 4
    assert selector.last_own_mode_guard["status"] == "ok"


def test_guard_reports_the_far_row_through_the_runner_when_not_engaged():
    # A plan with a near charge target stays on the LP; the far row is only seen.
    selector, _ = _select(_guard(modelled_steps=(4,)))
    assert selector.source == "lp"
    assert selector.last_own_mode_guard == {
        "engaged": False,
        "reason": None,
        "nearest_blocked_offset_quarters": 4,
        "status": "ok",
    }


def test_guard_is_idle_without_a_blocked_row():
    selector, _ = _select(_guard(modelled_steps=()))
    assert selector.last_own_mode_guard["status"] == "idle"
    assert selector.last_own_mode_guard["nearest_blocked_offset_quarters"] is None


def test_guard_helper_violated_when_engaged_with_every_blocked_row_far():
    rows = [
        _row(ems_runner.ACTION_CHARGE, FIRST + timedelta(minutes=15 * i), **_MOD)
        for i in (2, 4)
    ]
    guard = ems_runner.own_mode_far_row_guard
    got = guard(rows, NOW, True, "modelled_prices_only")
    assert got["status"] == "violated"
    assert got["nearest_blocked_offset_quarters"] == 2
    assert guard(rows, NOW, False, None)["status"] == "ok"
    assert guard(rows, NOW, True, "stale_prices")["status"] == "ok"
    near = [_row(ems_runner.ACTION_EXPORT, FIRST + timedelta(minutes=15), **_MOD)]
    assert guard(near, NOW, True, "modelled_prices_only")["status"] == "ok"
    assert guard([], NOW, False, None)["status"] == "idle"


def test_stale_prices_skip_lp_steering():
    limit = EMS_MAX_PRICE_AGE_MINUTES
    selector, out = _select(_guard(prices_age=limit + 1))
    assert out == () and selector.source == "alphaess_own"
    assert selector.own_mode_active
    assert selector.reason == "stale_prices"
    selector, out = _select(_guard(prices_age=limit - 1))
    assert selector.source == "lp"


def test_stale_pv_forecast_skips_lp_steering():
    limit = EMS_MAX_PV_FORECAST_AGE_MINUTES
    selector, out = _select(_guard(pv_age=limit + 1))
    assert out == () and selector.source == "alphaess_own"
    assert selector.own_mode_active
    assert selector.reason == "stale_pv_forecast"
    selector, out = _select(_guard(pv_age=limit - 1))
    assert selector.source == "lp"


def test_unknown_ages_are_not_refused():
    assert ems_runner.stale_input_reason(_guard(), NOW) is None
    assert ems_runner.stale_input_reason(None, NOW) is None


def test_own_steering_ignores_the_guard():
    guard = _guard(modelled_steps=(0, 1, 4), prices_age=10**6, pv_age=10**6)
    selector, out = _select(guard, steering="alphaess_own")
    assert out == () and selector.reason == "steering_own"
    assert selector.skipped_modelled_quarters == 0


def _row(action, start, **kw):
    return ems_runner.RowSpec(
        start=start,
        end=start + timedelta(minutes=15),
        action=action,
        battery_kwh=0.5,
        grid_authorised_kwh=0.0,
        grid_export_target_kwh=0.0,
        grid_export_caused_kwh=0.0,
        desired_grid_kw=0.0,
        **kw,
    )


@pytest.mark.parametrize(
    "action",
    [ems_runner.ACTION_CHARGE, ems_runner.ACTION_DISCHARGE, ems_runner.ACTION_EXPORT],
)
def test_mark_modelled_rows_blocks_each_action(action):
    rows = (
        _row(action, FIRST),
        _row(action, FIRST + timedelta(minutes=15)),
        _row(action, FIRST + timedelta(minutes=30), not_executable="held"),
    )
    modelled = frozenset(r.start for r in rows)
    out, skipped = ems_runner.mark_modelled_rows(
        rows, modelled, (ems_runner.ACTION_CHARGE, action, ems_runner.ACTION_EXPORT)
    )
    assert skipped == 2
    assert [r.not_executable for r in out] == [
        "modelled_price",
        "modelled_price",
        "held",
    ]
    # Only not_executable differs from the input.
    for before, after in zip(rows, out, strict=True):
        assert replace(after, not_executable=None) == replace(
            before, not_executable=None
        )
    # An actual-price quarter is unchanged.
    same, none = ems_runner.mark_modelled_rows(rows, frozenset(), (action,))
    assert same == rows and none == 0


def test_mark_modelled_rows_only_touches_the_given_actions():
    rows = (
        _row(ems_runner.ACTION_CHARGE, FIRST),
        _row(ems_runner.ACTION_DISCHARGE, FIRST + timedelta(minutes=15)),
    )
    out, skipped = ems_runner.mark_modelled_rows(
        rows, frozenset(r.start for r in rows), (ems_runner.ACTION_DISCHARGE,)
    )
    assert skipped == 1
    assert [r.not_executable for r in out] == [None, "modelled_price"]


@pytest.fixture
def discharge_rows(monkeypatch):
    """The translator emits discharge rows only through export; label the pure
    discharge steps as ACTION_DISCHARGE rows so the selector sees them."""
    real = ems_runner.plan_to_quarter_rows

    def relabel(plan, anchor, *args, **kw):
        rows = real(plan, anchor, *args, **kw)
        return tuple(
            replace(
                r,
                action=ems_runner.ACTION_DISCHARGE,
                not_executable=None,
                battery_kwh=s.discharge_ac_kwh,
            )
            if s.discharge_ac_kwh > 0 and s.export_kwh == 0
            else r
            for s, r in zip(plan.steps, rows, strict=True)
        )

    monkeypatch.setattr(ems_runner, "plan_to_quarter_rows", relabel)


def test_a_modelled_discharge_row_is_blocked_and_counted_without_own_mode(
    discharge_rows,
):
    selector, out = _select(
        _guard(modelled_steps=(1,)),
        _outcome([_step(0), _step(1, discharge=0.5)]),
    )
    assert selector.source == "lp" and out == ()
    assert not selector.own_mode_active
    assert selector.skipped_modelled_quarters == 1


def test_a_modelled_discharge_row_is_not_counted_when_the_price_is_actual(
    discharge_rows,
):
    selector, _ = _select(_guard(), _outcome([_step(0), _step(1, discharge=0.5)]))
    assert selector.skipped_modelled_quarters == 0


def test_a_modelled_discharge_in_the_current_quarter_executes_nothing(
    discharge_rows,
):
    selector, _ = _select(
        _guard(modelled_steps=(0,)), _outcome([_step(0, discharge=0.5)])
    )
    assert selector.skipped_modelled_quarters == 1
    assert not selector.executed_step_kw
    assert selector.quarter_decisions[0].power_kw == 0.0


def test_modelled_export_row_alone_enters_own_mode():
    selector, out = _select(
        _guard(modelled_steps=(0,)), _outcome([_export_step(0, 0.5, 0.4)])
    )
    assert out == () and selector.reason == "modelled_prices_only"
    assert selector.skipped_modelled_quarters == 1


FLOORS = [
    pytest.param(2.0, id="off"),
    pytest.param(2.0, id="not-raised"),
    pytest.param(4.0, id="raised"),
]


@pytest.mark.parametrize("floor_kwh", FLOORS)
def test_actual_price_recovery_charge_stays_executable(floor_kwh, discharge_rows):
    # Step 0 (actual price) is the recovery charge from 1.0 kWh; the discharge in
    # step 1 and the charge in step 4 sit in modelled quarters.
    selector, out = _select(
        _guard(modelled_steps=(1, 4)),
        _outcome(
            [_step(0, 0.5), _step(1, discharge=0.3), _step(2), _step(3), _step(4, 0.4)]
        ),
        reserve_floor_kwh=floor_kwh,
        measured_soc_kwh=1.0,
    )
    assert selector.source == "lp" and not selector.own_mode_active
    assert len(out) == 1 and out[0]["purchase_class"] == "reserve_recovery_buy"
    assert selector.skipped_modelled_quarters == 2


@pytest.mark.parametrize("floor_kwh", FLOORS)
def test_only_blocked_discharge_never_enters_own_mode(floor_kwh, discharge_rows):
    selector, out = _select(
        _guard(modelled_steps=(1,)),
        _outcome([_step(0), _step(1, discharge=0.5)]),
        reserve_floor_kwh=floor_kwh,
        measured_soc_kwh=5.0,
    )
    assert out == () and selector.source == "lp"
    assert selector.reason != "modelled_prices_only"


def _far_plan(blocked_step):
    """Hold now, a charge row at ``blocked_step`` (modelled), nothing else."""
    steps = [_step(i) for i in range(blocked_step)] + [_step(blocked_step, 0.4)]
    return _outcome(steps)


@pytest.mark.parametrize("floor_kwh", FLOORS)
@pytest.mark.parametrize("blocked_step", [2, 3, 4, 40])
def test_blocked_modelled_charge_beyond_the_next_quarter_stays_on_the_lp(
    floor_kwh, blocked_step
):
    selector, out = _select(
        _guard(modelled_steps=(blocked_step,)),
        _far_plan(blocked_step),
        reserve_floor_kwh=floor_kwh,
        measured_soc_kwh=5.0,
    )
    assert out == () and selector.source == "lp"
    assert not selector.own_mode_active
    assert selector.reason != "modelled_prices_only"
    assert selector.current_row_action == ems_runner.ACTION_HOLD


@pytest.mark.parametrize("floor_kwh", FLOORS)
@pytest.mark.parametrize("blocked_step", [0, 1])
def test_blocked_modelled_charge_in_this_or_the_next_quarter_enters_own_mode(
    floor_kwh, blocked_step
):
    selector, out = _select(
        _guard(modelled_steps=(blocked_step,)),
        _far_plan(blocked_step),
        reserve_floor_kwh=floor_kwh,
        measured_soc_kwh=5.0,
    )
    assert out == () and selector.own_mode_active
    assert selector.reason == "modelled_prices_only"


@pytest.mark.parametrize("floor_kwh", FLOORS)
def test_blocked_modelled_export_in_the_next_quarter_enters_own_mode(floor_kwh):
    selector, out = _select(
        _guard(modelled_steps=(1,)),
        _outcome([_step(0), _export_step(1, 0.5, 0.4)]),
        reserve_floor_kwh=floor_kwh,
        measured_soc_kwh=5.0,
    )
    assert out == () and selector.reason == "modelled_prices_only"


@pytest.mark.parametrize("floor_kwh", FLOORS)
def test_blocked_charge_and_export_next_to_a_target_still_publish_it(floor_kwh):
    selector, out = _select(
        _guard(modelled_steps=(4,)),
        _outcome([_step(0, 0.5), _step(1), _step(2), _step(3), _step(4, 0.4)]),
        reserve_floor_kwh=floor_kwh,
        measured_soc_kwh=1.0,
    )
    assert selector.source == "lp" and len(out) == 1
    assert selector.skipped_modelled_quarters == 1


# The policy floor (15 %) differs from the write floor the LP and the writer use;
# the battery test double maps percent to kWh as percent / 10.
_POLICY_PERCENT = 15.0
_STATES = [
    pytest.param("off", 20.0, id="off"),
    pytest.param("on_not_raised", 30.0, id="on-not-raised"),
    pytest.param("on_raised", 40.0, id="on-raised"),
]


def _live_coord(state, write_percent, modelled_steps, steps):
    coord = _gate_coord(armed_valid=True)
    coord.ems_shadow.async_run = AsyncMock(return_value=_outcome(steps))
    coord.ems_shadow.tariff_assessment = CONFIRMED
    coord.ems_shadow.input_guard = _guard(modelled_steps=modelled_steps)
    coord.ems_shadow.price_fill = {}
    coord.ems_shadow.measured_soc_kwh = 1.0
    coord.data = {
        "battery_plan": SimpleNamespace(
            state=SimpleNamespace(
                limits=SimpleNamespace(energy_for_soc=lambda p: p / 10.0)
            ),
            reserve=SimpleNamespace(
                effective_min_soc_percent=_POLICY_PERCENT,
                rounded_write_floor_percent=write_percent,
            ),
        )
    }
    if state != "off":
        coord.entry.options["emergency_reserve_enabled"] = True
        coord.ems_shadow._emergency = SimpleNamespace(reserve_source="fresh")
    return coord


def _run_live(coord, state):
    with patch(
        "custom_components.alpha_ems_manager.ems_runtime.shadow.emergency_enabled",
        return_value=state != "off",
    ):
        return asyncio.run(coord._async_live_targets(NOW, MagicMock()))


@pytest.mark.parametrize(("state", "write_percent"), _STATES)
def test_live_targets_count_all_three_actions_and_keep_the_recovery_target(
    state, write_percent, discharge_rows
):
    # Step 0 is an actual-price recovery charge; the discharge (1), export (3)
    # and second charge (6) sit in modelled quarters.
    steps = [
        _step(0, 0.5),
        _step(1, discharge=0.3),
        _step(2),
        _export_step(3, 0.5, 0.4),
        _step(4),
        _step(5),
        _step(6, 0.4),
    ]
    coord = _live_coord(state, write_percent, (1, 3, 6), steps)
    out = _run_live(coord, state)
    live = coord.ems_live
    assert live.source == "lp" and not live.own_mode_active
    assert len(out) == 1 and out[0]["purchase_class"] == "reserve_recovery_buy"
    assert out[0]["reserve_floor_kwh"] == write_percent / 10.0
    assert live.skipped_modelled_quarters == 3
    assert coord.ems_shadow.price_fill["skipped_modelled_price_quarters"] == 3


@pytest.mark.parametrize(("state", "write_percent"), _STATES)
def test_blocked_export_next_to_an_executable_target_still_publishes_it(
    state, write_percent
):
    steps = [_step(0, 0.5), _step(1), _step(2), _export_step(3, 0.5, 0.4)]
    coord = _live_coord(state, write_percent, (3,), steps)
    out = _run_live(coord, state)
    assert coord.ems_live.source == "lp" and len(out) == 1
    assert out[0]["purchase_class"] == "reserve_recovery_buy"
    assert coord.ems_live.skipped_modelled_quarters == 1
    assert coord.ems_shadow.price_fill["skipped_modelled_price_quarters"] == 1


@pytest.mark.parametrize(("state", "write_percent"), _STATES)
def test_blocked_export_alone_enters_own_mode_in_every_reserve_state(
    state, write_percent
):
    coord = _live_coord(state, write_percent, (0,), [_export_step(0, 0.5, 0.4)])
    out = _run_live(coord, state)
    assert out == () and coord.ems_live.reason == "modelled_prices_only"


@pytest.mark.parametrize(("state", "write_percent"), _STATES)
def test_blocked_discharge_alone_stays_on_lp_in_every_reserve_state(
    state, write_percent, discharge_rows
):
    coord = _live_coord(state, write_percent, (1,), [_step(0), _step(1, discharge=0.5)])
    out = _run_live(coord, state)
    assert out == () and coord.ems_live.source == "lp"
    assert coord.ems_live.skipped_modelled_quarters == 1
    assert coord.ems_shadow.price_fill["skipped_modelled_price_quarters"] == 1


def test_input_guard_marks_the_low_confidence_quarters():
    snap = BridgeSnapshot(
        now=NOW,
        soc_kwh=1.0,
        battery_capacity_kwh=10.0,
        battery_min_soc_percent=10.0,
        battery_max_charge_kw=5.0,
        battery_max_discharge_kw=5.0,
        battery_round_trip_efficiency_percent=90.0,
        prices_start=FIRST,
        price_low_confidence=(False, False, True, True),
        prices_updated_at=NOW,
    )
    guard = ems_runner.input_guard(snap)
    assert guard.modelled_starts == {FIRST + i * timedelta(minutes=15) for i in (2, 3)}
    assert guard.prices_updated_at == NOW


def test_snapshot_from_coordinator_reads_the_timestamps():
    issued = NOW - timedelta(hours=1)
    coord = SimpleNamespace(
        pv_forecast=ForecastSeries(issued, FIRST, 15, (0.0,), (0.0,), (0.0,)),
        prices_updated_at=NOW - timedelta(minutes=5),
    )
    snap = snapshot_from_coordinator(coord, NOW)
    assert ems_runner.input_guard(snap).pv_updated_at == issued
    assert snap.prices_updated_at == (NOW - timedelta(minutes=5)).astimezone(UTC)
    assert snapshot_from_coordinator(SimpleNamespace(), NOW).prices_updated_at is None


def test_source_updated_at_takes_the_oldest_known_stamp():
    def fc(t):
        return SimpleNamespace(provenance=SimpleNamespace(source_updated_at=t))

    old, new = NOW - timedelta(hours=5), NOW
    assert ems_runner._source_updated_at([fc(new), fc(old), fc(None)]) == old
    assert ems_runner._source_updated_at([fc(None), SimpleNamespace()]) is None


def test_the_new_reasons_are_options_with_en_and_nl_translations():
    assert all(r in NG_FALLBACK_REASON_OPTIONS for r in NEW_REASONS)
    root = Path(const.__file__).parent / "translations"
    for lang in ("en", "nl"):
        data = json.loads((root / f"{lang}.json").read_text(encoding="utf-8"))
        states = data["entity"]["sensor"]["ng_fallback_reason"]["state"]
        assert set(NG_FALLBACK_REASON_OPTIONS) <= set(states)
        assert all(states[r] for r in NEW_REASONS)


_Q = timedelta(minutes=15)


def test_covered_prices_fetched_10h_ago_are_not_stale():
    guard = _guard(prices_age=600, prices_start=FIRST, prices_count=8)
    assert ems_runner.stale_input_reason(guard, NOW) is None


def test_covered_prices_with_a_33h_old_stamp_are_not_stale():
    guard = _guard(prices_age=33 * 60, prices_start=FIRST - 20 * _Q, prices_count=96)
    assert ems_runner.stale_input_reason(guard, NOW) is None


def test_prices_starting_after_now_are_stale():
    guard = _guard(prices_age=10, prices_start=FIRST + _Q, prices_count=40)
    assert ems_runner.stale_input_reason(guard, NOW) == "stale_prices"


def test_prices_that_ended_before_now_are_stale():
    guard = _guard(prices_age=10, prices_start=FIRST - 40 * _Q, prices_count=10)
    assert ems_runner.stale_input_reason(guard, NOW) == "stale_prices"


def test_fewer_than_min_steps_ahead_is_stale():
    short = _guard(prices_age=10, prices_start=FIRST, prices_count=MIN_STEPS - 1)
    assert ems_runner.stale_input_reason(short, NOW) == "stale_prices"
    edge = _guard(prices_age=10, prices_start=FIRST, prices_count=MIN_STEPS)
    assert ems_runner.stale_input_reason(edge, NOW) is None


def test_coverage_is_evaluated_at_selection_time_now():
    guard = _guard(prices_age=60, prices_start=FIRST, prices_count=12)
    assert ems_runner.stale_input_reason(guard, FIRST + _Q) is None
    assert ems_runner.stale_input_reason(guard, FIRST + 6 * _Q) == "stale_prices"
    # The same fetch stamp: only ``now`` moved.
    assert ems_runner.prices_cover_horizon(guard, FIRST + 4 * _Q) is True
    assert ems_runner.prices_cover_horizon(guard, FIRST + 5 * _Q) is False


def test_unknown_coverage_falls_back_to_the_age_check():
    limit = EMS_MAX_PRICE_AGE_MINUTES
    assert ems_runner.prices_cover_horizon(_guard(prices_age=1), NOW) is None
    assert ems_runner.stale_input_reason(_guard(prices_age=limit - 1), NOW) is None
    assert (
        ems_runner.stale_input_reason(_guard(prices_age=limit + 1), NOW)
        == "stale_prices"
    )
    empty = _guard(prices_age=limit + 1, prices_start=FIRST, prices_count=0)
    assert ems_runner.stale_input_reason(empty, NOW) == "stale_prices"


def test_stamp_older_than_the_cap_is_stale_even_when_covered():
    guard = _guard(
        prices_age=EMS_MAX_PRICE_AGE_MINUTES + 1, prices_start=FIRST, prices_count=96
    )
    assert ems_runner.stale_input_reason(guard, NOW) == "stale_prices"
    assert EMS_MAX_PRICE_AGE_MINUTES == 2400


def test_evening_source_fetched_20h_ago_is_judged_by_coverage():
    age = 20 * 60
    assert age < EMS_MAX_PRICE_AGE_MINUTES
    # Late evening: the next 8 quarters are still priced (series ends exactly there).
    covered = _guard(prices_age=age, prices_start=FIRST - 80 * _Q, prices_count=88)
    assert ems_runner.prices_cover_horizon(covered, NOW) is True
    assert ems_runner.stale_input_reason(covered, NOW) is None
    # Same age, series ends one quarter short of the minimum window.
    short = _guard(prices_age=age, prices_start=FIRST - 80 * _Q, prices_count=87)
    assert ems_runner.prices_cover_horizon(short, NOW) is False
    assert ems_runner.stale_input_reason(short, NOW) == "stale_prices"
    # Same covered series, but the source is older than the age cap.
    old = _guard(
        prices_age=EMS_MAX_PRICE_AGE_MINUTES + 1,
        prices_start=FIRST - 80 * _Q,
        prices_count=88,
    )
    assert ems_runner.stale_input_reason(old, NOW) == "stale_prices"


def test_pv_staleness_is_unchanged_by_price_coverage():
    guard = _guard(
        pv_age=EMS_MAX_PV_FORECAST_AGE_MINUTES + 1, prices_start=FIRST, prices_count=96
    )
    assert ems_runner.stale_input_reason(guard, NOW) == "stale_pv_forecast"


def _snap(**kw):
    return BridgeSnapshot(
        now=NOW,
        soc_kwh=1.0,
        battery_capacity_kwh=10.0,
        battery_min_soc_percent=10.0,
        battery_max_charge_kw=5.0,
        battery_max_discharge_kw=5.0,
        battery_round_trip_efficiency_percent=90.0,
        prices_start=FIRST,
        prices_updated_at=NOW,
        **kw,
    )


def test_input_guard_fills_the_coverage_from_both_snapshot_forms():
    final = ems_runner.input_guard(
        _snap(import_prices=(0.2,) * 12, export_prices=(0.1,) * 12)
    )
    assert (final.prices_start, final.prices_count) == (FIRST, 12)
    market = ems_runner.input_guard(_snap(market_prices=(0.1,) * 9))
    assert (market.prices_start, market.prices_count) == (FIRST, 9)
    assert ems_runner.input_guard(_snap()).prices_count == 0


def test_own_source_prices_with_a_stale_fetch_stamp_are_stale():
    limit = EMS_MAX_PRICE_AGE_MINUTES
    guard = _guard(prices_age=limit + 1, prices_start=FIRST, prices_count=96)
    assert ems_runner.stale_input_reason(guard, NOW) == "stale_prices"
    selector, out = _select(guard)
    assert out == () and selector.source == "alphaess_own"
    assert selector.reason == "stale_prices"
