"""Tests for the daily financial row builder and its aggregates."""

from datetime import date, timedelta

import pytest

from custom_components.alpha_ems_manager.ems.insight import day_history
from custom_components.alpha_ems_manager.ems.insight.day_history import (
    AGGREGATE_EXTRA_FIELDS,
    BENEFIT_FIELDS,
    EXTRA_FIELDS,
    NUMERIC_FIELDS,
    REQUIRED_FIELDS,
    FinanceDay,
    aggregate,
    build_day_row,
    decode_row,
    encode_row,
    sum_check,
)
from custom_components.alpha_ems_manager.ems.insight.value_labels import not_computed


def _ev(realised=2.0, baseline=3.0, regret=0.5, hindsight=1.5):
    def fig(v, reason):
        return (
            {"value": v, "label": "derived"} if v is not None else not_computed(reason)
        )

    return {
        "realised_cost_eur": fig(realised, "no_realised"),
        "baseline_cost_eur": fig(baseline, "no_baseline"),
        "regret_eur": fig(regret, "no_hindsight"),
        "hindsight_cost_eur": fig(hindsight, "no_hindsight"),
    }


def _extras(**kw):
    args = {
        "conversion_loss_eur": 0.5,
        "cash_saving_eur": 2.0,
        "stored_value_eur": 0.1,
        "net_result_eur": 1.9,
    }
    args.update(kw)
    return args


def _open(reasons):
    """Reasons without the benefit fields (``None`` until a caller supplies them)."""
    return {k: v for k, v in reasons.items() if k not in BENEFIT_FIELDS}


def _row(day, version="1", **kw):
    args = {
        "evaluation": _ev(),
        "no_battery_cost": 2.0,
        "no_battery_reason": "",
        "plan_cost": 1.5,
        "wear": 0.2,
        "cycles": 0.8,
        "no_solar_no_battery_cost": 5.0,
        **_extras(),
    }
    args.update(kw)
    return build_day_row(
        day, version, assumptions={"efficiency_source": "measured"}, **args
    )


def _source_row(assumptions):
    return build_day_row(
        date(2026, 3, 1),
        "1",
        assumptions=assumptions,
        evaluation=_ev(),
        no_battery_cost=2.0,
        no_battery_reason="",
        plan_cost=1.5,
        wear=0.2,
        cycles=0.8,
        **_extras(),
    )


def test_efficiency_source_from_real_settlement_shape():
    row = _source_row({"round_trip_source": "learned", "wear_source": "option"})
    assert row.efficiency_source == "learned"


def test_efficiency_source_key_wins_and_none_without_keys():
    both = {"efficiency_source": "measured", "round_trip_source": "learned"}
    assert _source_row(both).efficiency_source == "measured"
    assert _source_row({"wear_source": "option"}).efficiency_source is None
    assert _source_row(None).efficiency_source is None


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
    assert row.hindsight_cost_eur == 1.5
    assert row.efficiency_source == "measured"
    assert _open(row.reasons) == {}
    assert row.complete


def test_row_none_not_zero():
    row = _row(
        "2026-03-01",
        evaluation=_ev(realised=None),
        no_battery_cost=None,
        no_battery_reason="no_prices",
        plan_cost=None,
        wear=float("nan"),
        cycles=None,
    )
    assert row.actual_net_cost_eur is None
    assert row.reasons["actual_net_cost_eur"] == "no_realised"
    assert row.cost_without_battery_eur is None
    assert row.reasons["cost_without_battery_eur"] == "no_prices"
    for name in ("planned_net_cost_eur", "wear_eur", "cycles"):
        assert getattr(row, name) is None
        assert row.reasons[name] == "no_input"
    assert not row.complete
    # a missing evaluation altogether
    row = _row("2026-03-01", evaluation=None)
    assert row.missed_eur is None and row.reasons["missed_eur"] == "no_evaluation"
    assert row.cost_without_battery_eur == 2.0


def test_no_battery_cost_non_finite_is_none_with_reason():
    row = _row("2026-03-01", no_battery_cost=float("inf"), no_battery_reason="bad")
    assert row.cost_without_battery_eur is None
    assert row.reasons["cost_without_battery_eur"] == "bad"
    row = _row("2026-03-01", no_battery_cost=None, no_battery_reason="")
    assert row.cost_without_battery_eur is None
    assert row.reasons["cost_without_battery_eur"] == "missing"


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
    # the boundary week is split per regime; the full-year fixture holds only 2026
    assert week["2026-W53:netting_2026"]["days"] == 4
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


def test_evaluation_fields_maps_the_four_figures_and_reasons():
    from custom_components.alpha_ems_manager.ems.insight.day_history import (
        evaluation_fields,
    )

    values, reasons = evaluation_fields(_ev(2.0, 3.0, 0.5))
    assert values == {
        "actual_net_cost_eur": 2.0,
        "plain_self_consumption_cost_eur": 3.0,
        "missed_eur": 0.5,
        "hindsight_cost_eur": 1.5,
    }
    assert set(reasons.values()) == {""}
    values, reasons = evaluation_fields(None)
    assert set(values.values()) == {None}
    assert set(reasons.values()) == {"no_evaluation"}


def test_aggregate_counts_a_completed_day_as_complete():
    day = "2026-06-01"
    sealed = build_day_row(day, "v", None, 1.0, "", 1.0, 0.1, 0.5)
    assert aggregate([sealed], "year")["2026"]["complete_days"] == 0
    values, _ = __import__(
        "custom_components.alpha_ems_manager.ems.insight.day_history",
        fromlist=["evaluation_fields"],
    ).evaluation_fields(_ev())
    completed = encode_row(sealed)
    completed.update(values)
    completed["reasons"] = {}
    out = aggregate([decode_row(completed)], "year")["2026"]
    assert out["complete_days"] == 1
    assert out["actual_net_cost_eur"] == pytest.approx(2.0)
    assert out["hindsight_cost_eur"] == pytest.approx(1.5)


def test_wear_rate_fields_round_trip_and_stay_out_of_sums():
    plain = _row(date(2026, 3, 1))
    assert plain.wear_rate_eur_per_dc_kwh is None and plain.wear_cpy_known is None
    row = _row(date(2026, 3, 1), wear_rate=0.0477, wear_cpy_known=False)
    data = encode_row(row)
    assert data["wear_rate_eur_per_dc_kwh"] == 0.0477
    assert data["wear_cpy_known"] is False
    assert decode_row(data) == row
    assert row.wear_eur == plain.wear_eur and row.complete
    assert "wear_rate_eur_per_dc_kwh" not in NUMERIC_FIELDS
    # Invalid values are dropped, not stored.
    bad = _row(date(2026, 3, 1), wear_rate=float("nan"), wear_cpy_known=1)
    assert bad.wear_rate_eur_per_dc_kwh is None and bad.wear_cpy_known is None


def test_old_row_without_wear_rate_keys_decodes_unchanged():
    data = encode_row(_row(date(2026, 3, 1)))
    del data["wear_rate_eur_per_dc_kwh"], data["wear_cpy_known"]
    back = decode_row(data)
    assert back.wear_rate_eur_per_dc_kwh is None and back.wear_cpy_known is None
    assert _open(back.reasons) == {} and back.complete
    assert decode_row({"date": "2026-03-01"}).reasons.keys() == set(NUMERIC_FIELDS)


def test_soc_and_stored_value_rate_round_trip_and_stay_out_of_sums():
    plain = _row(date(2026, 3, 1))
    assert plain.soc_start_kwh is None and plain.stored_value_rate_eur_kwh is None
    row = _row(
        date(2026, 3, 1),
        soc_start_kwh=2.0,
        soc_end_kwh=6.5,
        stored_value_rate_eur_kwh=0.12,
    )
    data = encode_row(row)
    assert data["soc_start_kwh"] == 2.0 and data["soc_end_kwh"] == 6.5
    assert data["stored_value_rate_eur_kwh"] == 0.12
    assert decode_row(data) == row
    assert row.complete == plain.complete and row.reasons == plain.reasons
    for name in ("soc_start_kwh", "soc_end_kwh", "stored_value_rate_eur_kwh"):
        assert name not in NUMERIC_FIELDS
    assert aggregate([row], "year") == aggregate([plain], "year")


def test_old_row_without_soc_keys_decodes_as_none():
    data = encode_row(_row(date(2026, 3, 1)))
    for name in ("soc_start_kwh", "soc_end_kwh", "stored_value_rate_eur_kwh"):
        del data[name]
    back = decode_row(data)
    assert back.soc_start_kwh is None and back.soc_end_kwh is None
    assert back.stored_value_rate_eur_kwh is None
    assert back.complete and _open(back.reasons) == {}


def test_sum_check_passes_and_fails():
    assert sum_check(2.0, 0.5, 0.25, 1.75) == ("ok", pytest.approx(0.0))
    status, diff = sum_check(2.0, 0.5, 0.25, 1.5)
    assert status == "failed" and diff == pytest.approx(0.25)
    assert sum_check(None, 0.5, 0.25, 1.75) == (None, None)
    assert sum_check(2.0, 0.5, 0.25, float("nan")) == (None, None)


def test_sum_check_boundary_is_inclusive_at_one_cent():
    status, diff = sum_check(1.01, 0.0, 0.0, 1.0)
    assert status == "ok" and diff == pytest.approx(0.01)
    status, diff = sum_check(1.0, 0.0, 0.0, 1.01)
    assert status == "ok" and diff == pytest.approx(-0.01)
    status, diff = sum_check(1.011, 0.0, 0.0, 1.0)
    assert status == "failed" and diff == pytest.approx(0.011)


