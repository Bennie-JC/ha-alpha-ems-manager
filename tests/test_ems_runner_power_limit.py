"""The learned power limit reaches the planner's battery bounds (min only)."""

from __future__ import annotations

import asyncio
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from itertools import pairwise
from types import SimpleNamespace

import pytest

from custom_components.alpha_ems_manager import coordinator as coordinator_mod
from custom_components.alpha_ems_manager import ems_runner
from custom_components.alpha_ems_manager.api import LoadForecast
from custom_components.alpha_ems_manager.const import (
    CONF_EMERGENCY_RESERVE_ENABLED,
    CONF_EMERGENCY_TARGET_NORMAL,
)
from custom_components.alpha_ems_manager.coordinator import AlphaEmsCoordinator
from custom_components.alpha_ems_manager.ems.emergency_reserve import runtime as rt
from custom_components.alpha_ems_manager.ems.forecast.power_learn import (
    BandEntry,
    band_key,
)
from custom_components.alpha_ems_manager.ems.insight.achievable_power import (
    CHARGE_POWER_MARGIN_FRACTION,
    AchievablePowerState,
    effective_power_limits,
)
from custom_components.alpha_ems_manager.ems.planner import committed as committed_mod
from custom_components.alpha_ems_manager.ems.reserve_model import rounded_cutoff_percent

from .test_ems_shadow_comparisons import _lp_solver
from .test_ems_shadow_runner import NOW, _coordinator, _view

# SoC 5.0 of 10.0 kWh is 50 %: the 50-70 band, in both directions.
KEEP = 1.0 - CHARGE_POWER_MARGIN_FRACTION
EVIDENCE = NOW.astimezone(UTC)
ON = {CONF_EMERGENCY_RESERVE_ENABLED: True, CONF_EMERGENCY_TARGET_NORMAL: 0.3}


def _state(charge=None, discharge=None, age=timedelta(0)) -> AchievablePowerState:
    state = AchievablePowerState()
    for direction, limit in (("charge", charge), ("discharge", discharge)):
        if limit is not None:
            state.bands[band_key(direction, 50.0)] = BandEntry(
                limit_kw=limit,
                confirmations=3,
                last_evidence=EVIDENCE - age,
            )
    return state


def _problem(coord):
    snap = ems_runner.snapshot_from_refresh(coord, NOW, _view())
    return snap, ems_runner.build_problem_inputs(snap).inputs.problem


def _coord(state, options=None, min_soc=10.0):
    coord = _coordinator(_lp_solver)
    coord.achievable_power = state
    coord.config.battery_min_soc_percent = min_soc
    coord.entry.options = options or {}
    return coord


def test_effective_power_limits_is_a_min_that_ignores_none():
    assert effective_power_limits(5.0, 3.0) == 3.0
    assert effective_power_limits(5.0, 8.0) == 5.0
    assert effective_power_limits(5.0, None) == 5.0
    assert effective_power_limits(None, 3.0) == 3.0
    assert effective_power_limits(None, None) is None
    assert effective_power_limits(5.0, float("nan")) == 5.0
    assert effective_power_limits(5.0, -1.0) == 5.0


def test_active_learned_limit_below_configured_is_the_bound():
    coord = _coord(_state(charge=3.0, discharge=2.5))
    snap, problem = _problem(coord)
    assert (snap.battery_max_charge_kw, snap.battery_max_discharge_kw) == (
        pytest.approx(3.0 * KEEP),
        2.5,
    )
    assert problem.battery.max_charge_kw == pytest.approx(3.0 * KEEP)
    assert problem.battery.max_discharge_kw == 2.5
    applied = coord.achievable_power.diagnostics()["applied_by"]
    assert applied["charge"]["source"] == "learned"
    assert applied["discharge"]["source"] == "learned"


def test_one_direction_only_lowers_that_direction():
    coord = _coord(_state(charge=3.0))
    _, problem = _problem(coord)
    assert problem.battery.max_charge_kw == pytest.approx(3.0 * KEEP)
    assert problem.battery.max_discharge_kw == 5.0
    applied = coord.achievable_power.last_applied
    assert applied["discharge"]["source"] == "configured"


@pytest.mark.parametrize(
    "age", [timedelta(days=8), timedelta(days=15)], ids=["retest", "expired"]
)
def test_retest_and_expired_use_the_configured_limit(age):
    coord = _coord(_state(charge=3.0, discharge=2.5, age=age))
    _, problem = _problem(coord)
    assert problem.battery.max_charge_kw == pytest.approx(5.0 * KEEP)
    assert problem.battery.max_discharge_kw == 5.0
    assert coord.achievable_power.last_applied["charge"]["source"] == "configured"


def test_not_computed_uses_the_configured_limit():
    coord = _coord(AchievablePowerState())
    _, problem = _problem(coord)
    assert problem.battery.max_charge_kw == pytest.approx(5.0 * KEEP)
    assert problem.battery.max_discharge_kw == 5.0


