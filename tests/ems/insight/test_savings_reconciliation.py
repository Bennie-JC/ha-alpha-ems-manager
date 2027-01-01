"""Tests for the per-date savings reconciliation (pure)."""

from __future__ import annotations

import json
from types import SimpleNamespace

from custom_components.alpha_ems_manager.ems.insight.day_history import FinanceDay
from custom_components.alpha_ems_manager.ems.insight.return_levels import (
    savings_reconciliation,
)


def _led(d: str, total, plain) -> SimpleNamespace:
    return SimpleNamespace(date=d, total_eur=total, self_consumption_total_eur=plain)


def _fin(d: str, base, real) -> FinanceDay:
    return FinanceDay(
        date=d, plain_self_consumption_cost_eur=base, actual_net_cost_eur=real
    )


def test_rows_difference_and_only_in_lists() -> None:
    out = savings_reconciliation(
        [
            _led("2026-12-01", 5.0, 1.0),
            _led("2026-12-02", 2.0, 1.5),
            _led("2026-11-30", 1, 0),
        ],
        [
            _fin("2026-12-01", 4.0, 3.5),
            _fin("2026-12-02", 3.0, 2.0),
            _fin("2026-12-03", 1, 1),
        ],
        {"value": 6.08, "days": 2, "window": "a/b"},
        {"value": 0.48, "days": 7, "window": "c/d"},
    )
    assert [r["date"] for r in out["rows"]] == ["2026-12-01", "2026-12-02"]
    first = out["rows"][0]
    assert (first["ledger_saving_eur"], first["evaluation_saving_eur"]) == (4.0, 0.5)
    assert first["difference_eur"] == 3.5
    assert out["only_in_ledger"] == ["2026-11-30"]
    assert out["only_in_evaluation"] == ["2026-12-03"]
    assert out["common_days"] == 2
    assert out["common_total_ledger_eur"] == 4.5
    assert out["common_total_evaluation_eur"] == 1.5
    assert out["common_total_difference_eur"] == 3.0
    assert out["ledger_headline"] == {"value_eur": 6.08, "days": 2, "window": "a/b"}
    assert out["evaluation_headline"]["value_eur"] == 0.48
    assert out["reason"] is None
    json.dumps(out)


def test_missing_figures_are_none_with_reason_not_zero() -> None:
    out = savings_reconciliation(
        [_led("2026-12-01", 5.0, None)], [_fin("2026-12-01", 4.0, None)]
    )
    row = out["rows"][0]
    assert row["ledger_saving_eur"] is None
    assert row["evaluation_saving_eur"] is None
    assert row["difference_eur"] is None
    assert "self_consumption_total_eur missing" in row["reason"]
    assert "actual_net_cost_eur missing" in row["reason"]
    assert out["common_days"] == 0
    assert out["common_total_difference_eur"] is None


def test_empty_sources() -> None:
    out = savings_reconciliation(None, [])
    assert out["rows"] == [] and out["reason"] == "no date present in both sources"
    assert out["ledger_headline"]["value_eur"] is None


_TERMS = (
    "ledger_stored_value_rate_eur_kwh",
    "ledger_soc_start_kwh",
    "ledger_soc_end_kwh",
    "ledger_soc_adjust_eur",
    "evaluation_stored_value_rate_eur_kwh",
    "evaluation_soc_start_kwh",
    "evaluation_soc_end_kwh",
    "evaluation_stored_value_eur",
    "stored_value_rate_diff_eur_kwh",
    "soc_end_diff_kwh",
    "load_basis_offset_eur",
    "day_path_gap_eur",
)