def test_row_carries_extras_and_the_check_marks_failure():
    day = date(2026, 3, 1)
    row = _row(day, wear=0.2, **_extras())
    assert row.sum_check == "ok" and "sum_check" not in row.reasons
    assert row.conversion_loss_eur == 0.5
    bad = _row(day, wear=0.2, **_extras(net_result_eur=1.911))
    assert bad.sum_check == "failed"
    assert bad.sum_check_diff_eur == pytest.approx(-0.011)
    assert bad.reasons["sum_check"] == "sum_check_failed"
    assert bad.wear_eur == 0.2  # the row stays complete and stored
    assert decode_row(encode_row(bad)) == bad


def test_row_without_sealed_day_leaves_extras_none_with_reason():
    row = _row(
        date(2026, 3, 1),
        no_solar_no_battery_cost=None,
        **dict.fromkeys(_extras()),
    )
    for name in EXTRA_FIELDS:
        assert getattr(row, name) is None
    assert row.reasons["sum_check"] == "no_input"
    assert row.reasons["cash_saving_eur"] == "no_input"


def test_old_row_decodes_with_none_extras():
    old = encode_row(_row(date(2026, 3, 1)))
    for name in EXTRA_FIELDS:
        old.pop(name)
    old["reasons"] = {}
    decoded = decode_row(old)
    assert decoded is not None
    assert decoded.reasons == {}
    assert all(getattr(decoded, name) is None for name in EXTRA_FIELDS)
    assert decoded.actual_net_cost_eur == 2.0


def test_extras_do_not_change_completeness_or_aggregates():
    plain = _year()
    extra = [
        _row(r_date, v, **_extras())
        for r_date, v in ((date.fromisoformat(r.date), r.version) for r in plain)
    ]
    for by in ("week", "month", "year", "version"):
        assert aggregate(extra, by) == aggregate(plain, by)
    assert all(r.complete for r in extra)
    bare = [
        _row(
            date.fromisoformat(r.date),
            r.version,
            **_extras(**dict.fromkeys(day_history.AGGREGATE_EXTRA_FIELDS)),
        )
        for r in plain
    ]
    assert all(r.complete for r in bare)
    assert [r.complete for r in bare] == [r.complete for r in plain]
    assert [encode_row(r) for r in bare] != [encode_row(r) for r in plain]
    assert not set(EXTRA_FIELDS) & set(NUMERIC_FIELDS)


def test_week_net_result_is_sum_of_three_days_and_empty_is_none():
    values = (1.5, -0.25, 2.0)
    rows = [_row(date(2026, 3, 2 + i), net_result_eur=v) for i, v in enumerate(values)]
    week = aggregate(rows, "week")["2026-W10"]
    assert week["net_result_eur"] == pytest.approx(sum(values))
    assert week["days"] == 3
    assert week["cash_saving_eur"] == pytest.approx(6.0)
    assert week["stored_value_eur"] == pytest.approx(0.3)
    assert week["conversion_loss_eur"] == pytest.approx(1.5)
    none_rows = [
        _row(
            date(2026, 3, 2),
            **_extras(**dict.fromkeys(day_history.AGGREGATE_EXTRA_FIELDS)),
        )
    ]
    group = aggregate(none_rows, "week")["2026-W10"]
    for name in day_history.AGGREGATE_EXTRA_FIELDS:
        assert group[name] is None
    assert group["complete_days"] == 1


def test_month_price_revaluation_is_summed_and_reconciles_stored_value():
    # Opening stock S, closing stock E and stored-value rate r per day; each day
    # opens where the previous one closed. Stored value of a day is (E - S) * r
    # and its revaluation is S * (r - r_previous_day).
    r0 = 0.10
    days = [(2.0, 5.0, 0.12), (5.0, 3.0, 0.20), (3.0, 4.0, 0.15)]
    rows = []
    prev = r0
    for i, (start, end, rate) in enumerate(days):
        rows.append(
            _row(
                date(2026, 3, 2 + i),
                **_extras(
                    stored_value_eur=(end - start) * rate,
                    price_revaluation_eur=start * (rate - prev),
                ),
            )
        )
        prev = rate
    month = aggregate(rows, "month")["2026-03"]
    reval = sum(
        s * (r - p) for (s, _, r), p in zip(days, [r0, 0.12, 0.20], strict=True)
    )
    assert month["price_revaluation_eur"] == pytest.approx(reval)
    # Sign: day stored values PLUS the summed revaluation equal the stock
    # change valued at the end rate, minus the opening stock at the rate before
    # the first day (the month figure at the end rate: E_n*r_n - S_1*r_0).
    assert month["stored_value_eur"] + month["price_revaluation_eur"] == pytest.approx(
        days[-1][1] * days[-1][2] - days[0][0] * r0
    )
    # Missing stays None, never 0; a partial month sums the days that have it.
    none_rows = [_row(date(2026, 3, 2), **_extras(price_revaluation_eur=None))]
    assert aggregate(none_rows, "month")["2026-03"]["price_revaluation_eur"] is None
    partial = [*none_rows, _row(date(2026, 3, 3), **_extras(price_revaluation_eur=0.4))]
    assert aggregate(partial, "month")["2026-03"][
        "price_revaluation_eur"
    ] == pytest.approx(0.4)


def test_coverage_fields_round_trip_and_old_rows_decode_to_none():
    row = _row(date(2026, 3, 1))
    data = encode_row(row)
    data.update(
        priced_quarters=90, expected_quarters=96, price_source="live", tariff="a:b"
    )
    back = decode_row(data)
    assert (back.priced_quarters, back.expected_quarters) == (90, 96)
    assert back.price_source == "live" and back.tariff == "a:b"
    assert isinstance(back.priced_quarters, int)
    for name in ("priced_quarters", "expected_quarters", "price_source", "tariff"):
        data.pop(name)
    old = decode_row(data)
    assert old.priced_quarters is None and old.tariff is None
    assert old.actual_net_cost_eur == row.actual_net_cost_eur


def _mrow(day: str, missed: float | None) -> dict:
    return day_history.encode_row(day_history.FinanceDay(date=day, missed_eur=missed))


def _regime(d) -> str:
    return "a" if d.isoformat() < "2026-12-10" else "b"


def test_rolling_missed_window_boundary_and_regimes() -> None:
    rows = [
        _mrow("2026-12-15", 1.0),  # day itself
        _mrow("2026-12-09", 2.0),  # 6 days back: both windows
        _mrow("2026-12-08", 4.0),  # 7 days back: 30d only
        _mrow("2026-11-16", 8.0),  # 29 days back: 30d only
        _mrow("2026-11-15", 16.0),  # 30 days back: excluded
        _mrow("2026-12-12", None),  # no missed_eur: excluded
        _mrow("2026-12-14", -0.5),  # negatives count
    ]
    out = day_history.rolling_missed(rows, "2026-12-15", _regime)
    assert out["7d"] == {
        "b": {"eur": 0.5, "days": 2},
        "a": {"eur": 2.0, "days": 1},
    }
    assert out["30d"]["a"] == {"eur": 14.0, "days": 3}
    assert out["30d"]["b"] == {"eur": 0.5, "days": 2}


def test_rolling_missed_gaps_state_fewer_days_and_empty_is_empty() -> None:
    out = day_history.rolling_missed([_mrow("2026-12-15", 1.0)], "2026-12-15", _regime)
    assert out["30d"]["b"]["days"] == 1
    assert day_history.rolling_missed([], "2026-12-15", _regime) == {
        "7d": {},
        "30d": {},
    }


def test_shadow_missed_round_trips_through_encode_decode() -> None:
    shadow = {"7d": {"b": {"eur": 1.0, "days": 1}}, "30d": {}}
    row = day_history.FinanceDay(date="2026-12-15", shadow_missed=shadow)
    assert day_history.decode_row(day_history.encode_row(row)).shadow_missed == shadow
    assert (
        day_history.decode_row({"date": "x", "shadow_missed": 3}).shadow_missed is None
    )


def test_missed_split_fields_parts_and_failure_reason() -> None:
    regret = {
        "split": "computed",
        "components": {
            "execution": {"value": 0.25},
            "forecast": {"value": 0.125},
            "model_threshold": {"value": 0.0625},
        },
    }
    values, reasons = day_history.missed_split_fields(regret)
    assert values == {
        "missed_execution_eur": 0.25,
        "missed_planning_eur": 0.1875,
        "missed_forecast_eur": 0.125,
    }
    assert reasons == {}
    failed = {
        "split": "unavailable",
        "failed_step": "issued",
        "failure_reasons": {"issued": "no_issued_plan"},
    }
    values, reasons = day_history.missed_split_fields(failed)
    assert set(values.values()) == {None}
    assert reasons == {
        "missed_execution_eur": "no_issued_plan",
        "missed_forecast_eur": "no_issued_plan",
    }
    _, reasons = day_history.missed_split_fields({"split": "unavailable"})
    assert reasons == {
        "missed_execution_eur": "not_computed",
        "missed_forecast_eur": "not_computed",
    }
    assert day_history.missed_split_fields(None) == (
        {
            "missed_execution_eur": None,
            "missed_planning_eur": None,
            "missed_forecast_eur": None,
        },
        {},
    )


