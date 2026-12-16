"""Wear exposure counter (invented data)."""

from __future__ import annotations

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
    percentile,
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
def test_runner_fallback_reads_power_in_both_sign_conventions(sign, raw_w) -> None:
    coord, trace = _coord(raw_w, sign, None)
    ShadowRunner._record_wear_exposure(coord, trace, UTC)
    assert coord.wear_exposure.days[DAY]["c_rates"] == [0.2]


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
    assert len(out) == 6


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
