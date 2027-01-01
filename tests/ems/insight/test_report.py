"""Insight diagnostics block."""

from __future__ import annotations

import json
import re
from types import SimpleNamespace

import pytest

from custom_components.alpha_ems_manager.ems.insight.report import insight_report

_ENTITY_ID = re.compile(r"^[a-z_]+\.[a-z0-9_]+$")


def _strings(value):
    if isinstance(value, dict):
        for v in value.values():
            yield from _strings(v)
    elif isinstance(value, str):
        yield value


def test_all_none_when_nothing_is_known() -> None:
    out = insight_report(None, None, None)
    assert out["comparison"]["day"] is None
    assert out["comparison"]["reason"] == "no_closed_day"
    for key in (
        "realised_cost_eur",
        "baseline_cost_eur",
        "hindsight_cost_eur",
        "regret_eur",
        "issued_plan_cost_eur",
        "saving_vs_baseline_eur",
        "realised_end_soc_kwh",
        "baseline_end_soc_kwh",
        "baseline_reserve_respected",
        "baseline_end_soc_below_reserve_kwh",
    ):
        assert out["comparison"][key] is None
    assert out["forecast_quality"]["n"] is None
    assert out["missed"] == {
        "lost_eur": None,
        "bound_label": None,
        "day": None,
        "regret_eur": None,
        "source": None,
        "reason": "no_closed_day",
    }
    assert out["active_strategy"] is None
    json.dumps(out)


def test_values_are_passed_through() -> None:
    snap = SimpleNamespace(
        active_strategy="lp",
        fallback_reason="solver_timeout",
        solve_time_ms=12.5,
        plan_horizon_h=24.0,
        plan_horizon_steps=96,
        plan_horizon_limit_reason="prices_short",
        plan_day2_pv_used=True,
        plan_net_cost_eur=1.5,
        plan_terminal_value_eur=0.4,
        plan_terminal_slope_eur_kwh=0.21,
        plan_terminal_basis="scenario_tail",
        net_today_eur=0.2,
        net_month_eur=3.0,
    )
    q = SimpleNamespace(coverage=0.8, bias=-0.1, n=100, calibrated=True)
    m = SimpleNamespace(lost_eur=0.7, bound_label="upper-bound")
    out = insight_report(snap, q, m)
    assert out["active_strategy"] == "lp"
    assert out["plan_terminal_slope_eur_kwh"] == 0.21
    assert out["plan_terminal_basis"] == "scenario_tail"
    snap.plan_terminal_basis = "horizon_tail_filled"
    out = insight_report(snap, q, m)
    assert out["plan_terminal_basis"] == "horizon_tail_filled"
    assert out["plan_horizon_h"] == 24.0
    assert out["plan_horizon_steps"] == 96.0
    assert out["plan_horizon_limit_reason"] == "prices_short"
    assert out["plan_day2_pv_used"] is True
    assert out["forecast_quality"] == {
        "coverage": 0.8,
        "bias": -0.1,
        "n": 100,
        "calibrated": True,
    }
    assert out["missed"] == {
        "lost_eur": 0.7,
        "bound_label": "upper-bound",
        "day": None,
        "regret_eur": None,
        "source": "memory",
        "reason": None,
    }
    json.dumps(out)


def test_strings_outside_the_closed_enums_are_dropped() -> None:
    snap = SimpleNamespace(
        active_strategy="sensor.house_load",
        fallback_reason="free text",
        plan_horizon_limit_reason="because",
        plan_day2_pv_used="yes",
    )
    m = SimpleNamespace(lost_eur=float("nan"), bound_label="sensor.x_y")
    out = insight_report(snap, None, m)
    assert out["active_strategy"] is None
    assert out["fallback_reason"] is None
    assert out["plan_terminal_basis"] is None
    assert out["plan_terminal_slope_eur_kwh"] is None
    assert out["plan_horizon_limit_reason"] is None
    assert out["plan_day2_pv_used"] is None
    assert out["missed"]["lost_eur"] is None
    assert out["missed"]["bound_label"] is None
    assert out["missed"]["reason"] == "not_computed"
    assert not any(_ENTITY_ID.match(s) for s in _strings(out))


def test_curtailment_key_is_none_without_the_argument() -> None:
    assert insight_report(None, None, None)["curtailment"] is None


