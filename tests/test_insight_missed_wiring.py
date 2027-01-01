"""The day-close hook stores the missed-value report and runs it in the executor."""

from __future__ import annotations

import asyncio
import logging
import threading
from datetime import date, timedelta
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch
from zoneinfo import ZoneInfo

import pytest

pytest.importorskip("highspy")

from custom_components.alpha_ems_manager import diagnostics
from custom_components.alpha_ems_manager.const import (
    CONF_BATTERY_THROUGHPUT_COST_EUR_PER_KWH,
    CONF_REGRET_GAP_TOLERANT_ISSUED,
    CONF_REGRET_ISSUED_MIN_COVERAGE,
    clamp_regret_min_coverage,
)
from custom_components.alpha_ems_manager.ems.assets.battery import BatterySpec
from custom_components.alpha_ems_manager.ems.assets.pv import InverterSpec
from custom_components.alpha_ems_manager.ems.insight.missed import (
    CurtailValue,
    MissedReport,
)
from custom_components.alpha_ems_manager.ems.optimizer import Problem, solve_plan
from custom_components.alpha_ems_manager.ems_insight_inputs import PRICE_CAPTURE_DAYS
from custom_components.alpha_ems_manager.ems_runtime import finance_regime
from custom_components.alpha_ems_manager.ems_runtime import missed as missed_mod
from custom_components.alpha_ems_manager.storage import DayRecord, interval_start_utc

TZ = ZoneInfo("Europe/Amsterdam")
DAY = date(2026, 6, 1)
IMP = [0.10, 0.10, 0.30, 0.30, 0.10, 0.20]
LOAD = [0.5, 0.0, 0.5, 0.5, 0.0, 0.5]


class _Hass:
    """Runs executor jobs in a worker thread and records the job functions."""

    def __init__(self) -> None:
        self.jobs: list[Any] = []
        self.tasks: list[Any] = []

    async def async_add_executor_job(self, func: Any, *args: Any) -> Any:
        self.jobs.append(func)
        return await asyncio.get_running_loop().run_in_executor(None, func, *args)

    def async_create_task(self, coro: Any) -> Any:
        self.tasks.append(coro)
        return coro


def _record(**gap: Any) -> DayRecord:
    record = DayRecord(day=DAY, tz_key=str(TZ), interval_count=6)
    for i in range(6):
        values = {
            "measured_kwh": LOAD[i],
            "ev_kwh": None,
            "ev_expected": False,
            "soc_percent": 50.0,
            "pv_kwh": 0.0,
            "grid_import_kwh": LOAD[i],
            "grid_export_kwh": 0.0,
        }
        if i == 3:
            values.update(gap)
        record.record_interval(i, **values)
    return record


def _coord(record: DayRecord, *, export_price=0.0, skip=None, options=None) -> Any:
    prices = {
        interval_start_utc(DAY, i, TZ): (IMP[i], export_price)
        for i in range(6)
        if i != skip
    }
    return SimpleNamespace(
        hass=_Hass(),
        insight_reports={},
        _day_prices={DAY: prices},
        store=SimpleNamespace(days={DAY: record}),
        entry=SimpleNamespace(data={}, options=options or {}),
        config=SimpleNamespace(
            battery_capacity_kwh=2.0,
            battery_min_soc_percent=0.0,
            battery_max_charge_kw=2.0,
            battery_max_discharge_kw=2.0,
            battery_round_trip_efficiency_percent=100.0,
        ),
    )


def _run(coord: Any) -> None:
    asyncio.run(missed_mod.async_close_day(coord, DAY, TZ))


def test_day_close_stores_the_report_object_and_diagnostics_show_it() -> None:
    # The expected 0.25 EUR is the wear-free value. A stored 0.0 is inert now, so
    # the wear is made negligible with a derived value from a tiny investment.
    coord = _coord(
        _record(), options={"battery_investment_eur": 1e-6, "battery_subsidy_eur": 0.0}
    )
    coord.insight_reports["quality"] = sentinel = object()
    _run(coord)
    report = coord.insight_reports["missed"]
    assert isinstance(report, MissedReport)
    assert coord.insight_reports["quality"] is sentinel
    assert "curtailment" not in coord.insight_reports
    block = diagnostics._insight_report(coord)
    assert block["missed"]["lost_eur"] == pytest.approx(0.25, abs=0.01)
    assert block["missed"]["bound_label"] == "near-upper-bound"
    assert block["curtailment"] is None


def test_the_solve_goes_through_the_executor() -> None:
    coord = _coord(_record())
    _run(coord)
    assert coord.hass.jobs == [missed_mod.missed_value, missed_mod._regret_record]


def test_the_lp_solve_runs_off_the_event_loop() -> None:
    from custom_components.alpha_ems_manager.ems.insight import missed as core

    seen: list[threading.Thread] = []
    real = core.solve_plan

    def spy(problem: Any) -> Any:
        seen.append(threading.current_thread())
        return real(problem)

    coord = _coord(_record())
    with patch.object(core, "solve_plan", spy):
        _run(coord)
    assert seen and all(t is not threading.main_thread() for t in seen)


@pytest.mark.parametrize(
    "case",
    [
        {"export_price": None},  # never filled by the import price
        {"skip": 2},
    ],
)
def test_a_missing_price_keeps_the_previous_report(case: dict[str, Any]) -> None:
    coord = _coord(_record(), skip=case.get("skip"))
    if "export_price" in case:
        coord._day_prices[DAY] = {
            start: (imp, None) for start, (imp, _) in coord._day_prices[DAY].items()
        }
    previous = coord.insight_reports["missed"] = object()
    with patch.object(missed_mod, "missed_value") as spy:
        _run(coord)
    spy.assert_not_called()
    assert coord.insight_reports["missed"] is previous


@pytest.mark.parametrize(
    "gap",
    [
        {"measured_kwh": None},
        {"pv_kwh": None},
        {"grid_import_kwh": None},
        {"grid_export_kwh": None},
    ],
)
def test_a_gap_in_the_day_keeps_the_previous_report(gap: dict[str, Any]) -> None:
    coord = _coord(_record(**gap))
    previous = coord.insight_reports["missed"] = object()
    with patch.object(missed_mod, "missed_value") as spy:
        _run(coord)
    spy.assert_not_called()
    assert coord.insight_reports["missed"] is previous


def test_a_raising_solve_warns_and_keeps_the_previous_report(
    caplog: pytest.LogCaptureFixture,
) -> None:
    coord = _coord(_record())
    previous = coord.insight_reports["missed"] = object()
    with (
        patch.object(missed_mod, "missed_value", side_effect=ValueError("boom")),
        caplog.at_level(logging.WARNING),
    ):
        _run(coord)
    assert coord.insight_reports["missed"] is previous
    assert any(r.levelno == logging.WARNING for r in caplog.records)


def test_curtailment_only_with_the_option_and_via_the_executor() -> None:
    coord = _coord(_record(), options={"pv_curtail_supported": True})
    _run(coord)
    assert coord.hass.jobs == [
        missed_mod.missed_value,
        missed_mod._regret_record,
        missed_mod.curtailment_value,
    ]
    value = coord.insight_reports["curtailment"]
    assert isinstance(value, CurtailValue) and value.executable is False
    block = diagnostics._insight_report(coord)
    assert block["curtailment"]["executable"] is False


def test_a_failing_curtailment_keeps_missed_and_the_previous_value(
    caplog: pytest.LogCaptureFixture,
) -> None:
    coord = _coord(_record(), options={"pv_curtail_supported": True})
    previous = coord.insight_reports["curtailment"] = object()
    with (
        patch.object(missed_mod, "curtailment_value", side_effect=ValueError("x")),
        caplog.at_level(logging.WARNING),
    ):
        _run(coord)
    assert isinstance(coord.insight_reports["missed"], MissedReport)
    assert coord.insight_reports["curtailment"] is previous
    assert any(r.levelno == logging.WARNING for r in caplog.records)


def test_on_day_close_schedules_a_task_and_never_raises() -> None:
    coord = _coord(_record())
    missed_mod.on_day_close(coord, DAY, TZ)
    assert len(coord.hass.tasks) == 1
    coord.hass.tasks[0].close()
    coord.hass = None  # no scheduler: swallowed
    missed_mod.on_day_close(coord, DAY, TZ)


def test_price_capture_cap_constant() -> None:
    assert PRICE_CAPTURE_DAYS == 3


class _Evidence:
    def __init__(self, days: dict[str, dict[str, Any]] | None = None) -> None:
        self.days = days or {}

    def get_day(self, day: str) -> dict[str, Any] | None:
        return self.days.get(day)

    def merge_section(self, day: str, section: str, payload: dict[str, Any]) -> bool:
        self.days.setdefault(day, {})[section] = payload
        return True


def _plans(values: list[float | None]) -> dict[str, Any]:
    quarters = {}
    for i, v in enumerate(values):
        key = interval_start_utc(DAY, i, TZ).astimezone(TZ).strftime("%H:%M")
        if v is not None:
            quarters[key] = {"planned_battery_kwh": {"value": v, "label": "model"}}
    return {"quarters": quarters}


