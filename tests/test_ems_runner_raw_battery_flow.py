"""Raw (unfloored) battery energy in the stored quarter_history row (#3714)."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import pytest

from custom_components.alpha_ems_manager.const import MIN_QUARTER_COVERAGE
from custom_components.alpha_ems_manager.ems.insight import (
    battery_inventory_buckets as buckets,
)
from custom_components.alpha_ems_manager.ems.insight.battery_flow_allocation import (
    build_allocation_record,
)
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


# --- grid-charge gap (#4947): one test per candidate cause -------------------

from custom_components.alpha_ems_manager.ems_purchase_value_store import (  # noqa: E402
    PurchaseValueStore,
)

_STEP = timedelta(minutes=15)
_G0 = datetime(2030, 1, 1, 10, 0, tzinfo=UTC)
_CHARGE_KWH = 1.0  # per charged quarter of the synthetic day


class _GapDay:
    """A runner, meter, stores and a synthetic inverter counter for one day."""

    def __init__(self, charged: set[int], soc_percent: float | None = 50.0) -> None:
        self.runner = ShadowRunner()
        self.meter = BatteryFlowMeter(UTC)
        self.store = PurchaseValueStore(MagicMock(), "e")
        self.store._mark_dirty = lambda: None
        self.evidence = EmsEvidenceStore(MagicMock(), "e", now=lambda: _G0)
        self.evidence.schedule_save = lambda: None
        self.soc_percent = soc_percent
        self.coord = SimpleNamespace(
            purchase_value_store=self.store,
            evidence_store=self.evidence,
            config=SimpleNamespace(battery_capacity_kwh=10.0),
            read_soc_percent=lambda: self.soc_percent,
        )
        self.charged = charged
        #: the synthetic inverter counter: kWh grid-charged over the day
        self.counter_kwh = _CHARGE_KWH * len(charged)

    def feed_meter(self, quarter_index: int) -> None:
        watts = 4000.0 if quarter_index in self.charged else 0.0
        start = _G0 + quarter_index * _STEP
        for minute in range(15):
            self.meter.add_sample(start + timedelta(minutes=minute), watts)
        self.meter.add_sample(start + _STEP, 0.0)

    def refresh(self, quarter_index: int) -> None:
        """A refresh inside quarter ``quarter_index`` (closes the one before)."""
        now = _G0 + quarter_index * _STEP + timedelta(minutes=1)
        self.runner._feed_purchase_value(self.coord, now, None, {}, self.meter, UTC)

    def entries(self) -> dict[str, dict[str, Any]]:
        out: dict[str, dict[str, Any]] = {}
        for day in self.evidence.days():
            section = (self.evidence.get_day(day) or {}).get("battery_allocation")
            out.update((section or {}).get("quarters") or {})
        return out

    def register_kwh(self) -> float:
        return sum(e.get("grid_charge_kwh") or 0.0 for e in self.entries().values())


@pytest.fixture
def grid_charge_gap_day() -> _GapDay:
    """Synthetic day shaped like the 29-12 finding: 4 charged quarters, one
    of them closed while the refresh loop was stalled for more than 4 quarters."""
    day = _GapDay(charged={1, 2, 3, 5})
    day.runner._pv_first_quarter = _G0
    for index in range(14):
        day.feed_meter(index)
    return day


def _key(index: int) -> str:
    return (_G0 + index * _STEP).strftime("%H:%M")


def test_candidate_b_gap_beyond_catchup_window_is_recovered_from_the_meter(
    grid_charge_gap_day: _GapDay,
) -> None:
    day = grid_charge_gap_day
    for index in (2, 3, 4):  # closes quarters 1, 2, 3
        day.refresh(index)
    day.refresh(13)  # the loop stalled: quarters 4..8 are beyond the window
    entries = day.entries()
    # The charged quarter 5 lies beyond the window: its metered grid charge is kept.
    assert entries[_key(5)]["grid_charge_kwh"] == pytest.approx(_CHARGE_KWH, abs=0.01)
    assert "catchup_window_exceeded" in entries[_key(5)]["reason"]
    assert entries[_key(5)]["battery_to_house_kwh"] is None  # never 0
    assert day.register_kwh() == pytest.approx(day.counter_kwh, rel=0.03)
    for index in (4, 6, 7):  # nothing charged: figure 0 is metered, reason stays
        assert "catchup_window_exceeded" in entries[_key(index)]["reason"]


def test_candidate_b_stalled_charged_quarter_is_recovered_with_a_reason() -> None:
    day = _GapDay(charged={1, 2})
    day.runner._pv_first_quarter = _G0
    for index in range(10):
        day.feed_meter(index)
    day.refresh(2)  # books quarter 1
    day.refresh(9)  # quarter 2 is more than 4 quarters before quarter 8
    assert day.register_kwh() == pytest.approx(day.counter_kwh, rel=0.03)
    entry = day.entries()[_key(2)]
    assert "catchup_window_exceeded" in entry["reason"]
    assert entry["grid_charge_kwh"] == pytest.approx(_CHARGE_KWH, abs=0.01)


def test_catchup_recovery_is_idempotent_and_never_feeds_the_store() -> None:
    day = _GapDay(charged={1, 2})
    day.runner._pv_first_quarter = _G0
    for index in range(10):
        day.feed_meter(index)
    day.refresh(2)
    day.refresh(9)
    first = dict(day.entries())
    last_quarter = day.store.last_quarter
    day.runner._record_skipped(
        day.coord,
        _G0 + _STEP,
        _G0 + 3 * _STEP,
        UTC,
        "catchup_window_exceeded",
        day.meter,
        consume_share=True,
    )
    assert day.entries() == first  # same sums, no duplicate keys
    assert len(day.entries()) == len(first)
    assert day.store.last_quarter == last_quarter  # inventory untouched


def test_candidate_c_restart_with_unknown_soc_recovers_charge_with_a_reason() -> None:
    day = _GapDay(charged={1, 2})
    day.store._verified = False  # restart: no valid SoC yet
    day.coord.config.battery_capacity_kwh = 0.0
    day.runner._pv_first_quarter = _G0
    for index in range(5):
        day.feed_meter(index)
    for index in (2, 3, 4):
        day.refresh(index)  # SoC unknown: verify_soc stays False
    assert day.store.last_quarter is None  # the store was not fed
    assert day.register_kwh() == pytest.approx(day.counter_kwh, rel=0.03)
    for index in (1, 2):
        entry = day.entries()[_key(index)]
        assert "soc_unverified" in entry["reason"]
        assert entry["grid_charge_kwh"] == pytest.approx(_CHARGE_KWH, abs=0.01)
        assert entry["battery_to_grid_kwh"] is None
    day.coord.config.battery_capacity_kwh = 10.0
    day.refresh(5)  # SoC known again: the window books what it still can
    assert day.store.last_quarter is not None
    assert day.register_kwh() == pytest.approx(day.counter_kwh, rel=0.03)


def test_candidate_d_refused_feed_quarter_has_a_reason_record() -> None:
    day = _GapDay(charged={1})
    day.runner._pv_first_quarter = _G0
    day.feed_meter(1)
    day.feed_meter(2)
    day.store.feed_quarter = lambda *a, **k: False
    day.refresh(2)
    entry = day.entries()[_key(1)]
    assert entry["reason"] == "not_fed"
    assert entry["grid_charge_kwh"] is None
    assert entry["pv_charge_kwh"] is None


def _key_utc(index: int) -> str:
    return (_G0 + index * _STEP).isoformat()


def test_candidate_d_refused_quarter_keeps_an_existing_real_record() -> None:
    day = _GapDay(charged={1})
    day.runner._pv_first_quarter = _G0
    for index in range(3):
        day.feed_meter(index)
    day.refresh(2)
    real = dict(day.entries()[_key(1)])
    assert real["grid_charge_kwh"] == pytest.approx(_CHARGE_KWH, abs=0.01)
    day.store.feed_quarter = lambda *a, **k: False
    day.store._last_quarter = _key_utc(0)  # quarter 1 is fed again and refused
    day.refresh(2)
    assert day.entries()[_key(1)] == real  # no loss: the reason did not overwrite


def test_candidate_e_coverage_zero_quarter_loses_energy_with_a_reason() -> None:
    day = _GapDay(charged={1})
    day.runner._pv_first_quarter = _G0
    for index in range(3):
        day.feed_meter(index)
    real = day.meter.closed_quarter(_G0 + _STEP)
    assert real is not None
    blind = replace(real, coverage=0.0)  # the meter saw nothing of the quarter
    day.meter.closed_quarter = lambda start: blind if start == _G0 + _STEP else None
    day.refresh(2)
    entry = day.entries()[_key(1)]
    assert entry["grid_charge_kwh"] is None
    assert entry["charge_dc_kwh"] is None
    assert "no_meter_coverage" in entry["reason"]
    assert day.register_kwh() < day.counter_kwh  # energy lost, with a reason


def test_candidate_e_unknown_share_keeps_charge_but_no_grid_charge() -> None:

    record = build_allocation_record(
        _G0, 1.0, None, 0.0, buckets.BucketState(), 0.0, 0.2, 0.1
    )
    assert record["charge_dc_kwh"] == 1.0
    assert record["grid_charge_kwh"] is None  # energy not in the register
    assert "unknown_grid_share" in record["reason"]


def test_runner_always_provides_a_share_so_the_register_is_complete() -> None:
    day = _GapDay(charged={1})
    day.runner._pv_first_quarter = _G0
    for index in range(3):
        day.feed_meter(index)
    day.refresh(2)
    entry = day.entries()[_key(1)]
    assert entry["grid_charge_kwh"] == pytest.approx(_CHARGE_KWH, abs=0.01)
    assert day.register_kwh() == pytest.approx(day.counter_kwh, abs=0.01)  # no loss


def test_candidate_a_unknown_flow_quarter_is_a_gap_only_with_none_fields() -> None:
    day = _GapDay(charged={1})
    day.runner._pv_first_quarter = _G0
    day.feed_meter(0)  # quarter 1 was never metered after the run started
    day.refresh(2)
    entry = day.entries()[_key(1)]
    assert entry["reason"] == "unknown_flow"
    assert all(
        entry[k] is None
        for k in (
            "grid_charge_kwh",
            "pv_charge_kwh",
            "battery_to_grid_kwh",
            "battery_to_house_kwh",
        )
    )
    assert day.register_kwh() < day.counter_kwh  # energy lost, with a reason


# --- counter_pending backfill (#5704) ----------------------------------------


class _BackfillEvidence:
    """In-memory evidence store with the two methods the record path uses."""

    def __init__(self) -> None:
        self.days: dict[str, dict] = {}

    def get_day(self, day):
        rec = self.days.get(day)
        return None if rec is None else dict(rec)

    def merge_section(self, day, section, payload):
        self.days.setdefault(day, {})[section] = payload
        return True

    def quarter(self, start: datetime) -> dict | None:
        section = self.days.get(DAY, {}).get("battery_allocation") or {}
        return (section.get("quarters") or {}).get(start.strftime("%H:%M"))


def _backfill_setup(*, booked: bool = False, reason: str = "counter_pending"):
    from custom_components.alpha_ems_manager.alphaess_device import (
        SENSOR_BATTERY_TOTAL_CHARGE,
        SENSOR_BATTERY_TOTAL_DISCHARGE,
    )
    from custom_components.alpha_ems_manager.ems.insight.counter_samples import (
        CounterSamples,
    )

    evidence = _BackfillEvidence()
    store = SimpleNamespace(buckets=buckets.BucketState(), feed_quarter=MagicMock())
    coordinator = SimpleNamespace(
        evidence_store=evidence,
        purchase_value_store=store,
        counter_samples=CounterSamples(),
    )
    runner = ShadowRunner()
    if booked:
        rec = build_allocation_record(
            T0, 0.4, 1.0, 0.2, buckets.BucketState(), 0.0, None, None
        )
    else:
        rec = build_allocation_record(
            T0, None, None, None, buckets.BucketState(), None, None, None
        )
        rec["reason"] = reason
    from custom_components.alpha_ems_manager.ems.insight.evidence_sections import (
        merge_allocation_quarter,
    )

    evidence.merge_section(
        DAY, "battery_allocation", merge_allocation_quarter(None, "10:00", rec)
    )

    def add(end_minutes: int) -> None:
        for name, total in (
            (SENSOR_BATTERY_TOTAL_CHARGE, 0.5),
            (SENSOR_BATTERY_TOTAL_DISCHARGE, 0.25),
        ):
            # Linear counters: 0 at the quarter start, ``total`` at minute 15.
            coordinator.counter_samples.add(name, T0, 0.0)
            coordinator.counter_samples.add(
                name, T0 + timedelta(minutes=end_minutes), total * end_minutes / 15
            )

    return runner, coordinator, evidence, store, add


def test_backfill_completes_pending_quarter_once_samples_reach_its_end() -> None:
    runner, coord, ev, store, add = _backfill_setup()
    add(10)  # samples stop short of the quarter end
    runner._backfill_counter_quarters(coord, T0 + timedelta(minutes=30), UTC)
    assert ev.quarter(T0)["reason"] == "counter_pending"  # AC-2: unchanged
    before = dict(ev.quarter(T0))
    runner._backfill_counter_quarters(coord, T0 + timedelta(minutes=35), UTC)
    assert ev.quarter(T0) == before  # same quarter pass: no second run
    add(15)
    runner._backfill_counter_quarters(coord, T0 + timedelta(minutes=45), UTC)
    rec = ev.quarter(T0)  # AC-1
    assert rec["source"] == "counter_delta"
    assert "counter_pending" not in (rec["reason"] or "")
    assert rec["counter_battery_charge_kwh"] == pytest.approx(0.5)
    assert rec["counter_battery_discharge_kwh"] == pytest.approx(0.25)
    snapshot = dict(rec)
    runner._backfill_counter_quarters(coord, T0 + timedelta(minutes=60), UTC)
    assert ev.quarter(T0) == snapshot  # idempotent
    store.feed_quarter.assert_not_called()  # AC-5


def test_backfill_gives_counter_unavailable_after_the_window() -> None:
    runner, coord, ev, store, add = _backfill_setup()
    add(10)
    # age 4 (still inside the window): stays pending
    runner._backfill_counter_quarters(coord, T0 + timedelta(minutes=60), UTC)
    assert ev.quarter(T0)["reason"] == "counter_pending"
    # age 5: past the window
    runner._backfill_counter_quarters(coord, T0 + timedelta(minutes=75), UTC)
    rec = ev.quarter(T0)  # AC-3
    assert rec["reason"] == "counter_unavailable"
    assert rec["charge_dc_kwh"] is None
    store.feed_quarter.assert_not_called()


def test_backfill_survives_a_restart_with_the_same_evidence_store() -> None:
    runner, coord, ev, _store, add = _backfill_setup()
    add(10)  # the counter lags: samples stop short of the quarter end
    runner._backfill_counter_quarters(coord, T0 + timedelta(minutes=30), UTC)
    assert ev.quarter(T0)["reason"] == "counter_pending"
    add(15)
    fresh = ShadowRunner()  # AC-4: no in-memory state, same evidence
    fresh._backfill_counter_quarters(coord, T0 + timedelta(minutes=45), UTC)
    assert ev.quarter(T0)["source"] == "counter_delta"
    assert "counter_pending" not in (ev.quarter(T0)["reason"] or "")


def test_backfill_never_replaces_a_booked_record() -> None:
    runner, coord, ev, store, add = _backfill_setup(booked=True)
    add(15)
    before = dict(ev.quarter(T0))
    assert before["source"] == "meter"
    for minutes in (30, 45, 120):
        runner._backfill_counter_quarters(coord, T0 + timedelta(minutes=minutes), UTC)
    assert ev.quarter(T0) == before  # AC-5
    store.feed_quarter.assert_not_called()


def test_backfill_retries_counter_unavailable_inside_the_window() -> None:
    runner, coord, ev, store, add = _backfill_setup(reason="counter_unavailable")
    add(15)  # AC-1: the samples now bracket the quarter
    runner._backfill_counter_quarters(coord, T0 + timedelta(minutes=30), UTC)
    rec = ev.quarter(T0)
    assert rec["source"] == "counter_delta"
    assert rec["counter_battery_charge_kwh"] == pytest.approx(0.5)
    store.feed_quarter.assert_not_called()


def test_backfill_leaves_old_counter_unavailable_untouched() -> None:
    runner, coord, ev, _store, add = _backfill_setup(reason="counter_unavailable")
    add(15)
    ev.merge_section = MagicMock(wraps=ev.merge_section)  # AC-2
    before = dict(ev.quarter(T0))
    runner._backfill_counter_quarters(coord, T0 + timedelta(minutes=75), UTC)
    ev.merge_section.assert_not_called()
    assert ev.quarter(T0) == before


def test_backfill_does_not_rewrite_unchanged_counter_unavailable() -> None:
    runner, coord, ev, _store, add = _backfill_setup(reason="counter_unavailable")
    add(10)  # unfillable: samples stop short of the quarter end
    ev.merge_section = MagicMock(wraps=ev.merge_section)  # AC-4
    for minutes in (30, 45):
        runner._backfill_counter_quarters(coord, T0 + timedelta(minutes=minutes), UTC)
    ev.merge_section.assert_not_called()
    assert ev.quarter(T0)["reason"] == "counter_unavailable"


async def test_row_takes_counter_fill_from_the_allocation_record(hass: Any) -> None:
    store = EmsEvidenceStore(hass, "e", now=lambda: T0)
    await store.async_load()
    record = build_allocation_record(
        T0, 0.4, 1.0, 0.1, buckets.BucketState(), None, None, None,
        counter_charge_kwh=0.4, counter_discharge_kwh=0.1,
        source="counter_delta",
    )  # fmt: skip
    store.merge_section(DAY, "battery_allocation", {"quarters": {"10:00": record}})
    coordinator = SimpleNamespace(evidence_store=store, raw_battery_flow_meter=None)
    ShadowRunner()._record_closed_quarter(coordinator, _trace(), UTC)
    row = store.get_day(DAY)["quarter_history"]["quarters"]["10:00"]
    assert row["raw_battery_source"] == "counter_delta"
    assert row["counter_battery_charge_kwh"] == 0.4
    assert row["counter_battery_discharge_kwh"] == 0.1
    assert row["raw_battery_charge_kwh"] is None


async def test_row_without_allocation_record_has_no_source(hass: Any) -> None:
    row = await _row(hass, None)
    assert row["raw_battery_source"] is None
    assert row["counter_battery_charge_kwh"] is None


# --- idle_noise (#5707) ------------------------------------------------------


def _quiet_day(charge: float, discharge: float) -> _GapDay:
    day = _GapDay(charged=set())
    day.runner._pv_first_quarter = _G0
    for index in range(3):
        day.feed_meter(index)
    real = day.meter.closed_quarter(_G0 + _STEP)
    assert real is not None
    quiet = replace(real, charge_kwh=charge, discharge_kwh=discharge, coverage=1.0)
    day.meter.closed_quarter = lambda start: quiet if start == _G0 + _STEP else None
    day.refresh(2)  # no export accrual ran: the export of quarter 1 is unknown
    return day


def test_quiet_quarter_through_the_runner_is_idle_noise() -> None:
    """Runner path: a metered quiet quarter without an export accrual.

    Before the fix this ended as ``unknown_export`` (allocation path in
    ``build_allocation_record``, fed by ``_record_battery_allocation``).
    """
    entry = _quiet_day(0.01, 0.02).entries()[_key(1)]
    assert entry["charge_dc_kwh"] == 0.01
    assert entry["discharge_dc_kwh"] == 0.02
    assert entry["export_kwh"] == 0.0
    assert "idle_noise" in entry["reason"].split(",")
    assert "unknown_export" not in entry["reason"].split(",")


def test_quarter_above_the_threshold_keeps_unknown_export() -> None:
    entry = _quiet_day(0.02, 0.0201).entries()[_key(1)]
    assert "unknown_export" in entry["reason"].split(",")
    assert "idle_noise" not in entry["reason"].split(",")


def test_quarter_without_any_measurement_is_still_unknown_flow() -> None:
    day = _GapDay(charged=set())
    day.runner._pv_first_quarter = _G0
    day.feed_meter(0)
    day.refresh(2)
    entry = day.entries()[_key(1)]
    assert entry["reason"] == "unknown_flow"
    assert entry["charge_dc_kwh"] is None


def test_counter_unavailable_record_keeps_the_sub_reason_as_counter_detail() -> None:
    from custom_components.alpha_ems_manager.alphaess_device import (
        SENSOR_BATTERY_TOTAL_CHARGE,
    )

    runner, coord, ev, _store, _add = _backfill_setup()
    # Charge counter drops inside the quarter (reset); discharge has no samples.
    for minute, value in ((0, 5.0), (10, 4.0), (20, 6.0)):
        coord.counter_samples.add(
            SENSOR_BATTERY_TOTAL_CHARGE, T0 + timedelta(minutes=minute), value
        )
    runner._backfill_counter_quarters(coord, T0 + timedelta(minutes=30), UTC)
    rec = ev.quarter(T0)
    assert rec["reason"] == "counter_unavailable"  # AC-3: token unchanged
    assert rec["counter_detail"] == {  # AC-1
        "charge": "counter_reset",
        "discharge": "counter_missing",
    }


def test_merge_allocation_quarter_keeps_counter_detail() -> None:  # AC-4
    from custom_components.alpha_ems_manager.ems.insight.evidence_sections import (
        merge_allocation_quarter,
    )

    rec = build_allocation_record(
        T0, None, None, None, buckets.BucketState(), None, None, None
    )
    rec["reason"] = "counter_unavailable"
    rec["counter_detail"] = {"charge": "counter_gap"}
    merged = merge_allocation_quarter(None, "10:00", rec)
    assert merged["quarters"]["10:00"]["counter_detail"] == {"charge": "counter_gap"}
    again = merge_allocation_quarter(merged, "10:00", rec)
    assert again["quarters"]["10:00"] == rec
