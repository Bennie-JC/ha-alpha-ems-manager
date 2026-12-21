"""Pure inputs of the missed-value and curtailment replays (synthetic data)."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from functools import partial
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

pytest.importorskip("highspy")

from custom_components.alpha_ems_manager.ems.assets.battery import (
    BatterySpec,
    EfficiencyBand,
)
from custom_components.alpha_ems_manager.ems.assets.pv import InverterSpec
from custom_components.alpha_ems_manager.ems.insight.comparison import StrategyRun
from custom_components.alpha_ems_manager.ems.insight.missed import (
    StepActual,
    missed_value,
)
from custom_components.alpha_ems_manager.ems_insight_inputs import (
    MIN_HINDSIGHT_COVERAGE_QUARTERS,
    PRICE_CAPTURE_DAYS,
    build_day_inputs,
    build_missed_problem,
    capture_day_prices,
)
from custom_components.alpha_ems_manager.storage import (
    DayRecord,
    interval_start_utc,
)

TZ = ZoneInfo("Europe/Amsterdam")
DAY = date(2026, 6, 1)
IMP = [0.10, 0.10, 0.30, 0.30, 0.10, 0.20]
LOAD = [0.5, 0.0, 0.5, 0.5, 0.0, 0.5]
BATT = BatterySpec(
    capacity_kwh=2.0,
    min_soc_frac=0.0,
    max_soc_frac=1.0,
    max_charge_kw=2.0,
    max_discharge_kw=2.0,
    bands=(EfficiencyBand(2.0, 1.0, 1.0),),
)
INV = InverterSpec(max_ac_kw=10.0, curtail_supported=False)
MAKE = partial(build_missed_problem, battery=BATT, inverter=INV, max_export_kw=None)


def _record(overrides=None) -> DayRecord:
    overrides = overrides or {}
    record = DayRecord(day=DAY, tz_key=str(TZ), interval_count=6)
    for i in range(6):
        values = {
            "measured_kwh": LOAD[i],
            "ev_kwh": None,
            "ev_expected": False,
            "soc_percent": 50.0,  # 1.0 kWh of 2.0 kWh throughout
            "pv_kwh": 0.0,
            "grid_import_kwh": LOAD[i],
            "grid_export_kwh": 0.0,
        }
        values.update(overrides.get(i, {}))
        record.record_interval(i, **values)
    return record


def _prices(skip=None, export=0.0):
    return {
        interval_start_utc(DAY, i, TZ): (IMP[i], export) for i in range(6) if i != skip
    }


def test_day_inputs_follow_the_closed_day() -> None:
    inputs = build_day_inputs(_record(), _prices(), 2.0, None, TZ)
    assert inputs is not None
    assert [a.import_price for a in inputs.actuals] == IMP
    assert [a.load_kwh for a in inputs.actuals] == LOAD
    assert inputs.run.name == "realised" and inputs.run.source == "measured"
    assert inputs.run.soc_start_kwh == 1.0  # first quarter's own value
    assert inputs.run.end_soc_kwh == 1.0
    assert all(f.throughput_dc_kwh == 0.0 for f in inputs.run.flows)


def test_a_missing_ev_sample_keeps_the_quarter_with_its_measured_total() -> None:
    record = _record({2: {"ev_kwh": None, "ev_expected": True}})
    assert record.baseline_at(2) is None  # the strict reading still refuses it
    inputs = build_day_inputs(record, _prices(), 2.0, None, TZ)
    assert inputs is not None
    assert len(inputs.actuals) == 6
    assert [a.load_kwh for a in inputs.actuals] == LOAD


def test_previous_day_soc_gives_the_start_and_first_throughput() -> None:
    inputs = build_day_inputs(_record(), _prices(), 2.0, 25.0, TZ)
    assert inputs.run.soc_start_kwh == pytest.approx(0.5)
    assert inputs.run.flows[0].throughput_dc_kwh == pytest.approx(0.5)


@pytest.mark.parametrize(
    "gap",
    [
        {"measured_kwh": None},
        {"pv_kwh": None},
        {"grid_import_kwh": None},
        {"grid_export_kwh": None},
        {"soc_percent": None},
    ],
)
def test_a_gap_in_any_array_skips_the_day(gap) -> None:
    assert build_day_inputs(_record({3: gap}), _prices(), 2.0, None, TZ) is None


def test_a_missing_price_skips_the_day() -> None:
    assert build_day_inputs(_record(), _prices(skip=2), 2.0, None, TZ) is None


def test_known_fixture_loses_a_quarter_euro_near_upper_bound() -> None:
    # The realised run holds the battery and buys every load kWh. Perfect
    # foresight (export price 0, end SoC >= 1.0, 2 kW) refills 1.0 kWh at 0.10
    # in quarters 1-2 and discharges it into the 0.30 loads of quarters 3-4
    # (saves 1.0 * 0.20), and refills 0.5 kWh at 0.10 in quarter 5 for the 0.20
    # load of quarter 6 (saves 0.5 * 0.10 = 0.05): 0.25 EUR in total.
    actuals = build_day_inputs(_record(), _prices(), 2.0, None, TZ)
    report = missed_value(actuals.run, actuals.actuals, MAKE, 0.0, 0.0, False)
    assert report.lost_eur == pytest.approx(0.25, abs=0.01)
    assert report.bound_label == "near-upper-bound"


def test_problem_floor_and_window() -> None:
    actuals = [StepActual(datetime(2026, 1, 1, tzinfo=UTC), 0.1, 0.0, 0.2, 0.0)] * 4
    batt = replace(BATT, min_soc_frac=0.1, max_soc_frac=0.9)
    make = partial(build_missed_problem, battery=batt, inverter=INV, max_export_kw=3.0)
    problem = make(actuals, 5.0, 0.0)  # soc0 above the window, floor below it
    assert problem.steps == 4 and problem.step_h == 0.25
    assert problem.soc0_kwh == pytest.approx(1.8)
    assert problem.max_export_kw == 3.0
    bp = problem.terminal.breakpoints_kwh[0]
    assert 0 < bp < batt.usable_kwh
    assert problem.terminal.slopes_eur_kwh == (10.0, 0.0)
    assert problem.inverter.curtail_supported is False
    assert make(actuals, 1.0, 1.0, True).inverter.curtail_supported is True


def _interval(start, imp, exp):
    return SimpleNamespace(
        start_utc=start, import_price_eur_kwh=imp, export_price_eur_kwh=exp
    )


def test_price_capture_needs_both_prices_and_caps_days() -> None:
    store = {}
    t = datetime(2026, 6, 1, 10, tzinfo=UTC)
    forecast = SimpleNamespace(
        intervals=[
            _interval(t, 0.3, 0.1),
            _interval(t + timedelta(minutes=15), 0.3, None),
        ]
    )
    capture_day_prices(store, {DAY: forecast}, TZ)
    assert store == {DAY: {t: (0.3, 0.1)}}
    for d in range(1, 6):
        start = t + timedelta(days=d)
        capture_day_prices(
            store, {DAY: SimpleNamespace(intervals=[_interval(start, 0.2, 0.0)])}, TZ
        )
    assert len(store) == PRICE_CAPTURE_DAYS
    assert DAY not in store


def test_strategy_run_type_is_used() -> None:
    inputs = build_day_inputs(_record(), _prices(), 2.0, None, TZ)
    assert isinstance(inputs.run, StrategyRun)


def test_a_half_known_price_skips_the_day() -> None:
    prices = _prices()
    start = interval_start_utc(DAY, 2, TZ)
    prices[start] = (prices[start][0], None)
    assert build_day_inputs(_record(), prices, 2.0, None, TZ) is None


def test_missed_problem_clamps_export_above_import() -> None:
    t = datetime(2026, 1, 1, tzinfo=UTC)
    actuals = [
        StepActual(t, 0.1, 0.0, 0.2, 0.0),
        StepActual(t, 0.1, 0.0, 0.10, 0.12),
    ]
    problem = MAKE(actuals, 2.0, 1.0)
    assert problem.export_price[1] == 0.10
    assert problem.export_price[0] == 0.0


def _day96(missing: set[int]) -> tuple[DayRecord, dict]:
    record = DayRecord(day=DAY, tz_key=str(TZ), interval_count=96)
    prices = {}
    for i in range(96):
        gap = i in missing
        record.record_interval(
            i,
            measured_kwh=None if gap else 0.1,
            ev_kwh=None,
            ev_expected=False,
            soc_percent=50.0,
            pv_kwh=0.0,
            grid_import_kwh=0.1,
            grid_export_kwh=0.0,
        )
        prices[interval_start_utc(DAY, i, TZ)] = (0.2, 0.0)
    return record, prices


def test_one_missing_quarter_is_a_partial_day_of_95() -> None:
    record, prices = _day96({10})
    assert build_day_inputs(record, prices, 2.0, None, TZ) is None
    inputs = build_day_inputs(
        record, prices, 2.0, None, TZ, MIN_HINDSIGHT_COVERAGE_QUARTERS
    )
    assert inputs is not None and inputs.coverage_quarters == 95
    assert len(inputs.actuals) == len(inputs.run.flows) == 95
    assert interval_start_utc(DAY, 10, TZ) not in [a.start for a in inputs.actuals]
    assert inputs.run.flows[10].throughput_dc_kwh == 0.0  # SoC carried across


def test_fewer_than_the_minimum_quarters_stays_not_computed() -> None:
    record, prices = _day96(set(range(7)))  # 89 covered
    assert (
        build_day_inputs(record, prices, 2.0, None, TZ, MIN_HINDSIGHT_COVERAGE_QUARTERS)
        is None
    )
    record, prices = _day96(set(range(6)))  # 90 covered
    inputs = build_day_inputs(
        record, prices, 2.0, None, TZ, MIN_HINDSIGHT_COVERAGE_QUARTERS
    )
    assert inputs is not None and inputs.coverage_quarters == 90


def test_complete_day_has_full_coverage() -> None:
    record, prices = _day96(set())
    inputs = build_day_inputs(
        record, prices, 2.0, None, TZ, MIN_HINDSIGHT_COVERAGE_QUARTERS
    )
    assert inputs.coverage_quarters == 96