def test_day_close_stores_the_regret_ladder_from_the_issued_plans() -> None:
    coord = _coord(_record(), options={CONF_BATTERY_THROUGHPUT_COST_EUR_PER_KWH: 0.0})
    coord.evidence_store = _Evidence({DAY.isoformat(): {"plans": _plans([0.0] * 6)}})
    _run(coord)
    regret = coord.evidence_store.days[DAY.isoformat()]["regret"]
    assert regret["split"] == "computed"
    total = sum(c["value"] for c in regret["components"].values())
    assert total == pytest.approx(regret["regret_eur"]["value"], abs=1e-5)
    evaluation = coord.evidence_store.days[DAY.isoformat()]["evaluation"]
    assert regret["regret_eur"]["value"] == pytest.approx(
        evaluation["regret_eur"]["value"], abs=1e-5
    )
    assert len(regret["quarters"]) == 6


def test_day_close_without_issued_plans_marks_the_split_unavailable() -> None:
    coord = _coord(_record())
    coord.evidence_store = _Evidence()
    _run(coord)
    days = coord.evidence_store.days[DAY.isoformat()]
    regret = days["regret"]
    assert regret["split"] == "unavailable"
    assert regret["failed_step"] == "issued"
    assert regret["failure_reasons"]["issued"] == "no_issued_plan"
    assert "value" in regret["regret_eur"]
    assert "value" in days["evaluation"]["realised_cost_eur"]


_ZERO_WEAR = {CONF_BATTERY_THROUGHPUT_COST_EUR_PER_KWH: 0.0}


def _gap_close(values: list[float | None], **options: Any) -> dict[str, Any]:
    coord = _coord(_record(), options={**_ZERO_WEAR, **options})
    coord.evidence_store = _Evidence({DAY.isoformat(): {"plans": _plans(values)}})
    _run(coord)
    return coord.evidence_store.days[DAY.isoformat()]["regret"]


_GAP = [0.0, 0.0, None, 0.0, 0.0, 0.0]  # 5 of 6 quarters = 0.833


def test_gap_off_by_default_keeps_no_issued_plan_and_adds_no_keys() -> None:
    regret = _gap_close(_GAP)
    assert regret["split"] == "unavailable"
    assert regret["failure_reasons"]["issued"] == "no_issued_plan"
    assert "issued_coverage" not in regret
    assert "issued_filled_quarters" not in regret
    off = _gap_close(_GAP, **{CONF_REGRET_GAP_TOLERANT_ISSUED: False})
    assert off == regret


def test_gap_on_computes_the_split_and_the_planned_cost() -> None:
    regret = _gap_close(_GAP, **{CONF_REGRET_GAP_TOLERANT_ISSUED: True})
    assert regret["split"] == "computed"
    assert regret["steps"]["issued"]["label"] != "not computed"
    assert isinstance(regret["steps"]["issued"]["value"], float)
    assert regret["issued_filled_quarters"] == 1
    assert regret["issued_coverage"] == pytest.approx(5 / 6, abs=1e-3)
    full = _gap_close([0.0] * 6)
    assert regret["steps"]["issued"]["value"] == full["steps"]["issued"]["value"]


def test_gap_on_below_the_minimum_reports_the_reason_and_counts() -> None:
    regret = _gap_close(
        [0.0, 0.0, None, None, 0.0, 0.0],
        **{CONF_REGRET_GAP_TOLERANT_ISSUED: True},
    )
    assert regret["split"] == "unavailable"
    assert regret["failure_reasons"]["issued"] == "issued_coverage_below_min"
    assert regret["issued_filled_quarters"] == 2
    assert regret["issued_coverage"] == pytest.approx(4 / 6, abs=1e-3)
    lowered = _gap_close(
        [0.0, 0.0, None, None, 0.0, 0.0],
        **{CONF_REGRET_GAP_TOLERANT_ISSUED: True, CONF_REGRET_ISSUED_MIN_COVERAGE: 0.5},
    )
    assert lowered["split"] == "computed"


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("x", 0.8),
        (None, 0.8),
        (float("nan"), 0.8),
        (float("inf"), 0.8),
        (0.1, 0.5),
        (7, 1.0),
        (0.9, 0.9),
    ],
)
def test_min_coverage_falls_back_or_clamps(raw: Any, expected: float) -> None:
    assert clamp_regret_min_coverage(raw) == expected


def test_invalid_stored_coverage_uses_the_default_in_the_close() -> None:
    # 4 of 6 = 0.667 < the 0.8 default that a non-numeric value falls back to.
    regret = _gap_close(
        [0.0, 0.0, None, None, 0.0, 0.0],
        **{CONF_REGRET_GAP_TOLERANT_ISSUED: True, CONF_REGRET_ISSUED_MIN_COVERAGE: "x"},
    )
    assert regret["failure_reasons"]["issued"] == "issued_coverage_below_min"


def _night_problem() -> Problem:
    n = 8
    return Problem(
        steps=n,
        step_h=0.25,
        import_price=[0.10] * 4 + [0.40] * 4,
        export_price=[0.05] * n,
        load_kwh=[0.5] * n,
        pv_kwh=[0.0] * n,
        battery=BatterySpec(capacity_kwh=10.0, min_soc_frac=0.1, max_soc_frac=0.95),
        inverter=InverterSpec(max_ac_kw=5.0, curtail_supported=False),
        soc0_kwh=3.0,
    )


def _rows(plan: Any) -> list[tuple[float, float, float]]:
    return [(s.charge_ac_kwh, s.discharge_ac_kwh, s.soc_kwh) for s in plan.steps]


def test_default_off_keeps_battery_plan_and_reserve() -> None:
    """The retrospective close never feeds the executed plan: rows and reserve equal."""
    problem = _night_problem()
    before = solve_plan(problem)
    reserve_before = problem.battery.min_soc_frac
    inputs_before = (
        list(problem.import_price),
        list(problem.load_kwh),
        problem.soc0_kwh,
    )
    assert any(c > 0 for c, _, _ in _rows(before))  # a real, non-trivial plan
    _gap_close(_GAP)  # default off, same fixture family
    _gap_close(_GAP, **{CONF_REGRET_GAP_TOLERANT_ISSUED: True})
    after = solve_plan(problem)
    assert _rows(after) == _rows(before)
    assert after.end_soc_kwh == before.end_soc_kwh
    assert problem.battery.min_soc_frac == reserve_before
    assert (list(problem.import_price), list(problem.load_kwh), problem.soc0_kwh) == (
        inputs_before
    )


def test_a_current_reserve_adds_a_constrained_hindsight_solve() -> None:
    coord = _coord(_record())
    coord.evidence_store = _Evidence({DAY.isoformat(): {"plans": _plans([0.0] * 6)}})
    coord._reserve_percent_now = lambda: 60.0
    _run(coord)
    regret = coord.evidence_store.days[DAY.isoformat()]["regret"]
    assert regret["steps"]["constrained"]["label"] != "not computed"
    assert regret["components"]["model_threshold"]["value"] >= -1e-6


def test_day_close_stores_findings_built_from_the_stored_regret() -> None:
    from custom_components.alpha_ems_manager.ems.insight.findings import (
        SECTION_FINDINGS,
        build_findings,
    )

    coord = _coord(_record(), options={CONF_BATTERY_THROUGHPUT_COST_EUR_PER_KWH: 0.0})
    coord.evidence_store = _Evidence({DAY.isoformat(): {"plans": _plans([0.0] * 6)}})
    _run(coord)
    day = coord.evidence_store.days[DAY.isoformat()]
    assert SECTION_FINDINGS in day
    assert day[SECTION_FINDINGS] == build_findings(day["regret"])
    assert set(day[SECTION_FINDINGS]) == {"day", "quarters"}


def test_day_close_without_issued_plans_stores_findings_not_computed() -> None:
    coord = _coord(_record())
    coord.evidence_store = _Evidence()
    _run(coord)
    findings = coord.evidence_store.days[DAY.isoformat()]["findings"]
    assert findings["quarters"] == {
        "label": "not computed",
        "reason": "split_unavailable:issued",
    }


def test_a_failing_findings_build_is_swallowed_and_keeps_regret() -> None:
    coord = _coord(_record())
    coord.evidence_store = _Evidence()
    with patch.object(missed_mod, "build_findings", side_effect=RuntimeError("x")):
        _run(coord)
    days = coord.evidence_store.days[DAY.isoformat()]
    assert "findings" not in days and "regret" in days and "evaluation" in days


def _captured_wear(coord: Any) -> float:
    seen: list[float] = []
    real = missed_mod.wear_for_battery

    def spy(snapshot: Any, battery: Any) -> Any:
        resolved = real(snapshot, battery)
        seen.append(resolved.eur_per_dc_kwh)
        return resolved

    with patch.object(missed_mod, "wear_for_battery", spy):
        _run(coord)
    assert seen
    return seen[0]