def test_curtailment_is_always_marked_not_executable() -> None:
    from custom_components.alpha_ems_manager.ems.insight.missed import CurtailValue

    out = insight_report(None, None, None, curtail=CurtailValue(1.5, 3.0))
    assert out["curtailment"] == {
        "eur": 1.5,
        "kwh_curtailed": 3.0,
        "executable": False,
    }
    json.dumps(out)


def _wq(**over):
    block = {
        "mae_by_lead": {"3h": 1.0, "6h": 2.5, "9h": None},
        "load_r2_with_weather": 0.8,
        "load_r2_without_weather": 0.3,
        "r2_basis": "in_sample",
        "n": 90,
    }
    block.update(over)
    return insight_report(None, None, None, weather_quality=block)["weather_quality"]


def test_mae_by_lead_published() -> None:
    out = _wq()
    assert out["mae_by_lead"] == {"3h": 1.0, "6h": 2.5, "9h": None}
    assert out["worst_bucket"] == {"bucket": "6h", "mae": 2.5}
    assert _wq(mae_by_lead={"3h": None})["worst_bucket"] is None
    json.dumps(out)


def test_r2_with_without_weather() -> None:
    out = _wq()
    assert out["load_r2_with_weather"] == 0.8
    assert out["load_r2_without_weather"] == 0.3
    assert out["r2_basis"] == "in_sample"


def test_in_sample_r2_is_labelled_upper_estimate() -> None:
    assert "upper estimate" in _wq(r2_basis="in_sample")["note"]
    assert "upper estimate" not in _wq(r2_basis="holdout")["note"]


def test_no_data_reports_none() -> None:
    assert insight_report(None, None, None)["weather_quality"] is None
    out = _wq(
        mae_by_lead={"3h": None},
        load_r2_with_weather=None,
        load_r2_without_weather=None,
    )
    assert out["mae_by_lead"] == {"3h": None}
    assert out["load_r2_with_weather"] is None
    assert out["load_r2_without_weather"] is None


def test_weather_quality_drops_foreign_keys_and_strings() -> None:
    out = _wq(mae_by_lead={"sensor.secret": 1.0, "3h": 1.0}, r2_basis="free text")
    assert out["mae_by_lead"] == {"3h": 1.0}
    assert out["r2_basis"] is None and out["note"] is None


def test_every_published_fallback_reason_survives_the_report():
    from custom_components.alpha_ems_manager.const import NG_FALLBACK_REASON_OPTIONS
    from custom_components.alpha_ems_manager.ems.insight import report

    # ``none`` is a sensor-only state (the LP steers); the report never carries it.
    assert set(NG_FALLBACK_REASON_OPTIONS) - {"none"} == report.FALLBACK_REASONS
    for reason in report.FALLBACK_REASONS:
        assert report._enum(reason, report.FALLBACK_REASONS) == reason


_STORED = {
    "regret_eur": {"value": 1.25, "label": "model"},
    "bound_label": "near_upper_bound",
}


def test_missed_falls_back_to_the_stored_evaluation() -> None:
    out = insight_report(
        None, None, None, stored_day="2026-12-16", stored_record=_STORED
    )
    assert out["missed"] == {
        "lost_eur": 1.25,
        "bound_label": "near-upper-bound",
        "day": "2026-12-16",
        "regret_eur": 1.25,
        "source": "stored",
        "reason": None,
    }


def test_missed_memory_report_wins_over_the_stored_record() -> None:
    from types import SimpleNamespace

    m = SimpleNamespace(lost_eur=0.7, bound_label="upper-bound")
    out = insight_report(None, None, m, stored_day="2026-12-16", stored_record=_STORED)
    assert out["missed"]["source"] == "memory"
    assert out["missed"]["lost_eur"] == 0.7
    assert out["missed"]["day"] is None


def test_missed_stored_not_computed_gives_its_reason() -> None:
    record = {"regret_eur": {"label": "not computed", "reason": "no_prices"}}
    out = insight_report(
        None, None, None, stored_day="2026-12-16", stored_record=record
    )
    assert out["missed"]["lost_eur"] is None
    assert out["missed"]["reason"] == "no_prices"
    assert out["missed"]["source"] == "stored"
    unknown = {"regret_eur": {"label": "not computed", "reason": "weird"}}
    out = insight_report(None, None, None, stored_day="d", stored_record=unknown)
    assert out["missed"]["reason"] == "not_computed"