def test_split_fields_round_trip_and_old_rows_decode_to_none() -> None:
    row = day_history.FinanceDay(
        date="2026-12-15", missed_execution_eur=0.5, missed_planning_eur=0.25
    )
    back = day_history.decode_row(day_history.encode_row(row))
    assert (back.missed_execution_eur, back.missed_planning_eur) == (0.5, 0.25)
    old = day_history.decode_row({"date": "2026-12-01", "missed_eur": 1.0})
    assert old.missed_execution_eur is None and old.missed_planning_eur is None
    assert old.missed_eur == 1.0


def test_hindsight_round_trip():
    row = _row(date(2026, 3, 1))
    data = encode_row(row)
    assert data["hindsight_cost_eur"] == 1.5 and data["schema"] == 3
    assert decode_row(data) == row


def test_missing_hindsight_is_none_with_the_evaluation_reason():
    row = _row(date(2026, 3, 1), evaluation=_ev(hindsight=None))
    assert row.hindsight_cost_eur is None
    assert row.reasons["hindsight_cost_eur"] == "no_hindsight"
    assert row.complete


def test_old_row_without_hindsight_stays_complete():
    data = encode_row(_row(date(2026, 3, 1)))
    del data["hindsight_cost_eur"]
    data["schema"] = 1
    back = decode_row(data)
    assert back.hindsight_cost_eur is None
    assert back.reasons["hindsight_cost_eur"] == "missing"
    assert back.complete


def test_aggregate_hindsight_skips_none_day_and_never_counts_zero():
    rows = [
        _row("2026-03-02"),
        _row("2026-03-03", evaluation=_ev(hindsight=None)),
        _row("2026-03-04", evaluation=_ev(hindsight=2.5)),
    ]
    week = aggregate(rows, "week")["2026-W10"]
    assert week["hindsight_cost_eur"] == pytest.approx(4.0)
    assert week["days"] == 3
    month = aggregate(rows, "month")["2026-03"]
    assert month["hindsight_cost_eur"] == pytest.approx(4.0)
    only_none = aggregate([rows[1]], "month")["2026-03"]
    assert only_none["hindsight_cost_eur"] is None


def _sections(gaps: dict[str, str | None], values: dict[str, float], split="computed"):
    return {
        "execution": {"quarters": {k: {"execution_gap": g} for k, g in gaps.items()}},
        "regret": {
            "split": split,
            "quarters": {k: {"execution": v} for k, v in values.items()},
        },
    }


def test_fault_causes_signed_sum_per_code() -> None:
    sections = _sections(
        {
            "10:00": "not_executed",
            "10:15": "not_executed",
            "10:30": "not_commanded",
            "10:45": None,
            "11:00": "discharged_instead",
        },
        {"10:00": 0.5, "10:15": -0.125, "10:30": 0.25, "10:45": 9.0, "11:00": None},
    )
    causes, reason = day_history.fault_causes_from_sections(sections)
    assert causes == {"not_executed": 0.375, "not_commanded": 0.25}
    assert reason == ""


def test_fault_causes_books_hold_leak_with_sign_and_skips_missing_value() -> None:
    sections = _sections(
        {"10:00": "hold_leak", "10:15": "hold_leak", "10:30": "hold_leak"},
        {"10:00": 0.125, "10:15": -0.025, "10:30": None},
    )
    causes, reason = day_history.fault_causes_from_sections(sections)
    assert causes == {"hold_leak": 0.1}
    assert reason == ""
    no_value = _sections({"10:00": "hold_leak"}, {"10:00": None})
    assert day_history.fault_causes_from_sections(no_value) == ({}, "")


def test_hold_leak_is_a_fault_cause_and_old_rows_without_it_load() -> None:
    assert "hold_leak" in day_history.FAULT_CAUSES
    data = day_history.encode_row(
        day_history.build_day_row(
            "2026-06-03",
            "1",
            None,
            None,
            "",
            1.0,
            0.1,
            0.5,
            fault_causes={"not_executed": 0.5, "hold_leak": 0.08},
        )
    )
    assert data["fault_causes"] == {"not_executed": 0.5, "hold_leak": 0.08}
    data["fault_causes"] = {"not_executed": 0.5}
    old = day_history.decode_row(data)
    assert old is not None and old.fault_causes == {"not_executed": 0.5}


def test_fault_causes_empty_cases() -> None:
    assert day_history.fault_causes_from_sections(_sections({"10:00": None}, {})) == (
        {},
        "",
    )
    unavailable = _sections({"10:00": "not_executed"}, {}, split="split_unavailable")
    assert day_history.fault_causes_from_sections(unavailable) == (
        {},
        "split_unavailable",
    )
    assert day_history.fault_causes_from_sections(None) == ({}, "split_unavailable")


def test_fault_causes_round_trip_and_old_rows() -> None:
    row = day_history.build_day_row(
        "2026-06-01",
        "1.0.0",
        None,
        None,
        "",
        1.0,
        0.1,
        0.5,
        fault_causes={
            "not_executed": 0.5,
            "bogus": 1.0,
            "not_commanded": float("nan"),
            "discharged_instead": "x",
        },
    )
    data = day_history.encode_row(row)
    assert data["fault_causes"] == {"not_executed": 0.5}
    back = day_history.decode_row(data)
    assert back is not None and back.fault_causes == {"not_executed": 0.5}
    del data["fault_causes"]
    old = day_history.decode_row(data)
    assert old is not None and old.fault_causes == {}
    empty = day_history.build_day_row(
        "2026-06-02",
        "1",
        None,
        None,
        "",
        1.0,
        0.1,
        0.5,
        fault_causes_reason="split_unavailable",
    )
    assert empty.fault_causes == {} and empty.reasons["fault_causes"] == (
        "split_unavailable"
    )


def test_gross_cash_saving_identity_and_none_cases():
    day = date(2026, 3, 1)
    row = _row(
        day,
        wear=0.4,
        **_extras(
            conversion_loss_eur=0.2,
            cash_saving_eur=2.3,
            stored_value_eur=0.5,
            net_result_eur=2.4,
        ),
    )
    assert row.gross_cash_saving_eur == pytest.approx(2.5)
    identity = (
        row.gross_cash_saving_eur
        - row.conversion_loss_eur
        - row.wear_eur
        + row.stored_value_eur
    )
    assert identity == pytest.approx(row.net_result_eur, abs=0.01)
    assert row.net_result_eur == 2.4 and row.cash_saving_eur == 2.3
    assert row.sum_check == "ok"
    assert decode_row(encode_row(row)) == row
    # A negative-signed wear breaks the identity (guards the sign convention).
    assert (
        abs(
            row.gross_cash_saving_eur
            - row.conversion_loss_eur
            + row.wear_eur
            + row.stored_value_eur
            - row.net_result_eur
        )
        > 0.01
    )
    for missing in ("conversion_loss_eur", "cash_saving_eur"):
        assert _row(day, **_extras(**{missing: None})).gross_cash_saving_eur is None


def test_old_row_without_gross_decodes_as_none():
    old = encode_row(_row(date(2026, 3, 1)))
    old.pop("gross_cash_saving_eur")
    decoded = decode_row(old)
    assert decoded is not None and decoded.gross_cash_saving_eur is None
    assert decoded.net_result_eur == 1.9


def test_price_revaluation_round_trips_and_stays_out_of_sums():
    row = build_day_row(date(2026, 6, 1), "1", _ev(), 4.0, "", 1.0, 0.4, 0.5)
    assert row.price_revaluation_eur is None
    row = build_day_row(
        date(2026, 6, 1),
        "1",
        _ev(),
        4.0,
        "",
        1.0,
        0.4,
        0.5,
        price_revaluation_eur=0.2,
        net_result_eur=1.2,
        cash_saving_eur=1.5,
        stored_value_eur=0.1,
    )
    assert row.price_revaluation_eur == 0.2
    assert row.sum_check == "ok"  # net_result_eur is not touched by it
    assert decode_row(encode_row(row)).price_revaluation_eur == 0.2
    assert "price_revaluation_eur" in EXTRA_FIELDS
    assert "price_revaluation_eur" not in NUMERIC_FIELDS
    old = encode_row(row)
    del old["price_revaluation_eur"]
    assert decode_row(old).price_revaluation_eur is None
    bad = build_day_row(
        date(2026, 6, 1), "1", _ev(), 4.0, "", 1.0, 0.4, 0.5,
        price_revaluation_eur=float("nan"),
    )  # fmt: skip
    assert bad.price_revaluation_eur is None


def test_load_basis_offset_round_trips_and_changes_nothing_else():
    args = (date(2026, 6, 1), "1", _ev(), 4.0, "", 1.0, 0.4, 0.5)
    base = build_day_row(*args, net_result_eur=1.2, cash_saving_eur=1.5)
    row = build_day_row(
        *args, net_result_eur=1.2, cash_saving_eur=1.5, load_basis_offset_eur=0.07
    )
    assert base.load_basis_offset_eur is None
    assert "load_basis_offset_eur" not in base.reasons
    assert row.load_basis_offset_eur == 0.07
    assert decode_row(encode_row(row)).load_basis_offset_eur == 0.07
    assert "load_basis_offset_eur" in EXTRA_FIELDS
    assert "load_basis_offset_eur" not in NUMERIC_FIELDS
    assert "load_basis_offset_eur" not in REQUIRED_FIELDS
    assert "load_basis_offset_eur" not in AGGREGATE_EXTRA_FIELDS
    for name in ("complete", "sum_check", "delta_basis_gap_eur", "net_result_eur"):
        assert getattr(row, name) == getattr(base, name)
    old = encode_row(row)
    del old["load_basis_offset_eur"]
    assert decode_row(old).load_basis_offset_eur is None
    nan = build_day_row(*args, load_basis_offset_eur=float("nan"))
    assert nan.load_basis_offset_eur is None


