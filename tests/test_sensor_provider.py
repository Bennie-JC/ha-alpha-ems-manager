"""Household load provider: total includes EV, sum invariant, no double count."""

from __future__ import annotations

from datetime import date, timedelta
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from custom_components.alpha_ems_manager.ems.insight.value_labels import VALUE_LABELS
from custom_components.alpha_ems_manager.sensor_provider import (
    HouseholdLoad,
    household_load_from_record,
    household_load_today,
    unavailable_reason,
)
from custom_components.alpha_ems_manager.storage import DayRecord

DAY = date(2026, 6, 1)


def make_day(measured, ev, ev_expected=True):
    record = DayRecord(day=DAY, tz_key="Europe/Amsterdam")
    record.measured = list(measured) + [None] * (96 - len(measured))
    record.ev = list(ev) + [None] * (96 - len(ev))
    record.ev_expected = [ev_expected] * 96
    record.pv = [None] * 96
    return record


def assert_invariant(load):
    parts = load.base_kwh + load.ev_kwh + sum(load.components_kwh.values())
    assert load.total_kwh == pytest.approx(parts + load.residual_kwh, abs=1e-6)
    assert load.sums_ok is True


def test_ev_less_day():
    load = household_load_from_record(make_day([0.2] * 8, [0.0] * 8))
    assert load.total_kwh == pytest.approx(1.6)
    assert load.base_kwh == pytest.approx(1.6)
    assert load.ev_kwh == pytest.approx(0.0)
    assert_invariant(load)


def test_ev_only_day():
    load = household_load_from_record(make_day([1.5] * 4, [1.5] * 4))
    assert load.total_kwh == pytest.approx(6.0)
    assert load.base_kwh == pytest.approx(0.0)
    assert load.ev_kwh == pytest.approx(6.0)
    assert_invariant(load)


def test_house_meter_containing_ev_counts_ev_once():
    # meter reads 0.3 base + 1.2 EV per quarter: total is the meter, not meter+EV
    load = household_load_from_record(make_day([1.5] * 4, [1.2] * 4))
    assert load.total_kwh == pytest.approx(6.0)
    assert load.base_kwh == pytest.approx(1.2)
    assert load.ev_kwh == pytest.approx(4.8)
    assert load.base_kwh + load.ev_kwh == pytest.approx(load.total_kwh)
    assert_invariant(load)


def test_no_ev_configured_is_not_corrected():
    # ev_expected False and no EV series: base equals the measurement, no subtraction
    record = make_day([0.4] * 4, [None] * 4, ev_expected=False)
    load = household_load_from_record(record)
    assert load.base_kwh == pytest.approx(1.6)
    assert load.total_kwh == pytest.approx(1.6)
    assert_invariant(load)


def test_missing_ev_reading_quarter_counts_total_and_residual():
    record = make_day([0.5, 0.5, 0.5], [0.1, None, 0.1])
    load = household_load_from_record(record)
    assert load.total_kwh == pytest.approx(1.5)
    assert load.base_kwh == pytest.approx(0.8)
    assert load.ev_kwh == pytest.approx(0.2)
    assert load.residual_kwh == pytest.approx(0.5)
    assert_invariant(load)


def test_unsplit_quarters_among_split_ones_go_to_the_residual():
    load = household_load_from_record(make_day([0.5] * 5, [None, None, None, 0.0, 0.0]))
    assert load.total_kwh == pytest.approx(2.5)
    assert load.base_kwh == pytest.approx(1.0)
    assert load.ev_kwh == pytest.approx(0.0)
    assert load.residual_kwh == pytest.approx(1.5)
    assert_invariant(load)


def test_day_with_only_unsplit_quarters_keeps_the_total():
    load = household_load_from_record(make_day([0.5, 0.5], [None, None]))
    assert load.total_kwh == pytest.approx(1.0)
    assert load.base_kwh == pytest.approx(0.0)
    assert load.ev_kwh == pytest.approx(0.0)
    assert_invariant(load)