def test_day_close_uses_the_planner_wear_with_the_capacity_raise() -> None:
    from custom_components.alpha_ems_manager.ems.insight.capacity_trend import (
        CapacityTrendState,
    )
    from custom_components.alpha_ems_manager.ems_bridge import resolved_wear_dc

    trend = CapacityTrendState()
    trend.factor, trend.status = 1.5, "raising"
    trend.evidence_day = date.today().isoformat()
    options = {"battery_investment_eur": 10000.0, "battery_subsidy_eur": 0.0}
    plain = _coord(_record(), options=options)
    raised = _coord(_record(), options=options)
    raised.capacity_trend = trend
    # Derived on the usable window (10 % floor planned as its rounded write
    # floor of 11 %, 100 % ceiling).
    # No cycles estimate: the prior of 365 cycles per year (factor 0.5475).
    derived = 10000.0 / (10000 * 2.0 * 0.89) * (365 / (10000 / 15))
    assert _captured_wear(plain) == pytest.approx(derived)
    assert _captured_wear(raised) == pytest.approx(derived * 1.5)
    assert _captured_wear(raised) == pytest.approx(
        resolved_wear_dc(raised).eur_per_dc_kwh
    )
    # an override wins over the raise, on the same path (efficiency 100 %: eta 1)
    over = _coord(_record(), options={CONF_BATTERY_THROUGHPUT_COST_EUR_PER_KWH: 1.0})
    over.capacity_trend = trend
    assert _captured_wear(over) == pytest.approx(1.0 * 2.0)


def test_day_close_uses_the_learned_usage_ratio_like_the_other_readers() -> None:
    from custom_components.alpha_ems_manager.ems_bridge import resolved_wear_dc

    days = {
        f"2026-01-{i + 1:02d}": {"step_quarters": 96, "throughput_kwh": 3.0}
        for i in range(40)
    }
    options = {"battery_investment_eur": 10000.0, "battery_subsidy_eur": 0.0}
    plain = _coord(_record(), options=options)
    used = _coord(_record(), options=options)
    used.wear_exposure = SimpleNamespace(days=days)
    assert resolved_wear_dc(used).inputs["cpy_est"] is not None
    assert _captured_wear(used) == pytest.approx(resolved_wear_dc(used).eur_per_dc_kwh)
    assert _captured_wear(used) < _captured_wear(plain)


def _finance_coord(evidence: Any = None) -> Any:
    from custom_components.alpha_ems_manager.ems.insight import day_history
    from custom_components.alpha_ems_manager.ems_finance_day_store import (
        FinanceDayStore,
    )

    coord = _coord(_record(), options={CONF_BATTERY_THROUGHPUT_COST_EUR_PER_KWH: 0.0})
    coord.evidence_store = evidence or _Evidence()
    store = FinanceDayStore.__new__(FinanceDayStore)
    store._days = {}
    store._dirty = False
    store._read_only = False
    store._ignored = 0
    store._store = SimpleNamespace(async_delay_save=lambda *a, **k: None)
    store.put_row(
        DAY.isoformat(),
        day_history.encode_row(
            day_history.build_day_row(DAY, "v", None, 1.0, "", 1.0, 0.1, 0.5)
        ),
    )
    coord.finance_day_store = store
    return coord


def test_day_close_completes_the_sealed_finance_row() -> None:
    coord = _finance_coord()
    assert coord.finance_day_store.get_row(DAY.isoformat())["missed_eur"] is None
    _run(coord)
    row = coord.finance_day_store.get_row(DAY.isoformat())
    evaluation = coord.evidence_store.days[DAY.isoformat()]["evaluation"]
    assert row["actual_net_cost_eur"] == pytest.approx(
        evaluation["realised_cost_eur"]["value"]
    )
    assert row["missed_eur"] is not None
    assert "missed_eur" not in row["reasons"]


def test_a_not_computed_evaluation_leaves_the_finance_row_open() -> None:
    coord = _finance_coord()
    coord.config.battery_capacity_kwh = None
    _run(coord)
    row = coord.finance_day_store.get_row(DAY.isoformat())
    assert row["actual_net_cost_eur"] is None
    assert row["reasons"]["actual_net_cost_eur"] == "no_evaluation"


def test_startup_completes_open_rows_and_never_raises() -> None:
    from custom_components.alpha_ems_manager.ems.insight.daily_evaluation import (
        SECTION_EVALUATION,
    )

    coord = _finance_coord()
    _run(coord)  # stores the evaluation and completes the row
    evaluation = coord.evidence_store.days[DAY.isoformat()][SECTION_EVALUATION]
    fresh = _finance_coord(
        _Evidence({DAY.isoformat(): {SECTION_EVALUATION: evaluation}})
    )
    assert missed_mod.complete_open_finance_rows(fresh) == 1
    assert fresh.finance_day_store.get_row(DAY.isoformat())["missed_eur"] is not None
    assert missed_mod.complete_open_finance_rows(fresh) == 0

    class _Broken:
        def rows(self) -> list[Any]:
            raise RuntimeError("boom")

    assert (
        missed_mod.complete_open_finance_rows(
            SimpleNamespace(finance_day_store=_Broken())
        )
        == 0
    )


class _SectionStore:
    def __init__(self) -> None:
        self.sections: dict[tuple[str, str], dict[str, Any]] = {}

    def merge_section(self, day: str, section: str, record: dict[str, Any]) -> None:
        self.sections[(day, section)] = record


def _day96(covered: int) -> tuple[DayRecord, dict]:
    record = DayRecord(day=DAY, tz_key=str(TZ), interval_count=96)
    for i in range(96):
        record.record_interval(
            i,
            measured_kwh=0.1,
            ev_kwh=None,
            ev_expected=False,
            soc_percent=50.0,
            pv_kwh=0.0,
            grid_import_kwh=0.1,
            grid_export_kwh=0.0,
        )
    prices = {interval_start_utc(DAY, i, TZ): (0.2, 0.1) for i in range(covered)}
    return record, prices


def _evaluation(coord: Any) -> dict[str, Any]:
    return coord.evidence_store.sections[(DAY.isoformat(), "evaluation")]


def test_incomplete_inputs_record_the_covered_quarter_count() -> None:
    record, prices = _day96(89)
    coord = _coord(record)
    coord._day_prices = {DAY: prices}
    coord.evidence_store = _SectionStore()
    _run(coord)
    stored = _evaluation(coord)
    assert stored["realised_cost_eur"]["reason"] == "incomplete_inputs"
    assert stored["coverage_quarters"] == 89
    assert stored["min_coverage_quarters"] == 90


def test_no_prices_carries_no_count_keys() -> None:
    record, _ = _day96(0)
    coord = _coord(record)
    coord._day_prices = {DAY: {}}
    coord.evidence_store = _SectionStore()
    _run(coord)
    stored = _evaluation(coord)
    assert stored["realised_cost_eur"]["reason"] == "no_prices"
    assert "coverage_quarters" not in stored
    assert "min_coverage_quarters" not in stored


def test_no_battery_capacity_carries_no_count_keys() -> None:
    record, prices = _day96(89)
    coord = _coord(record)
    coord._day_prices = {DAY: prices}
    coord.config.battery_capacity_kwh = None
    coord.evidence_store = _SectionStore()
    _run(coord)
    stored = _evaluation(coord)
    assert stored["realised_cost_eur"]["reason"] == "no_battery_capacity"
    assert "coverage_quarters" not in stored
    assert "min_coverage_quarters" not in stored


def _spy_inputs(coord: Any) -> dict[str, Any]:
    """Run the close and return the prices ``build_day_inputs`` received."""
    seen: dict[str, Any] = {}
    real = missed_mod.build_day_inputs

    def spy(record: Any, prices: Any, *args: Any) -> Any:
        seen["prices"] = dict(prices)
        return real(record, prices, *args)

    with patch.object(missed_mod, "build_day_inputs", spy):
        _run(coord)
    return seen


def _with_resolved(coord: Any, buy: list[Any], sell: list[Any]) -> None:
    coord._prices_for_day = lambda day, count: (buy, sell, "live_forecast")


def test_the_evaluation_uses_the_prices_of_the_realised_window() -> None:
    """AC-2: a half-day capture with other values changes nothing."""
    coord = _finance_coord()
    buy = [0.11, 0.12, 0.13, 0.14, 0.15, 0.16]
    sell = [0.01] * 6
    _with_resolved(coord, buy, sell)
    coord._day_prices[DAY] = {
        interval_start_utc(DAY, i, TZ): (9.0, 9.0) for i in range(3)
    }
    seen = _spy_inputs(coord)
    assert seen["prices"] == {
        interval_start_utc(DAY, i, TZ): (buy[i], sell[i]) for i in range(6)
    }
    row = coord.finance_day_store.get_row(DAY.isoformat())
    assert row["price_source"] == "live_forecast"
    assert (row["priced_quarters"], row["expected_quarters"]) == (6, 6)
    assert "priced_quarters" not in row["reasons"]


