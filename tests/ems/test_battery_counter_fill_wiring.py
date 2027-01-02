"""Counter-delta fill of restart quarters in the allocation record (record only)."""

from __future__ import annotations

from dataclasses import replace
from datetime import timedelta
from unittest.mock import MagicMock

import pytest

from custom_components.alpha_ems_manager import ems_runner
from custom_components.alpha_ems_manager.alphaess_device import (
    SENSOR_BATTERY_TOTAL_CHARGE,
    SENSOR_BATTERY_TOTAL_DISCHARGE,
)
from custom_components.alpha_ems_manager.ems.insight.battery_flow_meter import (
    BatteryFlowMeter,
)
from custom_components.alpha_ems_manager.ems.insight.counter_samples import (
    CounterSamples,
)

from ..test_ems_shadow_runner import _coordinator, _view
from .test_battery_allocation_runner_wiring import (
    SLOT,
    FakeEvidence,
    _entries,
    _purchase_store,
)
from .test_plan_execution_runner_wiring import _flows, _planned, _real_step_solver

KEY = SLOT.astimezone(_view().tz).strftime("%H:%M")


def _samples(charge=(0.0, 0.5), discharge=(0.0, 0.25), reach_end=True):
    """Counter samples at the quarter start and (optionally) its end."""
    buffer = CounterSamples()
    end = SLOT + timedelta(minutes=15 if reach_end else 10)
    for entity, (first, last) in (
        (SENSOR_BATTERY_TOTAL_CHARGE, charge),
        (SENSOR_BATTERY_TOTAL_DISCHARGE, discharge),
    ):
        if first is not None:
            buffer.add(entity, SLOT, first)
            buffer.add(entity, end, last)
    return buffer


def _run(samples, *, metered_minutes=7, meter_none=False):
    """Close one quarter whose meter covers only ``metered_minutes``."""
    ev = FakeEvidence()
    coord = _coordinator(_real_step_solver(0.1, 0.0, 0.0))
    runner = _planned(coord)
    meter = BatteryFlowMeter(SLOT.tzinfo)
    coord.battery_flow_meter = meter
    coord.read_soc_percent = lambda: 50.0
    flows = replace(_flows(), grid_export_w=0.0)
    coord.read_flows = lambda: flows
    store = _purchase_store()
    store.feed_quarter = MagicMock(wraps=store.feed_quarter)
    coord.purchase_value_store = store
    coord.evidence_store = ev
    coord.counter_samples = samples
    runner._pv_first_quarter = SLOT
    for minute in range(16):
        moment = SLOT + timedelta(minutes=minute)
        if not meter_none and (minute <= metered_minutes or minute == 15):
            meter.add_sample(moment, -1000.0)
        runner.feed_net_return(coord, moment, _view())
    return store, _entries(ev)[1].get(KEY)


def test_low_coverage_quarter_is_filled_from_the_counters() -> None:  # AC-1, AC-5
    store, rec = _run(_samples())
    assert rec["source"] == "counter_delta"
    assert rec["charge_dc_kwh"] is not None
    assert rec["discharge_dc_kwh"] is not None
    assert rec["counter_battery_charge_kwh"] == pytest.approx(0.5)
    assert rec["counter_battery_discharge_kwh"] == pytest.approx(0.25)
    store.feed_quarter.assert_not_called()


def test_quarter_without_meter_data_is_filled_from_the_counters() -> None:  # AC-2, AC-5
    store, rec = _run(_samples(), meter_none=True)
    assert rec["source"] == "counter_delta"
    assert rec["charge_dc_kwh"] == pytest.approx(0.5)
    assert rec["discharge_dc_kwh"] == pytest.approx(0.25)
    assert rec["counter_battery_charge_kwh"] == pytest.approx(0.5)
    store.feed_quarter.assert_not_called()


def test_counter_lag_records_pending_and_no_numbers() -> None:  # AC-3
    _, rec = _run(_samples(reach_end=False), meter_none=True)
    assert rec["reason"] == "counter_pending"
    for name in (
        "charge_dc_kwh",
        "discharge_dc_kwh",
        "counter_battery_charge_kwh",
        "counter_battery_discharge_kwh",
    ):
        assert rec[name] is None, name
    _, rec = _run(_samples(reach_end=False))
    assert rec["reason"] == "counter_pending"
    assert rec["charge_dc_kwh"] is None and rec["discharge_dc_kwh"] is None


def test_unusable_counter_keeps_its_reason_other_direction_filled() -> None:  # AC-6
    _, rec = _run(_samples(discharge=(None, None)), meter_none=True)
    assert rec["source"] == "counter_delta"
    assert rec["charge_dc_kwh"] == pytest.approx(0.5)
    assert rec["discharge_dc_kwh"] is None
    assert "counter_unavailable" in rec["reason"]


def test_no_counter_samples_at_all_is_unavailable_not_silent() -> None:  # AC-7
    _, rec = _run(CounterSamples(), meter_none=True)
    assert rec["charge_dc_kwh"] is None and rec["discharge_dc_kwh"] is None
    assert "counter_unavailable" in rec["reason"]


def test_full_coverage_is_meter_and_never_calls_the_fill(monkeypatch) -> None:  # AC-4
    calls = []
    monkeypatch.setattr(
        ems_runner.ShadowRunner,
        "_counter_fill",
        staticmethod(lambda *a, **k: calls.append(a)),
    )
    store, rec = _run(_samples(), metered_minutes=14)
    assert calls == []
    assert rec["source"] == "meter"
    assert rec["counter_battery_charge_kwh"] is None
    store.feed_quarter.assert_called_once()


def test_feed_pass_runs_the_counter_backfill_once_per_quarter(monkeypatch) -> None:
    calls = []
    original = ems_runner.ShadowRunner._backfill_counter_quarters

    def spy(self, coordinator, now, tz):
        calls.append(now)
        return original(self, coordinator, now, tz)

    monkeypatch.setattr(ems_runner.ShadowRunner, "_backfill_counter_quarters", spy)
    _run(_samples())
    assert len(calls) == 16  # the method itself runs its pass once per quarter