def test_total_load_is_loose_and_baseline_stays_strict():
    record = make_day([0.5, 0.5], [0.1, None])
    assert record.total_load_at(1) == pytest.approx(0.5)
    assert record.baseline_at(1) is None
    assert record.total_load_at(2) is None  # no measurement


def test_noise_clamp_keeps_sum():
    load = household_load_from_record(make_day([0.50, 0.50], [0.505, 0.0]))
    assert load.sums_ok is True
    assert load.total_kwh == pytest.approx(
        load.base_kwh + load.ev_kwh + load.residual_kwh
    )


def test_missing_sources_give_none_not_exception():
    assert household_load_from_record(None) == HouseholdLoad()
    assert household_load_from_record(make_day([], [])) == HouseholdLoad()
    assert household_load_today(SimpleNamespace()) == HouseholdLoad()
    broken = SimpleNamespace(
        store=SimpleNamespace(days=None),
        lp_plan_view=lambda: 1 / 0,
        display_plan_view=lambda: 1 / 0,
    )
    assert household_load_today(broken) == HouseholdLoad()


def test_today_uses_record_and_lp_remainder():
    record = make_day([1.5] * 4, [1.2] * 4)
    day = SimpleNamespace(total_kwh=7.5, components_kwh={"ev": 2.0})
    view = SimpleNamespace(expectation=SimpleNamespace(today=day))
    coordinator = SimpleNamespace(
        store=SimpleNamespace(days={DAY: record}),
        lp_plan_view=lambda: view,
        display_plan_view=lambda: view,
    )
    with patch(
        "custom_components.alpha_ems_manager.sensor_provider.dt_util.now"
    ) as now:
        now.return_value.date.return_value = DAY
        load = household_load_today(coordinator)
    assert load.total_kwh == pytest.approx(6.0)
    assert load.lp_remainder_kwh == 7.5
    assert load.lp_components_kwh == {"ev": 2.0}
    assert_invariant(load)


def test_adapt_today_has_no_measured_total_parameter():
    import inspect

    from custom_components.alpha_ems_manager.forecast import adapt_today

    params = inspect.signature(adapt_today).parameters
    assert "measured_total_kwh" not in params
    assert "baseline_so_far_kwh" in params
    assert "measured_total_kwh" not in inspect.getsource(adapt_today)


_PRICE_REASON = (
    "custom_components.alpha_ems_manager.sensor_provider.price_unavailable_reason"
)


def _reason_code(coordinator, key, supplier_code):
    from custom_components.alpha_ems_manager.sensor_provider import unavailable_reason

    with patch(_PRICE_REASON, return_value=supplier_code):
        payload = unavailable_reason(coordinator, key)
    return None if payload is None else payload["code"]


def test_expected_energy_cost_reason_follows_the_supplier():
    coord = SimpleNamespace(insight=None)
    assert (
        _reason_code(coord, "expected_energy_cost", "supplier_unconfirmed")
        == "tariffs_unconfirmed"
    )
    # Another cause falls back to the key's default reason.
    assert _reason_code(coord, "expected_energy_cost", None) == "no_plan_yet"
    assert _reason_code(coord, "expected_energy_cost", "no_supplier") == "no_plan_yet"


@pytest.mark.parametrize("key", ["ng_net_return_today", "ng_net_return_month"])
def test_net_return_ledger_reasons_win_without_ledger_data(key):
    assert (
        _reason_code(SimpleNamespace(insight=None), key, "supplier_unconfirmed")
        == "no_ledger_yet"
    )
    no_day = SimpleNamespace(insight=SimpleNamespace(net_today=None))
    assert _reason_code(no_day, key, "supplier_unconfirmed") == "no_day_data"


