"""Cost ladder: execution, forecast and model/threshold split of the regret."""

from __future__ import annotations

import json
import random
from datetime import UTC, datetime, timedelta, timezone

import pytest

from custom_components.alpha_ems_manager.ems.assets.battery import (
    BatterySpec,
    EfficiencyBand,
)
from custom_components.alpha_ems_manager.ems.insight.missed import StepActual
from custom_components.alpha_ems_manager.ems.insight.regret_ladder import (
    COMPONENTS,
    SPLIT_COMPUTED,
    SPLIT_UNAVAILABLE,
    STEPS,
    LadderInput,
    build_regret_record,
    issued_plan_from_evidence,
    ladder_from_flows,
    replay_issued,
    unavailable_record,
)

T0 = datetime(2026, 1, 1, tzinfo=UTC)
BATT = BatterySpec(
    capacity_kwh=4.0,
    min_soc_frac=0.1,
    max_soc_frac=1.0,
    max_charge_kw=2.0,
    max_discharge_kw=2.0,
    bands=(EfficiencyBand(2.0, 0.95, 0.95),),
)
WEAR = 0.02
SOC0 = 2.0
N = 8


def _actuals(seed: int = 1) -> list[StepActual]:
    rnd = random.Random(seed)
    return [
        StepActual(
            T0 + timedelta(minutes=15 * i),
            rnd.uniform(0.0, 0.6),
            rnd.uniform(0.0, 0.4),
            rnd.uniform(0.1, 0.4),
            rnd.uniform(0.0, 0.1),
        )
        for i in range(N)
    ]


def _flows(plan, actuals):
    return replay_issued(plan, actuals, BATT, SOC0)


def _record(realised, issued, constrained, unconstrained, actuals=None, **kw):
    return ladder_from_flows(
        realised,
        actuals or _actuals(),
        SOC0,
        WEAR,
        0.0,
        UTC,
        issued_flows=issued,
        constrained_flows=constrained,
        unconstrained_flows=unconstrained,
        **kw,
    )


def _val(cell):
    return cell["value"]


@pytest.mark.parametrize("seed", range(25))
def test_components_sum_to_regret_on_random_scenarios(seed):
    rnd = random.Random(seed)
    actuals = _actuals(seed)
    plans = [[rnd.uniform(-0.5, 0.5) for _ in range(N)] for _ in range(4)]
    f = [_flows(p, actuals) for p in plans]
    rec = _record(f[0], f[1], f[2], f[3], actuals)
    assert rec["split"] == SPLIT_COMPUTED
    total = sum(_val(rec["components"][c]) for c in COMPONENTS)
    assert total == pytest.approx(_val(rec["regret_eur"]), abs=1e-5)
    assert _val(rec["sum_eur"]) == pytest.approx(_val(rec["regret_eur"]), abs=1e-5)


def test_only_execution_deviates_moves_only_execution():
    actuals = _actuals()
    ideal = _flows([0.3, -0.3] * 4, actuals)
    realised = _flows([0.0] * N, actuals)
    rec = _record(realised, ideal, ideal, ideal, actuals)
    comps = rec["components"]
    assert abs(_val(comps["execution"])) > 1e-3
    assert _val(comps["forecast"]) == 0
    assert _val(comps["model_threshold"]) == 0


def test_only_forecast_deviates_moves_only_forecast():
    actuals = _actuals()
    good = _flows([0.3, -0.3] * 4, actuals)
    issued = _flows([0.0] * N, actuals)
    rec = _record(issued, issued, good, good, actuals)
    comps = rec["components"]
    assert _val(comps["execution"]) == 0
    assert abs(_val(comps["forecast"])) > 1e-3
    assert _val(comps["model_threshold"]) == 0


def test_only_threshold_deviates_moves_only_model_threshold():
    actuals = _actuals()
    best = _flows([0.3, -0.3] * 4, actuals)
    constrained = _flows([0.0] * N, actuals)
    rec = _record(constrained, constrained, constrained, best, actuals)
    comps = rec["components"]
    assert _val(comps["execution"]) == 0
    assert _val(comps["forecast"]) == 0
    assert abs(_val(comps["model_threshold"])) > 1e-3


def test_quarter_assignment_sums_to_daily_value():
    actuals = _actuals(7)
    rnd = random.Random(7)
    f = [_flows([rnd.uniform(-0.5, 0.5) for _ in range(N)], actuals) for _ in range(4)]
    rec = _record(*f, actuals=actuals)
    assert len(rec["quarters"]) == N
    for name in COMPONENTS:
        assert sum(q[name] for q in rec["quarters"].values()) == pytest.approx(
            _val(rec["components"][name]), abs=1e-5
        )


def test_failed_step_marks_dependent_components_and_sum_not_computed():
    actuals = _actuals()
    ok = _flows([0.2] * N, actuals)
    rec = _record(ok, None, ok, ok, actuals, failures={"issued": "no_issued_plan"})
    assert rec["split"] == SPLIT_UNAVAILABLE
    assert rec["failed_step"] == "issued"
    assert rec["components"]["execution"]["reason"] == "step_failed:issued"
    assert rec["components"]["forecast"]["reason"] == "step_failed:issued"
    # model/threshold needs only (c) and (d): it stays computed
    assert _val(rec["components"]["model_threshold"]) == 0
    assert rec["sum_eur"]["label"] == "not computed"
    assert rec["sum_eur"]["reason"] == "step_failed:issued"
    assert rec["failure_reasons"] == {"issued": "no_issued_plan"}
    # the regret needs only (a) and (d): the record keeps it
    assert "value" in rec["regret_eur"]
    assert rec["quarters"] == {}
    json.dumps(rec, allow_nan=False)