def test_term_fields_on_both_sides_and_diffs() -> None:
    led = _led("2026-12-01", 5.0, 1.0)
    led.stored_value_rate_eur_kwh = 0.25
    led.soc_start_kwh = 2.0
    led.soc_end_kwh = 8.0
    led.soc_adjust_eur = 1.5
    fin = FinanceDay(
        date="2026-12-01",
        plain_self_consumption_cost_eur=4.0,
        actual_net_cost_eur=3.5,
        stored_value_rate_eur_kwh=0.2,
        soc_start_kwh=2.5,
        soc_end_kwh=7.0,
        stored_value_eur=1.1,
        load_basis_offset_eur=0.3,
        day_path_gap_eur=-0.2,
    )
    out = savings_reconciliation([led], [fin])
    row = out["rows"][0]
    assert row["ledger_stored_value_rate_eur_kwh"] == 0.25
    assert row["ledger_soc_start_kwh"] == 2.0
    assert row["ledger_soc_end_kwh"] == 8.0
    assert row["ledger_soc_adjust_eur"] == 1.5
    assert row["evaluation_stored_value_rate_eur_kwh"] == 0.2
    assert row["evaluation_soc_start_kwh"] == 2.5
    assert row["evaluation_soc_end_kwh"] == 7.0
    assert row["evaluation_stored_value_eur"] == 1.1
    assert row["stored_value_rate_diff_eur_kwh"] == 0.25 - 0.2
    assert row["soc_end_diff_kwh"] == 1.0
    assert row["load_basis_offset_eur"] == 0.3
    assert row["day_path_gap_eur"] == -0.2
    # Saving figures are unchanged by the term fields.
    assert (row["ledger_saving_eur"], row["evaluation_saving_eur"]) == (4.0, 0.5)
    assert row["difference_eur"] == 3.5
    json.dumps(out)


def test_term_fields_none_when_ledger_or_finance_lack_them() -> None:
    out = savings_reconciliation(
        [_led("2026-12-01", 5.0, 1.0)], [_fin("2026-12-01", 4.0, 3.5)]
    )
    row = out["rows"][0]
    for name in _TERMS:
        assert row[name] is None, name
    assert row["difference_eur"] == 3.5


def test_one_sided_terms_give_none_diffs() -> None:
    led = _led("2026-12-01", 5.0, 1.0)
    led.stored_value_rate_eur_kwh = 0.25
    led.soc_end_kwh = 8.0
    fin = FinanceDay(date="2026-12-01", plain_self_consumption_cost_eur=4.0)
    row = savings_reconciliation([led], [fin])["rows"][0]
    assert row["ledger_stored_value_rate_eur_kwh"] == 0.25
    assert row["evaluation_stored_value_rate_eur_kwh"] is None
    assert row["stored_value_rate_diff_eur_kwh"] is None
    assert row["soc_end_diff_kwh"] is None


def _terms_pair(adjust, offset, total=5.0, plain=1.0, base=4.0, real=3.5, realized=1.0):
    led = _led("2026-12-01", total, plain)
    led.soc_adjust_eur = adjust
    led.self_consumption_realized_eur = realized
    fin = FinanceDay(
        date="2026-12-01",
        plain_self_consumption_cost_eur=base,
        actual_net_cost_eur=real,
        load_basis_offset_eur=offset,
    )
    return led, fin


def test_explained_and_unexplained_split_per_row_and_total() -> None:
    out = savings_reconciliation([_terms_pair(1.5, 0.3)[0]], [_terms_pair(1.5, 0.3)[1]])
    row = out["rows"][0]
    assert row["terms"] == {
        "ledger_soc_adjust_eur": 1.5,
        "load_basis_offset_eur": 0.3,
        "baseline_soc_value_eur": 0.0,
    }
    assert row["difference_eur"] == 3.5
    assert abs(row["explained_eur"] - 1.8) < 1e-9
    assert abs(row["unexplained_eur"] - 1.7) < 1e-9
    assert abs(out["common_total_explained_eur"] - 1.8) < 1e-9
    assert abs(out["common_total_unexplained_eur"] - 1.7) < 1e-9
    json.dumps(out)