@pytest.mark.parametrize("key", ["ng_net_return_today", "ng_net_return_month"])
def test_net_return_with_day_data_reports_unconfirmed_tariffs(key):
    coord = SimpleNamespace(insight=SimpleNamespace(net_today=object()))
    assert _reason_code(coord, key, "supplier_unconfirmed") == "tariffs_unconfirmed"
    assert _reason_code(coord, key, None) == "no_day_data"


def test_tariffs_unconfirmed_is_an_explained_reason():
    from custom_components.alpha_ems_manager.sensor_provider import (
        TARIFF_DEPENDENT_KEYS,
        UNAVAILABLE_REASONS,
    )

    assert UNAVAILABLE_REASONS["tariffs_unconfirmed"]
    assert len(TARIFF_DEPENDENT_KEYS) == 5


# --- forecast trend / reliability reasons (#2284) and sealing text (#2287) ---


def _trend_coord(summary, challenger=None, pv=None):
    class _T:
        def summary(self, now):
            return summary

    return SimpleNamespace(
        forecast_error_trend=_T(),
        _ems_issued_challenger=challenger or {},
        _ems_issued_pv=pv or {},
    )


_TREND_KEYS = (
    "forecast_error_trend_cop",
    "forecast_error_trend_load",
    "forecast_error_trend_pv",
    "forecast_reliability",
)


def _code(coord, key):
    return unavailable_reason(coord, key)["code"]


@pytest.mark.parametrize(
    ("key", "expected"),
    [
        ("forecast_error_trend_cop", "no_challenger_forecast"),
        ("forecast_error_trend_load", "no_challenger_forecast"),
        ("forecast_error_trend_pv", "no_pv_forecast_issued"),
        ("forecast_reliability", "no_challenger_forecast"),
    ],
)
def test_no_samples_and_no_forecast_issued_names_the_missing_forecast(key, expected):
    coord = _trend_coord({"active": {}, "quantities": {}})
    assert _code(coord, key) == expected


def test_comparison_disabled_by_design_gets_its_own_reason():
    coord = _trend_coord({"active": {}, "quantities": {}})
    coord._ems_comparison_disabled = True
    assert _code(coord, "forecast_reliability") == "comparison_disabled"
    assert _code(coord, "forecast_error_trend_load") == "comparison_disabled"
    assert _code(coord, "forecast_error_trend_pv") == "no_pv_forecast_issued"
    coord._ems_comparison_disabled = False
    assert _code(coord, "forecast_reliability") == "no_challenger_forecast"
    coord._ems_comparison_disabled = True
    coord._ems_issued_challenger = {1: 1.0}
    assert _code(coord, "forecast_reliability") == "no_day_scored_yet"


def test_issued_challenger_without_samples_gives_no_day_scored_yet_for_load_trend():
    coord = _trend_coord({"active": {}, "quantities": {}}, challenger={1: 1.0})
    coord._ems_comparison_disabled = False
    assert _code(coord, "forecast_error_trend_load") == "no_day_scored_yet"


def test_comparison_disabled_also_names_the_cop_trend_sensor():
    coord = _trend_coord({"active": {}, "quantities": {}})
    coord._ems_comparison_disabled = True
    assert _code(coord, "forecast_error_trend_cop") == "comparison_disabled"


def test_no_challenger_text_no_longer_blames_the_load_history():
    import json
    from pathlib import Path

    from custom_components.alpha_ems_manager.sensor_provider import (
        UNAVAILABLE_REASONS,
    )

    texts = [UNAVAILABLE_REASONS["no_challenger_forecast"]]
    base = Path(__file__).parent.parent / "custom_components/alpha_ems_manager"
    for lang in ("en", "nl"):
        data = json.loads((base / f"translations/{lang}.json").read_text("utf-8"))
        texts.append(
            data["selector"]["unavailable_reason"]["options"]["no_challenger_forecast"]
        )
    for text in texts:
        assert "load history" not in text and "verbruikshistorie" not in text
        assert "weather" in text.lower() or "weer" in text.lower()