def test_a_quarter_without_both_prices_is_not_priced_and_marks_partial() -> None:
    coord = _finance_coord()
    _with_resolved(coord, [0.1, None, 0.1, 0.1, 0.1, 0.1], [0.0] * 6)
    _run(coord)
    row = coord.finance_day_store.get_row(DAY.isoformat())
    assert (row["priced_quarters"], row["expected_quarters"]) == (5, 6)
    assert row["reasons"]["priced_quarters"] == "partial_coverage"


def test_fallback_prices_the_day_from_the_capture_alone() -> None:
    """AC-3: no resolved prices -> the capture, never a union with stored rows."""
    coord = _finance_coord()
    coord._prices_for_day = lambda day, count: None
    stored = [(interval_start_utc(DAY, i, TZ), 0.1, 7.0, 7.0) for i in range(6)]
    coord.display_price_rows = lambda: stored
    capture = {interval_start_utc(DAY, i, TZ): (IMP[i], 0.0) for i in range(3)}
    coord._day_prices[DAY] = capture
    seen = _spy_inputs(coord)
    assert seen["prices"] == capture
    row = coord.finance_day_store.get_row(DAY.isoformat())
    assert row["price_source"] == "capture"
    assert row["priced_quarters"] == 3
    assert row["reasons"]["priced_quarters"] == "partial_coverage"


def test_fallback_without_a_capture_uses_the_stored_quarters_alone() -> None:
    coord = _finance_coord()
    coord._prices_for_day = lambda day, count: None
    coord._day_prices[DAY] = {}
    stored = [
        (interval_start_utc(DAY, i, TZ), 0.1, 0.2 + i / 100, 0.0) for i in range(6)
    ]
    coord.display_price_rows = lambda: stored
    seen = _spy_inputs(coord)
    assert seen["prices"] == {s: (imp, exp) for s, _m, imp, exp in stored}
    row = coord.finance_day_store.get_row(DAY.isoformat())
    assert row["price_source"] == "stored_quarters"
    assert row["priced_quarters"] == 6


def test_the_row_stores_the_tariff_identifier_only() -> None:
    from custom_components.alpha_ems_manager.const import (
        CONF_CONTRACT_ID,
        CONF_SUPPLIER_ID,
    )

    coord = _finance_coord()
    coord.entry.options = {CONF_SUPPLIER_ID: "sup", CONF_CONTRACT_ID: "con"}
    _run(coord)
    assert coord.finance_day_store.get_row(DAY.isoformat())["tariff"] == "sup:con"
    other = _finance_coord()
    _run(other)
    assert other.finance_day_store.get_row(DAY.isoformat())["tariff"] is None


def test_a_not_computed_day_still_records_its_coverage() -> None:
    coord = _finance_coord()
    coord.config.battery_capacity_kwh = None
    _run(coord)
    row = coord.finance_day_store.get_row(DAY.isoformat())
    assert row["priced_quarters"] == 6 and row["price_source"] == "capture"


def test_coverage_survives_a_close_that_comes_before_the_seal() -> None:
    """The normal order: the day closes first, the finance row is sealed later."""
    from custom_components.alpha_ems_manager.const import (
        CONF_CONTRACT_ID,
        CONF_SUPPLIER_ID,
    )
    from custom_components.alpha_ems_manager.coordinator import AlphaEmsCoordinator

    coord = _finance_coord()
    coord.entry.options = {CONF_SUPPLIER_ID: "sup", CONF_CONTRACT_ID: "con"}
    iso = DAY.isoformat()
    del coord.finance_day_store._days[iso]  # no row yet at close
    coord._prices_for_day = lambda day, count: (
        [0.1, None, 0.1, 0.1, 0.1, 0.1],
        [0.0] * 6,
        "live_forecast",
    )
    _run(coord)
    assert coord.finance_day_store.get_row(iso) is None

    coord._no_battery_cost = lambda r, d, lim: (1.0, "")

    coord._no_solar_no_battery_cost = lambda r, d, lim: (None, "no_prices")
    coord._conversion_loss = lambda r, d, lim: (None, None)
    coord._day_realized_window = lambda *a, **k: None
    coord.ems_shadow = SimpleNamespace(
        net_return=SimpleNamespace(sealed_days=lambda: ())
    )
    coord.integration_version = "9.9.9"
    AlphaEmsCoordinator._seal_finance_row(coord, DAY, coord.store.days[DAY], None)
    row = coord.finance_day_store.get_row(iso)
    assert row is not None
    assert (row["priced_quarters"], row["expected_quarters"]) == (5, 6)
    assert row["price_source"] == "live_forecast" and row["tariff"] == "sup:con"
    assert row["reasons"]["priced_quarters"] == "partial_coverage"


def _seed(coord: Any, days_back: int, missed: float | None) -> None:
    from custom_components.alpha_ems_manager.ems.insight import day_history

    day = DAY - timedelta(days=days_back)
    coord.finance_day_store.put_row(
        day.isoformat(),
        day_history.encode_row(
            day_history.FinanceDay(date=day.isoformat(), missed_eur=missed)
        ),
    )


def test_close_stores_the_rolling_missed_shadow_in_the_row() -> None:
    coord = _finance_coord()
    for back, value in ((1, 1.0), (6, 2.0), (7, 4.0), (40, 8.0)):
        _seed(coord, back, value)
    _seed(coord, 3, None)
    missed_mod.on_day_close(coord, DAY, TZ)
    asyncio.run(coord.hass.tasks[0])
    row = coord.finance_day_store.get_row(DAY.isoformat())
    own = row["missed_eur"]
    shadow = row["shadow_missed"]
    assert own is not None
    regime = "netting_2026"
    assert shadow["7d"][regime]["days"] == 3
    assert shadow["7d"][regime]["eur"] == pytest.approx(3.0 + own, abs=1e-3)
    assert shadow["30d"][regime]["days"] == 4
    assert shadow["30d"][regime]["eur"] == pytest.approx(7.0 + own, abs=1e-3)
    # Set once; a later completion does not rewrite it.
    _seed(coord, 2, 100.0)
    missed_mod.complete_finance_row(coord, DAY)
    assert coord.finance_day_store.get_row(DAY.isoformat())["shadow_missed"] == shadow


def test_shadow_is_stored_when_the_row_is_sealed_after_the_close() -> None:
    coord = _finance_coord()
    iso = DAY.isoformat()
    sealed = coord.finance_day_store._days.pop(iso)
    _run(coord)  # no row yet
    assert coord.finance_day_store.get_row(iso) is None
    coord.finance_day_store.put_row(iso, sealed)
    missed_mod.complete_finance_row(coord, iso)
    assert coord.finance_day_store.get_row(iso)["shadow_missed"]["7d"]


def _split_row(coord: Any) -> dict[str, Any]:
    return coord.finance_day_store.get_row(DAY.isoformat())


def test_close_stores_the_execution_planning_split_in_the_row() -> None:
    coord = _finance_coord(_Evidence({DAY.isoformat(): {"plans": _plans([0.0] * 6)}}))
    _run(coord)
    row = _split_row(coord)
    regret = coord.evidence_store.days[DAY.isoformat()]["regret"]
    comps = regret["components"]
    assert row["missed_execution_eur"] == comps["execution"]["value"]
    assert row["missed_planning_eur"] == (
        comps["forecast"]["value"] + comps["model_threshold"]["value"]
    )
    assert row["missed_forecast_eur"] == comps["forecast"]["value"]
    total = row["missed_execution_eur"] + row["missed_planning_eur"]
    assert total == pytest.approx(regret["regret_eur"]["value"], abs=1e-6)
    assert total == pytest.approx(row["missed_eur"], abs=0.01)
    assert "missed_execution_eur" not in row["reasons"]


def test_executed_as_planned_shows_zero_execution() -> None:
    # The fixture day executes no battery energy; a zero plan matches it.
    coord = _finance_coord(_Evidence({DAY.isoformat(): {"plans": _plans([0.0] * 6)}}))
    _run(coord)
    row = _split_row(coord)
    regret = coord.evidence_store.days[DAY.isoformat()]["regret"]
    assert row["missed_execution_eur"] == 0.0
    assert row["missed_planning_eur"] == pytest.approx(
        regret["regret_eur"]["value"], abs=1e-6
    )


def test_a_plan_that_differs_from_the_executed_energy_shows_in_execution() -> None:
    coord = _finance_coord(
        _Evidence({DAY.isoformat(): {"plans": _plans([5.0, -5.0, 5.0, 0.0, 0.0, 0.0])}})
    )
    _run(coord)
    row = _split_row(coord)
    regret = coord.evidence_store.days[DAY.isoformat()]["regret"]
    assert row["missed_execution_eur"] == pytest.approx(-0.349947, abs=1e-6)
    assert row["missed_execution_eur"] + row["missed_planning_eur"] == pytest.approx(
        regret["regret_eur"]["value"], abs=1e-6
    )


