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
