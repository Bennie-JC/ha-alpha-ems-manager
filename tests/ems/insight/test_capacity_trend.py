"""Capacity trend: band, minimum evidence, bounded raise, hysteresis, expiry."""

import inspect
from datetime import date, timedelta
from types import SimpleNamespace

import pytest

from custom_components.alpha_ems_manager.const import (
    CONF_BATTERY_THROUGHPUT_COST_EUR_PER_KWH,
)
from custom_components.alpha_ems_manager.ems.insight import capacity_trend as ct
from custom_components.alpha_ems_manager.ems.optimizer import wear_model as wm
from custom_components.alpha_ems_manager.ems.optimizer.params import (
    PARAM_WEAR,
    provenance_report,
)
from custom_components.alpha_ems_manager.ems.optimizer.wear_derivation import (
    resolve_wear_dc,
)
from custom_components.alpha_ems_manager.ems_bridge import resolved_wear_dc

CAP = 10.0
START = date(2030, 1, 1)


def _days(n, ratio, throughput=40.0, start=START):
    """n closed days whose estimate is ``ratio`` of the configured capacity."""
    out = {}
    for i in range(n):
        swing = 50.0
        out[(start + timedelta(days=i)).isoformat()] = {
            "throughput_kwh": throughput,
            "energy_kwh": ratio * CAP * swing / 100.0,
            "soc_step_pct": swing,
        }
    return out


def _today(n, start=START):
    return start + timedelta(days=n)


def test_below_minimum_cycles_stays_at_base_with_insufficient_evidence() -> None:
    state = ct.CapacityTrendState()
    days = _days(40, 0.5, throughput=1.0)  # 4 cycles only
    state.update(_today(40), days, CAP)
    assert state.status == ct.STATUS_INSUFFICIENT
    assert state.raise_factor(_today(40)) is None
    model = wm.wear_model(
        None, None, state.raise_factor(), state.status, base=0.06, base_source="x"
    )
    assert model["source"] == "insufficient_evidence"
    assert model["value"] == 0.06
    # The report keeps the resolved source and names the evidence apart.
    wear = provenance_report(None, None, state.status)[PARAM_WEAR]
    assert wear["source"] == "fallback"
    assert wear["capacity_evidence"] == "insufficient_evidence"


def test_too_few_days_is_insufficient() -> None:
    state = ct.CapacityTrendState()
    state.update(_today(5), _days(5, 0.5, throughput=500.0), CAP)
    assert state.status == ct.STATUS_INSUFFICIENT


def test_fall_inside_the_noise_band_causes_no_raise() -> None:
    state = ct.CapacityTrendState()
    n = 40
    days = _days(n, 0.99)
    for i in range(n):
        state.update(_today(i + 1), dict(days), CAP)
    assert state.status == ct.STATUS_OK
    assert state.factor == 1.0


def test_sustained_fall_below_band_raises_one_step_per_day() -> None:
    state = ct.CapacityTrendState()
    days = _days(40, 0.5)
    today = _today(40)
    assert state.update(today, days, CAP)
    assert state.status == ct.STATUS_RAISING
    assert state.factor == pytest.approx(1.0 + ct.RAISE_STEP)
    # same day again: nothing changes
    assert not state.update(today, days, CAP)
    assert state.factor == pytest.approx(1.0 + ct.RAISE_STEP)
    # next day: one more step, never two
    state.update(today + timedelta(days=1), days, CAP)
    assert state.factor == pytest.approx(1.0 + 2 * ct.RAISE_STEP)


def test_factor_never_exceeds_raise_max() -> None:
    state = ct.CapacityTrendState()
    days = _days(40, 0.4)
    for i in range(80):
        state.update(_today(40 + i), days, CAP)
        days = _days(40, 0.4, start=_today(i + 1))
    assert state.factor <= ct.RAISE_MAX
    assert state.raise_factor(_today(120)) is None or state.raise_factor() <= 2.0


def test_no_reversal_next_day_without_double_evidence() -> None:
    state = ct.CapacityTrendState()
    days = _days(40, 0.5)
    state.update(_today(40), days, CAP)
    raised = state.factor
    # evidence just clears the hysteresis (single margin): no step down next day
    expected = state.expected
    ratio = expected + ct.HYSTERESIS - ct.NOISE_BAND + 0.001
    recovering = _days(40, ratio)
    state.update(_today(41), recovering, CAP)
    assert state.factor == raised
    # double evidence reverses
    strong = _days(40, expected + 2 * ct.HYSTERESIS - ct.NOISE_BAND + 0.001)
    state.update(_today(42), strong, CAP)
    assert state.factor < raised


def test_raise_clears_after_a_day_with_single_evidence() -> None:
    state = ct.CapacityTrendState()
    state.update(_today(40), _days(40, 0.5), CAP)
    raised = state.factor
    good = _days(40, state.expected + ct.HYSTERESIS + ct.NOISE_BAND + 0.001)
    state.update(_today(43), good, CAP)
    assert state.factor < raised