def test_a_learned_limit_in_another_band_is_ignored():
    state = AchievablePowerState()
    state.bands[band_key("charge", 95.0)] = BandEntry(
        limit_kw=1.0, confirmations=3, last_evidence=EVIDENCE
    )
    _, problem = _problem(_coord(state))
    assert problem.battery.max_charge_kw == pytest.approx(5.0 * KEEP)


def test_learned_above_configured_never_raises():
    coord = _coord(_state(charge=9.0, discharge=9.0))
    _, problem = _problem(coord)
    assert problem.battery.max_charge_kw == pytest.approx(5.0 * KEEP)
    assert problem.battery.max_discharge_kw == 5.0
    assert coord.achievable_power.last_applied["charge"]["source"] == "configured"


def test_no_state_on_the_coordinator_keeps_configured():
    coord = _coord(None)
    _, problem = _problem(coord)
    assert problem.battery.max_charge_kw == pytest.approx(5.0 * KEEP)


@pytest.mark.parametrize(
    ("options", "min_soc"),
    [({}, 10.0), (ON, 20.0), (ON, 2.0)],
    ids=["reserve_off", "on_not_raised", "on_raised"],
)
def test_floor_is_unchanged_and_the_bound_applied(options, min_soc):
    plain = _coord(AchievablePowerState(), options, min_soc)
    learned = _coord(_state(charge=3.0, discharge=2.5), options, min_soc)
    snap_plain, _ = _problem(plain)
    snap_learned, problem = _problem(learned)
    expected = rt.physical_floor_percent(min_soc, options)
    assert snap_plain.battery_min_soc_percent == expected
    assert snap_learned.battery_min_soc_percent == expected
    assert problem.battery.min_soc_frac == pytest.approx(
        rounded_cutoff_percent(expected) / 100.0
    )
    assert problem.battery.max_charge_kw == pytest.approx(3.0 * KEEP)
    assert problem.battery.max_discharge_kw == 2.5
    if options and min_soc == 2.0:
        assert expected == 10.0  # raised above the configured minimum


def test_committed_step_rerun_sees_the_same_bounds(monkeypatch):
    seen = {}
    real = committed_mod.committed_steps

    def spy(inputs, **kw):
        seen["i"] = inputs
        return real(inputs, **kw)

    coord = _coord(_state(charge=3.0, discharge=2.5))
    monkeypatch.setattr(ems_runner, "committed_steps", spy)
    asyncio.run(coord.ems_shadow.async_run(coord, NOW, _view()))
    assert seen["i"].max_charge_kw == pytest.approx(3.0 * KEEP)
    assert seen["i"].max_discharge_kw == 2.5


def test_restored_state_applies_on_the_first_run():
    stored = _state(charge=3.0, discharge=2.5).to_dict()
    restored = AchievablePowerState.from_dict(stored)  # the restart path
    coord = _coord(restored)
    _, problem = _problem(coord)  # first snapshot after the restart
    assert problem.battery.max_charge_kw == pytest.approx(3.0 * KEEP)
    assert problem.battery.max_discharge_kw == 2.5


def test_unknown_soc_keeps_configured_and_says_why():
    state = _state(charge=3.0)
    assert state.apply_limits(None, 5.0, 5.0, NOW) == (5.0, 5.0)
    assert state.last_applied["charge"]["reason"] == "soc_unknown"


def test_never_commanded_before_a_run_reports_not_computed():
    block = AchievablePowerState().diagnostics(datetime(2027, 1, 5, tzinfo=UTC))
    assert block["applied_by"]["charge"]["source"] == "not computed"
    assert block["applied_by"]["bms_limit"] == "not applicable"


# --- bounded automatic application (P-1168) ---------------------------------


from custom_components.alpha_ems_manager.ems.insight import (  # noqa: E402
    achievable_power as ap,
)


def _by(state, direction="charge"):
    return state.last_applied[direction]


def _entry_state(limit, confirmations, evidence):
    state = AchievablePowerState()
    state.bands[band_key("charge", 50.0)] = BandEntry(
        limit_kw=limit, confirmations=confirmations, last_evidence=evidence
    )
    return state


def test_too_few_confirmations_is_not_applied_and_says_why():
    state = _entry_state(3.0, ap.AUTO_LIMIT_MIN_CONFIRMATIONS - 1, EVIDENCE)
    assert state.apply_limits(50.0, 5.0, 5.0, EVIDENCE) == (5.0, 5.0)
    by = _by(state)
    assert by["source"] == "configured"
    assert by["auto_applied"] is False
    assert by["guard_reason"] == ap.GUARD_INSUFFICIENT
    coord = _coord(_entry_state(3.0, 1, EVIDENCE))
    _, problem = _problem(coord)
    assert problem.battery.max_charge_kw == pytest.approx(5.0 * KEEP)