def test_battery_standby_round_trips_and_changes_nothing_else():
    args = (date(2026, 6, 1), "1", _ev(), 4.0, "", 1.0, 0.4, 0.5)
    base = build_day_row(*args, net_result_eur=1.2, cash_saving_eur=1.5)
    row = build_day_row(
        *args,
        net_result_eur=1.2,
        cash_saving_eur=1.5,
        battery_standby_kwh=0.02,
        battery_standby_eur=0.006,
    )
    assert base.battery_standby_kwh is None
    assert base.battery_standby_eur is None
    assert decode_row(encode_row(row)).battery_standby_kwh == 0.02
    assert decode_row(encode_row(row)).battery_standby_eur == 0.006
    for name in ("battery_standby_kwh", "battery_standby_eur"):
        assert name in EXTRA_FIELDS
        assert name not in NUMERIC_FIELDS
        assert name not in REQUIRED_FIELDS
        assert name not in AGGREGATE_EXTRA_FIELDS
    for name in (
        "complete",
        "sum_check",
        "sum_check_diff_eur",
        "delta_basis_gap_eur",
        "cash_saving_eur",
        "net_result_eur",
    ):
        assert getattr(row, name) == getattr(base, name)
    old = encode_row(row)
    del old["battery_standby_kwh"]
    del old["battery_standby_eur"]
    legacy = decode_row(old)
    assert legacy.battery_standby_kwh is None
    assert legacy.battery_standby_eur is None
    nan = build_day_row(*args, battery_standby_kwh=float("nan"))
    assert nan.battery_standby_kwh is None


def test_meter_basis_diff_round_trips_and_changes_nothing_else():
    args = (date(2026, 6, 1), "1", _ev(), 4.0, "", 1.0, 0.4, 0.5)
    base = build_day_row(*args, net_result_eur=1.2, cash_saving_eur=1.5)
    row = build_day_row(
        *args,
        net_result_eur=1.2,
        cash_saving_eur=1.5,
        meter_basis_diff_kwh=0.96,
        meter_basis_diff_eur=0.24,
        meter_basis_source="counters",
    )
    assert base.meter_basis_source is None
    assert decode_row(encode_row(row)).meter_basis_source == "counters"
    none_row = build_day_row(*args, meter_basis_day_reason="counter_reset")
    assert decode_row(encode_row(none_row)).meter_basis_day_reason == "counter_reset"
    assert "meter_basis_source" not in none_row.reasons
    assert base.meter_basis_diff_kwh is None
    assert base.meter_basis_diff_eur is None
    assert "meter_basis_diff_kwh" not in row.reasons
    assert decode_row(encode_row(row)).meter_basis_diff_kwh == 0.96
    assert decode_row(encode_row(row)).meter_basis_diff_eur == 0.24
    for name in (
        "meter_basis_diff_kwh",
        "meter_basis_diff_eur",
        "meter_basis_source",
        "meter_basis_day_reason",
    ):
        assert name in EXTRA_FIELDS
        assert name not in NUMERIC_FIELDS
        assert name not in REQUIRED_FIELDS
        assert name not in AGGREGATE_EXTRA_FIELDS
    for name in (
        "complete",
        "sum_check",
        "sum_check_diff_eur",
        "delta_basis_gap_eur",
        "cash_saving_eur",
        "net_result_eur",
    ):
        assert getattr(row, name) == getattr(base, name)
    old = encode_row(row)
    del old["meter_basis_diff_kwh"]
    del old["meter_basis_diff_eur"]
    legacy = decode_row(old)
    assert legacy.meter_basis_diff_kwh is None
    assert legacy.meter_basis_diff_eur is None
    nan = build_day_row(*args, meter_basis_diff_kwh=float("nan"))
    assert nan.meter_basis_diff_kwh is None


def test_delta_basis_gap_equal_and_unequal_deltas():
    day = date(2026, 3, 1)
    # actual_net_cost 2.0 is the negative of a net return of -2.0.
    # cash_saving 1.5 + 2.0 -> a gap of 3.5; the no-battery level plays no role.
    row = _row(day, no_battery_cost=2.7, **_extras(cash_saving_eur=1.5))
    assert row.delta_basis_gap_eur == pytest.approx(3.5)
    other = _row(day, no_battery_cost=99.0, **_extras(cash_saving_eur=1.5))
    assert other.delta_basis_gap_eur == pytest.approx(3.5)
    zero = _row(day, **_extras(cash_saving_eur=-2.0))
    assert zero.delta_basis_gap_eur == pytest.approx(0.0, abs=1e-9)
    assert row.cash_saving_eur == 1.5 and row.net_result_eur == 1.9
    assert decode_row(encode_row(row)) == row


def test_delta_basis_gap_carries_a_known_meter_offset():
    day = date(2026, 3, 1)
    same = _row(day, **_extras(cash_saving_eur=1.0))
    # The same day with a P1-basis cash saving higher by a meter offset against
    # the unchanged inverter-basis evaluation path: the gap moves by the offset.
    offset = 0.25
    p1 = _row(day, **_extras(cash_saving_eur=1.0 + offset))
    assert p1.delta_basis_gap_eur == pytest.approx(same.delta_basis_gap_eur + offset)
    assert p1.delta_basis_gap_eur == pytest.approx(
        p1.cash_saving_eur + p1.actual_net_cost_eur
    )
    assert not hasattr(p1, "baseline_meter_basis")


def test_delta_basis_gap_none_when_any_input_missing():
    day = date(2026, 3, 1)
    assert _row(day, **_extras(cash_saving_eur=None)).delta_basis_gap_eur is None
    assert _row(day, evaluation=_ev(realised=None)).delta_basis_gap_eur is None
    # the no-battery level is not an input of the new gap
    assert _row(day, no_battery_cost=None).delta_basis_gap_eur is not None


def test_new_row_writes_no_legacy_baseline_gap():
    row = _row(date(2026, 3, 1))
    assert row.baseline_gap_eur is None
    assert "baseline_gap_eur" not in row.reasons
    assert decode_row(encode_row(row)).baseline_gap_eur is None


def test_gap_22_12_like_row_is_a_few_tenths_not_nine_euro():
    row = _row(
        date(2026, 12, 22),
        no_battery_cost=9.0011,
        wear=0.128,
        evaluation=_ev(realised=-0.037),
        **_extras(cash_saving_eur=-0.2332),
    )
    assert row.delta_basis_gap_eur == pytest.approx(-0.2702, abs=1e-4)
    assert abs(row.delta_basis_gap_eur) < 0.5
    # the legacy formula mixes a level into the delta and reads about -9 EUR
    legacy = day_history.baseline_gap(-0.2332, 9.0011, -0.037)
    assert legacy == pytest.approx(-9.2713, abs=1e-4)


def test_legacy_row_keeps_baseline_gap_and_has_no_delta_gap():
    stored = encode_row(_row(date(2026, 3, 1)))
    stored["baseline_gap_eur"] = 0.3
    stored.pop("delta_basis_gap_eur")
    decoded = decode_row(stored)
    assert decoded is not None
    assert decoded.baseline_gap_eur == 0.3
    assert decoded.delta_basis_gap_eur is None
    assert decode_row(encode_row(decoded)).baseline_gap_eur == 0.3


def test_old_row_without_baseline_gap_decodes_as_none():
    old = encode_row(_row(date(2026, 3, 1)))
    old.pop("baseline_gap_eur")
    old.pop("delta_basis_gap_eur")
    decoded = decode_row(old)
    assert decoded is not None and decoded.baseline_gap_eur is None
    assert decoded.delta_basis_gap_eur is None


_CONSISTENT = {
    "cash_saving": 2.30,
    "wear": 0.40,
    "stored_value": 0.50,
    "net": 2.40,
    "cost_without_battery": 10.00,
    "actual_net_cost": 8.00,
    "baseline_gap_eur": 0.30,
    "gross_cash_saving": 2.50,
    "conversion_loss": 0.20,
}


# The same inputs as a new row: route 2 reads ``delta_basis_gap_eur`` =
# cash_saving + actual_net_cost.
_CONSISTENT_NEW = {
    **{k: v for k, v in _CONSISTENT.items() if k != "baseline_gap_eur"},
    "delta_basis_gap_eur": 2.30 + 8.00,
}


def test_two_route_check_consistent_row_is_ok():
    status, diff = sum_check(**_CONSISTENT)
    assert status == "ok" and diff == pytest.approx(0.0)


def test_two_route_check_consistent_new_row_is_ok():
    status, diff = sum_check(**_CONSISTENT_NEW)
    assert status == "ok" and diff == pytest.approx(0.0)
    # route 2 really runs on the new field: moving it fails with that diff
    bad, bad_diff = sum_check(**{**_CONSISTENT_NEW, "delta_basis_gap_eur": 10.1})
    assert bad == "failed" and bad_diff == pytest.approx(-0.20)


