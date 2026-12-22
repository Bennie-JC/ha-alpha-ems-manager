"""Wear exposure counter (invented data)."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime, timedelta
from itertools import pairwise
from types import SimpleNamespace

import pytest

from custom_components.alpha_ems_manager.ems.insight.accounting import (
    equivalent_cycles,
    throughput_from_soc_step,
)
from custom_components.alpha_ems_manager.ems.insight.wear_exposure import (
    WINDOW_DAYS,
    WearExposureState,
    _new_day,
    calendar_ageing_report,
    cycles_per_year_estimate,
    evidence_breakdown,
    percentile,
    time_bound_report,
)
from custom_components.alpha_ems_manager.ems_runner import ShadowRunner

CAP = 10.0
DAY = "2030-01-01"


def test_cycles_equal_throughput_from_soc_steps() -> None:
    socs = [50.0, 60.0, 80.0, 70.0, 30.0]
    state = WearExposureState()
    for soc in socs:
        state.record_quarter(DAY, soc, 1.0, CAP)
    expected = sum(
        throughput_from_soc_step(a / 100 * CAP, b / 100 * CAP)
        for a, b in pairwise(socs)
    )
    out = state.summary(CAP)
    assert out["equivalent_cycles"] == round(equivalent_cycles(expected, CAP), 4)
    assert expected == pytest.approx(8.0)  # 1 + 2 + 1 + 4 kWh of SoC steps


def test_p95_and_mean_c_rate_match_known_series() -> None:
    state = WearExposureState()
    for i in range(1, 21):  # c-rates 0.1 .. 2.0 (power i/10 * CAP / 10)
        state.record_quarter(DAY, 50.0, i * CAP / 10.0, CAP)
    out = state.summary(CAP)
    assert out["c_rate_p95"] == pytest.approx(1.9)  # nearest rank 19 of 20
    assert out["c_rate_mean"] == pytest.approx(1.05)
    assert out["c_rate_label"] == "derived"
    assert percentile([], 0.95) is None


@pytest.mark.parametrize("power", [2.0, -2.0])
def test_c_rate_uses_magnitude_of_either_sign(power: float) -> None:
    state = WearExposureState()
    state.record_quarter(DAY, 50.0, power, CAP)
    assert state.summary(CAP)["c_rate_mean"] == pytest.approx(0.2)


@pytest.mark.parametrize(
    ("soc", "power", "cap"), [(None, 1.0, CAP), (50.0, None, CAP), (50.0, 1.0, None)]
)
def test_missing_input_is_counted_missing_never_zero(soc, power, cap) -> None:
    state = WearExposureState()
    state.record_quarter(DAY, 50.0, 1.0, CAP)
    state.record_quarter(DAY, soc, power, cap)
    out = state.summary(CAP)
    assert out["quarters_missing"] == 1
    assert out["quarters_measured"] == 1
    assert len(state.days[DAY]["c_rates"]) == 1  # no zero C-rate appended
    assert state.last_soc_percent is None  # step chain restarts


def test_only_missing_quarters_is_not_computed() -> None:
    state = WearExposureState()
    state.record_quarter(DAY, None, None, CAP)
    out = state.summary(CAP)
    assert out["status"] == "not computed"
    assert out["reason"] == "no_data"


def test_temperature_no_source_then_source() -> None:
    state = WearExposureState()
    state.record_quarter(DAY, 50.0, 1.0, CAP)
    assert state.summary(CAP)["temperature_c"] == {
        "status": "not computed",
        "reason": "no_source",
    }
    state.record_quarter(DAY, 50.0, 1.0, CAP, temperature_c=30.0)
    state.record_quarter(DAY, 50.0, 1.0, CAP, temperature_c=20.0)
    assert state.summary(CAP)["temperature_c"]["mean"] == 25.0


def test_soc_dwell_hours() -> None:
    state = WearExposureState()
    for soc in (95.0, 90.0, 50.0, 20.0, 10.0):
        state.record_quarter(DAY, soc, 0.0, CAP)
    out = state.summary(CAP)
    assert out["high_soc_hours"] == 0.5
    assert out["low_soc_hours"] == 0.5


def test_buckets_are_pruned_to_window() -> None:
    state = WearExposureState()
    for n in range(WINDOW_DAYS + 5):
        state.record_quarter(f"2030-{1 + n // 28:02d}-{1 + n % 28:02d}", 50.0, 1.0, CAP)
    assert len(state.days) == WINDOW_DAYS
    assert min(state.days) > "2030-01-05"


def test_round_trip_and_malformed_restore() -> None:
    state = WearExposureState()
    for soc in (50.0, 60.0):
        state.record_quarter(DAY, soc, 1.0, CAP, temperature_c=21.0)
    again = WearExposureState.from_dict(state.to_dict())
    assert again.to_dict() == state.to_dict()
    assert WearExposureState.from_dict("junk").days == {}
    broken = {"days": {DAY: {"quarters": "x"}, "d2": 5}, "last_soc_percent": "a"}
    restored = WearExposureState.from_dict(broken)
    assert restored.days == {} and restored.last_soc_percent is None


def _coord(raw_w, sign, measured_kw, soc=50.0):
    return SimpleNamespace(
        wear_exposure=WearExposureState(),
        runtime_store=None,
        read_soc_percent=lambda: soc,
        read_power_w=lambda entity: raw_w,
        config=SimpleNamespace(
            battery_power_entity="sensor.bat",
            battery_power_sign=sign,
            battery_capacity_kwh=CAP,
        ),
    ), SimpleNamespace(
        measured_battery_kw=measured_kw,
        slot_start=datetime(2030, 1, 1, 10, 0, tzinfo=UTC),
    )


@pytest.mark.parametrize(
    ("sign", "raw_w"), [("negative_is_charge", -2000.0), ("positive_is_charge", 2000.0)]
)
def test_runner_never_falls_back_to_a_live_power_read(sign, raw_w) -> None:
    coord, trace = _coord(raw_w, sign, None)
    ShadowRunner._record_wear_exposure(coord, trace, UTC)
    day = coord.wear_exposure.days[DAY]
    assert day["c_rates"] == []
    assert day["missing"] == 1


def test_runner_prefers_trace_power_and_records_missing() -> None:
    coord, trace = _coord(None, "negative_is_charge", 3.0)
    ShadowRunner._record_wear_exposure(coord, trace, UTC)
    assert coord.wear_exposure.days[DAY]["c_rates"] == [0.3]
    coord, trace = _coord(None, "negative_is_charge", None)
    ShadowRunner._record_wear_exposure(coord, trace, UTC)
    assert coord.wear_exposure.days[DAY]["missing"] == 1


def test_runner_saves_section_to_store() -> None:
    saved = {}
    coord, trace = _coord(None, "negative_is_charge", 1.0)
    coord.runtime_store = SimpleNamespace(
        set_section=lambda k, v: saved.setdefault(k, v)
    )
    ShadowRunner._record_wear_exposure(coord, trace, UTC)
    assert saved["wear_exposure"]["days"][DAY]["quarters"] == 1


def test_old_stored_day_without_capacity_fields_restores_with_zero() -> None:
    state = WearExposureState()
    for soc in (50.0, 60.0):
        state.record_quarter(DAY, soc, 2.0, CAP)
    raw = state.to_dict()
    assert raw["days"][DAY]["energy_kwh"] == 0.5
    assert raw["days"][DAY]["soc_step_pct"] == 10.0
    del raw["days"][DAY]["energy_kwh"], raw["days"][DAY]["soc_step_pct"]
    restored = WearExposureState.from_dict(raw)
    assert restored.days[DAY]["energy_kwh"] == 0.0
    assert restored.days[DAY]["quarters"] == 2


def test_runner_updates_and_saves_capacity_trend_section() -> None:
    from custom_components.alpha_ems_manager.ems.insight.capacity_trend import (
        CapacityTrendState,
    )

    saved = {}
    coord, trace = _coord(None, "negative_is_charge", 1.0)
    coord.capacity_trend = CapacityTrendState()
    coord.runtime_store = SimpleNamespace(
        set_section=lambda k, v: saved.__setitem__(k, v)
    )
    # 40 earlier days whose measured energy shows half the configured capacity
    for i in range(40):
        coord.wear_exposure.days[
            (date(2029, 11, 22) + timedelta(days=i)).isoformat()
        ] = dict(
            _new_day(),
            throughput_kwh=40.0,
            energy_kwh=0.5 * CAP * 0.5,
            soc_step_pct=50.0,
        )
    ShadowRunner._record_wear_exposure(coord, trace, UTC)
    assert saved["capacity_trend"]["status"] == "raising"
    assert coord.capacity_trend.factor > 1.0


def test_measured_throughput_replaces_the_net_soc_step() -> None:
    state = WearExposureState()
    state.record_quarter(DAY, 50.0, 1.0, CAP)
    # Charge and discharge cancel inside the quarter: the net step is zero.
    state.record_quarter(DAY, 50.0, 1.0, CAP, measured_throughput_kwh=1.5)
    bucket = state.days[DAY]
    assert bucket["throughput_kwh"] == pytest.approx(1.5)
    assert bucket["step_quarters"] == 1


def test_measured_throughput_needs_a_previous_soc() -> None:
    state = WearExposureState()
    state.record_quarter(DAY, 50.0, 1.0, CAP, measured_throughput_kwh=2.0)
    assert state.days[DAY]["throughput_kwh"] == 0.0


@pytest.mark.parametrize(
    "args", [(None, 1.0, CAP), (50.0, None, CAP), (50.0, 1.0, None), (50.0, 1.0, 0.0)]
)
def test_missing_input_still_counts_missing_with_measured_throughput(args) -> None:
    state = WearExposureState()
    state.record_quarter(DAY, 40.0, 1.0, CAP)
    state.record_quarter(DAY, *args, measured_throughput_kwh=2.0)
    bucket = state.days[DAY]
    assert bucket["missing"] == 1
    assert bucket["throughput_kwh"] == 0.0
    assert state.last_soc_percent is None


def test_runner_uses_the_flow_meter_when_covered() -> None:
    from custom_components.alpha_ems_manager.ems.insight.battery_flow_meter import (
        BatteryFlowMeter,
    )

    coord, trace = _coord(None, "negative_is_charge", 1.0)
    meter = BatteryFlowMeter(UTC)
    coord.battery_flow_meter = meter
    t0 = trace.slot_start
    for second in range(0, 901, 30):
        power = 4000.0 if second < 450 else -4000.0
        meter.add_sample(t0 + timedelta(seconds=second), power)
    ShadowRunner._record_wear_exposure(coord, trace, UTC)
    ShadowRunner._record_wear_exposure(coord, trace, UTC)
    # Second call has a previous SoC: measured charge + discharge, not net 0.
    assert coord.wear_exposure.days[DAY]["throughput_kwh"] == pytest.approx(1.0)


def _tb_days(n, kwh=6.0, steps=96, start=0):
    return {
        f"d{start + i:03d}": {"step_quarters": steps, "throughput_kwh": kwh}
        for i in range(n)
    }


def test_time_bound_annualises_counted_days() -> None:
    from custom_components.alpha_ems_manager.ems.insight.wear_exposure import (
        time_bound_report,
    )

    out = time_bound_report(_tb_days(30), 10.0, 3110)
    assert out["efc_per_year_rolling"] == pytest.approx(109.5)
    assert out["time_bound_efc_per_year"] == pytest.approx(311.0)
    assert out["ratio"] == pytest.approx(109.5 / 311.0, abs=1e-4)
    assert out["days_of_data"] == 30
    assert out["below_time_bound"] is True
    assert len(out) == 11


def test_time_bound_uncounted_days_do_not_count() -> None:
    from custom_components.alpha_ems_manager.ems.insight.wear_exposure import (
        time_bound_report,
    )

    days = {**_tb_days(20), **_tb_days(10, steps=71, start=100)}
    out = time_bound_report(days, 10.0, 3110)
    assert out["days_of_data"] == 20
    assert out["efc_per_year_rolling"] == pytest.approx(109.5)
    assert out["below_time_bound"] is False
    edge = time_bound_report(_tb_days(30, steps=72), 10.0, 3110)
    assert edge["days_of_data"] == 30


def test_time_bound_flag_above_limit_is_false() -> None:
    from custom_components.alpha_ems_manager.ems.insight.wear_exposure import (
        time_bound_report,
    )

    out = time_bound_report(_tb_days(30, kwh=20.0), 10.0, 3110)
    assert out["efc_per_year_rolling"] == pytest.approx(365.0)
    assert out["below_time_bound"] is False


@pytest.mark.parametrize(
    ("days", "cap", "cycles"),
    [({}, 10.0, 3110), (_tb_days(30), None, 3110), (_tb_days(30), 0, 3110)],
)
def test_time_bound_missing_inputs_are_null(days, cap, cycles) -> None:
    from custom_components.alpha_ems_manager.ems.insight.wear_exposure import (
        time_bound_report,
    )

    out = time_bound_report(days, cap, cycles)
    assert out["efc_per_year_rolling"] is None
    assert out["ratio"] is None
    assert out["below_time_bound"] is False


@pytest.mark.parametrize("cycles", [0, None, -5])
def test_time_bound_unusable_warranty_cycles(cycles) -> None:
    from custom_components.alpha_ems_manager.ems.insight.wear_exposure import (
        time_bound_report,
    )

    out = time_bound_report(_tb_days(30), 10.0, cycles)
    assert out["time_bound_efc_per_year"] is None
    assert out["ratio"] is None
    assert out["below_time_bound"] is False
    assert out["efc_per_year_rolling"] == pytest.approx(109.5)


def test_time_bound_under_30_days_never_flags() -> None:
    from custom_components.alpha_ems_manager.ems.insight.wear_exposure import (
        time_bound_report,
    )

    assert time_bound_report(_tb_days(29), 10.0, 3110)["below_time_bound"] is False


def _hist(n: int, kwh_per_day: float, quarters: int = 96) -> dict:
    return {
        f"d{i}": {"step_quarters": quarters, "throughput_kwh": kwh_per_day}
        for i in range(n)
    }


def _cal(days: dict, warranty_cycles: float = 5000) -> dict:
    return calendar_ageing_report(days, 10.0, warranty_cycles, 10, 6000.0, 40, 0.3)


def test_calendar_ageing_under_30_days_has_no_life_figures() -> None:
    """AC-1: fewer than 30 counted days gives None life, cost still known."""
    rep = _cal(_hist(29, 20.0))
    assert rep["expected_remaining_years"] is None
    assert rep["binding_limit"] is None
    assert rep["calendar_eur_per_day"] == round(6000 * 0.6 * 0.3 / 3650, 4)
    assert _cal(_hist(30, 20.0))["binding_limit"] == "time"


@pytest.mark.parametrize(
    ("kwh_per_day", "years", "binding"),
    [
        (5.0, 10.0, "time"),  # 91 cycles/yr against 36500 cycles
        (20.0, 10.0, "time"),  # 365 cycles/yr against 36500 cycles
    ],
)
def test_calendar_ageing_low_usage(kwh_per_day, years, binding) -> None:
    """AC-5: low usage is time bound (the throughput leg is longer)."""
    rep = _cal(_hist(60, kwh_per_day), warranty_cycles=36500)
    assert rep["expected_remaining_years"] == years
    assert rep["binding_limit"] == binding


def test_calendar_ageing_mid_and_near_limit_usage() -> None:
    """AC-5: heavy usage is throughput bound with the expected years."""
    # 20 kWh/day on 10 kWh = 1 cycle/day = 365/yr; 2920 cycles -> 8.0 years.
    mid = _cal(_hist(60, 20.0), warranty_cycles=2920)
    assert mid["binding_limit"] == "throughput"
    assert mid["expected_remaining_years"] == 8.0
    # Exactly at the limit: 3650 cycles over 10 years is not throughput bound.
    near = _cal(_hist(60, 20.0), warranty_cycles=3650)
    assert near["binding_limit"] == "time"
    assert near["expected_remaining_years"] == 10
    # Just over the limit: 36 cycles/yr more than allowed -> throughput.
    over = _cal(_hist(60, 20.0), warranty_cycles=3500)
    assert over["binding_limit"] == "throughput"
    assert over["expected_remaining_years"] == round(3500 / 365, 2)


def test_calendar_ageing_day_filter_matches_annualised_efc() -> None:
    """AC-6: 71 step quarters is not counted, 72 is."""
    assert _cal(_hist(30, 20.0, quarters=71))["days_of_data"] == 0
    assert _cal(_hist(30, 20.0, quarters=71))["expected_remaining_years"] is None
    assert _cal(_hist(30, 20.0, quarters=72))["days_of_data"] == 30
    assert _cal(_hist(30, 20.0, quarters=72))["expected_remaining_years"] == 10


def test_calendar_ageing_survives_the_state_round_trip() -> None:
    """AC-6: a restored 90-day window gives the same report."""
    state = WearExposureState()
    start = date(2030, 1, 1)
    for offset in range(90):
        day = (start + timedelta(days=offset)).isoformat()
        for q in range(80):
            state.record_quarter(day, 50.0 + (q % 2) * 10.0, 1.0, CAP)
    again = WearExposureState.from_dict(state.to_dict())
    assert state.days and _cal(state.days, 500)["days_of_data"] >= 30
    assert _cal(again.days, 500) == _cal(state.days, 500)


def test_calendar_ageing_is_total_for_unusable_inputs() -> None:
    """Junk inputs give None, never an exception."""
    rep = calendar_ageing_report({}, None, None, None, None, None, None)
    assert rep["calendar_eur_per_day"] is None
    assert rep["expected_remaining_years"] is None


def _lifetime_state(n: int, kwh: float = 6.0) -> WearExposureState:
    state = WearExposureState()
    for i in range(n):
        day = (date(2026, 1, 1) + timedelta(days=i)).isoformat()
        state.days[day] = {**_new_day(), "step_quarters": 96, "throughput_kwh": kwh}
        state._prune()
    return state


def test_lifetime_throughput_counter_accumulates_past_90_days() -> None:
    state = _lifetime_state(120)
    assert len(state.days) == 90
    assert state.lifetime_days_observed == 30
    assert state.lifetime() == {
        "lifetime_throughput_kwh": pytest.approx(720.0),
        "lifetime_days_observed": 120,
    }
    state._prune()
    state._prune()
    assert state.lifetime()["lifetime_days_observed"] == 120


def test_lifetime_counter_restored_from_store() -> None:
    state = _lifetime_state(100)
    restored = WearExposureState.from_dict(json.loads(json.dumps(state.to_dict())))
    assert restored.lifetime_throughput_kwh == state.lifetime_throughput_kwh
    assert restored.lifetime_days_observed == 10
    assert restored.lifetime_last_folded_date == state.lifetime_last_folded_date
    assert restored.lifetime() == state.lifetime()


def test_lifetime_total_equals_folded_plus_window_after_restart_and_prune() -> None:
    state = _lifetime_state(95)
    restored = WearExposureState.from_dict(state.to_dict())
    assert restored.lifetime()["lifetime_days_observed"] == 95
    day = (date(2026, 1, 1) + timedelta(days=95)).isoformat()
    restored.days[day] = {**_new_day(), "step_quarters": 96, "throughput_kwh": 6.0}
    restored._prune()
    assert restored.lifetime()["lifetime_days_observed"] == 96
    assert restored.lifetime()["lifetime_throughput_kwh"] == pytest.approx(576.0)


def _report(days: int, **kw):
    window = {
        f"d{i}": {"step_quarters": 96, "throughput_kwh": 6.0} for i in range(days)
    }
    return time_bound_report(window, 10.0, 3110, **kw)


def test_expected_life_binding_limit_time_vs_throughput() -> None:
    # 109.5 cycles per year
    assert (
        _report(40, expected_life_cycles=10000)["expected_life_binding_limit"] == "time"
    )
    out = _report(40, expected_life_cycles=500)
    assert out["expected_life_binding_limit"] == "throughput"
    assert out["expected_life_years"] == pytest.approx(4.57, abs=0.01)


def test_expected_life_status_values() -> None:
    assert _report(40, expected_life_cycles=10000)["expected_life_status"] == "ok"
    short = _report(5, expected_life_cycles=10000)
    assert short["expected_life_status"] == "insufficient_data"
    assert short["expected_life_years"] is None
    window = {f"d{i}": {"step_quarters": 96, "throughput_kwh": 6.0} for i in range(40)}
    none = time_bound_report(window, 10.0, 3110, 0, expected_life_cycles=None)
    assert none["expected_life_status"] == "no_limit"
    assert none["expected_life_years"] is None
    assert none["expected_life_binding_limit"] is None


def test_evidence_breakdown_threshold_and_empty() -> None:
    """AC-2/AC-5: 71 quarters is below, 72 and 96 count; counts only."""
    days = {
        "a": {"step_quarters": 71},
        "b": {"step_quarters": 72},
        "c": {"step_quarters": 96},
        "d": {"step_quarters": 0},
        "e": "junk",  # unusable bucket: not counted, not a step-less day
    }
    out = evidence_breakdown(days)
    assert out == {
        "window_days": 5,
        "counted_days": 2,
        "below_min_step_quarters": 2,
        "no_step_data": 1,
        "min_step_quarters": 72,
        "backfilled_days": 0,
    }
    assert all(isinstance(v, int) for v in out.values())
    assert evidence_breakdown({})["counted_days"] == 0


@pytest.mark.parametrize("quarters", [0, 71, 72, 96])
def test_evidence_breakdown_counted_matches_cycles_estimate(quarters: int) -> None:
    """AC-1: counted_days is the day count of cycles_per_year_estimate."""
    days = _hist(7, 10.0, quarters=quarters)
    days.update(_hist(3, 10.0, quarters=96))
    assert (
        evidence_breakdown(days)["counted_days"]
        == cycles_per_year_estimate(days, 10.0)[1]
    )


def test_restore_counts_dropped_days_and_keeps_others() -> None:
    """AC-3: one malformed day is dropped and counted, not persisted."""
    state = WearExposureState()
    for q in range(3):
        state.record_quarter("2026-01-01", 50.0 + q, 1.0, 10.0)
    raw = state.to_dict()
    bad = dict(raw["days"]["2026-01-01"])
    del bad["quarters"]
    raw["days"]["2026-01-02"] = bad
    restored = WearExposureState.from_dict(raw)
    assert restored.dropped_on_restore == 1
    assert list(restored.days) == ["2026-01-01"]
    assert "dropped_on_restore" not in restored.to_dict()
    assert WearExposureState.from_dict(state.to_dict()).dropped_on_restore == 0
