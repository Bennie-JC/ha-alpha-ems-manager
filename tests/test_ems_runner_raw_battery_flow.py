"""Raw (unfloored) battery energy in the stored quarter_history row (#3714)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest

from custom_components.alpha_ems_manager.const import MIN_QUARTER_COVERAGE
from custom_components.alpha_ems_manager.ems.insight.battery_flow_meter import (
    BatteryFlowMeter,
)
from custom_components.alpha_ems_manager.ems.insight.plan_inputs import COLUMNS
from custom_components.alpha_ems_manager.ems_evidence_store import EmsEvidenceStore
from custom_components.alpha_ems_manager.ems_runner import ShadowRunner
from tests.ems.insight.test_evidence_sections import _trace

T0 = datetime(2030, 1, 1, 10, 0, tzinfo=UTC)
DAY = "2030-01-01"


def _meter(watts: float, minutes: int) -> BatteryFlowMeter:
    """A raw meter that integrated ``watts`` for ``minutes`` of the T0 quarter."""
    meter = BatteryFlowMeter(UTC)
    for minute in range(minutes + 1):
        meter.add_sample(T0 + timedelta(minutes=minute), watts)
    # A sample in the next quarter closes the T0 one.
    meter.add_sample(T0 + timedelta(minutes=15), 0.0)
    return meter


async def _row(hass: Any, raw_meter: Any, **trace_kw: Any) -> dict[str, Any]:
    store = EmsEvidenceStore(hass, "e", now=lambda: T0)
    await store.async_load()
    coordinator = SimpleNamespace(
        evidence_store=store, raw_battery_flow_meter=raw_meter
    )
    ShadowRunner()._record_closed_quarter(coordinator, _trace(**trace_kw), UTC)
    return store.get_day(DAY)["quarter_history"]["quarters"]["10:00"]


async def test_full_coverage_stores_raw_energy_and_command(hass: Any) -> None:
    row = await _row(hass, _meter(50.0, 14), command_written=True)
    assert row["raw_battery_charge_kwh"] == pytest.approx(0.0125, abs=1e-6)
    assert row["raw_battery_discharge_kwh"] == 0.0
    assert row["raw_battery_command"] is True


async def test_discharge_peak_is_stored_as_raw_discharge(hass: Any) -> None:
    row = await _row(hass, _meter(-1000.0, 14), command_written=False)
    assert row["raw_battery_discharge_kwh"] > 0.2
    assert row["raw_battery_charge_kwh"] == 0.0
    assert row["raw_battery_command"] is False


async def test_low_coverage_stores_none_for_every_raw_field(hass: Any) -> None:
    meter = BatteryFlowMeter(UTC)
    meter.add_sample(T0, 50.0)
    meter.add_sample(T0 + timedelta(minutes=1), 50.0)
    # A long gap lowers the coverage of the quarter; nothing is invented.
    meter.add_sample(T0 + timedelta(minutes=15), 0.0)
    measured = meter.closed_quarter(T0)
    assert measured is not None and measured.coverage < MIN_QUARTER_COVERAGE
    row = await _row(hass, meter, command_written=True)
    assert row["raw_battery_charge_kwh"] is None
    assert row["raw_battery_discharge_kwh"] is None
    assert row["raw_battery_command"] is None


async def test_missing_raw_meter_or_quarter_stores_none(hass: Any) -> None:
    for meter in (None, BatteryFlowMeter(UTC)):
        row = await _row(hass, meter, command_written=True)
        assert row["raw_battery_charge_kwh"] is None
        assert row["raw_battery_discharge_kwh"] is None
        assert row["raw_battery_command"] is None


def _spike_meter(limits: Any) -> BatteryFlowMeter:
    meter = BatteryFlowMeter(UTC, None, limits)
    for minute in range(14):
        meter.add_sample(T0 + timedelta(minutes=minute), -500.0)
    meter.add_sample(T0 + timedelta(minutes=14), -11_150.0)
    meter.add_sample(T0 + timedelta(minutes=14, seconds=40), -500.0)
    meter.add_sample(T0 + timedelta(minutes=15), -500.0)
    return meter


def _over(meter: Any) -> tuple:
    coordinator = SimpleNamespace(raw_battery_flow_meter=meter)
    return ShadowRunner._raw_over_limit(coordinator, T0)


def test_raw_over_limit_reports_the_spike_from_the_raw_meter() -> None:
    samples, discharge, charge, peak, reason = _over(_spike_meter((10_000.0, 8_075.0)))
    assert samples == 1 and reason is None
    assert discharge == pytest.approx(11_150.0 * 40 / 3.6e6)
    assert charge == 0.0 and peak == 11_150.0


def test_raw_over_limit_reasons_are_null_never_zero() -> None:
    assert _over(None) == (None, None, None, None, "no_raw_meter")
    assert _over(_spike_meter(None)) == (None, None, None, None, "no_limits")
    assert _over(BatteryFlowMeter(UTC, None, (1.0, 1.0))) == (
        None,
        None,
        None,
        None,
        "raw_coverage_low",
    )
    low = BatteryFlowMeter(UTC, None, (10_000.0, 8_075.0))
    low.add_sample(T0, -11_150.0)
    low.add_sample(T0 + timedelta(minutes=1), -11_150.0)
    low.add_sample(T0 + timedelta(minutes=15), 0.0)
    measured = low.closed_quarter(T0)
    assert measured is not None and measured.coverage < MIN_QUARTER_COVERAGE
    assert _over(low) == (None, None, None, None, "raw_coverage_low")


async def test_over_limit_reaches_the_stored_execution_entry(hass: Any) -> None:
    store = EmsEvidenceStore(hass, "e", now=lambda: T0)
    await store.async_load()
    coordinator = SimpleNamespace(
        evidence_store=store, raw_battery_flow_meter=_spike_meter((10_000.0, 8_075.0))
    )
    samples, discharge, charge, peak, reason = ShadowRunner._raw_over_limit(
        coordinator, T0
    )
    trace = _trace(
        measured_source="counter",
        over_limit_samples=samples,
        over_limit_discharge_kwh=discharge,
        over_limit_charge_kwh=charge,
        peak_w=peak,
        over_limit_reason=reason,
    )
    ShadowRunner()._record_closed_quarter(coordinator, trace, UTC)
    day = store.get_day(DAY)
    execution = day["execution"]["quarters"]["10:00"]
    assert execution["measured_source"] == "counter"
    assert execution["over_limit_samples"] == 1 and execution["peak_w"] == 11_150.0
    history = day["quarter_history"]["quarters"]["10:00"]
    assert history["over_limit_samples"] == 1


async def test_prices_and_estimated_flag_come_from_the_lookups(hass: Any) -> None:
    store = EmsEvidenceStore(hass, "e", now=lambda: T0)
    await store.async_load()
    record = {
        "v": 2,
        "start": (T0 - timedelta(minutes=15)).isoformat(),
        "columns": list(COLUMNS),
        "steps": 3,
        "step_h": 0.25,
        "rows": [[None] * 8 + [f, None] for f in (0, 1, 0)],
    }
    store.merge_section(DAY, "plan_inputs", {"records": [record]})
    coordinator = SimpleNamespace(
        evidence_store=store,
        priced_quarters=lambda: [
            (T0 - timedelta(minutes=15), 0.1, 0.3, 0.09),
            (T0, -0.02, 0.2, -0.02),
        ],
    )
    ShadowRunner()._record_closed_quarter(coordinator, _trace(), UTC)
    row = store.get_day(DAY)["quarter_history"]["quarters"]["10:00"]
    assert row["export_price_eur_kwh"] == -0.02
    assert row["market_price_eur_kwh"] == -0.02
    assert row["price_estimated"] == 1
    assert row["price_estimated_reason"] is None
    assert row["grid_net_kwh"] == pytest.approx(0.025)


async def test_failing_lookups_still_store_the_quarter(hass: Any) -> None:
    def boom() -> Any:
        raise RuntimeError("x")

    store = EmsEvidenceStore(hass, "e", now=lambda: T0)
    await store.async_load()
    coordinator = SimpleNamespace(evidence_store=store, priced_quarters=boom)
    ShadowRunner()._record_closed_quarter(coordinator, _trace(), UTC)
    row = store.get_day(DAY)["quarter_history"]["quarters"]["10:00"]
    assert row["export_price_eur_kwh"] is None
    assert row["market_price_eur_kwh"] is None
    assert row["price_estimated"] is None
    assert row["price_estimated_reason"] == "no_plan_input_record"


@pytest.mark.parametrize(
    ("p1_net", "kwh", "source"),
    [(0.047, 0.047, "p1_integral"), (None, 0.025, "sample_mean")],
)
async def test_history_row_takes_the_p1_net_of_the_same_slot(
    hass: Any, p1_net: float | None, kwh: float, source: str
) -> None:
    """AC-7: a P1 value for the slot wins; a missing one falls back, no raise."""
    store = EmsEvidenceStore(hass, "e", now=lambda: T0)
    await store.async_load()
    seen: list[Any] = []

    def p1_for(slot: Any) -> float | None:
        seen.append(slot)
        return p1_net

    coordinator = SimpleNamespace(evidence_store=store, grid_p1_net_for=p1_for)
    ShadowRunner()._record_closed_quarter(
        coordinator, _trace(measured_grid_kw=0.1), UTC
    )
    assert seen == [T0]
    row = store.get_day(DAY)["quarter_history"]["quarters"]["10:00"]
    assert row["grid_net_kwh"] == pytest.approx(kwh)
    assert row["grid_net_source"] == source
    assert row["grid_net_sample_mean_kwh"] == pytest.approx(0.025)