_SETTLED = {
    "realised_cost_eur": {"value": 2.0, "label": "derived"},
    "baseline_cost_eur": {"value": 3.5, "label": "derived"},
    "hindsight_cost_eur": {"value": 1.5, "label": "model"},
    "regret_eur": {"value": 0.5, "label": "model"},
    "end_soc_kwh": {
        "realised": {"value": 4.0, "label": "derived"},
        "hindsight": {"value": 5.0, "label": "model"},
        "baseline": {"value": 3.0, "label": "model"},
    },
}


def test_comparison_settles_the_stored_day_in_euros() -> None:
    regret = {"steps": {"issued": {"value": 2.25, "label": "model"}}}
    out = insight_report(
        None,
        None,
        None,
        stored_day="2026-12-16",
        stored_record=_SETTLED,
        stored_regret=regret,
    )["comparison"]
    assert out["day"] == "2026-12-16"
    assert out["realised_cost_eur"] == 2.0
    assert out["baseline_cost_eur"] == 3.5
    assert out["hindsight_cost_eur"] == 1.5
    assert out["regret_eur"] == 0.5
    assert out["issued_plan_cost_eur"] == 2.25
    assert out["saving_vs_baseline_eur"] == 1.5  # baseline - realised
    assert out["basis"] == "baseline_cost_minus_realised_cost"
    assert out["realised_end_soc_kwh"] == 4.0
    assert out["baseline_end_soc_kwh"] == 3.0
    assert out["labels"]["realised_cost_eur"] == "derived"
    assert out["labels"]["hindsight_cost_eur"] == "model"
    assert out["labels"]["saving_vs_baseline_eur"] == "derived"
    assert out["reason"] is None
    json.dumps(out)


def _baseline_record(soc: float | None) -> dict:
    record = {**_SETTLED}
    record["end_soc_kwh"] = (
        {"baseline": {"value": soc, "label": "model"}} if soc is not None else {}
    )
    return record


def test_comparison_baseline_below_reserve() -> None:
    out = insight_report(
        None,
        None,
        None,
        stored_day="d",
        stored_record=_baseline_record(2.5),
        reserve_kwh=9.1,
    )["comparison"]
    assert out["baseline_reserve_respected"] is False
    assert out["baseline_end_soc_below_reserve_kwh"] == 6.6
    assert "baseline_reserve_is_current_reserve" in out["flags"]
    assert out["labels"]["baseline_reserve_respected"] == "model"
    assert out["labels"]["baseline_end_soc_below_reserve_kwh"] == "model"


def test_comparison_baseline_at_or_above_reserve() -> None:
    for soc in (9.1, 12.0):
        out = insight_report(
            None,
            None,
            None,
            stored_day="d",
            stored_record=_baseline_record(soc),
            reserve_kwh=9.1,
        )["comparison"]
        assert out["baseline_reserve_respected"] is True
        assert out["baseline_end_soc_below_reserve_kwh"] == 0.0


def test_comparison_baseline_reserve_unknown_is_none() -> None:
    base = insight_report(None, None, None, stored_day="d", stored_record=_SETTLED)
    no_reserve = base["comparison"]
    assert no_reserve["baseline_reserve_respected"] is None
    assert no_reserve["baseline_end_soc_below_reserve_kwh"] is None
    assert "baseline_reserve_is_current_reserve" not in no_reserve["flags"]
    no_soc = insight_report(
        None,
        None,
        None,
        stored_day="d",
        stored_record=_baseline_record(None),
        reserve_kwh=9.1,
    )["comparison"]
    assert no_soc["baseline_reserve_respected"] is None
    assert no_soc["baseline_end_soc_below_reserve_kwh"] is None
    # Figures and reason are identical with and without the reserve.
    with_reserve = insight_report(
        None, None, None, stored_day="d", stored_record=_SETTLED, reserve_kwh=9.1
    )["comparison"]
    for key in ("baseline_cost_eur", "saving_vs_baseline_eur", "reason"):
        assert with_reserve[key] == no_reserve[key]


def test_comparison_saving_is_model_labelled_when_an_input_is() -> None:
    record = {**_SETTLED, "baseline_cost_eur": {"value": 3.5, "label": "model"}}
    out = insight_report(None, None, None, stored_day="d", stored_record=record)
    assert out["comparison"]["labels"]["saving_vs_baseline_eur"] == "model"