@pytest.mark.parametrize(
    ("change", "expected_diff"),
    [
        ({"cost_without_battery": 10.20}, 0.20),  # route 2 only
        ({"conversion_loss": 0.35}, -0.15),  # loss leg only
        ({"wear": -0.40}, 0.80),  # both routes, route 1 and 2 equal
        ({"actual_net_cost": 7.80}, 0.20),  # route 2 only
        ({"gross_cash_saving": 2.70}, 0.20),  # loss leg only
        ({"baseline_gap_eur": 0.10}, -0.20),  # route 2 only
        ({"cash_saving": 2.50}, 0.20),  # route 1 only, loss leg -0.20
    ],
)
def test_two_route_check_fails_for_each_mutated_term(change, expected_diff):
    status, diff = sum_check(**{**_CONSISTENT, **change})
    assert status == "failed"
    assert abs(diff) == pytest.approx(abs(expected_diff))


@pytest.mark.parametrize(
    ("leg", "delta", "status"),
    [
        ("cost_without_battery", 0.0099, "ok"),
        ("cost_without_battery", 0.011, "failed"),
        ("conversion_loss", -0.0099, "ok"),
        ("conversion_loss", -0.011, "failed"),
    ],
)
def test_two_route_check_tolerance_edges_per_leg(leg, delta, status):
    row = {**_CONSISTENT, leg: _CONSISTENT[leg] + delta}
    assert sum_check(**row)[0] == status


def test_two_route_check_legacy_row_keeps_route_one_semantics():
    legacy = {k: _CONSISTENT[k] for k in ("cash_saving", "wear", "stored_value", "net")}
    assert sum_check(**legacy)[0] == "ok"
    assert sum_check(**{**legacy, "net": 1.0})[0] == "failed"
    partial = {**legacy, "cost_without_battery": 99.0, "actual_net_cost": 1.0}
    assert sum_check(**partial)[0] == "ok"  # gap missing: route 2 not run
    assert sum_check(**{**_CONSISTENT, "net": None}) == (None, None)


def test_build_day_row_runs_the_loss_leg_and_route_two():
    row = day_history.build_day_row(
        "2026-01-01",
        "v",
        {"realised_cost_eur": {"value": 8.0, "label": "x"}},
        10.0,
        "",
        None,
        0.4,
        1.0,
        conversion_loss_eur=0.2,
        cash_saving_eur=2.3,
        stored_value_eur=0.5,
        net_result_eur=2.4,
    )
    assert row.sum_check == "ok"
    assert row.sum_check_diff_eur == pytest.approx(0.0, abs=1e-9)
    assert row.baseline_gap_eur is None
    assert row.delta_basis_gap_eur == pytest.approx(10.3)


def test_aggregate_splits_the_year_boundary():
    rows = [_row(date(2026, 12, 31)), _row(date(2027, 1, 1))]
    week = aggregate(rows, "week")
    assert set(week) == {"2026-W53:netting_2026", "2026-W53:post_netting_2027"}
    assert week["2026-W53:netting_2026"]["days"] == 1
    assert week["2026-W53:post_netting_2027"]["days"] == 1
    month = aggregate(rows, "month")
    assert {k: v["days"] for k, v in month.items()} == {"2026-12": 1, "2027-01": 1}
    year = aggregate(rows, "year")
    assert {k: v["days"] for k, v in year.items()} == {"2026": 1, "2027": 1}


def test_delta_basis_gap_identity_collects_wear_stored_and_load_basis():
    """gap = cash_saving + actual_net_cost = cash_saving - net_return_evaluation.

    ``actual_net_cost`` is the negative of a net return, so the gap holds the
    wear term, the stored-value term and the load-basis difference, and no cash
    level (``cost_without_battery``) enters it.
    """
    day = date(2026, 3, 1)
    cash_saving_eval, wear, stored = 1.50, 0.30, 0.45  # evaluation path
    net_return_eval = cash_saving_eval - wear + stored
    actual_net_cost = -net_return_eval  # negative return
    cash_saving_row = 1.40  # house-load basis of the sealed day
    row = _row(
        day,
        no_battery_cost=3.00,
        evaluation=_ev(realised=actual_net_cost),
        **_extras(cash_saving_eur=cash_saving_row),
    )
    assert row.actual_net_cost_eur == pytest.approx(actual_net_cost)
    assert row.delta_basis_gap_eur == pytest.approx(cash_saving_row - net_return_eval)
    load_basis = cash_saving_row - cash_saving_eval
    assert row.delta_basis_gap_eur == pytest.approx(load_basis + wear - stored)


def test_missed_forecast_eur_roundtrip_and_old_row_decodes_none() -> None:
    row = day_history.decode_row({"date": "2027-01-05", "missed_forecast_eur": 0.125})
    assert row is not None and row.missed_forecast_eur == 0.125
    again = day_history.decode_row(day_history.encode_row(row))
    assert again is not None and again.missed_forecast_eur == 0.125
    old = day_history.decode_row({"date": "2027-01-04", "missed_planning_eur": 0.2})
    assert old is not None and old.missed_forecast_eur is None
    assert "missed_forecast_eur" not in day_history.AGGREGATE_EXTRA_FIELDS


def test_delta_basis_gap_from_p1_ledger_against_inverter_evaluation_path():
    from datetime import UTC, datetime

    from custom_components.alpha_ems_manager.ems.insight.accounting import (
        StepFlow,
        net_return,
    )

    price = (0.30, 0.05)
    t0 = datetime(2026, 3, 1, 10, 0, tzinfo=UTC)

    def step(baseline):
        return StepFlow(
            t0, 0.25, 0.8, 0.0, 1.0, 0.0, 0.0, 2.0, 0.0, baseline_load_kwh=baseline
        )

    # Idle battery; the inverter house load reads 0.2 kWh below the P1 import.
    ledger = net_return([step(1.0)], [price], 0.0, 2.0, 0.0)  # P1 basis
    evaluation = net_return([step(None)], [price], 0.0, 2.0, 0.0)  # inverter basis
    row = _row(
        date(2026, 3, 1),
        evaluation=_ev(realised=-evaluation.total_eur),
        **_extras(cash_saving_eur=ledger.import_saving_eur + ledger.export_gain_eur),
    )
    assert row.cash_saving_eur == pytest.approx(0.0)
    assert row.delta_basis_gap_eur == pytest.approx(0.2 * price[0])


# --- idle-day residuals ---------------------------------------------------

_IDLE_FLOWS = {
    "import_kwh": 6.753,
    "export_kwh": 0.0,
    "load_kwh": 10.0,
    "pv_kwh": 4.0,
    "charge_dc_kwh": 0.07,
    "discharge_dc_kwh": 0.28,
    "conversion_loss_kwh": 0.003,
}


def _idle(**kw):
    args = {
        "cash_saving": -0.30,
        "conversion_loss_eur": 0.003,
        "wear_eur": 0.006,
        "battery_standby_eur": 0.0,
        "meter_basis_diff_kwh": 0.0,
        **_IDLE_FLOWS,
    }
    args.update(kw)
    return day_history.idle_residual(**args)


def test_idle_residual_eur_follows_the_sign_convention() -> None:
    eur, _kwh, reason, _kr = _idle()
    assert eur == pytest.approx(0.291, abs=1e-6)
    assert reason == ""
    # Swapping the sign of the cash-saving term would give 0.309 (mutation).
    assert _idle(cash_saving=0.30)[0] == pytest.approx(0.309, abs=1e-6)


def test_idle_residual_kwh_is_the_constant_meter_offset() -> None:
    """40 W over 24 h on a consistent day gives 0.96 kWh."""
    _eur, kwh, _reason, _kr = _idle()
    assert kwh == pytest.approx(0.96, abs=1e-6)
    # Dropping the conversion loss from the AC net output gives 0.963 (mutation).
    assert _idle(conversion_loss_kwh=0.0)[1] == pytest.approx(0.963, abs=1e-6)


def test_idle_residual_is_none_on_a_busy_day_or_missing_input() -> None:
    busy = _idle(charge_dc_kwh=0.25, discharge_dc_kwh=0.25)
    assert busy == (None, None, "not_idle_day", "not_idle_day")
    assert _idle(charge_dc_kwh=0.2, discharge_dc_kwh=0.29)[0] is not None
    for name in ("cash_saving", "wear_eur", "import_kwh", "conversion_loss_kwh"):
        assert _idle(**{name: None}) == (None, None, "no_input", "no_input")


def test_idle_residual_names_estimated_quarters() -> None:
    lines = {"battery_standby_eur": 0.0, "meter_basis_diff_kwh": 0.0}
    assert _idle(estimated_quarters=3, **lines)[2:] == (
        "estimated_quarters",
        "estimated_quarters",
    )
    assert _idle(estimated_quarters=0, **lines)[2:] == ("", "")


_AC = {
    "cash_saving": -0.30,
    "conversion_loss_eur": 0.04,
    "wear_eur": 0.03,
    "import_kwh": 3.0,
    "export_kwh": 0.5,
    "load_kwh": 3.2,
    "pv_kwh": 1.0,
    "charge_dc_kwh": 0.2,
    "discharge_dc_kwh": 0.1,
    "conversion_loss_kwh": 0.02,
}