def test_a_day_without_stored_plans_leaves_the_split_open_with_the_reason() -> None:
    coord = _finance_coord()
    _run(coord)
    regret = coord.evidence_store.days[DAY.isoformat()]["regret"]
    assert regret["failed_step"] == "issued"
    row = _split_row(coord)
    assert row["missed_execution_eur"] is None
    assert row["missed_planning_eur"] is None
    assert row["missed_forecast_eur"] is None
    assert row["reasons"]["missed_forecast_eur"] == "no_issued_plan"
    assert row["reasons"]["missed_execution_eur"] == "no_issued_plan"
    assert row["reasons"]["missed_execution_eur"] == regret["failure_reasons"]["issued"]


def test_split_is_stored_when_the_row_is_sealed_after_the_close() -> None:
    coord = _finance_coord(_Evidence({DAY.isoformat(): {"plans": _plans([0.0] * 6)}}))
    iso = DAY.isoformat()
    sealed = coord.finance_day_store._days.pop(iso)
    _run(coord)
    assert coord.finance_day_store.get_row(iso) is None
    coord.finance_day_store.put_row(iso, sealed)
    assert missed_mod.apply_missed_split(coord, iso) is True
    assert _split_row(coord)["missed_execution_eur"] is not None
    # Set once, never rewritten.
    assert missed_mod.apply_missed_split(coord, iso) is False


def test_split_leaves_a_read_only_store_untouched() -> None:
    coord = _finance_coord(_Evidence({DAY.isoformat(): {"plans": _plans([0.0] * 6)}}))
    coord.finance_day_store._read_only = True
    _run(coord)
    row = _split_row(coord)
    assert row.get("missed_execution_eur") is None
    assert row.get("missed_planning_eur") is None


def test_resealing_a_row_whose_split_was_completed_is_not_refused() -> None:
    coord = _finance_coord()
    iso = DAY.isoformat()
    _run(coord)
    store = coord.finance_day_store
    completed = store.get_row(iso)
    assert completed["reasons"]["missed_execution_eur"] == "no_issued_plan"
    # The seal repeats the row as it was written, without the late fields.
    sealed = {**completed, "missed_execution_eur": None, "missed_planning_eur": None}
    sealed["shadow_missed"] = None
    sealed["reasons"] = {
        k: v for k, v in completed["reasons"].items() if k != "missed_execution_eur"
    }
    assert store.put_row(iso, sealed) is True
    assert store.ignored == 0


def test_seal_hook_stores_the_split_when_the_close_came_first() -> None:
    from custom_components.alpha_ems_manager.coordinator import AlphaEmsCoordinator

    coord = _finance_coord(_Evidence({DAY.isoformat(): {"plans": _plans([0.0] * 6)}}))
    iso = DAY.isoformat()
    del coord.finance_day_store._days[iso]
    _run(coord)
    coord._no_battery_cost = lambda r, d, lim: (1.0, "")
    coord._no_solar_no_battery_cost = lambda r, d, lim: (None, "no_prices")
    coord._conversion_loss = lambda r, d, lim: (None, None)
    coord._day_realized_window = lambda *a, **k: None
    coord.ems_shadow = SimpleNamespace(
        net_return=SimpleNamespace(sealed_days=lambda: ())
    )
    coord.integration_version = "9.9.9"
    AlphaEmsCoordinator._seal_finance_row(coord, DAY, coord.store.days[DAY], None)
    row = coord.finance_day_store.get_row(iso)
    assert row["missed_execution_eur"] == 0.0
    assert row["missed_planning_eur"] is not None


def test_split_fields_are_visible_in_the_diagnostics_finance_rows() -> None:
    from custom_components.alpha_ems_manager.diagnostics import _finance_days_block

    coord = _finance_coord(_Evidence({DAY.isoformat(): {"plans": _plans([0.0] * 6)}}))
    _run(coord)
    rows = _finance_days_block(coord)["rows"]
    row = next(r for r in rows if r["date"] == DAY.isoformat())
    assert row["missed_execution_eur"] == 0.0
    assert row["missed_planning_eur"] is not None


def _boundary_coord(values: dict[date, float]) -> Any:
    from custom_components.alpha_ems_manager.ems.insight import day_history

    coord = _finance_coord()
    coord.finance_day_store._days.clear()
    for day, value in values.items():
        coord.finance_day_store.put_row(
            day.isoformat(),
            day_history.encode_row(
                day_history.FinanceDay(date=day.isoformat(), missed_eur=value)
            ),
        )
    return coord


def test_year_boundary_rows_keep_their_own_regime_when_sealed_late() -> None:
    last, first = date(2026, 12, 31), date(2027, 1, 1)
    coord = _boundary_coord(
        {
            date(2026, 12, 25): 1.0,
            date(2026, 12, 29): 2.0,
            last: 4.0,
            first: 8.0,
        }
    )
    # The 1-1 row is processed first, the 31-12 row only afterwards (late seal).
    assert missed_mod.apply_shadow_missed(coord, first)
    assert missed_mod.apply_shadow_missed(coord, last)
    new = coord.finance_day_store.get_row(first.isoformat())["shadow_missed"]
    old = coord.finance_day_store.get_row(last.isoformat())["shadow_missed"]
    assert missed_mod._regime_of(last) == "netting_2026"
    assert missed_mod._regime_of(first) == "post_netting_2027"
    # 25-12 is 7 days before 1-1 (outside 7d) but 6 days before 31-12.
    assert new["7d"] == {
        "netting_2026": {"eur": 6.0, "days": 2},
        "post_netting_2027": {"eur": 8.0, "days": 1},
    }
    assert new["30d"] == {
        "netting_2026": {"eur": 7.0, "days": 3},
        "post_netting_2027": {"eur": 8.0, "days": 1},
    }
    # 31-12 window never sees the later 1-1 row.
    assert set(old["7d"]) == {"netting_2026"} == set(old["30d"])
    assert old["7d"]["netting_2026"] == {"eur": 7.0, "days": 3}
    assert old["30d"]["netting_2026"] == {"eur": 7.0, "days": 3}


def _plan_inputs_record() -> dict[str, Any]:
    start = interval_start_utc(DAY, 0, TZ)
    rows = [[0.5 + 0.1 * i, 0.0, 0.2 + 0.01 * i, 0.05, 0.0, 0.0, 1.0] for i in range(6)]
    return {"t": start.isoformat(), "rows": rows}


def _attribution_coord(plan_inputs: bool = True) -> Any:
    coord = _coord(_record(), options={CONF_BATTERY_THROUGHPUT_COST_EUR_PER_KWH: 0.0})
    day: dict[str, Any] = {"plans": _plans([0.5] * 6)}
    if plan_inputs:
        day["plan_inputs"] = {"records": [_plan_inputs_record()]}
    coord.evidence_store = _Evidence({DAY.isoformat(): day})
    return coord


def test_day_close_stores_attribution_summing_to_the_ladder_regret() -> None:
    coord = _attribution_coord()
    _run(coord)
    day = coord.evidence_store.days[DAY.isoformat()]
    attribution = day["attribution"]
    assert attribution["split"] == "computed"
    total = sum(c["value"] for c in attribution["categories"].values() if "value" in c)
    assert total == pytest.approx(day["regret"]["regret_eur"]["value"], abs=0.01)


def test_day_close_with_unavailable_ladder_stores_unavailable_attribution() -> None:
    coord = _coord(_record())
    coord.evidence_store = _Evidence()
    _run(coord)
    attribution = coord.evidence_store.days[DAY.isoformat()]["attribution"]
    assert attribution["split"] == "unavailable"
    assert attribution["reason"] == "no_issued_plan"
    assert attribution["categories"] == {}


def test_day_close_without_plan_inputs_marks_forecast_shares_unknown() -> None:
    coord = _attribution_coord(plan_inputs=False)
    _run(coord)
    attribution = coord.evidence_store.days[DAY.isoformat()]["attribution"]
    assert attribution["split"] == "computed"
    cats = attribution["categories"]
    for name in ("forecast_load", "forecast_pv", "price"):
        assert cats[name]["value"] == 0.0
    assert cats["unknown"]["reasons"] == {"missing_evidence": 6}


def test_a_failing_attribution_build_is_swallowed(
    caplog: pytest.LogCaptureFixture,
) -> None:
    coord = _attribution_coord()
    with (
        caplog.at_level("DEBUG"),
        patch.object(missed_mod, "build_attribution", side_effect=RuntimeError("x")),
    ):
        _run(coord)
    days = coord.evidence_store.days[DAY.isoformat()]
    assert "attribution" not in days
    assert "regret" in days and "findings" in days and "evaluation" in days
    assert "Attribution for" in caplog.text


# --- decision rows (O-0125 part 5) ---


def _decision_store() -> Any:
    from custom_components.alpha_ems_manager.ems_decision_day_store import (
        DecisionDayStore,
    )

    store = DecisionDayStore.__new__(DecisionDayStore)
    store._days = {}
    store._dirty = False
    store._read_only = False
    store._refused = 0
    store._store = SimpleNamespace(async_delay_save=lambda *a, **k: None)
    return store


def _decision_coord() -> Any:
    coord = _finance_coord(_Evidence({DAY.isoformat(): {"plans": _plans([0.0] * 6)}}))
    coord.decision_day_store = _decision_store()
    return coord