def test_comparison_without_a_ladder_has_no_issued_cost() -> None:
    out = insight_report(None, None, None, stored_day="d", stored_record=_SETTLED)
    assert out["comparison"]["issued_plan_cost_eur"] is None
    assert out["comparison"]["regret_eur"] == 0.5


def test_comparison_names_the_reason_for_a_missing_figure() -> None:
    record = {
        **_SETTLED,
        "baseline_cost_eur": {"label": "not computed", "reason": "no_baseline"},
    }
    out = insight_report(None, None, None, stored_day="d", stored_record=record)
    cmp = out["comparison"]
    assert cmp["baseline_cost_eur"] is None
    assert cmp["saving_vs_baseline_eur"] is None
    assert cmp["basis"] is None
    assert cmp["realised_cost_eur"] == 2.0
    assert cmp["reason"] == "no_baseline"


_SET = {
    "round_trip_percent": 88.0,
    "round_trip_source": "learned",
    "wear_eur_per_dc_kwh": 0.03,
    "wear_source": "derived",
}


def _settle(record, **kw):
    return insight_report(None, None, None, stored_day="d", stored_record=record, **kw)[
        "comparison"
    ]


def test_settlement_assumptions_block() -> None:
    cmp = _settle(_SETTLED, assumptions=_SET)
    assert cmp["assumptions"] == _SET
    assert set(cmp["sections"]) == {"realised", "baseline", "hindsight", "issued_plan"}
    assert all(
        s["assumptions_ref"] == "comparison.assumptions"
        for s in cmp["sections"].values()
    )
    assert cmp["assumptions_mismatch"] is False
    assert cmp["assumptions_mismatch_fields"] == []
    assert cmp["flags"] == []
    json.dumps(cmp)


def test_settlement_old_record_loads() -> None:
    cmp = _settle(_SETTLED)
    assert cmp["assumptions"] is None
    assert "assumptions_unrecorded" in cmp["flags"]
    assert cmp["realised_cost_eur"] == 2.0
    # A record that carries the set itself is read without the keyword.
    assert _settle({**_SETTLED, "assumptions": _SET})["assumptions"] == _SET
    assert _settle({**_SETTLED, "assumptions": "junk"})["assumptions"] is None


def test_settlement_assumption_mismatch_flagged() -> None:
    record = {
        **_SETTLED,
        "baseline_cost_eur": {
            "value": 3.5,
            "label": "model",
            "round_trip_percent": 90.0,
            "wear_eur_per_dc_kwh": 0.03,
        },
    }
    regret = {
        "steps": {
            "issued": {"value": 2.0, "label": "model", "wear_eur_per_dc_kwh": 0.05}
        }
    }
    cmp = _settle(record, stored_regret=regret, assumptions=_SET)
    assert cmp["assumptions_mismatch"] is True
    assert cmp["assumptions_mismatch_fields"] == [
        "round_trip_percent",
        "wear_eur_per_dc_kwh",
    ]
    assert cmp["sections"]["baseline"]["assumptions_mismatch_fields"] == [
        "round_trip_percent"
    ]
    assert cmp["sections"]["issued_plan"]["assumptions_mismatch_fields"] == [
        "wear_eur_per_dc_kwh"
    ]
    assert cmp["sections"]["realised"]["assumptions_mismatch"] is False
    same = {**_SETTLED, "realised_cost_eur": {"value": 2.0, "round_trip_percent": 88.0}}
    cmp = _settle(same, assumptions=_SET)
    assert cmp["assumptions_mismatch"] is False


def test_price_fill_detail_is_whitelisted() -> None:
    fill = {
        "filled_quarters": 4,
        "total_quarters": 10,
        "source": "local_forecast",
        "forecast_first_start": "2027-01-05T10:00:00+00:00",
        "forecast_last_start": "free text",
        "supplier_series_end": "2027-01-05T10:00:00+00:00",
        "filled_with_published_market": 3,
        "supplier_today_state": "available",
        "supplier_tomorrow_state": "sensor.secret_entity",
        "forecast_mode": "flat",
        "forecast_history_days": 5,
        "forecast_quality": "sensor.secret_entity",
        "prices_estimated": True,
        "first_estimated_start": "2027-01-05T10:00:00+00:00",
    }
    out = insight_report(None, None, None, price_fill=fill)["price_fill"]
    assert out["prices_estimated"] is True
    assert out["first_estimated_start"] == "2027-01-05T10:00:00+00:00"
    bad = {**fill, "prices_estimated": "yes", "first_estimated_start": "free text"}
    bad_out = insight_report(None, None, None, price_fill=bad)["price_fill"]
    assert bad_out["prices_estimated"] is None
    assert bad_out["first_estimated_start"] is None
    assert out["forecast_mode"] == "flat"
    assert out["forecast_history_days"] == 5
    assert out["forecast_quality"] is None
    hostile = {**fill, "forecast_mode": "free text", "forecast_history_days": "many"}
    out2 = insight_report(None, None, None, price_fill=hostile)["price_fill"]
    assert out2["forecast_mode"] is None
    assert out2["forecast_history_days"] is None
    assert out["forecast_first_start"] == "2027-01-05T10:00:00+00:00"
    assert out["forecast_last_start"] is None
    assert out["supplier_series_end"] == "2027-01-05T10:00:00+00:00"
    assert out["filled_with_published_market"] == 3
    assert out["supplier_today_state"] == "available"
    assert out["supplier_tomorrow_state"] is None


