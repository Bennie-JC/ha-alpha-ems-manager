"""Tests for the daily financial row builder and its aggregates."""

from datetime import date, timedelta

import pytest

from custom_components.alpha_ems_manager.ems.insight.day_history import (
    NUMERIC_FIELDS,
    FinanceDay,
    aggregate,
    build_day_row,
    decode_row,
    encode_row,
)
from custom_components.alpha_ems_manager.ems.insight.value_labels import not_computed


def _ev(realised=2.0, baseline=3.0, regret=0.5):
    def fig(v, reason):
        return (
            {"value": v, "label": "derived"} if v is not None else not_computed(reason)
        )

    return {
        "realised_cost_eur": fig(realised, "no_realised"),
        "baseline_cost_eur": fig(baseline, "no_baseline"),
        "regret_eur": fig(regret, "no_hindsight"),
    }


def _quarters(n=4, cost=0.5):
    return [{"cost_without_battery_eur": cost} for _ in range(n)]


def _row(day, version="1", **kw):
    args = {
        "evaluation": _ev(),
        "quarters": _quarters(),
        "plan_cost": 1.5,
        "wear": 0.2,
        "cycles": 0.8,
    }
    args.update(kw)
    return build_day_row(
        day, version, assumptions={"efficiency_source": "measured"}, **args
    )


def test_build_day_row_fields():
    row = _row(date(2026, 3, 1))
    assert row.date == "2026-03-01"
    assert row.version == "1"
    assert row.actual_net_cost_eur == 2.0
    assert row.cost_without_battery_eur == 2.0
    assert row.plain_self_consumption_cost_eur == 3.0
    assert row.planned_net_cost_eur == 1.5
    assert row.wear_eur == 0.2
    assert row.cycles == 0.8
    assert row.missed_eur == 0.5
    assert row.efficiency_source == "measured"
    assert row.reasons == {}
    assert row.complete


def test_row_none_not_zero():
    row = _row(
        "2026-03-01",
        evaluation=_ev(realised=None),
        quarters=[],
        plan_cost=None,
        wear=float("nan"),
        cycles=None,
    )
    assert row.actual_net_cost_eur is None
    assert row.reasons["actual_net_cost_eur"] == "no_realised"
    assert row.cost_without_battery_eur is None
    assert row.reasons["cost_without_battery_eur"] == "no_quarters"
    for name in ("planned_net_cost_eur", "wear_eur", "cycles"):
        assert getattr(row, name) is None
        assert row.reasons[name] == "no_input"
    assert not row.complete
    # a missing evaluation altogether, and a quarter without a cost
    row = _row("2026-03-01", evaluation=None, quarters=[{}])
    assert row.missed_eur is None and row.reasons["missed_eur"] == "no_evaluation"
    assert row.cost_without_battery_eur is None


def _year():
    rows = []
    day = date(2026, 1, 1)
    while day.year == 2026:
        version = "a" if day.month <= 4 else "b" if day.month <= 8 else "c"
        rows.append(_row(day, version))
        day += timedelta(days=1)
    return rows


def test_aggregate_week_month_year():
    rows = _year()
    year = aggregate(rows, "year")
    assert year["2026"]["days"] == 365
    assert year["2026"]["actual_net_cost_eur"] == pytest.approx(730.0)
    assert year["2026"]["cycles"] == pytest.approx(365 * 0.8)
    month = aggregate(rows, "month")
    assert len(month) == 12
    assert month["2026-02"]["days"] == 28
    assert month["2026-02"]["wear_eur"] == pytest.approx(28 * 0.2)
    week = aggregate(rows, "week")
    # 2026-01-01 is a Thursday: ISO week 1 holds 4 days; 2026-12-28..31 is week 53
    assert week["2026-W01"]["days"] == 4
    assert week["2026-W53"]["days"] == 4
    assert week["2026-W10"]["days"] == 7
    assert sum(g["days"] for g in week.values()) == 365
    assert sum(g["missed_eur"] for g in week.values()) == pytest.approx(182.5)


def test_aggregate_per_version():
    ver = aggregate(_year(), "version")
    assert {k: v["days"] for k, v in ver.items()} == {"a": 120, "b": 123, "c": 122}
    assert ver["a"]["actual_net_cost_eur"] == pytest.approx(240.0)
    assert ver["b"]["plain_self_consumption_cost_eur"] == pytest.approx(369.0)
    assert ver["c"]["complete_days"] == 122
    with pytest.raises(ValueError, match="unknown aggregate"):
        aggregate([], "day")


def test_aggregate_partial_days():
    rows = [_row("2026-03-01"), _row("2026-03-02", wear=None)]
    month = aggregate(rows, "month")["2026-03"]
    assert month["days"] == 2 and month["complete_days"] == 1
    assert month["wear_eur"] == pytest.approx(0.2)  # not 0.2 + 0
    only_missing = aggregate([_row("2026-03-02", wear=None)], "month")["2026-03"]
    assert only_missing["wear_eur"] is None


def test_row_decode_tolerant():
    row = _row("2026-03-01")
    assert decode_row(encode_row(row)) == row
    data = encode_row(row)
    del data["wear_eur"], data["version"], data["schema"], data["efficiency_source"]
    data["unknown_future_field"] = 1
    back = decode_row(data)
    assert isinstance(back, FinanceDay)
    assert back.wear_eur is None and back.reasons["wear_eur"] == "missing"
    assert back.version is None and back.actual_net_cost_eur == 2.0
    assert decode_row({"date": "2026-03-01"}).reasons.keys() == set(NUMERIC_FIELDS)
    assert decode_row({}) is None


def test_module_imports_without_homeassistant():
    import ast
    from pathlib import Path

    import custom_components.alpha_ems_manager.ems.insight.day_history as mod

    tree = ast.parse(Path(mod.__file__).read_text(encoding="utf-8"))
    names = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names += [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom):
            names.append(node.module or "")
    assert not [n for n in names if n.split(".")[0] == "homeassistant"]