def test_day_close_writes_one_decision_row_with_the_stored_sources() -> None:
    coord = _decision_coord()
    _run(coord)
    row = coord.decision_day_store.get_row(DAY.isoformat())
    assert row is not None and row["date"] == DAY.isoformat()
    assert row["regret_categories"] is not None
    assert row["missed_eur"] is not None
    assert row["regime"] is not None


def test_a_missing_source_leaves_the_field_none_with_a_reason() -> None:
    coord = _decision_coord()
    _run(coord)
    row = coord.decision_day_store.get_row(DAY.isoformat())
    for name in ("load_forecast_bias_pct", "pv_forecast_wape_pct"):
        assert row[name] is None
        assert row["reasons"][name] == "no_source"
    assert row["minutes_below_reserve"] is None


def test_day_close_keeps_the_accumulated_minutes_below_reserve() -> None:
    coord = _decision_coord()
    coord.decision_day_store.add_minutes_below_reserve(DAY.isoformat(), 25.0)
    _run(coord)
    row = coord.decision_day_store.get_row(DAY.isoformat())
    assert row["minutes_below_reserve"] == 25.0
    assert "minutes_below_reserve" not in row["reasons"]


def test_closing_a_day_twice_keeps_one_row_and_filled_fields() -> None:
    coord = _decision_coord()
    _run(coord)
    store = coord.decision_day_store
    first = store.get_row(DAY.isoformat())
    store._days[DAY.isoformat()]["cycles"] = 7.5
    _run(coord)
    assert store.days() == [DAY.isoformat()]
    assert store.get_row(DAY.isoformat())["cycles"] == 7.5
    assert store.get_row(DAY.isoformat())["missed_eur"] == first["missed_eur"]


def test_late_completion_fills_only_none_fields() -> None:
    coord = _decision_coord()
    missed_mod.write_decision_row(coord, DAY)
    store = coord.decision_day_store
    assert store.get_row(DAY.isoformat())["missed_eur"] is None
    _run(coord)
    assert store.get_row(DAY.isoformat())["missed_eur"] is not None
    assert missed_mod.complete_open_finance_rows(coord) == 0
    store._days[DAY.isoformat()]["missed_eur"] = None
    missed_mod.complete_open_finance_rows(coord)
    assert store.get_row(DAY.isoformat())["missed_eur"] is not None


def test_a_failing_decision_row_build_is_logged_and_close_still_completes(
    caplog: pytest.LogCaptureFixture,
) -> None:
    coord = _decision_coord()
    with (
        patch.object(missed_mod, "build_decision_row", side_effect=RuntimeError("x")),
        caplog.at_level(logging.WARNING),
    ):
        _run(coord)
    assert coord.decision_day_store.days() == []
    assert "Decision row" in caplog.text
    assert coord.finance_day_store.get_row(DAY.isoformat())["missed_eur"] is not None


def test_the_close_path_writes_the_row_mutation_check() -> None:
    coord = _decision_coord()
    with patch.object(missed_mod, "write_decision_row") as write:
        _run(coord)
    write.assert_called_once()
    assert write.call_args.args[1] == DAY


def test_130_closed_days_keep_the_newest_120_and_diagnostics_show_90() -> None:
    from custom_components.alpha_ems_manager.diagnostics import _decision_days_block

    coord = _decision_coord()
    for i in range(130):
        missed_mod.write_decision_row(coord, DAY + timedelta(days=i))
    block = _decision_days_block(coord)
    assert block["rows_stored"] == 120
    assert len(block["rows"]) == 90
    assert block["rows"][-1]["date"] == (DAY + timedelta(days=129)).isoformat()


def _reseal_without_plan(coord: Any) -> None:
    from custom_components.alpha_ems_manager.ems.insight import day_history

    iso = DAY.isoformat()
    coord.finance_day_store._days.pop(iso)
    coord.finance_day_store.put_row(
        iso,
        day_history.encode_row(
            day_history.build_day_row(
                DAY,
                "v",
                None,
                1.0,
                "",
                None,
                0.1,
                0.5,
                plan_cost_reason="regret_not_stored",
            )
        ),
    )


def test_planned_cost_is_completed_when_the_regret_arrives_after_the_seal() -> None:
    coord = _finance_coord(_Evidence({DAY.isoformat(): {"plans": _plans([0.0] * 6)}}))
    _reseal_without_plan(coord)
    row = _split_row(coord)
    assert row["planned_net_cost_eur"] is None
    assert row["reasons"]["planned_net_cost_eur"] == "regret_not_stored"
    _run(coord)
    row = _split_row(coord)
    issued = coord.evidence_store.days[DAY.isoformat()]["regret"]["steps"]["issued"]
    assert row["planned_net_cost_eur"] == pytest.approx(issued["value"])
    assert "planned_net_cost_eur" not in row["reasons"]
    assert missed_mod.apply_planned_cost(coord, DAY.isoformat()) is False


def test_planned_cost_gets_the_stored_reason_when_no_plan_was_issued() -> None:
    coord = _finance_coord(_Evidence({DAY.isoformat(): {}}))
    _reseal_without_plan(coord)
    _run(coord)
    row = _split_row(coord)
    assert row["planned_net_cost_eur"] is None
    assert row["reasons"]["planned_net_cost_eur"] == "no_issued_plan"


def _planned_diag(coord: Any) -> dict[str, Any]:
    from custom_components.alpha_ems_manager.diagnostics import _finance_days_block

    block = _finance_days_block(coord)
    return block["planned_cost_by_day"][0], block["planned_cost_reason_counts"]


def test_planned_cost_diagnosis_issued_plan_present_shows_the_value() -> None:
    coord = _finance_coord(_Evidence({DAY.isoformat(): {"plans": _plans([0.0] * 6)}}))
    _reseal_without_plan(coord)
    day, counts = _planned_diag(coord)
    assert day["planned_cost_reason"] == "regret_not_stored"
    assert day["issued_plan"] == {
        "state": "present",
        "quarters": 6,
        "quarters_expected": 96,
        "quarters_missing": 90,
    }
    assert counts == {"regret_not_stored": 1}
    _run(coord)
    day, counts = _planned_diag(coord)
    assert day["planned_net_cost_eur"] is not None
    assert day["planned_cost_reason"] is None
    assert counts == {"has_value": 1}
    assert "planned_net_cost_eur" not in _split_row(coord)["reasons"]


def _gap_planned(values: list[float | None], on: bool) -> tuple[Any, Any, Any]:
    coord = _finance_coord(_Evidence({DAY.isoformat(): {"plans": _plans(values)}}))
    coord.entry.options[CONF_REGRET_GAP_TOLERANT_ISSUED] = on
    _reseal_without_plan(coord)
    _run(coord)
    day, counts = _planned_diag(coord)
    return coord, day, counts


def test_gap_tolerant_option_fills_planned_cost_and_shows_the_coverage() -> None:
    gap = [0.0, 0.0, None, 0.0, 0.0, 0.0]
    _, off_day, _ = _gap_planned(gap, False)
    assert off_day["planned_net_cost_eur"] is None
    assert off_day["planned_cost_reason"] == "no_issued_plan"
    assert off_day["issued_coverage"] is None
    _, day, counts = _gap_planned(gap, True)
    assert isinstance(day["planned_net_cost_eur"], float)
    assert day["issued_filled_quarters"] == 1
    assert day["issued_coverage"] == pytest.approx(5 / 6, abs=1e-3)
    assert counts == {"has_value": 1}


def test_gap_below_the_minimum_shows_the_reason_and_counts_in_diagnostics() -> None:
    _, day, counts = _gap_planned([0.0, 0.0, None, None, 0.0, 0.0], True)
    assert day["planned_net_cost_eur"] is None
    assert day["planned_cost_reason"] == "issued_coverage_below_min"
    assert day["issued_filled_quarters"] == 2
    assert day["issued_coverage"] == pytest.approx(4 / 6, abs=1e-3)
    assert counts == {"issued_coverage_below_min": 1}


def test_planned_cost_diagnosis_no_issued_plan_shows_the_stored_reason() -> None:
    coord = _finance_coord(_Evidence({DAY.isoformat(): {}}))
    _reseal_without_plan(coord)
    _run(coord)
    assert _split_row(coord)["reasons"]["planned_net_cost_eur"] == "no_issued_plan"
    day, counts = _planned_diag(coord)
    assert day["planned_net_cost_eur"] is None
    assert day["planned_cost_reason"] == "no_issued_plan"
    assert day["issued_plan"]["state"] == "no_plans_section"
    assert day["issued_plan"]["quarters_expected"] is None
    assert day["issued_plan"]["quarters_missing"] is None
    assert counts == {"no_issued_plan": 1}


def test_planned_cost_diagnosis_regret_exception_shows_the_type_name() -> None:
    coord = _finance_coord(_Evidence({DAY.isoformat(): {"plans": _plans([0.0] * 6)}}))
    _reseal_without_plan(coord)
    with patch.object(missed_mod, "replay_issued", side_effect=RuntimeError("boom")):
        _run(coord)
    assert _split_row(coord)["reasons"]["planned_net_cost_eur"] == "RuntimeError"
    day, counts = _planned_diag(coord)
    assert day["planned_net_cost_eur"] is None
    assert day["planned_cost_reason"] == "RuntimeError"
    assert day["issued_plan"]["state"] == "present"
    assert counts == {"RuntimeError": 1}