def test_idle_residual_eur_nets_the_standby_once() -> None:
    eur, _k, reason, _kr = day_history.idle_residual(**_AC, battery_standby_eur=0.12)
    assert eur == pytest.approx(0.11)
    assert reason == ""
    raw = day_history.idle_residual(**_AC)
    assert raw[0] == pytest.approx(0.23)
    # A negative standby (net discharge) raises the residual.
    neg = day_history.idle_residual(**_AC, battery_standby_eur=-0.12)
    assert neg[0] == pytest.approx(0.35)


def test_idle_residual_kwh_nets_the_meter_diff_and_ignores_the_standby() -> None:
    kwh = day_history.idle_residual(**_AC, meter_basis_diff_kwh=0.15)[1]
    assert kwh == pytest.approx(0.03)
    kwh = day_history.idle_residual(**_AC, meter_basis_diff_kwh=-0.15)[1]
    assert kwh == pytest.approx(0.33)
    # s = 0: the standby changes neither field's kWh nor the kWh residual.
    other = day_history.idle_residual(
        **_AC, meter_basis_diff_kwh=0.15, battery_standby_eur=0.12
    )
    assert other[1] == pytest.approx(0.03)


def test_idle_residual_missing_line_stays_raw_with_its_own_code() -> None:
    eur, kwh, eur_reason, kwh_reason = day_history.idle_residual(
        **_AC, meter_basis_diff_kwh=0.15
    )
    assert eur == pytest.approx(0.23) and eur_reason == "standby_not_netted"
    assert kwh == pytest.approx(0.03) and kwh_reason == ""
    eur, kwh, eur_reason, kwh_reason = day_history.idle_residual(
        **_AC, battery_standby_eur=0.12
    )
    assert eur == pytest.approx(0.11) and eur_reason == ""
    assert kwh == pytest.approx(0.18) and kwh_reason == "meter_diff_not_netted"


def test_idle_residual_not_netted_code_wins_over_estimated_quarters() -> None:
    both = day_history.idle_residual(**_AC, estimated_quarters=2)
    assert both[2:] == ("standby_not_netted", "meter_diff_not_netted")
    one = day_history.idle_residual(
        **_AC, estimated_quarters=2, battery_standby_eur=0.12
    )
    assert one[2:] == ("estimated_quarters", "meter_diff_not_netted")


def test_build_day_row_carries_the_idle_residual() -> None:
    row = _row(
        "2026-12-23",
        flows=dict(_IDLE_FLOWS),
        cash_saving_eur=-0.30,
        conversion_loss_eur=0.003,
        wear=0.006,
        battery_standby_eur=0.0,
        meter_basis_diff_kwh=0.0,
    )
    assert row.idle_residual_eur == pytest.approx(0.291, abs=1e-6)
    assert row.idle_residual_kwh == pytest.approx(0.96, abs=1e-6)
    assert "idle_residual_eur" not in row.reasons
    unnetted = _row(
        "2026-12-23",
        flows=dict(_IDLE_FLOWS),
        cash_saving_eur=-0.30,
        conversion_loss_eur=0.003,
        wear=0.006,
    )
    assert unnetted.reasons["idle_residual_eur"] == "standby_not_netted"
    assert unnetted.reasons["idle_residual_kwh"] == "meter_diff_not_netted"
    netted = _row(
        "2026-12-23",
        flows=dict(_IDLE_FLOWS),
        cash_saving_eur=-0.30,
        conversion_loss_eur=0.003,
        wear=0.006,
        battery_standby_eur=0.1,
        meter_basis_diff_kwh=0.5,
    )
    assert netted.idle_residual_eur == pytest.approx(0.191, abs=1e-6)
    assert netted.idle_residual_kwh == pytest.approx(0.46, abs=1e-6)
    assert "idle_residual_eur" not in NUMERIC_FIELDS
    assert "idle_residual_eur" not in REQUIRED_FIELDS
    decoded = decode_row(encode_row(row))
    assert decoded is not None and decoded.idle_residual_kwh == row.idle_residual_kwh
    busy = _row("2026-12-24", flows={**_IDLE_FLOWS, "discharge_dc_kwh": 5.0})
    assert busy.idle_residual_eur is None and busy.idle_residual_kwh is None
    assert busy.reasons["idle_residual_eur"] == "not_idle_day"
    legacy = encode_row(row)
    legacy.pop("idle_residual_eur")
    legacy.pop("idle_residual_kwh")
    old = decode_row(legacy)
    assert old is not None and old.idle_residual_eur is None
    assert old.complete == row.complete


def test_cycle_fields_round_trip_and_old_rows_decode_to_none() -> None:
    from custom_components.alpha_ems_manager.ems.insight.day_history import (
        CYCLE_FIELDS,
    )

    details = [{"start": "a", "end": "b", "net_yield_eur": None}]
    row = day_history.build_day_row(
        "2026-06-01",
        "1",
        None,
        None,
        "",
        None,
        None,
        None,
        None,
        cycle_fields={
            "cycle_count": 1,
            "cycle_charged_kwh": 2.0,
            "cycle_discharged_kwh": 1.5,
            "cycle_net_yield_eur": None,
            "cycle_details": details,
            "cycle_carry": {"phase": "charge"},
        },
    )
    back = day_history.decode_row(day_history.encode_row(row))
    assert back is not None
    assert back.cycle_count == 1 and back.cycle_details == details
    assert back.cycle_net_yield_eur is None
    assert back.cycle_carry == {"phase": "charge"}
    # An old row without the fields decodes every one as None, never 0.
    old = {"date": "2026-05-01"}
    decoded = day_history.decode_row(old)
    assert decoded is not None
    for name in CYCLE_FIELDS:
        assert getattr(decoded, name) is None
        assert name not in decoded.reasons
    # A row built without cycle input also keeps None.
    plain = day_history.build_day_row("2026-06-02", "1", None, None, "", 1, 1, 1, None)
    assert all(getattr(plain, name) is None for name in CYCLE_FIELDS)


def test_planned_cost_from_regret_names_why_it_is_absent() -> None:
    from custom_components.alpha_ems_manager.ems.insight.day_history import (
        planned_cost_from_regret,
    )

    ok = {"steps": {"issued": {"value": 1.25, "label": "model"}}}
    assert planned_cost_from_regret(ok) == (1.25, "")
    assert planned_cost_from_regret(None) == (None, "regret_not_stored")
    assert planned_cost_from_regret({"steps": {}}) == (None, "issued_step_missing")
    failed = {
        "steps": {"issued": {"label": "not computed", "reason": "no_issued_plan"}}
    }
    assert planned_cost_from_regret(failed) == (None, "no_issued_plan")
    zero = {"steps": {"issued": {"value": 0.0}}}
    assert planned_cost_from_regret(zero) == (0.0, "")


def test_build_day_row_uses_the_specific_plan_cost_reason() -> None:
    row = _row("2026-12-10", plan_cost=None, plan_cost_reason="no_issued_plan")
    assert row.planned_net_cost_eur is None
    assert row.reasons["planned_net_cost_eur"] == "no_issued_plan"
    generic = _row("2026-12-10", plan_cost=None)
    assert generic.reasons["planned_net_cost_eur"] == "no_input"
    present = _row("2026-12-10", plan_cost=1.5, plan_cost_reason="no_issued_plan")
    assert present.planned_net_cost_eur == 1.5
    assert "planned_net_cost_eur" not in present.reasons


def _ev_soc(realised, hindsight, regret=-0.04):
    ev = _ev(regret=regret)
    ev["end_soc_kwh"] = {
        "realised": {"value": realised, "label": "derived"}
        if realised is not None
        else not_computed("no_soc"),
        "hindsight": {"value": hindsight, "label": "model"}
        if hindsight is not None
        else not_computed("no_soc"),
        "baseline": not_computed("no_baseline"),
    }
    return ev


def test_end_inventory_fields_with_a_fuller_realised_battery():
    row = _row(
        date(2026, 3, 1),
        evaluation=_ev_soc(realised=6.0, hindsight=4.0, regret=-0.04),
        soc_end_kwh=6.5,
        stored_value_rate_eur_kwh=0.1,
    )
    assert row.end_soc_hindsight_kwh == 4.0
    assert row.end_inventory_gap_kwh == pytest.approx(2.5)
    assert row.end_inventory_unequal is True
    # missed_eur is unchanged; the restated regret removes the 0.5 kWh reading gap
    assert row.missed_eur == -0.04
    assert row.regret_equal_inventory_eur == pytest.approx(-0.04 - 0.5 * 0.1)
    assert not {"end_soc_hindsight_kwh", "regret_equal_inventory_eur"} & set(
        row.reasons
    )
    assert decode_row(encode_row(row)) == row


def test_regret_equal_inventory_equals_missed_when_readings_agree():
    row = _row(
        date(2026, 3, 1),
        evaluation=_ev_soc(realised=6.5, hindsight=6.5, regret=0.25),
        soc_end_kwh=6.5,
        stored_value_rate_eur_kwh=0.1,
    )
    assert row.regret_equal_inventory_eur == row.missed_eur == 0.25
    assert row.end_inventory_unequal is False


def test_end_inventory_unequal_flag_boundary():
    def flag(gap):
        row = _row(
            date(2026, 3, 1),
            evaluation=_ev_soc(realised=5.0, hindsight=5.0 - gap),
            soc_end_kwh=5.0,
            stored_value_rate_eur_kwh=0.1,
        )
        return row.end_inventory_unequal

    tol = day_history.END_INVENTORY_TOLERANCE_KWH
    assert tol == 0.05
    assert flag(0.0) is False
    assert flag(0.05) is False  # at the tolerance
    assert flag(-0.05) is False
    assert flag(0.0501) is True
    assert flag(-0.0501) is True