def test_raise_expires_without_fresh_evidence() -> None:
    state = ct.CapacityTrendState()
    days = _days(40, 0.5)
    state.update(_today(40), days, CAP)
    assert state.raise_factor(_today(40)) > 1.0
    late = _today(40 + ct.STALE_DAYS + 5)
    assert state.raise_factor(late) == 1.0
    state.update(late, days, CAP)
    assert state.status == ct.STATUS_STALE
    assert state.factor == 1.0


def test_round_trip_and_malformed_restore() -> None:
    state = ct.CapacityTrendState()
    state.update(_today(40), _days(40, 0.5), CAP)
    again = ct.CapacityTrendState.from_dict(state.to_dict())
    assert again.to_dict() == state.to_dict()
    for junk in (None, "x", {"factor": "a", "band": 3, "status": 5}, {"factor": 9}):
        restored = ct.CapacityTrendState.from_dict(junk)
        assert 1.0 <= restored.factor <= ct.RAISE_MAX
    assert (
        ct.CapacityTrendState.from_dict({"last_eval_day": "nope"}).last_eval_day is None
    )


def test_thin_days_give_no_estimate() -> None:
    assert ct.day_ratio({"energy_kwh": 1.0, "soc_step_pct": 5.0}, CAP) is None
    assert ct.day_ratio({}, CAP) is None


def test_combined_factor_is_bounded_with_maximum_stress_and_evidence() -> None:
    top = {
        "c_rate": 9.0,
        "high_soc_fraction": 1.0,
        "low_soc_fraction": 1.0,
        "temperature_stress_c": 99.0,
    }
    for raise_factor in (1.0, 1.5, ct.RAISE_MAX, 50.0):
        model = wm.wear_model(
            None, top, raise_factor, ct.STATUS_RAISING, base=0.06, base_source="x"
        )
        base = 0.06
        assert base <= model["value"] <= 2.0 * base + 1e-12
        assert 1.0 <= model["stress_factor"] <= 2.0
    assert wm.combined_factor(2.0, ct.RAISE_MAX) == 2.0
    assert wm.combined_factor(None, None) is None


def test_a_binding_floor_is_not_scaled_by_the_resolver_raise() -> None:
    options = {
        CONF_BATTERY_THROUGHPUT_COST_EUR_PER_KWH: 0.07,
        "battery_investment_eur": 0.0,
    }
    got = resolve_wear_dc(options, 10.0, "option", 1.0, 1.0, 2.0)
    assert got.source == "floor" and got.eur_per_dc_kwh == pytest.approx(0.14)
    model = wm.wear_model(
        options, None, 2.0, ct.STATUS_RAISING, base=0.14, base_source=got.source
    )
    # The model, not the stored value, now decides: the raise applies again.
    assert model["source"] == wm.SOURCE_MODEL and model["value"] == pytest.approx(0.28)


def _coord(options, trend):
    return SimpleNamespace(
        entry=SimpleNamespace(data={}, options=options),
        config=SimpleNamespace(
            battery_capacity_kwh=CAP, battery_round_trip_efficiency_percent=100.0
        ),
        capacity_trend=trend,
    )


def test_one_resolver_for_planner_and_missed_paths() -> None:
    from custom_components.alpha_ems_manager import ems_bridge, ems_runner
    from custom_components.alpha_ems_manager.ems_runtime import missed

    trend = ct.CapacityTrendState()
    trend.update(_today(40), _days(40, 0.5), CAP)
    today = _today(40)
    options = {"battery_investment_eur": 10000.0, "battery_subsidy_eur": 0.0}
    coord = _coord(options, trend)
    prior_factor = 365 / (10000 / 15)  # unknown estimate: the prior
    expected = 10000.0 / (10000 * CAP * 0.89) * prior_factor * (1.0 + ct.RAISE_STEP)
    assert resolved_wear_dc(coord, today).eur_per_dc_kwh == pytest.approx(expected)
    snap = ems_bridge.snapshot_from_coordinator(coord, None)
    assert missed.wear_for_battery is ems_bridge.wear_for_battery
    assert ems_runner.resolved_wear_dc is resolved_wear_dc
    assert snap.wear_options == options
    assert snap.wear_capacity_raise == pytest.approx(1.0 + ct.RAISE_STEP)
    # a stored value is a floor: above the derived value it binds (eta 1: AC x 2)
    over = _coord(
        {CONF_BATTERY_THROUGHPUT_COST_EUR_PER_KWH: 0.05, "battery_investment_eur": 0.0},
        trend,
    )
    assert resolved_wear_dc(over, today).eur_per_dc_kwh == pytest.approx(0.10)
    assert resolved_wear_dc(over, today).source == "floor"


def test_module_reads_no_regret() -> None:
    code = inspect.getsource(ct).lower().split('"""', 2)[2]
    assert "regret" not in code