def test_reduction_above_the_maximum_is_capped():
    state = _entry_state(1.0, 3, EVIDENCE)
    charge, _ = state.apply_limits(50.0, 5.0, 5.0, EVIDENCE)
    assert charge == pytest.approx(5.0 * (1 - ap.AUTO_LIMIT_MAX_REDUCTION_REL))
    by = _by(state)
    assert by["capped_by_max_reduction"] is True
    assert by["auto_applied"] is True
    assert by["source"] == "learned"


def test_reduction_within_the_maximum_is_not_capped():
    state = _entry_state(3.0, 3, EVIDENCE)
    assert state.apply_limits(50.0, 5.0, 5.0, EVIDENCE)[0] == 3.0
    assert _by(state)["capped_by_max_reduction"] is False


def test_applied_limit_lapses_after_ttl_and_stays_off_during_retest():
    t0 = EVIDENCE
    state = _entry_state(3.0, 3, t0)
    assert state.apply_limits(50.0, 5.0, 5.0, t0)[0] == 3.0
    # Evidence stays fresh (status active) but the TTL has passed.
    late = t0 + ap.AUTO_LIMIT_TTL + timedelta(minutes=1)
    state.bands[band_key("charge", 50.0)].last_evidence = late
    assert state.apply_limits(50.0, 5.0, 5.0, late)[0] == 5.0
    assert _by(state)["guard_reason"] == ap.GUARD_TTL
    # Retest: no new confirmations, planning stays at configured power.
    later = late + timedelta(hours=1)
    state.bands[band_key("charge", 50.0)].last_evidence = later
    assert state.apply_limits(50.0, 5.0, 5.0, later)[0] == 5.0
    assert _by(state)["guard_reason"] == ap.GUARD_RETEST
    # Fresh confirmations bring it back, with a new TTL window.
    state.bands[band_key("charge", 50.0)].confirmations += 3
    assert state.apply_limits(50.0, 5.0, 5.0, later)[0] == 3.0
    assert state.guards[band_key("charge", 50.0)].applied_since == later


def test_temporary_shortfall_leaves_planning_at_configured_afterwards():
    key = band_key("charge", 50.0)
    state = AchievablePowerState()
    t = EVIDENCE
    for i in range(ap.MIN_QUARTERS + 4):  # a temporary shortfall: 2 of 4 kW
        state.record_quarter(50.0, 4.0, 2.0, 5.0, 5.0, t + timedelta(days=i))
    now = t + timedelta(days=ap.MIN_QUARTERS + 4)
    state.apply_limits(50.0, 5.0, 5.0, now)
    # The shortfall ends: quarters deliver, so no evidence; the TTL lapses it.
    after = now + ap.AUTO_LIMIT_TTL + timedelta(hours=1)
    state.bands[key].last_evidence = after  # keep the entry active
    for i in range(6):
        state.record_quarter(50.0, 4.0, 4.0, 5.0, 5.0, after + timedelta(hours=i))
    assert state.apply_limits(50.0, 5.0, 5.0, after) == (5.0, 5.0)
    later = after + timedelta(days=30)
    assert state.apply_limits(50.0, 5.0, 5.0, later) == (5.0, 5.0)


def test_section_without_the_guard_fields_loads_and_applies_nothing():
    legacy = _state(charge=3.0, discharge=2.5).to_dict()
    del legacy["auto"]  # as written by P-1158
    state = AchievablePowerState.from_dict(legacy)
    assert state.apply_limits(50.0, 5.0, 5.0, NOW) == (5.0, 5.0)
    assert _by(state)["guard_reason"] == ap.GUARD_RETEST
    entry = state.bands[band_key("charge", 50.0)]
    entry.confirmations += ap.AUTO_LIMIT_MIN_CONFIRMATIONS
    assert state.apply_limits(50.0, 5.0, 5.0, NOW)[0] == 3.0


def test_guard_fields_round_trip():
    state = _entry_state(3.0, 3, EVIDENCE)
    state.apply_limits(50.0, 5.0, 5.0, EVIDENCE)
    raw = state.to_dict()
    key = band_key("charge", 50.0)
    assert raw["auto"][key] == {
        "auto_applied_since": EVIDENCE.isoformat(),
        "confirmations": 0,
        "guard_reason": None,
    }
    again = AchievablePowerState.from_dict(raw)
    assert again.guards[key].applied_since == EVIDENCE
    assert again.to_dict() == raw
    assert state.pop_dirty() is True
    assert state.pop_dirty() is False


def test_malformed_guard_entries_fall_back_to_defaults():
    raw = _state(charge=3.0).to_dict()
    raw["auto"] = {
        band_key("charge", 50.0): {"auto_applied_since": "2027-01-01T00:00:00"},
        "nonsense": {},
    }
    state = AchievablePowerState.from_dict(raw)
    assert state.guards == {}


def test_runtime_storage_version_is_unchanged():
    from custom_components.alpha_ems_manager.const import RUNTIME_STORAGE_VERSION

    assert RUNTIME_STORAGE_VERSION == 1