def test_planned_cost_diagnosis_does_not_change_the_stored_row() -> None:
    coord = _finance_coord(_Evidence({DAY.isoformat(): {}}))
    _reseal_without_plan(coord)
    before = repr(_split_row(coord))
    _planned_diag(coord)
    assert repr(_split_row(coord)) == before


def test_apply_regime_fills_once() -> None:
    coord = _finance_coord()
    store = coord.finance_day_store
    iso = DAY.isoformat()
    assert finance_regime.apply_regime(coord, iso) is True
    row = store.get_row(iso)
    assert row["regime"] == finance_regime.regime_of(DAY)
    assert row["data_source"] == "sealed"
    # A second call and a different stored value are not overwritten.
    assert finance_regime.apply_regime(coord, iso) is False
    store._days[iso]["regime"] = "custom"
    assert finance_regime.apply_regime(coord, iso) is False
    assert store.get_row(iso)["regime"] == "custom"
    assert finance_regime.regime_of(date(2026, 12, 31)) != missed_mod.regime_of(
        date(2027, 1, 1)
    )
    assert finance_regime.apply_regime(coord, "2020-01-01") is False  # unknown day


# --- planned-cost repair pass (option regret_gap_tolerant_issued) -----------

_REPAIR_GAP = [0.0, 0.0, None, 0.0, 0.0, 0.0]


def _repair_coord(values: list[float | None] = _REPAIR_GAP) -> Any:
    """A coordinator whose sealed row was closed with the option off."""
    coord = _finance_coord(_Evidence({DAY.isoformat(): {"plans": _plans(values)}}))
    coord.entry.options[CONF_REGRET_GAP_TOLERANT_ISSUED] = False
    _reseal_without_plan(coord)
    _run(coord)
    assert _split_row(coord)["reasons"]["planned_net_cost_eur"] == "no_issued_plan"
    return coord


def _repair(coord: Any) -> int:
    return asyncio.run(missed_mod.async_repair_planned_cost(coord, TZ))


def _snapshot(coord: Any) -> tuple[Any, Any]:
    import copy

    return (
        copy.deepcopy(coord.finance_day_store._days),
        copy.deepcopy(coord.evidence_store.days),
    )


def test_repair_off_leaves_rows_byte_identical() -> None:
    coord = _repair_coord()
    before = _snapshot(coord)
    assert _repair(coord) == 0
    assert _snapshot(coord) == before
    assert coord.hass.tasks == []


def test_repair_on_fills_a_no_issued_plan_row_and_keeps_the_first_reason() -> None:
    coord = _repair_coord()
    coord.entry.options[CONF_REGRET_GAP_TOLERANT_ISSUED] = True
    assert _repair(coord) == 1
    row = _split_row(coord)
    assert isinstance(row["planned_net_cost_eur"], float)
    assert "planned_net_cost_eur" not in row["reasons"]
    assert row["reasons"]["planned_net_cost_eur_previous"] == "no_issued_plan"
    day, counts = _planned_diag(coord)
    assert day["previous_reason"] == "no_issued_plan"
    assert day["missing_input"] is None
    assert counts == {"has_value": 1}


def test_repair_twice_is_idempotent() -> None:
    coord = _repair_coord()
    coord.entry.options[CONF_REGRET_GAP_TOLERANT_ISSUED] = True
    _repair(coord)
    after_first = _snapshot(coord)
    assert _repair(coord) == 0
    assert _snapshot(coord) == after_first


def test_repair_keeps_a_specific_reason_and_never_writes_zero() -> None:
    coord = _repair_coord([0.0, 0.0, None, None, 0.0, 0.0])
    coord.entry.options[CONF_REGRET_GAP_TOLERANT_ISSUED] = True
    assert _repair(coord) == 0
    row = _split_row(coord)
    assert row["planned_net_cost_eur"] is None
    assert row["reasons"]["planned_net_cost_eur"] == "issued_coverage_below_min"
    assert row["reasons"]["planned_net_cost_eur_previous"] == "no_issued_plan"
    again = _snapshot(coord)
    _repair(coord)
    assert _snapshot(coord) == again


def test_repair_does_not_duplicate_or_corrupt_sections() -> None:
    coord = _repair_coord()
    sections_before = set(coord.evidence_store.days[DAY.isoformat()])
    coord.entry.options[CONF_REGRET_GAP_TOLERANT_ISSUED] = True
    _repair(coord)
    assert list(coord.evidence_store.days) == [DAY.isoformat()]
    sections = coord.evidence_store.days[DAY.isoformat()]
    assert set(sections) == sections_before
    for name in ("regret", "evaluation", "plans"):
        assert isinstance(sections[name], dict) and sections[name]
    assert sections["regret"]["split"] == "computed"
    assert len(coord.finance_day_store.rows()) == 1


def test_repair_skips_days_without_a_record_and_caps_at_seven() -> None:
    coord = _repair_coord()
    coord.store.days.clear()
    assert missed_mod.repairable_planned_cost_days(coord) == []
    coord.store.days[DAY] = _record()
    assert missed_mod.repairable_planned_cost_days(coord) == [DAY]
    store = coord.finance_day_store
    for i in range(1, 10):
        d = DAY - timedelta(days=i)
        row = dict(store.get_row(DAY.isoformat()))
        row["date"] = d.isoformat()
        store._days[d.isoformat()] = row
        coord.store.days[d] = _record()
    days = missed_mod.repairable_planned_cost_days(coord)
    assert len(days) == 7 and days[-1] == DAY


def test_repair_runs_days_one_after_another_and_never_raises() -> None:
    coord = _repair_coord()
    coord.entry.options[CONF_REGRET_GAP_TOLERANT_ISSUED] = True
    store = coord.finance_day_store
    row = dict(store.get_row(DAY.isoformat()))
    row["date"] = (DAY - timedelta(days=1)).isoformat()
    store._days[row["date"]] = row
    coord.store.days[DAY - timedelta(days=1)] = _record()
    active = 0
    peak = 0
    order: list[date] = []

    async def fake_close(c: Any, day: date, tz: Any) -> None:
        nonlocal active, peak
        active += 1
        peak = max(peak, active)
        order.append(day)
        await asyncio.sleep(0)
        active -= 1
        if day == DAY:
            raise RuntimeError("boom")

    with patch.object(missed_mod, "async_close_day", fake_close):
        _repair(coord)
    assert order == [DAY - timedelta(days=1), DAY]
    assert peak == 1
    assert _repair(SimpleNamespace(entry=None)) == 0


def test_diagnosis_names_only_what_is_observed() -> None:
    from custom_components.alpha_ems_manager.diagnostics import (
        _missing_planned_cost_input as missing,
    )

    ev = _Evidence()
    assert missing(ev, "d") == "regret_record_absent"
    ev.days["d"] = {"regret": {"steps": {"issued": {"value": 1.0}}}}
    assert missing(ev, "d") == "row_not_completed"
    ev.days["d"] = {
        "regret": {
            "steps": {"issued": {"value": None}},
            "failure_reasons": {"issued": "no_issued_plan"},
        }
    }
    assert missing(ev, "d") == "issued_step_failed"
    ev.days["d"] = {"regret": {"steps": {}, "split": "unavailable"}}
    assert missing(ev, "d") == "split_not_computed"
    ev.days["d"] = {"regret": {"steps": {}, "split": "computed"}}
    assert missing(ev, "d") == "unknown"
    assert missing(SimpleNamespace(get_day=None), "d") == "unknown"


def test_planned_cost_diagnosis_entry_key_set_is_pinned() -> None:
    coord = _finance_coord(_Evidence({DAY.isoformat(): {"plans": _plans([0.0] * 6)}}))
    _reseal_without_plan(coord)
    day, _ = _planned_diag(coord)
    assert set(day) == {
        "day",
        "planned_net_cost_eur",
        "planned_cost_reason",
        "issued_plan",
        "issued_filled_quarters",
        "issued_coverage",
        "missing_input",
        "issued_failure_reason",
    }
    assert set(day["issued_plan"]) == {
        "state",
        "quarters",
        "quarters_expected",
        "quarters_missing",
    }
    assert day["missing_input"] == "regret_record_absent"
    assert day["issued_failure_reason"] is None


def _planned_execution_section() -> dict[str, Any]:
    from datetime import UTC, datetime

    t0 = datetime(2026, 3, 2, 0, 0, tzinfo=UTC)
    quarters = {}
    for i in range(4):
        slot = t0 + timedelta(minutes=15 * i)
        quarters[slot.strftime("%H:%M")] = {
            "quarter_start": slot.isoformat(),
            "planned_battery_kwh": {"value": -2.0, "label": "model"},
            "measured_battery_kwh": {"value": None},
            "soc_start_pct": 30.0 if i == 0 else None,
        }
    return {"quarters": quarters}