def test_failed_realised_step_keeps_no_regret():
    actuals = _actuals()
    ok = _flows([0.2] * N, actuals)
    rec = _record(None, ok, ok, ok, actuals)
    assert rec["regret_eur"]["reason"] == "step_failed:realised"


def test_unavailable_record_is_json_and_not_computed():
    rec = unavailable_record("no_prices", 3)
    assert rec["split"] == SPLIT_UNAVAILABLE
    assert rec["steps_count"] == 3
    assert rec["regret_eur"]["label"] == "not computed"
    json.dumps(rec, allow_nan=False)


def test_replay_issued_needs_every_step_planned():
    actuals = _actuals()
    with pytest.raises(ValueError, match="no_issued_plan"):
        replay_issued([0.1] * (N - 1) + [None], actuals, BATT, SOC0)


def test_replay_respects_soc_and_power_limits():
    actuals = _actuals()
    flows = replay_issued([5.0] * N, actuals, BATT, SOC0)
    assert all(f.soc_end_kwh <= BATT.capacity_kwh + 1e-9 for f in flows)
    assert flows[0].soc_end_kwh - SOC0 <= 2.0 * 0.25 * 0.95 + 1e-9
    flows = replay_issued([-5.0] * N, actuals, BATT, SOC0)
    assert all(f.soc_end_kwh >= 0.4 - 1e-9 for f in flows)


def test_issued_plan_read_from_evidence_section_in_local_time():
    tz = timezone(timedelta(hours=1))
    starts = [T0, T0 + timedelta(minutes=15), T0 + timedelta(minutes=30)]
    section = {
        "quarters": {
            "01:00": {"planned_battery_kwh": {"value": 0.4, "label": "model"}},
            "01:15": {"planned_battery_kwh": {"label": "not computed", "reason": "x"}},
        }
    }
    assert issued_plan_from_evidence(section, starts, tz) == [0.4, None, None]
    assert issued_plan_from_evidence(None, starts, tz) == [None, None, None]


def _gappy(missing: int) -> list[float | None]:
    return [None] * missing + [0.1] * (96 - missing)


def _actuals96() -> list[StepActual]:
    rnd = random.Random(3)
    return [
        StepActual(
            T0 + timedelta(minutes=15 * i),
            rnd.uniform(0.0, 0.6),
            rnd.uniform(0.0, 0.4),
            0.2,
            0.05,
        )
        for i in range(96)
    ]


def test_strict_mode_unchanged_on_one_missing_quarter():
    with pytest.raises(ValueError, match=r"^no_issued_plan$"):
        replay_issued(_gappy(1), _actuals96(), BATT, SOC0, min_coverage=None)


@pytest.mark.parametrize("missing", [10, 1])
def test_tolerant_mode_holds_missing_quarters(missing):
    actuals = _actuals96()
    plan = _gappy(missing)
    flows = replay_issued(plan, actuals, BATT, SOC0, min_coverage=0.8)
    held = [0.0 if v is None else v for v in plan]
    assert flows == replay_issued(held, actuals, BATT, SOC0)
    assert flows[0].soc_end_kwh == SOC0


def test_below_min_coverage_names_counts():
    with pytest.raises(ValueError, match=r"^issued_coverage_below_min:26/96$"):
        replay_issued(_gappy(70), _actuals96(), BATT, SOC0, min_coverage=0.8)


def test_full_plan_identical_in_both_modes():
    actuals = _actuals96()
    plan = [0.1, -0.1] * 48
    assert replay_issued(plan, actuals, BATT, SOC0) == replay_issued(
        plan, actuals, BATT, SOC0, min_coverage=0.8
    )


def test_evidence_reader_tolerant_mode():
    tz = timezone(timedelta(hours=1))
    starts = [T0 + timedelta(minutes=15 * i) for i in range(5)]
    section = {
        "quarters": {
            f"{1 + i // 4:02d}:{15 * (i % 4):02d}": {
                "planned_battery_kwh": {"value": 0.4, "label": "model"}
            }
            for i in range(4)
        }
    }
    assert issued_plan_from_evidence(section, starts, tz, min_coverage=0.8) == [
        0.4
    ] * 4 + [0.0]
    with pytest.raises(ValueError, match="issued_coverage_below_min:4/5"):
        issued_plan_from_evidence(section, starts, tz, min_coverage=0.9)


def test_record_coverage_fields_only_when_supplied():
    costs = {s: [1.0, 2.0] for s in STEPS}
    base = build_regret_record(LadderInput(costs, ["00:00", "00:15"]))
    assert "issued_filled_quarters" not in base
    assert "issued_coverage" not in base
    rec = build_regret_record(
        LadderInput(
            costs,
            ["00:00", "00:15"],
            issued_filled_quarters=10,
            issued_coverage=0.895833,
        )
    )
    assert rec["issued_filled_quarters"] == 10
    assert rec["issued_coverage"] == 0.895833
    assert {k: v for k, v in rec.items() if not k.startswith("issued_")} == base