def test_no_samples_but_forecasts_issued_says_no_day_scored_yet():
    coord = _trend_coord(
        {"active": {}, "quantities": {}}, challenger={1: 1.0}, pv={1: 1.0}
    )
    for key in _TREND_KEYS:
        assert _code(coord, key) == "no_day_scored_yet"


def test_reliability_with_too_few_samples_and_load_trend_still_learning():
    window = {"mae": 0.2, "bias_pct": 1.0, "n": 95}
    summary = {"quantities": {"load": {"c": {"24h": None, "7d": window}}}}
    coord = _trend_coord(summary)
    assert _code(coord, "forecast_reliability") == "too_few_samples"
    assert _code(coord, "forecast_error_trend_load") == "learning_in_progress"
    assert _code(coord, "forecast_error_trend_pv") == "no_pv_forecast_issued"


def test_a_broken_trend_does_not_raise():
    coord = SimpleNamespace(forecast_error_trend=object())
    assert _code(coord, "forecast_reliability") == "no_challenger_forecast"


def test_sealing_pending_text_names_the_next_day_change():
    import json
    import pathlib

    from custom_components.alpha_ems_manager.sensor_provider import (
        UNAVAILABLE_REASONS,
    )

    root = pathlib.Path("custom_components/alpha_ems_manager/translations")
    for lang in ("en", "nl"):
        text = json.loads((root / f"{lang}.json").read_text())
        assert "refresh" not in json.dumps(text).split('"sealing_pending"')[1][:200]
    assert "next refresh" not in UNAVAILABLE_REASONS["sealing_pending"]
    assert "next day change" in UNAVAILABLE_REASONS["sealing_pending"]


def test_reliability_threshold_matches_the_sensor_constant():
    from custom_components.alpha_ems_manager import sensor, sensor_provider

    assert (
        sensor_provider._RELIABILITY_MIN_SAMPLES
        == sensor.FORECAST_RELIABILITY_MIN_SAMPLES
    )
    assert "96" in sensor_provider.UNAVAILABLE_REASONS["too_few_samples"]


# --- One synthetic day through the three "saving" figures --------------------
#
# Definitions (all in EUR, a positive figure is a gain for the owner):
#   * saving vs self-consumption (sensor): realised total of the system
#     (import saving + export gain + wear + SoC revaluation) minus the total of
#     plain self-consumption (cash plus its SoC value) over the same flows.
#   * battery_return ``daily_delta_eur``: the realised cash flow of the day
#     (import saving + export gain + wear) WITHOUT the SoC revaluation; a gain
#     is positive. It has no baseline: it is not a difference to anything.
#   * insight comparison ``saving_vs_baseline_eur``: baseline COST minus
#     realised COST. A cost is minus a return, so a gain is positive too.
# Hence a saving and a delta may differ in size (basis) but, for a day whose
# whole saving is cash, never in sign.


def _synthetic_day_figures(
    import_saving, export_gain, wear, soc_adjust, baseline_cash, baseline_soc
):
    from custom_components.alpha_ems_manager.coordinator import _daily_delta_attrs
    from custom_components.alpha_ems_manager.ems.insight.report import _comparison
    from custom_components.alpha_ems_manager.net_return import SealedDay
    from custom_components.alpha_ems_manager.sensor_provider import (
        SAVINGS_SELF_CONSUMPTION_KEY,
        realised_savings,
    )

    day = date.min + timedelta(days=1)
    total = import_saving + export_gain + wear + soc_adjust
    baseline_total = baseline_cash + baseline_soc
    sealed = SealedDay(
        day.isoformat(), import_saving, export_gain, wear, soc_adjust, total,
        96, 0.0, True, baseline_cash, None, None, baseline_total,
    )  # fmt: skip
    accumulator = SimpleNamespace(sealed_days=lambda: (sealed,), no_soc_source=False)
    coordinator = SimpleNamespace(ems_shadow=SimpleNamespace(net_return=accumulator))
    # The sensor reads the stored finance-day row (plain - actual net cost).
    coordinator.finance_day_store = SimpleNamespace(
        rows=lambda: [
            {
                "date": day.isoformat(),
                "plain_self_consumption_cost_eur": -baseline_total,
                "actual_net_cost_eur": -total,
            }
        ]
    )
    sensor = realised_savings(coordinator, SAVINGS_SELF_CONSUMPTION_KEY).value

    cash = import_saving + export_gain + wear
    rows = [(day, cash, soc_adjust, total)]
    delta = _daily_delta_attrs(rows)["daily_delta_eur"][0]["delta_eur"]

    def figure(cost):
        return {"value": cost, "label": VALUE_LABELS[0]}

    # Costs are minus the returns of the same two runs.
    record = {
        "realised_cost_eur": figure(-total),
        "baseline_cost_eur": figure(-baseline_total),
    }
    insight = _comparison(day.isoformat(), record)["saving_vs_baseline_eur"]
    return sensor, delta, insight, cash, total, baseline_total


