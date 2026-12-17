"""Insight diagnostics block."""

from __future__ import annotations

import json
import re
from types import SimpleNamespace

from custom_components.alpha_ems_manager.ems.insight.report import insight_report

_ENTITY_ID = re.compile(r"^[a-z_]+\.[a-z0-9_]+$")


def _strings(value):
    if isinstance(value, dict):
        for v in value.values():
            yield from _strings(v)
    elif isinstance(value, str):
        yield value


def test_all_none_when_nothing_is_known() -> None:
    out = insight_report(None, None, None, None)
    assert out["comparison"] == {
        "delta_eur": None,
        "soc_adjusted_delta_eur": None,
        "dp_end_soc_kwh": None,
        "lp_end_soc_kwh": None,
    }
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
        plan_net_cost_eur=1.5,
        plan_terminal_value_eur=0.4,
        plan_terminal_slope_eur_kwh=0.21,
        plan_terminal_basis="scenario_tail",
        net_today_eur=0.2,
        net_month_eur=3.0,
    )
    cmp = SimpleNamespace(
        delta_eur=0.5, a_end_soc_kwh=5.0, b_end_soc_kwh=4.0, soc_price_eur_kwh=0.1
    )
    q = SimpleNamespace(coverage=0.8, bias=-0.1, n=100, calibrated=True)
    m = SimpleNamespace(lost_eur=0.7, bound_label="upper-bound")
    out = insight_report(snap, cmp, q, m)
    assert out["active_strategy"] == "lp"
    assert out["plan_terminal_slope_eur_kwh"] == 0.21
    assert out["plan_terminal_basis"] == "scenario_tail"
    assert out["comparison"]["soc_adjusted_delta_eur"] == 0.5
    assert abs(out["comparison"]["delta_eur"] - 0.4) < 1e-9
    assert out["comparison"]["dp_end_soc_kwh"] == 5.0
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
        active_strategy="sensor.house_load", fallback_reason="free text"
    )
    m = SimpleNamespace(lost_eur=float("nan"), bound_label="sensor.x_y")
    out = insight_report(snap, None, None, m)
    assert out["active_strategy"] is None
    assert out["fallback_reason"] is None
    assert out["plan_terminal_basis"] is None
    assert out["plan_terminal_slope_eur_kwh"] is None
    assert out["missed"]["lost_eur"] is None
    assert out["missed"]["bound_label"] is None
    assert out["missed"]["reason"] == "not_computed"
    assert not any(_ENTITY_ID.match(s) for s in _strings(out))


def test_curtailment_key_is_none_without_the_argument() -> None:
    assert insight_report(None, None, None, None)["curtailment"] is None


def test_curtailment_is_always_marked_not_executable() -> None:
    from custom_components.alpha_ems_manager.ems.insight.missed import CurtailValue

    out = insight_report(None, None, None, None, curtail=CurtailValue(1.5, 3.0))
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
    return insight_report(None, None, None, None, weather_quality=block)[
        "weather_quality"
    ]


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
    assert insight_report(None, None, None, None)["weather_quality"] is None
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
        None, None, None, None, stored_day="2026-12-16", stored_record=_STORED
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
    out = insight_report(
        None, None, None, m, stored_day="2026-12-16", stored_record=_STORED
    )
    assert out["missed"]["source"] == "memory"
    assert out["missed"]["lost_eur"] == 0.7
    assert out["missed"]["day"] is None


def test_missed_stored_not_computed_gives_its_reason() -> None:
    record = {"regret_eur": {"label": "not computed", "reason": "no_prices"}}
    out = insight_report(
        None, None, None, None, stored_day="2026-12-16", stored_record=record
    )
    assert out["missed"]["lost_eur"] is None
    assert out["missed"]["reason"] == "no_prices"
    assert out["missed"]["source"] == "stored"
    unknown = {"regret_eur": {"label": "not computed", "reason": "weird"}}
    out = insight_report(None, None, None, None, stored_day="d", stored_record=unknown)
    assert out["missed"]["reason"] == "not_computed"
