"""Achievable power learning: taper, guard, hysteresis, step, expiry."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from custom_components.alpha_ems_manager.ems.forecast.power_learn import (
    LIFETIME,
    MAX_STEP_KW,
    MIN_QUARTERS,
    RETEST_AFTER,
    band_key,
)
from custom_components.alpha_ems_manager.ems.insight.achievable_power import (
    AchievablePowerState,
)

T0 = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
CFG = 5.0


def _feed(state, soc, cmd, got, now, n=1, cfg=CFG):
    changed = False
    for i in range(n):
        changed |= state.record_quarter(
            soc, cmd, got, cfg, cfg, now + timedelta(minutes=15 * i)
        )
    return changed


def test_taper_lowers_only_the_tapered_band() -> None:
    state = AchievablePowerState()
    _feed(state, 92.0, 5.0, 2.0, T0, MIN_QUARTERS)
    _feed(state, 60.0, 5.0, 5.0, T0, 20)
    assert state.limit_kw("charge", 92.0, T0) is not None
    assert state.limit_kw("charge", 92.0, T0) < CFG
    assert state.limit_kw("charge", 60.0, T0) is None
    assert state.limit_kw("discharge", 92.0, T0) is None


def test_no_requested_power_never_enters_the_sample() -> None:
    state = AchievablePowerState()
    _feed(state, 92.0, 0.0, 0.0, T0, 50)
    _feed(state, 92.0, 0.1, 0.0, T0, 50)  # below the minimum request
    assert all(not e.samples for e in state.bands.values())
    assert state.limit_kw("charge", 92.0, T0) is None


def test_below_minimum_quarters_is_not_computed() -> None:
    state = AchievablePowerState()
    _feed(state, 92.0, 5.0, 2.0, T0, MIN_QUARTERS - 1)
    assert state.limit_kw("charge", 92.0, T0) is None
    assert state.diagnostics(T0)["bands"]["charge_90_95"]["status"] == "not computed"


def test_limit_never_above_configured_and_step_is_bounded() -> None:
    state = AchievablePowerState()
    _feed(state, 92.0, 5.0, 1.0, T0, MIN_QUARTERS)
    first = state.bands["charge_90_95"].limit_kw
    assert CFG - first <= MAX_STEP_KW + 1e-9
    # more evidence the same day does not move it further
    _feed(state, 92.0, 5.0, 1.0, T0 + timedelta(hours=2), 10)
    assert state.bands["charge_90_95"].limit_kw == first
    # the next day moves at most one more step
    _feed(state, 92.0, 5.0, 1.0, T0 + timedelta(days=1), 1)
    second = state.bands["charge_90_95"].limit_kw
    assert 0 < first - second <= MAX_STEP_KW + 1e-9
    assert second <= CFG


def test_hysteresis_ignores_small_differences() -> None:
    state = AchievablePowerState()
    _feed(state, 92.0, 5.0, 4.0, T0, MIN_QUARTERS)  # 4.0 vs 5.0 steps to 4.5
    entry = state.bands["charge_90_95"]
    limit = entry.limit_kw
    # candidate within 5 % of configured of the current limit: no move
    entry.samples.clear()
    for _ in range(MIN_QUARTERS):
        entry.samples.append((5.0, limit - 0.1))
    _feed(state, 92.0, 5.0, limit - 0.1, T0 + timedelta(days=1), 1)
    assert entry.limit_kw == limit


def test_discharge_uses_magnitude() -> None:
    state = AchievablePowerState()
    _feed(state, 92.0, -5.0, -2.0, T0, MIN_QUARTERS)
    assert state.limit_kw("discharge", 92.0, T0) < CFG


def test_expiry_and_retest() -> None:
    state = AchievablePowerState()
    _feed(state, 92.0, 5.0, 2.0, T0, MIN_QUARTERS)
    end = T0 + timedelta(minutes=15 * MIN_QUARTERS)
    assert state.diagnostics(end)["bands"]["charge_90_95"]["status"] == "active"
    retest = T0 + RETEST_AFTER + timedelta(hours=3)
    assert state.diagnostics(retest)["bands"]["charge_90_95"]["status"] == "retest"
    assert state.limit_kw("charge", 92.0, retest) is None  # retest quarter allowed
    late = T0 + LIFETIME + timedelta(days=1)
    assert state.diagnostics(late)["bands"]["charge_90_95"]["status"] == "expired"
    assert state.limit_kw("charge", 92.0, late) is None
    # a later quarter drops the expired limit and starts clean
    _feed(state, 92.0, 5.0, 5.0, late, 1)
    assert state.bands["charge_90_95"].limit_kw is None
    assert len(state.bands["charge_90_95"].samples) == 0


def test_retest_confirmed_by_new_evidence_becomes_active() -> None:
    state = AchievablePowerState()
    _feed(state, 92.0, 5.0, 2.0, T0, MIN_QUARTERS)
    later = T0 + RETEST_AFTER + timedelta(hours=3)
    _feed(state, 92.0, 5.0, 2.0, later, 1)
    assert state.diagnostics(later)["bands"]["charge_90_95"]["status"] == "active"


def test_round_trip_and_malformed_reset() -> None:
    state = AchievablePowerState()
    _feed(state, 92.0, 5.0, 2.0, T0, MIN_QUARTERS)
    again = AchievablePowerState.from_dict(state.to_dict())
    assert again.to_dict() == state.to_dict()
    assert AchievablePowerState.from_dict("junk").bands == {}
    bad = {"bands": {"charge_90_95": {"last_evidence": "2026-01-01T00:00:00"}}}
    assert AchievablePowerState.from_dict(bad).bands == {}
    assert AchievablePowerState.from_dict({"bands": {"nope": {}}}).bands == {}


def test_band_key_edges() -> None:
    assert band_key("charge", 90.0) == "charge_90_95"
    assert band_key("charge", 100.0) == "charge_95_100"
    assert band_key("charge", 101.0) is None
    assert band_key("sideways", 50.0) is None


def test_runner_hook_feeds_state_and_persists() -> None:
    from types import SimpleNamespace

    from custom_components.alpha_ems_manager.ems.insight.plan_execution import (
        QuarterTrace,
    )
    from custom_components.alpha_ems_manager.ems_runner import ShadowRunner

    saved = {}
    coord = SimpleNamespace(
        achievable_power=AchievablePowerState(),
        config=SimpleNamespace(battery_max_charge_kw=CFG, battery_max_discharge_kw=CFG),
        read_soc_percent=lambda: 92.0,
        runtime_store=SimpleNamespace(
            set_section=lambda key, value: saved.__setitem__(key, value)
        ),
    )
    trace = QuarterTrace(
        T0, 1.0, 0.5, 10, commanded_battery_kw=5.0, measured_battery_kw=2.0
    )
    for i in range(MIN_QUARTERS):
        ShadowRunner._learn_achievable_power(
            coord, trace, T0 + timedelta(minutes=15 * i)
        )
    assert coord.achievable_power.limit_kw("charge", 92.0, T0) < CFG
    assert saved["achievable_power"] == coord.achievable_power.to_dict()
    broken = SimpleNamespace(achievable_power=object())
    ShadowRunner._learn_achievable_power(broken, trace, T0)  # never raises