def test_learner_saves_the_guard_change():
    from types import SimpleNamespace

    state = _entry_state(3.0, 3, EVIDENCE)
    state.apply_limits(50.0, 5.0, 5.0, EVIDENCE)
    saved = {}
    store = SimpleNamespace(set_section=lambda k, v: saved.setdefault(k, v))
    coord = SimpleNamespace(
        achievable_power=state,
        runtime_store=store,
        config=SimpleNamespace(battery_max_charge_kw=5.0, battery_max_discharge_kw=5.0),
        read_soc_percent=lambda: None,
    )
    trace = SimpleNamespace(commanded_battery_kw=None, measured_battery_kw=None)
    ems_runner.ShadowRunner._learn_achievable_power(coord, trace, NOW)
    assert "auto" in saved["achievable_power"]


@pytest.mark.parametrize(
    ("day", "ytd_import", "ytd_export", "expected"),
    [
        # 2026: netting. Export within the import headroom earns the import price.
        (date(2026, 6, 1), 3000.0, 1000.0, 2.0 * 0.30),
        # 2026 with the headroom used up: all at the feed-in price.
        (date(2026, 6, 1), 1000.0, 1000.0, 2.0 * 0.05),
        # 2026 with 1 kWh headroom left: 1 at import, 1 at feed-in.
        (date(2026, 6, 1), 1001.0, 1000.0, 0.30 + 0.05),
        # 2027: no netting, feed-in price regardless of the headroom.
        (date(2027, 6, 1), 3000.0, 1000.0, 2.0 * 0.05),
    ],
    ids=["2026_headroom", "2026_none", "2026_partial", "2027"],
)
def test_modelled_cost_effect_follows_netting(day, ytd_import, ytd_export, expected):
    from custom_components.alpha_ems_manager.ems.comparison.netting import (
        netting_fraction,
    )
    from custom_components.alpha_ems_manager.ems.tariffs.rules import (
        DUTCH_RULES,
        netting_active_at,
    )

    out = ap.modelled_cost_effect(day, 2.0, ytd_import, ytd_export, 0.30, 0.05)
    assert out["label"] == "model"
    assert out["value_eur"] == pytest.approx(expected)
    assert netting_active_at(day, DUTCH_RULES) == (day.year == 2026)
    fraction = netting_fraction([day.year], [ytd_import], [ytd_export])[day.year]
    assert (fraction == 1.0) == (ytd_import >= ytd_export)


def test_modelled_cost_effect_without_inputs_is_not_computed():
    out = ap.modelled_cost_effect(date(2026, 6, 1), None, 0.0, 0.0, 0.3, 0.05)
    assert out == {"label": "not computed", "reason": "missing_input"}


@pytest.mark.parametrize(
    ("options", "min_soc"),
    [({}, 10.0), (ON, 20.0), (ON, 2.0)],
    ids=["reserve_off", "on_not_raised", "on_raised"],
)
@pytest.mark.parametrize("learned", [None, 3.0, 9.0])
def test_charge_bound_is_margin_adjusted_and_discharge_untouched(
    options, min_soc, learned
):
    """AC-1/2/5/7/8: margin on charge only; discharge equals apply_limits."""
    state = _state(charge=learned, discharge=2.5) if learned else AchievablePowerState()
    coord = _coord(state, options, min_soc)
    cfg = coord.config
    capacity = float(cfg.battery_capacity_kwh)
    soc = 0.5 * capacity
    charge, discharge = ems_runner._planner_power_limits(coord, cfg, soc, NOW)
    ref_charge, ref_discharge = state.apply_limits(
        50.0, cfg.battery_max_charge_kw, cfg.battery_max_discharge_kw, NOW
    )
    assert charge == pytest.approx(ref_charge * (1.0 - CHARGE_POWER_MARGIN_FRACTION))
    assert discharge == ref_discharge
    snap, _ = _problem(coord)
    assert snap.battery_min_soc_percent == rt.physical_floor_percent(min_soc, options)


def test_margin_applies_without_any_achievable_power_state():
    """AC-7: no state on the coordinator, the configured bound still gets it."""
    coord = _coord(None)
    charge, discharge = ems_runner._planner_power_limits(coord, coord.config, 5.0, NOW)
    assert charge == pytest.approx(5.0 * KEEP)
    assert discharge == 5.0


def test_margin_applies_when_apply_limits_raises():
    class Boom:
        def apply_limits(self, *a):
            raise RuntimeError

    coord = _coord(Boom())
    charge, discharge = ems_runner._planner_power_limits(coord, coord.config, 5.0, NOW)
    assert (charge, discharge) == (pytest.approx(5.0 * KEEP), 5.0)