def test_not_computed_day_with_assumptions_has_no_unrecorded_flag() -> None:
    from custom_components.alpha_ems_manager.ems.insight.daily_evaluation import (
        not_computed_record,
    )

    record = not_computed_record("incomplete_inputs", assumptions=_SET)
    cmp = _settle(record)
    assert cmp["reason"] == "incomplete_inputs"
    assert cmp["assumptions"] == _SET
    assert "assumptions_unrecorded" not in cmp["flags"]
    assert "assumptions_unrecorded" in _settle(not_computed_record("x"))["flags"]


def test_partial_coverage_is_flagged_and_shown() -> None:
    cmp = _settle(
        {**_SETTLED, "coverage_quarters": 95, "flags": ["partial_coverage"]},
        assumptions=_SET,
    )
    assert cmp["coverage_quarters"] == 95
    assert "partial_coverage" in cmp["flags"]
    full = _settle({**_SETTLED, "coverage_quarters": 96}, assumptions=_SET)
    assert full["coverage_quarters"] == 96 and full["flags"] == []


def test_not_computed_record_shows_the_coverage_count_only_when_stored() -> None:
    from custom_components.alpha_ems_manager.ems.insight.daily_evaluation import (
        not_computed_record,
    )

    old = _settle(not_computed_record("incomplete_inputs"))
    assert old["coverage_quarters"] is None
    new = _settle(
        not_computed_record(
            "incomplete_inputs", coverage_quarters=89, min_coverage_quarters=90
        )
    )
    assert new["coverage_quarters"] == 89


def test_report_shows_cash_stored_value_and_sum() -> None:
    snap = SimpleNamespace(net_today_eur=-0.5, soc_revaluation_today_eur=0.669)
    out = insight_report(snap, None, None)
    assert out["cash_result_today_eur"] == -0.5
    assert out["stored_value_today_eur"] == 0.669
    assert out["net_incl_stored_value_today_eur"] == pytest.approx(0.169)


@pytest.mark.parametrize("value", [0.0, -0.5, 1.25, None])
def test_cash_result_equals_net_today(value) -> None:
    snap = SimpleNamespace(net_today_eur=value, soc_revaluation_today_eur=0.0)
    out = insight_report(snap, None, None)
    assert out["cash_result_today_eur"] == out["net_today_eur"]
    if value is None:
        assert out["cash_result_today_eur"] is None
        assert out["net_today_eur"] is None
        assert out["net_incl_stored_value_today_eur"] is None
    else:
        assert out["cash_result_today_eur"] == value


def test_report_sum_is_none_without_stored_value() -> None:
    out = insight_report(SimpleNamespace(net_today_eur=-0.5), None, None)
    assert out["net_incl_stored_value_today_eur"] is None


def test_terminal_share_and_breakeven_are_published_with_a_threshold() -> None:
    snap = SimpleNamespace(
        plan_terminal_value_eur=3.59,
        plan_terminal_breakeven_avoided_ac_eur_kwh=0.159123,
    )
    out = insight_report(snap, None, None, trading_gain=0.59)
    assert out["plan_terminal_share"] == pytest.approx(6.0847, abs=1e-3)
    assert out["plan_terminal_breakeven_avoided_ac_eur_kwh"] == pytest.approx(0.159123)
    expl = out["plan_terminal_share_explanation"]
    assert expl["unit"] == "ratio"
    assert "6.1" in expl["en"] and "0.159" in expl["nl"]
    # Below the threshold the share is shown but not explained.
    low = insight_report(snap, None, None, trading_gain=3.0)
    assert low["plan_terminal_share"] == pytest.approx(1.1967, abs=1e-3)
    assert low["plan_terminal_share_explanation"] is None
    # No positive gain: no share, no explanation.
    for gain in (None, 0.0, -1.0):
        none = insight_report(snap, None, None, trading_gain=gain)
        assert none["plan_terminal_share"] is None
        assert none["plan_terminal_share_explanation"] is None
    json.dumps(out)