def test_explained_is_none_when_a_term_is_missing_but_present_term_shows() -> None:
    for adjust, offset in ((1.5, None), (None, 0.3), (None, None)):
        led, fin = _terms_pair(adjust, offset)
        out = savings_reconciliation([led], [fin])
        row = out["rows"][0]
        assert row["terms"] == {
            "ledger_soc_adjust_eur": adjust,
            "load_basis_offset_eur": offset,
            "baseline_soc_value_eur": 0.0,
        }
        assert row["explained_eur"] is None
        assert row["unexplained_eur"] is None
        assert out["common_total_explained_eur"] is None
        assert out["common_total_unexplained_eur"] is None
        assert row["difference_eur"] == 3.5


def test_common_total_explained_sums_only_rows_with_both() -> None:
    a_led, a_fin = _terms_pair(1.0, 0.5)
    b_led, b_fin = _terms_pair(None, 0.5)
    b_led.date = b_fin.date = "2026-12-02"
    z_led, z_fin = _terms_pair(0.0, 0.0, total=2.0, plain=1.0, base=2.0, real=1.0)
    z_led.date = z_fin.date = "2026-12-03"
    out = savings_reconciliation([a_led, b_led, z_led], [a_fin, b_fin, z_fin])
    assert [r["explained_eur"] for r in out["rows"]] == [1.5, None, 0.0]
    assert out["rows"][2]["unexplained_eur"] == 0.0
    assert out["common_total_explained_eur"] == 1.5
    assert abs(out["common_total_unexplained_eur"] - 2.0) < 1e-9
    assert out["common_total_difference_eur"] == 3.5 + 3.5 + 0.0


def _net_led(d: str, total: float) -> SimpleNamespace:
    return SimpleNamespace(date=d, total_eur=total, self_consumption_total_eur=0.0)


def test_ledger_rows_mismatch_names_missing_day_and_difference() -> None:  # AC-2
    ledger = [_net_led(f"2026-12-{d:02d}", 1.0) for d in (15, 16, 17)]
    rows = [FinanceDay(date=f"2026-12-{d:02d}", net_result_eur=1.0) for d in (15, 17)]
    out = savings_reconciliation(ledger, rows)["ledger_rows"]
    assert out["status"] == "mismatch"
    assert out["missing_rows_for_days"] == ["2026-12-16"]
    assert out["difference_eur"] == 1.0


def test_ledger_rows_ok_within_tolerance_and_flags_backfill() -> None:
    ledger = [_net_led("2026-12-15", 1.0), _net_led("2026-12-16", 2.0)]
    rows = [
        FinanceDay(date="2026-12-15", net_result_eur=1.005),
        FinanceDay(
            date="2026-12-16", net_result_eur=2.0, data_source="ledger_backfill"
        ),
    ]
    out = savings_reconciliation(ledger, rows)["ledger_rows"]
    assert out["status"] == "ok"
    assert out["backfilled_days"] == ["2026-12-16"]


def _split_inputs():
    ledger = [
        _led("2026-12-01", 5.0, 1.0),
        _led("2026-12-02", 4.0, 1.0),
        _led("2026-12-03", 3.0, 1.0),
    ]
    fin = [
        _fin("2026-12-02", 4.0, 3.0),
        _fin("2026-12-03", 2.0, 1.5),
        _fin("2026-12-04", 3.0, 1.0),
    ]
    return ledger, fin


def test_headline_gap_split_residual_zero_when_headlines_are_row_sums() -> None:
    ledger, fin = _split_inputs()
    # ledger savings 4, 3, 2; evaluation savings (common) 1, 0.5; only 2.0
    out = savings_reconciliation(
        ledger,
        fin,
        {"value": 9.0, "days": 3, "window": "2026-12-01/2026-12-03"},
        {"value": 3.5, "days": 3, "window": "2026-12-02/2026-12-04"},
    )
    split = out["headline_gap_split"]
    assert split["ledger_only_eur"] == 4.0
    assert split["evaluation_only_eur"] == 2.0
    assert split["common_days_difference_eur"] == 3.5
    assert split["headline_gap_eur"] == 5.5
    assert abs(split["headline_gap_residual_eur"]) < 1e-9
    assert split["reason"] is None