def test_one_day_saving_delta_and_insight_comparison_relations():
    sensor, delta, insight, cash, total, baseline_total = _synthetic_day_figures(
        import_saving=3.0, export_gain=1.0, wear=-0.4, soc_adjust=-0.5,
        baseline_cash=1.5, baseline_soc=-0.2,
    )  # fmt: skip
    # Basis: sensor and insight comparison share one basis (total incl. SoC
    # value versus the self-consumption baseline) and so agree exactly.
    assert sensor == pytest.approx(total - baseline_total)
    assert insight == pytest.approx(sensor)
    # Basis: the delta is cash only, without SoC revaluation and baseline.
    assert delta == pytest.approx(cash)
    assert delta - sensor == pytest.approx(0.5 + baseline_total)
    # Sign: a gain over self-consumption is a gain in both figures.
    assert sensor > 0 and insight > 0 and delta > 0


def test_one_day_cash_only_saving_and_delta_never_have_opposite_signs():
    # No SoC revaluation on either side: the cash delta and the saving over a
    # self-consumption baseline of zero are the same quantity.
    for cash_parts, baseline in (((2.0, 0.5, -0.3), 0.0), ((0.0, 0.0, -0.3), 0.0)):
        sensor, delta, insight, *_ = _synthetic_day_figures(
            *cash_parts, 0.0, baseline, 0.0
        )
        assert sensor == pytest.approx(delta)
        assert insight == pytest.approx(delta)
        assert (sensor > 0) == (delta > 0) == (insight > 0)


def test_one_day_soc_revaluation_alone_may_split_delta_and_saving():
    # Documented, not a bug: cash is negative (wear only) while the stored
    # energy gained value, so the saving over self-consumption is positive.
    sensor, delta, insight, *_ = _synthetic_day_figures(0.0, 0.0, -0.3, 1.0, 0.0, 0.0)
    assert delta < 0 < sensor
    assert insight == pytest.approx(sensor)


@pytest.mark.parametrize(
    ("incomplete", "reason"),
    [(59.0, "no_usable_capacity"), (60.0, "no_day_data")],
)
def test_ledger_reason_no_day_data_when_no_minute_was_measured(incomplete, reason):
    from datetime import UTC, datetime

    from custom_components.alpha_ems_manager.sensor_provider import _ledger_reason

    net = SimpleNamespace(throughput_dc_kwh=0.0)
    insight = SimpleNamespace(net_today=net, incomplete_minutes_today=incomplete)
    coordinator = SimpleNamespace(insight=insight)
    fixed = datetime(2026, 6, 15, 1, 0, 30, tzinfo=UTC)  # 60 whole minutes elapsed
    with patch(
        "custom_components.alpha_ems_manager.sensor_provider.dt_util.now",
        return_value=fixed,
    ):
        assert _ledger_reason(coordinator, "ng_equivalent_cycles_today") == reason