@pytest.mark.parametrize("option", [False, True])
@pytest.mark.parametrize("learned", [None, 2.5, 9.0])
@pytest.mark.parametrize("soc", [1.0, 5.0, 9.5])
def test_discharge_margin_follows_write_budget_option(option, learned, soc):
    """AC-1/2/3: discharge margin only with the option; charge never changes."""
    state = _state(charge=3.0, discharge=learned) if learned else AchievablePowerState()
    coord = _coord(state)
    coord.config.write_budget_constraint = option
    cfg = coord.config
    percent = 100.0 * soc / float(cfg.battery_capacity_kwh)
    ref_charge, ref_discharge = state.apply_limits(
        percent, cfg.battery_max_charge_kw, cfg.battery_max_discharge_kw, NOW
    )
    charge, discharge = ems_runner._planner_power_limits(coord, cfg, soc, NOW)
    assert charge == pytest.approx(ref_charge * KEEP)
    if option:
        assert discharge == pytest.approx(ref_discharge * KEEP)
    else:
        assert discharge == ref_discharge


@pytest.mark.parametrize("option", [False, True])
def test_discharge_margin_without_achievable_power_state(option):
    coord = _coord(None)
    coord.config.write_budget_constraint = option
    charge, discharge = ems_runner._planner_power_limits(coord, coord.config, 5.0, NOW)
    assert charge == pytest.approx(5.0 * KEEP)
    assert discharge == pytest.approx(5.0 * KEEP if option else 5.0)


@pytest.mark.parametrize("option", [False, True])
def test_discharge_margin_when_apply_limits_raises(option):
    class Boom:
        def apply_limits(self, *a):
            raise RuntimeError

    coord = _coord(Boom())
    coord.config.write_budget_constraint = option
    _, discharge = ems_runner._planner_power_limits(coord, coord.config, 5.0, NOW)
    assert discharge == pytest.approx(5.0 * KEEP if option else 5.0)


def test_charge_ceiling_bands_identical_with_option_on_and_off():
    state = _state(charge=3.0, discharge=2.5)
    bands = []
    for option in (False, True):
        coord = _coord(state)
        coord.config.write_budget_constraint = option
        bands.append(ems_runner._charge_ceiling_bands(coord, coord.config, NOW))
    assert bands[0] == bands[1]


def test_the_margin_is_small_and_named():
    assert 0.0 < CHARGE_POWER_MARGIN_FRACTION <= 0.1


# == the plan's charge limit (the command clamp source) follows the planner ===

PLAN_DAY = date(2027, 1, 6)
PLAN_CONFIGURED_KW = 5.0
PLAN_CAPACITY_KWH = 10.0
PLAN_SOC_PERCENT = 50.0  # the 50-70 band used by ``_state``
PLAN_RESERVES = {"off": None, "on_not_raised": 30.0, "on_raised": 60.0}
PLAN_MANUAL_FLOOR = 15.0
PLAN_DISCHARGE_KW = 4.0


def _flat_forecast(day):
    return LoadForecast(
        day=day,
        tz_key="Europe/Amsterdam",
        interval_count=96,
        intervals=(0.3,) * 96,
        filled=(False,) * 96,
        available=True,
        unavailable_reason=None,
        model_days=14,
        confidence_percent=80.0,
    )


def plan_coordinator(
    monkeypatch,
    state,
    *,
    reserve=None,
    soc_percent=PLAN_SOC_PERCENT,
    configured_kw=PLAN_CONFIGURED_KW,
):
    """A coordinator whose real ``_build_battery_plan`` has run; returns both."""
    monkeypatch.setattr(
        coordinator_mod,
        "load_forecast_from",
        lambda f, *, tz_key, **k: _flat_forecast(PLAN_DAY),
    )
    monkeypatch.setattr(
        coordinator_mod,
        "resolve_coordinator_efficiency",
        lambda c: SimpleNamespace(value_pct=90),
    )
    monkeypatch.setattr(
        coordinator_mod, "read_discharge_cutoff_percent", lambda h: 10.0
    )
    monkeypatch.setattr(coordinator_mod.dt_util, "utcnow", lambda: NOW)
    coord = object.__new__(AlphaEmsCoordinator)
    coord.entry = SimpleNamespace(
        data={},
        options={CONF_EMERGENCY_RESERVE_ENABLED: reserve is not None},
    )
    coord.hass = SimpleNamespace()
    coord.config = SimpleNamespace(
        battery_capacity_kwh=PLAN_CAPACITY_KWH,
        battery_max_charge_kw=configured_kw,
        battery_max_discharge_kw=PLAN_DISCHARGE_KW,
        battery_min_soc_percent=PLAN_MANUAL_FLOOR,
    )
    coord.emergency_reserve = (
        None
        if reserve is None
        else SimpleNamespace(
            enabled=True,
            current_reserve_frac=reserve / 100,
            current_reserve_kwh=reserve / 100 * PLAN_CAPACITY_KWH,
            backup_hours=None,
        )
    )
    coord.achievable_power = state
    coord._outage_confirmed = False
    coord._floor_hold = None
    coord._read_soc_percent = lambda: soc_percent
    coord._canonical_battery_power_w = lambda: 0.0
    plan = coord._build_battery_plan(
        today=PLAN_DAY,
        elapsed=40,
        baseline_today=None,
        tomorrow=None,
        tz_key="Europe/Amsterdam",
    )
    assert plan is not None
    coord.data = {"battery_plan": plan}
    return coord, plan