def test_headline_gap_split_nonzero_residual_formula() -> None:
    ledger, fin = _split_inputs()
    out = savings_reconciliation(ledger, fin, {"value": 10.0}, {"value": 3.0})[
        "headline_gap_split"
    ]
    assert out["headline_gap_eur"] == 7.0
    assert abs(out["headline_gap_residual_eur"] - (7.0 - 3.5 - 4.0 + 2.0)) < 1e-9


def test_headline_gap_split_none_when_figure_or_headline_missing() -> None:
    ledger, fin = _split_inputs()
    ledger.append(_led("2026-12-05", 1.0, None))
    out = savings_reconciliation(ledger, fin, {"value": 9.0}, {"value": 3.5})
    split = out["headline_gap_split"]
    assert split["ledger_only_eur"] is None
    assert "2026-12-05" in split["reason"]
    assert split["evaluation_only_eur"] == 2.0
    assert split["headline_gap_residual_eur"] is None
    assert split["headline_gap_eur"] == 5.5
    # missing headline value and no common date
    no_head = savings_reconciliation(*_split_inputs())["headline_gap_split"]
    assert no_head["headline_gap_eur"] is None
    assert no_head["headline_gap_residual_eur"] is None
    none_common = savings_reconciliation(
        [_led("2026-12-01", 5.0, 1.0)],
        [_fin("2026-12-02", 4.0, 3.0)],
        {"value": 4.0},
        {"value": 1.0},
    )["headline_gap_split"]
    assert none_common["common_days_difference_eur"] is None
    assert none_common["headline_gap_residual_eur"] is None
    assert none_common["ledger_only_eur"] == 4.0


def test_empty_sources_have_split_and_windows() -> None:
    out = savings_reconciliation(None, [])
    split = out["headline_gap_split"]
    assert split["ledger_only_eur"] == 0.0 and split["evaluation_only_eur"] == 0.0
    assert split["headline_gap_residual_eur"] is None
    assert out["windows"] == {
        "ledger": {"window": None, "dates": []},
        "last_7_days": {"window": None, "dates": []},
        "month": {"window": None, "dates": []},
    }


def test_windows_dates_by_bounds_and_stored_figure() -> None:
    ledger, fin = _split_inputs()
    ledger.append(_led("2026-12-05", 1.0, None))
    out = savings_reconciliation(
        ledger,
        fin,
        {"value": 1.0, "window": "2026-12-01/2026-12-05"},
        {},
        {"last_7_days": "2026-12-03/2026-12-04", "month": "garbage"},
    )["windows"]
    assert out["ledger"]["dates"] == ["2026-12-01", "2026-12-02", "2026-12-03"]
    assert out["last_7_days"] == {
        "window": "2026-12-03/2026-12-04",
        "dates": ["2026-12-03", "2026-12-04"],
    }
    assert out["month"] == {"window": "garbage", "dates": []}


_LED_F = {
    "total_eur": 11.0,
    "self_consumption_total_eur": 7.0,
    "self_consumption_realized_eur": 6.5,
    "import_saving_eur": 5.5,
    "export_gain_eur": 4.5,
    "wear_eur": 0.75,
    "soc_adjust_eur": 1.25,
}
_EV_F = {
    "plain_self_consumption_cost_eur": 3.0,
    "actual_net_cost_eur": 2.0,
    "cost_without_battery_eur": 9.5,
    "wear_eur": 0.5,
    "stored_value_eur": 0.25,
    "price_revaluation_eur": 0.125,
    "meter_basis_diff_eur": 0.0625,
}


def _comp_row(led: dict, ev: dict) -> dict:
    out = savings_reconciliation(
        [SimpleNamespace(date="2026-12-01", **led)],
        [FinanceDay(date="2026-12-01", **ev)],
    )
    return out["rows"][0]["components"]