@pytest.mark.parametrize(
    "kwargs",
    [
        {"evaluation": _ev_soc(6.0, None), "soc_end_kwh": 6.0},
        {"evaluation": _ev(), "soc_end_kwh": 6.0},
        {"evaluation": _ev_soc(6.0, 4.0), "soc_end_kwh": None},
    ],
)
def test_unknown_end_inventory_input_is_none_with_reason(kwargs):
    row = _row(date(2026, 3, 1), stored_value_rate_eur_kwh=0.1, **kwargs)
    assert row.end_inventory_gap_kwh is None
    assert row.end_inventory_unequal is None
    assert row.missed_eur == kwargs["evaluation"]["regret_eur"]["value"]
    if "end_soc_kwh" not in kwargs["evaluation"]:
        assert not {n for n in row.reasons if "inventory" in n or "hindsight_kwh" in n}
        return  # an old evaluation without the block: no reasons, simply old
    assert row.reasons["end_inventory_gap_kwh"] == "no_input"
    assert row.reasons["end_inventory_unequal"] == "no_input"
    if kwargs["soc_end_kwh"] is None:
        assert row.regret_equal_inventory_eur is None
        assert row.reasons["regret_equal_inventory_eur"] == "no_input"
    else:
        assert row.end_soc_hindsight_kwh is None
        assert row.reasons["end_soc_hindsight_kwh"] == "no_soc"


def test_regret_equal_inventory_needs_rate_and_evaluation_reading():
    no_rate = _row(date(2026, 3, 1), evaluation=_ev_soc(6.0, 4.0), soc_end_kwh=6.5)
    assert no_rate.regret_equal_inventory_eur is None
    assert no_rate.reasons["regret_equal_inventory_eur"] == "no_input"
    assert no_rate.end_inventory_gap_kwh == pytest.approx(2.5)
    no_reading = _row(
        date(2026, 3, 1),
        evaluation=_ev_soc(None, 4.0),
        soc_end_kwh=6.5,
        stored_value_rate_eur_kwh=0.1,
    )
    assert no_reading.regret_equal_inventory_eur is None
    assert no_reading.end_inventory_gap_kwh == pytest.approx(2.5)


def test_end_inventory_flag_decodes_only_as_bool():
    data = encode_row(_row(date(2026, 3, 1)))
    data["end_inventory_unequal"] = 1
    assert decode_row(data).end_inventory_unequal is None


def _bridge_row(house_cash: float, ac_cash: float, realised_cash: float, **kw):
    """A row whose no-battery zero-lines are ``house_cash`` and ``ac_cash``.

    ``cash_saving_eur`` is the house-load zero-line minus the realised cash cost;
    ``cost_without_battery_eur`` is the AC-load zero-line (a cash level).
    """
    return build_day_row(
        date(2026, 6, 1), "1", _ev(), ac_cash, "", 1.0, 0.4, 0.5,
        cash_saving_eur=house_cash - realised_cash,
        load_basis_offset_eur=house_cash - ac_cash,
        **kw,
    )  # fmt: skip


@pytest.mark.parametrize(
    ("basis", "house", "ac", "realised"),
    [("p1", 6.30, 6.15, 4.80), ("inverter", 5.90, 5.90 - 0.11, 4.80)],
)
def test_cost_without_battery_and_cash_saving_close_through_the_offset(
    basis, house, ac, realised
):
    """Regression: the two zero-lines differ exactly by ``load_basis_offset_eur``.

    ``cash_saving_eur = cost_without_battery_eur - realised cash cost + offset``
    on a P1-sealed day and on an inverter-basis day.
    """
    row = decode_row(encode_row(_bridge_row(house, ac, realised)))
    assert row.cost_without_battery_eur == pytest.approx(ac)
    assert row.cash_saving_eur == pytest.approx(house - realised)
    bridged = row.cost_without_battery_eur - realised + row.load_basis_offset_eur
    assert row.cash_saving_eur == pytest.approx(bridged)
    # Without the offset the two figures do not agree (the counter-proof).
    assert row.cash_saving_eur != pytest.approx(row.cost_without_battery_eur - realised)
    # The level is never a return: actual_net_cost_eur is untouched by the bridge.
    assert (
        row.actual_net_cost_eur == _bridge_row(house, ac, realised).actual_net_cost_eur
    )


def test_loss_and_wear_count_once_in_net_result():  # AC-3
    # Synthetic day: gross 3.0, conversion loss 0.5, wear 0.2, stored value 0.1.
    # The loss is already inside the net cash saving; wear and stored value are
    # the only other terms: net = 3.0 - 0.5 - 0.2 + 0.1.
    gross, loss, wear, stored = 3.0, 0.5, 0.2, 0.1
    cash = gross - loss
    net = cash - wear + stored
    assert net == pytest.approx(2.4)
    row = _row(
        date(2026, 3, 1),
        wear=wear,
        **_extras(
            conversion_loss_eur=loss,
            cash_saving_eur=cash,
            stored_value_eur=stored,
            net_result_eur=net,
        ),
    )
    assert row.sum_check == "ok"
    assert row.net_result_eur == pytest.approx(gross - loss - wear + stored)
    # The loss leg ties the gross saving to the cash saving exactly once.
    assert sum_check(
        cash, wear, stored, net, gross_cash_saving=gross, conversion_loss=loss
    ) == ("ok", pytest.approx(0.0))
    status, _ = sum_check(
        cash, wear, stored, net, gross_cash_saving=gross, conversion_loss=2 * loss
    )
    assert status == "failed"
    # Subtracting loss or wear a second time breaks the check.
    for twice in (net - loss, net - wear):
        bad = _row(
            date(2026, 3, 1),
            wear=wear,
            **_extras(
                conversion_loss_eur=loss,
                cash_saving_eur=cash,
                stored_value_eur=stored,
                net_result_eur=twice,
            ),
        )
        assert bad.sum_check == "failed"


def test_regime_and_tax_year_round_trip_and_old_rows_decode_to_none():
    data = encode_row(_row(date(2026, 3, 1)))
    data.update(regime="netting", tax_year=2026)
    back = decode_row(data)
    assert back.regime == "netting" and back.tax_year == 2026
    assert isinstance(back.tax_year, int)
    assert decode_row({**data, "tax_year": "x", "regime": 5}).tax_year is None
    assert decode_row({**data, "regime": 5}).regime is None
    for name in ("regime", "tax_year"):
        data.pop(name)
    old = decode_row(data)
    assert old.regime is None and old.tax_year is None


def test_regime_and_tax_year_are_in_no_aggregate_sum():
    for name in ("regime", "tax_year"):
        assert name not in day_history.AGGREGATE_EXTRA_FIELDS
        assert name not in day_history.NUMERIC_FIELDS
    rows = [
        decode_row(
            {
                **encode_row(_row(date(2026, 3, 1))),
                "regime": "netting",
                "tax_year": 2026,
            }
        )
    ]
    group = aggregate(rows, "year")["2026"]
    assert "regime" not in group and "tax_year" not in group


def test_regime_and_tax_year_are_late_fields_of_the_store():
    from custom_components.alpha_ems_manager.ems_finance_day_store import _LATE_FIELDS

    assert "regime" in _LATE_FIELDS and "tax_year" in _LATE_FIELDS


def test_week_split_per_regime_sums_to_the_week_total():
    days = [date(2026, 12, 28) + timedelta(days=i) for i in range(7)]
    rows = [_row(d, plan_cost=1.0 + i, wear=0.1 * (i + 1)) for i, d in enumerate(days)]
    week = aggregate(rows, "week")
    assert set(week) == {"2026-W53:netting_2026", "2026-W53:post_netting_2027"}
    assert week["2026-W53:netting_2026"]["days"] == 4
    assert week["2026-W53:post_netting_2027"]["days"] == 3
    for field in ("wear_eur", "actual_net_cost_eur"):
        parts = sum(g[field] for g in week.values())
        assert parts == pytest.approx(sum(getattr(r, field) for r in rows))
    assert week["2026-W53:netting_2026"]["wear_eur"] == pytest.approx(1.0)
    assert week["2026-W53:post_netting_2027"]["wear_eur"] == pytest.approx(1.8)
    # a week inside one regime keeps its plain key
    assert set(aggregate([_row(date(2027, 1, 6))], "week")) == {"2027-W01"}


def test_week_split_keeps_missing_fields_none():
    rows = [
        _row(date(2026, 12, 31), cash_saving_eur=None),
        _row(date(2027, 1, 1), cash_saving_eur=None, stored_value_eur=None),
    ]
    week = aggregate(rows, "week")
    for cell in week.values():
        assert cell["cash_saving_eur"] is None
        assert cell["days"] == 1


def test_week_split_leaves_the_battery_plan_unchanged():
    """Financial layer only: the same solve before and after the split aggregate."""
    from custom_components.alpha_ems_manager import ems_bridge
    from custom_components.alpha_ems_manager.ems_runner import solve_joint
    from tests.test_ems_bridge import _snap

    def solve():
        problem = ems_bridge.build_problem_inputs(_snap()).inputs.problem
        plan = solve_joint(
            ems_bridge.shadow_joint_problem(problem, None, (0,), None),
            time_limit_s=10.0,
        )
        return [(s.charge_ac_kwh, s.discharge_ac_kwh) for s in plan.steps]

    before = solve()
    days = [date(2026, 12, 28) + timedelta(days=i) for i in range(7)]
    assert len(aggregate([_row(d) for d in days], "week")) == 2
    assert before and solve() == before