def _lp_charge_kw(coord, soc_percent=PLAN_SOC_PERCENT):
    soc_kwh = None if soc_percent is None else soc_percent / 100 * PLAN_CAPACITY_KWH
    return ems_runner._planner_power_limits(coord, coord.config, soc_kwh, NOW)[0]


def test_plan_charge_limit_is_configured_with_margin_without_learned_limit(
    monkeypatch,
):
    """AC-1: no learned limit, the plan limit is configured x 0.95 like the LP."""
    coord, plan = plan_coordinator(monkeypatch, AchievablePowerState())
    assert plan.state.limits.max_charge_kw == pytest.approx(PLAN_CONFIGURED_KW * KEEP)
    assert plan.state.limits.max_charge_kw == pytest.approx(_lp_charge_kw(coord))


def test_plan_charge_limit_uses_the_lower_learned_limit_with_margin(monkeypatch):
    """AC-2: an active learned limit below configured wins, margin included."""
    coord, plan = plan_coordinator(monkeypatch, _state(charge=3.0))
    assert plan.state.limits.max_charge_kw == pytest.approx(3.0 * KEEP)
    assert plan.state.limits.max_charge_kw == pytest.approx(_lp_charge_kw(coord))


@pytest.mark.parametrize("learned", [None, 3.0, 9.0, 5.0])
def test_plan_charge_limit_never_exceeds_configured(monkeypatch, learned):
    """AC-3: also when the learned limit is above configured."""
    state = _state(charge=learned) if learned else AchievablePowerState()
    _, plan = plan_coordinator(monkeypatch, state)
    assert plan.state.limits.max_charge_kw <= PLAN_CONFIGURED_KW


def test_plan_charge_limit_is_clamped_if_the_planner_value_is_higher(monkeypatch):
    """AC-3: the clamp itself, with a planner value forced above configured."""
    monkeypatch.setattr(
        coordinator_mod, "_planner_power_limits", lambda *a: (99.0, 4.0)
    )
    _, plan = plan_coordinator(monkeypatch, AchievablePowerState())
    assert plan.state.limits.max_charge_kw == PLAN_CONFIGURED_KW


@pytest.mark.parametrize("reserve", ["off", "on_not_raised", "on_raised"])
def test_plan_discharge_reserve_and_write_floor_are_unchanged(monkeypatch, reserve):
    """AC-4: only the charge limit moves; discharge, reserve and floor do not."""
    percent = PLAN_RESERVES[reserve]
    state = _state(charge=3.0, discharge=2.5)
    _, plan = plan_coordinator(monkeypatch, state, reserve=percent)
    # Discharge is the configured value, never the learned or margin one.
    assert plan.state.limits.max_discharge_kw == PLAN_DISCHARGE_KW
    expected_floor = (
        PLAN_MANUAL_FLOOR if percent is None else max(PLAN_MANUAL_FLOOR, percent)
    )
    # Reference: the same coordinator with the pre-change (raw configured) limit.
    monkeypatch.setattr(
        coordinator_mod,
        "_planner_power_limits",
        lambda c, cfg, soc, now: (
            cfg.battery_max_charge_kw,
            cfg.battery_max_discharge_kw,
        ),
    )
    _, ref = plan_coordinator(monkeypatch, state, reserve=percent)
    assert plan.reserve == ref.reserve
    assert plan.reserve.write_floor_percent == ref.reserve.write_floor_percent
    assert plan.state.limits.max_discharge_kw == ref.state.limits.max_discharge_kw
    assert replace(plan.state.limits, max_charge_kw=0.0) == replace(
        ref.state.limits, max_charge_kw=0.0
    )
    assert plan.reserve.write_floor_percent >= expected_floor
    assert plan.state.limits.max_charge_kw == pytest.approx(3.0 * KEEP)
    assert ref.state.limits.max_charge_kw == PLAN_CONFIGURED_KW


def _retest_state():
    state = _state(charge=3.0)
    key = band_key("charge", 50.0)
    state.bands[key].confirmations = ap.AUTO_LIMIT_MIN_CONFIRMATIONS - 1
    return state


def _expired_state():
    return _state(charge=3.0, age=ap.AUTO_LIMIT_TTL * 4)


class _RaisingState:
    def apply_limits(self, *a):
        raise RuntimeError


@pytest.mark.parametrize(
    ("make_state", "soc_percent"),
    [
        (_retest_state, PLAN_SOC_PERCENT),
        (_expired_state, PLAN_SOC_PERCENT),
        (AchievablePowerState, PLAN_SOC_PERCENT),
        (_RaisingState, PLAN_SOC_PERCENT),
        (lambda: None, PLAN_SOC_PERCENT),
    ],
    ids=["retest", "expired", "not_computed", "raises", "no_state"],
)
def test_plan_charge_limit_falls_back_to_configured_margin(
    monkeypatch, make_state, soc_percent
):
    """AC-5: no applicable learned limit, both sides give configured x 0.95."""
    coord, plan = plan_coordinator(monkeypatch, make_state(), soc_percent=soc_percent)
    assert plan.state.limits.max_charge_kw == pytest.approx(PLAN_CONFIGURED_KW * KEEP)
    assert _lp_charge_kw(coord, soc_percent) == pytest.approx(PLAN_CONFIGURED_KW * KEEP)