def test_components_verbatim_with_three_diffs() -> None:
    c = _comp_row(_LED_F, _EV_F)
    assert c["ledger"] == _LED_F
    assert c["evaluation"] == _EV_F
    assert c["missing"] == {}
    assert c["diff"] == {
        "wear_eur": 0.25,
        "stored_value_vs_soc_adjust_eur": 1.0,
        "baseline_total_vs_plain_cost_eur": 10.0,
    }


def test_components_legacy_missing_and_non_numeric_are_none() -> None:
    led = {k: v for k, v in _LED_F.items() if k != "self_consumption_realized_eur"}
    led["wear_eur"] = "bad"
    ev = dict(_EV_F, stored_value_eur=None)
    c = _comp_row(led, ev)
    assert c["ledger"]["self_consumption_realized_eur"] is None
    assert c["ledger"]["wear_eur"] is None
    assert c["evaluation"]["stored_value_eur"] is None
    assert c["missing"] == {
        "ledger.self_consumption_realized_eur": "not_stored",
        "ledger.wear_eur": "not_stored",
        "evaluation.stored_value_eur": "not_stored",
    }
    assert c["diff"]["wear_eur"] is None
    assert c["diff"]["stored_value_vs_soc_adjust_eur"] is None
    assert c["diff"]["baseline_total_vs_plain_cost_eur"] == 10.0


def test_components_when_a_side_has_no_fields() -> None:
    c = _comp_row({}, _EV_F)
    assert all(v is None for v in c["ledger"].values())
    assert all(v is None for v in c["diff"].values())
    assert len(c["missing"]) == 7


def test_ac1_baseline_soc_value_term_shrinks_unexplained() -> None:
    led, fin = _terms_pair(1.5, 0.3, plain=1.0, realized=0.4)
    row = savings_reconciliation([led], [fin])["rows"][0]
    assert abs(row["terms"]["baseline_soc_value_eur"] - 0.6) < 1e-9
    assert abs(row["explained_eur"] - 2.4) < 1e-9
    assert abs(row["unexplained_eur"] - 1.1) < 1e-9  # was 1.7 without the term


def test_ac2_missing_realized_gives_none_term_and_none_explained() -> None:
    led, fin = _terms_pair(1.5, 0.3, realized=None)
    out = savings_reconciliation([led], [fin])
    row = out["rows"][0]
    assert row["terms"]["baseline_soc_value_eur"] is None
    assert row["explained_eur"] is None
    assert row["unexplained_eur"] is None
    assert row["difference_eur"] == 3.5


def test_ac3_totals_sum_only_days_with_all_terms() -> None:
    a_led, a_fin = _terms_pair(1.0, 0.5, realized=0.5)
    b_led, b_fin = _terms_pair(1.0, 0.5, realized=None)
    b_led.date = b_fin.date = "2026-12-02"
    out = savings_reconciliation([a_led, b_led], [a_fin, b_fin])
    assert abs(out["common_total_explained_eur"] - 2.0) < 1e-9
    assert abs(out["common_total_unexplained_eur"] - 1.5) < 1e-9
    assert out["common_total_difference_eur"] == 7.0


def _bridge_fin(d: str, base, real, cash, wear, stored) -> FinanceDay:
    return FinanceDay(
        date=d,
        plain_self_consumption_cost_eur=base,
        actual_net_cost_eur=real,
        cash_saving_eur=cash,
        wear_eur=wear,
        stored_value_eur=stored,
    )