def test_aggregate_new_fields_unknown_is_none():
    unknown = day_history.build_day_row("2026-06-01", "v", None, None, "", 1, 0.1, 0.5)
    known = day_history.build_day_row(
        "2026-06-02",
        "v",
        None,
        None,
        "",
        1,
        0.1,
        0.5,
        pv_benefit_eur=1.5,
        ems_extra_eur=0.0,
    )
    both = day_history.aggregate([unknown, known], "month")["2026-06"]
    assert both["pv_benefit_eur"] == 1.5 and both["ems_extra_eur"] == 0.0
    assert both["battery_benefit_eur"] is None
    assert both["export_revenue_eur"] is None
    only = day_history.aggregate([unknown], "month")["2026-06"]
    assert all(only[name] is None for name in day_history.BENEFIT_FIELDS)


def _prow(day: str, net: float | None, **extra) -> FinanceDay:
    return FinanceDay(
        date=day,
        actual_net_cost_eur=net,
        cost_without_battery_eur=net,
        plain_self_consumption_cost_eur=net,
        planned_net_cost_eur=net,
        wear_eur=net,
        cycles=net,
        missed_eur=net,
        **extra,
    )


def test_month_record_is_idempotent():
    rows = [_prow(f"2026-03-{d:02d}", float(d), import_kwh=1.5) for d in range(1, 32)]
    first = day_history.build_period_records(rows)
    again = day_history.build_period_records([*rows])
    assert first == again
    month = first["months"]["2026-03"]
    assert month["actual_net_cost_eur"] == pytest.approx(sum(range(1, 32)))
    assert month["import_kwh"] == pytest.approx(46.5)
    assert month["days"] == 31 and month["complete_days"] == 31
    assert first["years"]["2026"]["actual_net_cost_eur"] == pytest.approx(496.0)


def test_year_record_unknown_is_not_zero():
    rows = [
        _prow("2026-01-10", 2.0),
        _prow("2026-02-10", None),
        _prow("2026-02-11", None),
    ]
    rec = day_history.build_period_records(rows)
    assert rec["months"]["2026-02"]["actual_net_cost_eur"] is None
    assert rec["months"]["2026-02"]["unknown_days"] == 2
    year = rec["years"]["2026"]
    assert year["actual_net_cost_eur"] == pytest.approx(2.0)
    assert year["unknown_days"] == 2 and year["days"] == 3
    only_unknown = day_history.build_period_records([_prow("2026-02-10", None)])
    assert only_unknown["years"]["2026"]["actual_net_cost_eur"] is None


def test_period_records_ignore_price_revaluation():
    # A day whose only euro value is the revaluation stays unknown in the stored
    # period record, and the record gets no revaluation key.
    only_reval = FinanceDay(date="2026-05-01", price_revaluation_eur=0.4)
    rec = day_history.build_period_records([only_reval])
    month = rec["months"]["2026-05"]
    assert month["unknown_days"] == 1
    assert rec["years"]["2026"]["unknown_days"] == 1
    assert "price_revaluation_eur" not in month
    assert "price_revaluation_eur" not in rec["years"]["2026"]
    # aggregate() still sums it
    assert aggregate([only_reval], "month")["2026-05"][
        "price_revaluation_eur"
    ] == pytest.approx(0.4)


def test_unknown_and_incomplete_days_counted():
    incomplete = FinanceDay(date="2026-05-02", actual_net_cost_eur=1.0)
    rows = [_prow("2026-05-01", 1.0), incomplete, FinanceDay(date="2026-05-03")]
    month = day_history.build_period_records(rows)["months"]["2026-05"]
    assert month["days"] == 3
    assert month["complete_days"] == 1
    assert month["unknown_days"] == 1
    assert month["actual_net_cost_eur"] == pytest.approx(2.0)


def test_period_regimes_and_sources_and_year_boundary():
    rows = [
        _prow("2026-12-31", 1.0, regime="netting_2026", data_source="sealed"),
        _prow("2027-01-01", 1.0, regime="post_netting_2027", data_source="sealed"),
        _prow("2027-01-02", 1.0),
    ]
    rec = day_history.build_period_records(rows)
    assert set(rec["years"]) == {"2026", "2027"}
    assert rec["months"]["2026-12"]["regimes"] == ["netting_2026"]
    assert rec["months"]["2027-01"]["regimes"] == ["post_netting_2027"]
    assert rec["months"]["2027-01"]["sources"] == ["sealed"]
    assert rec["months"]["2027-01"]["days"] == 2


def test_reference_cost_is_stored_and_round_trips():
    row = _row(date(2026, 3, 1), no_solar_no_battery_cost=4.25)
    assert row.cost_no_solar_no_battery_eur == 4.25
    assert "cost_no_solar_no_battery_eur" not in row.reasons
    decoded = decode_row(encode_row(row))
    assert decoded is not None
    assert decoded.cost_no_solar_no_battery_eur == 4.25


def test_reference_cost_open_keeps_a_reason_on_that_field_only():
    base = _row(date(2026, 3, 1), no_solar_no_battery_cost=4.25)
    open_ = _row(
        date(2026, 3, 1),
        no_solar_no_battery_cost=None,
        no_solar_no_battery_reason="incomplete_quarters",
    )
    assert open_.cost_no_solar_no_battery_eur is None
    assert open_.reasons["cost_no_solar_no_battery_eur"] == "incomplete_quarters"
    no_reason = _row(date(2026, 3, 1), no_solar_no_battery_cost=None)
    assert no_reason.reasons["cost_no_solar_no_battery_eur"] == "missing"
    a, b = encode_row(base), encode_row(open_)
    for name in a:
        if name not in ("cost_no_solar_no_battery_eur", "reasons"):
            assert a[name] == b[name], name
    assert dict(open_.reasons.items()) == {
        **base.reasons,
        "cost_no_solar_no_battery_eur": "incomplete_quarters",
    }
    assert open_.complete


def test_row_sealed_before_the_reference_cost_decodes_none_and_complete():
    old = encode_row(_row(date(2026, 3, 1), no_solar_no_battery_cost=4.25))
    old.pop("cost_no_solar_no_battery_eur")
    old["reasons"] = {}
    decoded = decode_row(old)
    assert decoded is not None
    assert decoded.cost_no_solar_no_battery_eur is None
    assert decoded.complete
    assert "cost_no_solar_no_battery_eur" not in REQUIRED_FIELDS


def test_aggregate_year_counts_days_with_data_and_empty_rows():
    """AC-3/AC-4: 28 rows, 14 empty ``no_input`` rows, 14 with data."""
    empty = [day_history.FinanceDay(date=f"2026-08-{d:02d}") for d in range(1, 15)]
    full = [
        day_history.FinanceDay(date=f"2026-10-{d:02d}", actual_net_cost_eur=1.5)
        for d in range(1, 15)
    ]
    year = aggregate([*empty, *full], "year")["2026"]
    assert year["days"] == 28
    assert year["days_with_data"] == 14
    assert year["days_empty"] == 14
    assert year["actual_net_cost_eur"] == pytest.approx(21.0)
    assert year["field_days"]["actual_net_cost_eur"] == 14
    only_data = aggregate(full, "year")["2026"]
    assert {k: v for k, v in year.items() if k not in _NEW_DAY_KEYS} == {
        k: v
        for k, v in {**only_data, "days": 28, "complete_days": 0}.items()
        if k not in _NEW_DAY_KEYS
    }


_NEW_DAY_KEYS = ("days_with_data", "days_empty")


def test_no_solar_cost_reason_recorded():
    """A row without the reference cost names the caller's reason (AC-1)."""
    for reason in ("no_prices", "incomplete_quarters"):
        row = _row(
            date(2026, 3, 1),
            no_solar_no_battery_cost=None,
            no_solar_no_battery_reason=reason,
        )
        assert row.cost_no_solar_no_battery_eur is None
        assert row.reasons["cost_no_solar_no_battery_eur"] == reason
    bare = _row(date(2026, 3, 1), no_solar_no_battery_cost=None)
    assert bare.reasons["cost_no_solar_no_battery_eur"] == day_history.REASON_MISSING


def test_export_revenue_reason_recorded():
    """The export revenue reason is the caller's, else no_input (AC-2)."""
    day = date(2026, 3, 1)
    row = _row(
        day, export_revenue_eur=None, export_revenue_reason="incomplete_quarters"
    )
    assert row.reasons["export_revenue_eur"] == "incomplete_quarters"
    other = _row(day, export_revenue_eur=None, export_revenue_reason="no_prices")
    assert other.reasons["export_revenue_eur"] == "no_prices"
    # Other benefit fields keep the generic reason.
    assert row.reasons["pv_benefit_eur"] == day_history.REASON_NO_INPUT
    valued = _row(
        day, export_revenue_eur=1.5, export_revenue_reason="incomplete_quarters"
    )
    assert valued.export_revenue_eur == 1.5
    assert "export_revenue_eur" not in valued.reasons
    plain = _row(day, export_revenue_eur=None)
    assert plain.reasons["export_revenue_eur"] == day_history.REASON_NO_INPUT