def test_report_tolerates_a_snapshot_with_every_plan_field_cleared() -> None:
    snap = SimpleNamespace(
        active_strategy="native",
        fallback_reason="no_solver",
        solve_time_ms=None,
        plan_horizon_h=None,
        plan_horizon_steps=None,
        plan_horizon_limit_reason=None,
        plan_day2_pv_used=None,
        plan_net_cost_eur=None,
        plan_terminal_value_eur=None,
        plan_terminal_slope_eur_kwh=None,
        plan_terminal_basis=None,
        plan_terminal_breakeven_avoided_ac_eur_kwh=None,
        net_today_eur=0.2,
        net_month_eur=3.0,
    )
    out = insight_report(snap, None, None, trading_gain=0.59)
    for key in (
        "solve_time_ms",
        "plan_horizon_h",
        "plan_net_cost_eur",
        "plan_terminal_value_eur",
        "plan_terminal_slope_eur_kwh",
        "plan_terminal_basis",
        "plan_terminal_share",
        "plan_terminal_breakeven_avoided_ac_eur_kwh",
        "plan_terminal_share_explanation",
    ):
        assert out[key] is None, key
    assert out["fallback_reason"] == "no_solver"
    json.dumps(out)


def test_hindsight_worse_flag_and_gap_are_shown() -> None:
    gaps = {"cost_gap_eur": 0.06, "end_soc_gap_kwh": 3.0}
    cmp = _settle(
        {
            **_SETTLED,
            "flags": ["hindsight_worse_than_baseline"],
            "hindsight_vs_baseline": gaps,
        },
        assumptions=_SET,
    )
    assert "hindsight_worse_than_baseline" in cmp["flags"]
    assert cmp["hindsight_vs_baseline"] == gaps
    old = _settle(_SETTLED, assumptions=_SET)
    assert old["hindsight_vs_baseline"] is None
    assert "hindsight_worse_than_baseline" not in old["flags"]


def test_shadow_blocks_are_published_as_finite_numbers_or_none() -> None:
    snap = SimpleNamespace(
        plan_terminal_detail=(
            ("soc_end_kwh", 5.0),
            ("breakpoints_kwh", (2.0, float("nan"))),
            ("binding_segment", 1),
            ("x_kwh", float("inf")),
            ("terminal_basis", "conservative_outlook"),
            ("outlook_price_eur_kwh", 0.4),
            ("outlook_p25_eur_kwh", 0.2),
            ("trailing_mean_eur_kwh", 0.3),
            ("clamp_eur_kwh", 0.2),
            ("clamp_binding", "p25"),
            ("daytype_proxy", "weekend"),
            ("shadow_slope_eur_kwh", 0.2),
            ("shadow_value_delta_eur", -0.5),
            ("shadow_reason", None),
        ),
        plan_objective_breakdown=(("import_eur", 1.5), ("eta_discharge", None)),
    )
    out = insight_report(snap, None, None)
    assert out["plan_terminal_detail"] == {
        "soc_end_kwh": 5.0,
        "breakpoints_kwh": [2.0, None],
        "binding_segment": 1.0,
        "x_kwh": None,
        "terminal_basis": "conservative_outlook",
        "outlook_price_eur_kwh": 0.4,
        "outlook_p25_eur_kwh": 0.2,
        "trailing_mean_eur_kwh": 0.3,
        "clamp_eur_kwh": 0.2,
        "clamp_binding": "p25",
        "daytype_proxy": "weekend",
        "shadow_slope_eur_kwh": 0.2,
        "shadow_value_delta_eur": -0.5,
        "shadow_reason": None,
    }
    assert out["plan_objective_breakdown"] == {
        "import_eur": 1.5,
        "eta_discharge": None,
    }
    empty = insight_report(None, None, None)
    assert empty["plan_terminal_detail"] is None
    assert empty["plan_objective_breakdown"] is None
    json.dumps(out)