def test_plan_still_builds_when_the_planner_limit_raises(monkeypatch):
    """AC-5: a failing planner helper falls back to configured, never None."""

    def boom(*a):
        raise RuntimeError

    monkeypatch.setattr(coordinator_mod, "_planner_power_limits", boom)
    _, plan = plan_coordinator(monkeypatch, AchievablePowerState())
    assert plan.state.limits.max_charge_kw == PLAN_CONFIGURED_KW


def test_unreadable_soc_falls_back_to_configured_margin(monkeypatch):
    """AC-5: an unreadable SoC gives configured x 0.95 on the LP side and the helper.

    With no SoC the battery plan itself is not built (``state`` is ``None``), so
    the call site is covered through ``_planner_charge_limit_kw``.
    """
    coord, _ = plan_coordinator(monkeypatch, _state(charge=3.0))
    assert _lp_charge_kw(coord, None) == pytest.approx(PLAN_CONFIGURED_KW * KEEP)
    assert coord._planner_charge_limit_kw(None) == pytest.approx(
        PLAN_CONFIGURED_KW * KEEP
    )


# --- start-of-quarter SoC and the charge ceiling table -----------------------


def _learn(soc_start, soc_close=97.6):
    from custom_components.alpha_ems_manager.ems.insight.plan_execution import (
        QuarterTrace,
    )

    state = AchievablePowerState()
    coord = SimpleNamespace(
        achievable_power=state,
        runtime_store=SimpleNamespace(set_section=lambda *_: None),
        config=SimpleNamespace(battery_max_charge_kw=9.5, battery_max_discharge_kw=9.5),
        read_soc_percent=lambda: soc_close,
    )
    trace = QuarterTrace(
        NOW,
        1.5,
        0.8,
        10,
        commanded_battery_kw=9.5,
        measured_battery_kw=3.2,
        soc_start_pct=soc_start,
        soc_end_pct=soc_close,
    )
    ems_runner.ShadowRunner._learn_achievable_power(coord, trace, NOW)
    return state


def test_closed_quarter_is_banded_by_its_start_soc():
    state = _learn(93.6)
    assert list(state.bands) == ["charge_90_94"]
    assert len(state.bands["charge_90_94"].samples) == 1


def test_close_soc_is_only_the_fallback_for_a_missing_start_soc():
    assert list(_learn(None).bands) == ["charge_97_100"]


def test_snapshot_carries_the_charge_ceiling_table():
    state = AchievablePowerState()
    state.bands[band_key("charge", 95.0)] = BandEntry(
        limit_kw=2.5, confirmations=3, last_evidence=EVIDENCE
    )
    coord = _coord(state)
    snap, _ = _problem(coord)
    assert snap.battery_charge_ceiling_bands == ((94.0, pytest.approx(2.5 * KEEP)),)
    # The scalar bound follows the current SoC band (50 %), not the table.
    assert snap.battery_max_charge_kw == pytest.approx(5.0 * KEEP)


def test_snapshot_ceiling_table_is_empty_without_state_or_on_error():
    coord = _coord(AchievablePowerState())
    assert _problem(coord)[0].battery_charge_ceiling_bands == ()
    coord.achievable_power = None
    assert _problem(coord)[0].battery_charge_ceiling_bands == ()

    class Broken(AchievablePowerState):
        def charge_ceiling_table(self, *_a, **_k):
            raise RuntimeError("boom")

    coord.achievable_power = Broken()
    snap, _ = _problem(coord)
    assert snap.battery_charge_ceiling_bands == ()
    assert snap.battery_max_charge_kw == pytest.approx(5.0 * KEEP)


def test_snapshot_table_reaches_the_lp_battery_and_bounds_each_quarter():
    """AC-5: ``snapshot_from_refresh`` -> ``_battery`` -> the real LP solve."""
    from custom_components.alpha_ems_manager.ems.optimizer import solve_plan

    state = _state(charge=4.0)
    for soc, limit in ((95.0, 2.4), (98.0, 1.2)):
        state.bands[band_key("charge", soc)] = BandEntry(
            limit_kw=limit, confirmations=3, last_evidence=EVIDENCE
        )
    snap, problem = _problem(_coord(state))
    battery = problem.battery
    assert len(snap.battery_charge_ceiling_bands) == 3
    assert battery.charge_ceiling_bands == snap.battery_charge_ceiling_bands
    lines = battery.charge_ceiling_envelope()
    assert lines
    plan = solve_plan(problem)
    soc = problem.soc0_kwh
    for step in plan.steps:
        pct = 100.0 * soc / battery.capacity_kwh
        ceiling = min(a + b * pct for a, b in lines)
        assert step.charge_ac_kwh / problem.step_h <= ceiling + 1e-6
        soc = step.soc_kwh