def _capped_row(spec: Any) -> dict[str, Any]:
    from custom_components.alpha_ems_manager.ems_runtime import missed as mod

    coord = _decision_coord()
    coord.evidence_store.days.setdefault(DAY.isoformat(), {})["execution"] = (
        _planned_execution_section()
    )
    with patch.object(mod, "baseline_battery_spec", return_value=spec):
        missed_mod.write_decision_row(coord, DAY)
    return coord.decision_day_store.get_row(DAY.isoformat())


def test_write_decision_row_caps_with_the_baseline_battery_spec() -> None:
    from custom_components.alpha_ems_manager.ems.assets.battery import (
        BatterySpec,
        EfficiencyBand,
    )

    spec = BatterySpec(
        capacity_kwh=10.0,
        min_soc_frac=0.10,
        max_soc_frac=0.95,
        bands=(EfficiencyBand(5.0, 0.9, 0.9),),
    )
    row = _capped_row(spec)
    assert row["planned_discharge_kwh"] == 1.8
    assert row["planned_discharge_raw_kwh"] == 8.0
    assert row["planned_over_feasible"] is True
    assert "planned_discharge_kwh" not in row["reasons"]


def test_write_decision_row_without_a_spec_is_cap_unknown() -> None:
    row = _capped_row(None)
    assert row["planned_discharge_kwh"] == row["planned_discharge_raw_kwh"] == 8.0
    assert row["planned_over_feasible"] is None
    assert row["reasons"]["planned_discharge_kwh"] == "cap_unknown"


def _cycle_row(wear: float | None) -> dict[str, Any]:
    """A decision row written through ``write_decision_row`` with one cycle."""
    coord = _decision_coord()
    day = DAY.isoformat()
    quarters = {
        f"q{i}": {
            "quarter_start": f"{day}T{i // 4:02d}:{i % 4 * 15:02d}:00+00:00",
            "price": 0.10,  # synthetic flat prices: no profitable discharge
        }
        for i in range(8)
    }
    coord.evidence_store.days.setdefault(DAY.isoformat(), {})["quarter_history"] = {
        "quarters": quarters
    }
    cycle = {  # synthetic cycle
        "start": f"{DAY.isoformat()}T00:00:00+00:00",
        "end": f"{DAY.isoformat()}T03:00:00+00:00",
        "charged_kwh": 3.0,
        "discharged_kwh": 3.0,
    }
    finance = {"cycle_details": [cycle]}
    with (
        patch.object(coord.finance_day_store, "get_row", return_value=finance),
        patch.object(
            missed_mod,
            "settlement_assumptions",
            return_value={"wear_eur_per_dc_kwh": wear},
        ),
    ):
        missed_mod.write_decision_row(coord, DAY)
    return coord.decision_day_store.get_row(DAY.isoformat())


def test_write_decision_row_passes_cycles_and_wear_to_the_row() -> None:
    row = _cycle_row(0.03)
    assert row["unnecessary_cycle_count"] == 1
    assert row["unnecessary_cycle_kwh"] == 3.0
    assert row["unnecessary_cycle_eur"] == pytest.approx(0.09)  # wear 0.03 x 3 kWh
    assert row["error_register"]["d"]["source"] == "cycle_settlements"
    assert row["error_register"]["d"]["count"] == 1


def test_write_decision_row_without_wear_records_no_wear() -> None:
    row = _cycle_row(None)
    assert row["unnecessary_cycle_kwh"] is None
    assert row["reasons"]["unnecessary_cycle_kwh"] == "no_wear"


def _pv_history(predicted: list, actual: list, status: list) -> Any:
    snap = SimpleNamespace(predicted=tuple(predicted))
    out = SimpleNamespace(
        actual=tuple(actual),
        status=tuple(status),
        scored_indices=tuple(i for i, s in enumerate(status) if s == "valid"),
        flags=(),
        status_counts=lambda: {},
    )
    return SimpleNamespace(
        latest_pv_snapshot=lambda day: snap,
        pv_outcome=lambda day: out,
        row=lambda day: None,
    )


def test_decision_external_adds_pv_day_parts_and_eur_weight() -> None:
    """AC-1: split and EUR weight come from the same snapshot and outcome."""
    n = 96
    pred = [1.0] * n
    act = [0.5] * n
    coord = _decision_coord()
    coord.history = _pv_history(pred, act, ["valid"] * n)
    ext = missed_mod._decision_external(coord, DAY)
    assert ext["pv_forecast_bias_pct"] == 100.0
    parts = ext["pv_error_day_parts"]
    assert set(parts) == {"morning", "midday", "afternoon"}
    assert parts["midday"]["bias_pct"] == 100.0
    assert "pv_error_eur" in ext
    _run(coord)
    row = coord.decision_day_store.get_row(DAY.isoformat())
    assert row["pv_forecast_bias_pct"] == 100.0
    assert row["pv_error_day_parts"]["morning"]["bias_pct"] == 100.0
    assert row["pv_error_eur"]["days_with_value"] in (0, 1)


def test_decision_external_without_snapshot_has_no_pv_split() -> None:
    """AC-2: no snapshot leaves the new fields None with no_source."""
    coord = _decision_coord()
    coord.history = SimpleNamespace(
        latest_pv_snapshot=lambda day: None,
        pv_outcome=lambda day: None,
        row=lambda day: None,
    )
    _run(coord)
    row = coord.decision_day_store.get_row(DAY.isoformat())
    for name in ("pv_error_day_parts", "pv_error_eur"):
        assert row[name] is None and row["reasons"][name] == "no_source"


def _planned_only_open(
    reason: str | None, regret: dict[str, Any] | None
) -> tuple[Any, str]:
    """Coordinator whose sealed row is complete except for the planned cost."""
    from custom_components.alpha_ems_manager.ems.insight.daily_evaluation import (
        SECTION_EVALUATION,
    )

    seed = _finance_coord()
    _run(seed)
    days = {
        DAY.isoformat(): {
            SECTION_EVALUATION: seed.evidence_store.days[DAY.isoformat()][
                SECTION_EVALUATION
            ]
        }
    }
    if regret is not None:
        days[DAY.isoformat()]["regret"] = regret
    coord = _finance_coord(_Evidence(days))
    iso = DAY.isoformat()
    missed_mod.complete_finance_row(coord, iso)  # all evaluation fields set
    row = coord.finance_day_store._days[iso]
    row["planned_net_cost_eur"] = None
    row.setdefault("reasons", {}).pop("planned_net_cost_eur", None)
    if reason is not None:
        row["reasons"]["planned_net_cost_eur"] = reason
    assert not any(row.get(n) is None for n, _k in missed_mod.EVALUATION_FIELDS)
    return coord, iso


_ISSUED = {"steps": {"issued": {"value": 1.25}}}


def test_ac1_startup_completes_a_row_open_only_on_planned_cost() -> None:
    for reason in (None, "no_input", "regret_not_stored"):
        coord, iso = _planned_only_open(reason, _ISSUED)
        assert missed_mod.complete_open_finance_rows(coord) == 1
        row = coord.finance_day_store.get_row(iso)
        assert row["planned_net_cost_eur"] == pytest.approx(1.25)
        assert "planned_net_cost_eur" not in row["reasons"]


def test_ac2_startup_without_a_regret_value_changes_nothing() -> None:
    coord, iso = _planned_only_open("no_input", None)
    assert missed_mod.complete_open_finance_rows(coord) == 0
    row = coord.finance_day_store.get_row(iso)
    assert row["planned_net_cost_eur"] is None
    assert row["reasons"]["planned_net_cost_eur"] == "no_input"
    step = {"steps": {"issued": {"value": None, "reason": "no_issued_plan"}}}
    coord, iso = _planned_only_open("no_input", step)
    missed_mod.complete_open_finance_rows(coord)
    assert coord.finance_day_store.get_row(iso)["planned_net_cost_eur"] is None


def test_ac3_startup_does_not_redo_an_unrecoverable_reason() -> None:
    coord, iso = _planned_only_open("no_issued_plan", _ISSUED)
    assert missed_mod.complete_open_finance_rows(coord) == 0
    row = coord.finance_day_store.get_row(iso)
    assert row["planned_net_cost_eur"] is None
    assert row["reasons"]["planned_net_cost_eur"] == "no_issued_plan"
    assert missed_mod.finance_row_needs_completion(row) is False


def test_ac4_startup_never_raises_and_keeps_an_existing_value() -> None:
    coord, iso = _planned_only_open("no_input", _ISSUED)
    coord.finance_day_store._days[iso]["planned_net_cost_eur"] = 9.0
    assert missed_mod.complete_open_finance_rows(coord) == 0
    assert coord.finance_day_store.get_row(iso)["planned_net_cost_eur"] == 9.0

    class _Broken:
        def rows(self) -> list[Any]:
            return [{"date": iso, "planned_net_cost_eur": None, "reasons": 5}]

    assert (
        missed_mod.complete_open_finance_rows(
            SimpleNamespace(finance_day_store=_Broken(), evidence_store=None)
        )
        == 0
    )