def test_bridge_ac1_cash_to_ledger_to_evaluation() -> None:
    led = _led("2026-12-31", 1.3267, 1.25)
    led.wear_eur = 0.0931
    led.soc_adjust_eur = 0.0412
    out = savings_reconciliation(
        [led], [_bridge_fin("2026-12-31", 2.113, 2.17, 0.2817, 0.1248, 0.02)]
    )
    bridge = out["rows"][0]["bridge"]
    assert bridge["informational"] is True
    assert bridge["reasons"] == []
    inputs, steps = bridge["inputs"], bridge["steps"]
    assert inputs["cash_saving_eur"] == 0.2817
    assert inputs["wear_eur"] == 0.1248
    assert inputs["stored_value_eur"] == 0.02
    assert inputs["ledger_wear_eur"] == 0.0931
    assert inputs["ledger_soc_adjust_eur"] == 0.0412
    assert abs(inputs["ledger_saving_eur"] - 0.0767) < 1e-9
    assert abs(inputs["evaluation_saving_eur"] - -0.057) < 1e-9
    assert abs(steps["cash_minus_wear_plus_stored_eur"] - 0.1769) < 1e-9
    assert abs(steps["cash_to_ledger_remainder_eur"] - -0.1002) < 1e-9
    assert abs(steps["ledger_to_evaluation_difference_eur"] - 0.1337) < 1e-9
    assert (
        steps["ledger_to_evaluation_difference_eur"] == out["rows"][0]["difference_eur"]
    )
    assert steps["unexplained_eur"] == out["rows"][0]["unexplained_eur"]
    json.dumps(out)


def test_bridge_missing_input_is_none_with_named_reason() -> None:
    out = savings_reconciliation(
        [_led("2026-12-31", 1.3267, 1.25)],
        [_bridge_fin("2026-12-31", 2.113, 2.17, 0.2817, None, 0.02)],
    )
    row = out["rows"][0]
    steps = row["bridge"]["steps"]
    assert row["bridge"]["inputs"]["wear_eur"] is None
    assert steps["cash_minus_wear_plus_stored_eur"] is None
    assert steps["cash_to_ledger_remainder_eur"] is None
    assert row["bridge"]["reasons"] == ["wear_eur missing"]
    # second leg unaffected
    assert abs(steps["ledger_to_evaluation_difference_eur"] - 0.1337) < 1e-9
    assert out["common_total_cash_to_ledger_remainder_eur"] is None


def test_bridge_existing_values_unchanged_and_not_in_other_totals() -> None:
    led = _led("2026-12-31", 1.3267, 1.25)
    with_bridge = savings_reconciliation(
        [led], [_bridge_fin("2026-12-31", 2.113, 2.17, 0.2817, 0.1248, 0.02)]
    )
    without = savings_reconciliation([led], [_fin("2026-12-31", 2.113, 2.17)])
    for key in (
        "common_total_ledger_eur",
        "common_total_evaluation_eur",
        "common_total_difference_eur",
        "common_total_explained_eur",
        "common_total_unexplained_eur",
        "headline_gap_split",
    ):
        assert with_bridge[key] == without[key], key
    a, b = with_bridge["rows"][0], without["rows"][0]
    for key in b:
        if key in ("bridge", "components", "evaluation_stored_value_eur"):
            continue
        assert a[key] == b[key], key


def test_bridge_common_total_sums_only_complete_days() -> None:
    out = savings_reconciliation(
        [
            _led("2026-12-29", 1.5123, 1.4),  # remainder below
            _led("2026-12-30", 1.3267, 1.25),
            _led("2026-12-31", 1.3267, 1.25),
        ],
        [
            _bridge_fin("2026-12-29", 2.0, 1.9, 0.3111, 0.1, 0.0213),
            _bridge_fin("2026-12-30", 2.113, 2.17, 0.2817, 0.1248, 0.02),
            _bridge_fin("2026-12-31", 2.113, 2.17, 0.2817, None, 0.02),
        ],
    )
    day1 = 1.5123 - 1.4 - (0.3111 - 0.1 + 0.0213)
    day2 = (1.3267 - 1.25) - (0.2817 - 0.1248 + 0.02)
    total = out["common_total_cash_to_ledger_remainder_eur"]
    assert abs(total - (day1 + day2)) < 1e-9
