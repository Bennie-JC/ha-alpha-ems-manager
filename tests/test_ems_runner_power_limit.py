"""The learned power limit reaches the planner's battery bounds (min only)."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta

import pytest

from custom_components.alpha_ems_manager import ems_runner
from custom_components.alpha_ems_manager.const import (
    CONF_EMERGENCY_RESERVE_ENABLED,
    CONF_EMERGENCY_TARGET_NORMAL,
)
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
    assert problem.battery.min_soc_frac == pytest.approx(expected / 100.0)
    assert problem.battery.max_charge_kw == pytest.approx(3.0 * KEEP)
    assert problem.battery.max_discharge_kw == 2.5
    if options and min_soc == 2.0:
        assert expected == 4.0  # raised above the configured minimum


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

from datetime import date  # noqa: E402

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


def test_the_margin_is_small_and_named():
    assert 0.0 < CHARGE_POWER_MARGIN_FRACTION <= 0.1