def test_snapshot_without_a_table_gives_a_battery_without_envelope():
    _, problem = _problem(_coord(_state(charge=4.0)))
    assert problem.battery.charge_ceiling_bands == ()
    assert problem.battery.charge_ceiling_envelope() == ()


def _table_state(rows):
    state = _state()
    for soc, limit in rows:
        state.bands[band_key("charge", soc)] = BandEntry(
            limit_kw=limit, confirmations=3, last_evidence=EVIDENCE
        )
    return state


def _raw_table(state, configured=5.0):
    return state.charge_ceiling_table(configured, NOW)


def _assert_solve_within(problem, snap):
    from custom_components.alpha_ems_manager.ems.optimizer import solve_plan

    battery = problem.battery
    lines = battery.charge_ceiling_envelope()
    assert lines
    plan = solve_plan(problem)
    soc = problem.soc0_kwh
    for step in plan.steps:
        pct = 100.0 * soc / battery.capacity_kwh
        ceiling = min(a + b * pct for a, b in lines)
        assert step.charge_ac_kwh / problem.step_h <= ceiling + 1e-6
        soc = step.soc_kwh
    return plan


def test_rising_table_is_made_non_increasing_and_stays_active():
    """AC-1, AC-2, AC-6: low band 5.0 kW, higher band 6.0 kW (rising)."""
    state = _table_state(((10.0, 3.0), (94.0, 3.6)))
    raw = dict(_raw_table(state))
    snap, problem = _problem(_coord(state))
    rows = snap.battery_charge_ceiling_bands
    assert len(rows) >= 2
    assert all(b[1] <= a[1] + 1e-9 for a, b in pairwise(rows))
    assert problem.battery.charge_ceiling_envelope()
    for start, kw in rows:
        assert kw <= raw[start] + 1e-9
    low = min(kw for _, kw in rows)
    plan = _assert_solve_within(problem, snap)
    assert all(s.charge_ac_kwh / problem.step_h <= low + 1e-6 for s in plan.steps)


def test_one_row_table_at_zero_percent_bounds_every_quarter():
    """AC-3: a lone 0 % row gets a second row and bounds the whole solve."""
    state = _table_state(((0.0, 2.0),))
    snap, problem = _problem(_coord(state))
    rows = snap.battery_charge_ceiling_bands
    assert len(rows) == 2 and rows[0][0] == 0.0
    assert rows[1][1] == rows[0][1]
    plan = _assert_solve_within(problem, snap)
    assert all(
        s.charge_ac_kwh / problem.step_h <= rows[0][1] + 1e-6 for s in plan.steps
    )


def test_one_row_table_above_zero_percent_stays_ignored():
    """AC-4: a lone row above 0 % is unchanged, so the battery ignores it."""
    state = _table_state(((95.0, 2.0),))
    snap, problem = _problem(_coord(state))
    assert snap.battery_charge_ceiling_bands == _raw_table(state)
    assert len(snap.battery_charge_ceiling_bands) == 1
    assert problem.battery.charge_ceiling_bands == ()


def test_valid_non_increasing_table_reaches_the_battery_unchanged():
    """AC-5."""
    state = _table_state(((95.0, 2.4), (98.0, 1.2)))
    raw = _raw_table(state)
    snap, problem = _problem(_coord(state))
    assert snap.battery_charge_ceiling_bands == raw
    assert problem.battery.charge_ceiling_bands == raw


@pytest.mark.parametrize(
    "options",
    [{}, {CONF_EMERGENCY_RESERVE_ENABLED: True}, ON],
    ids=["off", "on", "on-raised-target"],
)
def test_row_cap_tables_reach_the_problem_only_with_the_option_on(options):
    """#5232 through the real call site: snapshot -> problem, option on and off."""
    coord = _coord(_state(charge=3.0, discharge=2.5), options)
    coord.config.planner_cap_rows_on_achievable_power = True
    snap, problem = _problem(coord)
    discharge = dict(problem.battery.discharge_row_cap_bands)
    charge = dict(problem.battery.charge_row_cap_bands)
    assert (
        snap.battery_discharge_row_cap_bands == problem.battery.discharge_row_cap_bands
    )
    assert discharge[50.0] == pytest.approx(2.5)
    assert charge[50.0] == pytest.approx(3.0 * KEEP)
    assert discharge[0.0] == 5.0
    coord.config.planner_cap_rows_on_achievable_power = False
    snap, problem = _problem(coord)
    assert snap.battery_charge_row_cap_bands == ()
    assert snap.battery_discharge_row_cap_bands == ()
    assert problem.battery.charge_row_cap_bands == ()
    assert problem.battery.discharge_row_cap_bands == ()
