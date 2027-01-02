"""Net return after wear and payback sensors (per device and in total).

All data is synthetic; the figures are derived by hand in the comments.
"""

from __future__ import annotations

import json
import math
from dataclasses import replace
from datetime import date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager import sensor, sensor_provider
from custom_components.alpha_ems_manager.const import (
    ROI_MIN_SAMPLE_DAYS,
    ROI_TRAILING_LONG_DAYS,
)
from custom_components.alpha_ems_manager.data_provider.reasons import (
    REASON_CODES,
    REASON_FIRST_DAY_IN_PROGRESS,
    REASON_NO_DAY_DATA,
    REASON_NO_INVESTMENT,
    REASON_NO_REALISED_BENEFIT,
    REASON_NO_REALISED_SOURCE,
)
from custom_components.alpha_ems_manager.ems.insight.returns import (
    DAYS_PER_YEAR,
    payback_seasonal,
)
from custom_components.alpha_ems_manager.net_return import (
    NetReturnAccumulator,
    SealedDay,
)
from custom_components.alpha_ems_manager.sensor import (
    PAYBACK_DEVICE_SENSORS,
    PAYBACK_TOTAL_SENSOR,
    SENSORS,
    _payback_descriptions,
)
from custom_components.alpha_ems_manager.sensor_provider import (
    _REALISED_DAY_SOURCES,
    NET_RETURN_AFTER_WEAR_KEY,
    PAYBACK_DEVICE_KEYS,
    PAYBACK_TOTAL_KEY,
    SAVINGS_NO_BATTERY_KEY,
    UNAVAILABLE_REASONS,
    _device_returns,
    device_realised_days,
    measured_return_devices,
    measured_sealed_days,
    net_return_after_wear_reading,
    payback_attributes,
    payback_reading,
    pv_sealed_days,
    realised_savings,
    unavailable_reason,
)

SENSOR_BY_KEY = {d.key: d for d in (*SENSORS, PAYBACK_TOTAL_SENSOR)}
TRANSLATIONS = Path(__file__).parent.parent / "custom_components/alpha_ems_manager"
TODAY = date(2026, 12, 14)
BOUGHT = "2025-12-14"  # exactly 365 days before TODAY


def _day(index, imp=2.0, exp=0.0, wear=-0.5, complete=True):
    day = (date(2026, 3, 1) + timedelta(days=index)).isoformat()
    return SealedDay(
        day,
        imp,
        exp,
        wear,
        0.0,
        imp + exp + wear,
        96,
        0.0 if complete else 200.0,
        complete,
    )


MIN_DAYS = ROI_MIN_SAMPLE_DAYS


def _coordinator(days=(), *, config=None, first_day=False, no_soc=False):
    fields = {"net_today": object() if first_day else None}
    accumulator = SimpleNamespace(
        sealed_days=lambda: tuple(days),
        no_soc_source=no_soc,
        snapshot_fields=lambda: fields,
    )
    return SimpleNamespace(
        ems_shadow=SimpleNamespace(net_return=accumulator),
        config=SimpleNamespace(**(config or {})),
    )


BATTERY_CONFIG = {
    "battery_investment_eur": 6000.0,
    "battery_subsidy_eur": 0.0,
    "other_one_time_credit_eur": 0.0,
    "battery_investment_date": BOUGHT,
}
#: An unset battery investment now defaults to a net 9,750 EUR (#2829), so "no
#: battery amount" needs an explicit zero net investment.
NO_BATTERY_AMOUNT = {"battery_investment_eur": 0.0, "battery_subsidy_eur": 0.0}


def test_net_return_after_wear_is_savings_minus_wear_without_a_plan():
    days = [_day(i) for i in range(3)]
    coord = _coordinator(days)
    net = net_return_after_wear_reading(coord)
    savings = realised_savings(coord, SAVINGS_NO_BATTERY_KEY)
    # 3 days x (2.0 import saving + 0 export gain) - 3 x 0.5 wear.
    assert savings.value == pytest.approx(6.0)
    assert net.value == pytest.approx(4.5)
    assert net.value == pytest.approx(savings.value + 3 * -0.5)
    attrs = SENSOR_BY_KEY[NET_RETURN_AFTER_WEAR_KEY].attributes_fn(coord)
    assert attrs["wear_eur"] == pytest.approx(-1.5)
    assert attrs["sealed_days"] == 3
    assert attrs["unavailable_reason"] is None
    # ``<scope>_regimes`` lists (at most two regime names) are intentional since
    # a0a1ff7 (#5013) and are allowed the same way as in test_six_figures_publish.
    # ``missing_days`` and ``unfigured_days`` (capped date lists, #5547) feed the
    # missing-days card.
    assert not [
        k
        for k, v in attrs.items()
        if isinstance(v, (dict, list))
        and not k.endswith("_regimes")
        and k not in ("missing_days", "unfigured_days")
    ]


def test_savings_sensors_carry_a_level_next_to_days_and_period():
    coord = _coordinator([_day(i) for i in range(3)])
    expected = {
        "savings_vs_no_battery": "realised_cash",
        "savings_vs_self_consumption": "realised_incl_stored_value",
        NET_RETURN_AFTER_WEAR_KEY: "after_wear",
    }
    for key, level in expected.items():
        attrs = SENSOR_BY_KEY[key].attributes_fn(coord)
        assert attrs["level"] == level
        assert "sealed_days" in attrs
        assert "period" in attrs
    assert (
        SENSOR_BY_KEY["savings_vs_no_battery"].attributes_fn(coord)["sealed_days"] == 3
    )


def test_wear_is_included_when_it_is_zero():
    net = net_return_after_wear_reading(_coordinator([_day(0, wear=0.0)]))
    assert net.value == pytest.approx(2.0)


def test_payback_battery_matches_the_hand_computed_case():
    days = [_day(i) for i in range(MIN_DAYS)]  # 1.5 EUR per day after wear
    coord = _coordinator(days, config=BATTERY_CONFIG)
    # Open amount = investment - cumulative return, not investment - residual.
    expected_days = (6000.0 - 1.5 * MIN_DAYS) / 1.5
    result = payback_reading(coord, "payback_battery", TODAY)
    assert result.value == pytest.approx(expected_days / DAYS_PER_YEAR)
    assert result.unit == "y"
    attrs = payback_attributes(coord, "payback_battery", TODAY)
    age_years = 365 / DAYS_PER_YEAR
    assert attrs["residual_value_eur"] == pytest.approx(6000.0 * (1 - age_years / 15.0))
    assert attrs["depreciation_rule"] == "straight_line"
    assert attrs["life_years"] == 15.0
    assert attrs["provenance"] == "unconfirmed"
    assert attrs["investment_eur"] == 6000.0
    # The total counts the same single device and gives the same figure.
    total = payback_reading(coord, PAYBACK_TOTAL_KEY, TODAY)
    assert total.value == pytest.approx(result.value)


def test_payback_is_not_the_time_to_earn_back_depreciation():
    # Investment 12,000, cumulative 9 EUR, mean 0.30 per day over 30 days:
    # (12,000 - 9) / 0.30 = 39,970 days (about 109 years), never ~2 years.
    coord = _coordinator(
        [_day(i, imp=0.8, wear=-0.5) for i in range(MIN_DAYS)],
        config={**BATTERY_CONFIG, "battery_investment_eur": 12000.0},
    )
    result = payback_reading(coord, "payback_battery", TODAY)
    assert result.value * DAYS_PER_YEAR == pytest.approx(39970.0)
    assert 105 < result.value < 115


def test_payback_uses_the_trailing_window_for_the_mean_not_the_cumulative():
    old = [_day(i, imp=0.5, wear=0.0) for i in range(60)]  # 0.5 per day
    recent = [_day(60 + i, imp=3.0, wear=0.0) for i in range(ROI_TRAILING_LONG_DAYS)]
    coord = _coordinator(old + recent, config=BATTERY_CONFIG)
    cumulative = 0.5 * 60 + 3.0 * ROI_TRAILING_LONG_DAYS
    expected = (6000.0 - cumulative) / 3.0
    result = payback_reading(coord, "payback_battery", TODAY)
    assert result.value == pytest.approx(expected / DAYS_PER_YEAR)


YEAR_END_TODAY = date(2027, 1, 3)
YEAR_END_START = date(2026, 12, 4)  # 28 days in 2026 + 2 days in 2027


def _year_end_days():
    """30 consecutive sealed days 2026-12-04 .. 2027-01-02, realised = imp."""
    days = []
    for i in range(30):
        on = (YEAR_END_START + timedelta(days=i)).isoformat()
        imp = 1.0 + 0.01 * i
        days.append(SealedDay(on, imp, 0.0, 0.0, 0.0, imp, 96, 0.0, True))
    return days


def test_year_end_fixture_has_no_duplicate_or_missing_date():
    days = _year_end_days()
    dates = [d.date for d in days]
    assert len(set(dates)) == 30
    assert dates == [
        (YEAR_END_START + timedelta(days=i)).isoformat() for i in range(30)
    ]
    assert dates[0] == "2026-12-04" and dates[-1] == "2027-01-02"
    assert dates[-2:] == ["2027-01-01", "2027-01-02"]


def test_payback_over_the_30_day_window_across_the_year_boundary():
    days = _year_end_days()
    coord = _coordinator(days, config=BATTERY_CONFIG)
    values = [1.0 + 0.01 * i for i in range(30)]
    cumulative = math.fsum(values)
    mean = cumulative / 30
    expected = (6000.0 - cumulative) / mean / DAYS_PER_YEAR
    result = payback_reading(coord, "payback_battery", YEAR_END_TODAY)
    assert result.value == pytest.approx(expected)
    attrs = payback_attributes(coord, "payback_battery", YEAR_END_TODAY)
    assert attrs["sealed_days"] == 30
    assert "sample_days" not in attrs


def test_each_2027_day_is_counted_once_in_the_payback_sample():
    days = _year_end_days()
    only_2026 = _coordinator(days[:28], config=BATTERY_CONFIG)
    result = payback_reading(only_2026, "payback_battery", YEAR_END_TODAY)
    assert (result.value, result.reason) == (None, "insufficient_history")
    attrs = payback_attributes(only_2026, "payback_battery", YEAR_END_TODAY)
    assert attrs["sample_days"] == 28
    assert attrs["needed_days"] == MIN_DAYS == 30
    assert days[27].date == "2026-12-31"
    full = _coordinator(days, config=BATTERY_CONFIG)
    assert payback_reading(full, "payback_battery", YEAR_END_TODAY).value is not None


def test_investment_date_on_new_year_keeps_only_the_2027_days():
    config = {**BATTERY_CONFIG, "battery_investment_date": "2027-01-01"}
    coord = _coordinator(_year_end_days(), config=config)
    result = payback_reading(coord, "payback_battery", YEAR_END_TODAY)
    assert (result.value, result.reason) == (None, "insufficient_history")
    attrs = payback_attributes(coord, "payback_battery", YEAR_END_TODAY)
    assert attrs["sample_days"] == 2
    assert attrs["sealed_days"] == 30


def test_incomplete_days_do_not_count_towards_the_minimum():
    days = [_day(i) for i in range(MIN_DAYS - 1)]
    days += [_day(MIN_DAYS - 1 + i, complete=False) for i in range(5)]
    coord = _coordinator(days, config=BATTERY_CONFIG)
    for key in ("payback_battery", PAYBACK_TOTAL_KEY):
        result = payback_reading(coord, key, TODAY)
        assert (result.value, result.reason) == (None, "insufficient_history")


@pytest.mark.parametrize("complete", [1, MIN_DAYS - 1])
def test_insufficient_history_exposes_progress_attributes(complete):
    days = [_day(i) for i in range(complete)]
    days += [_day(complete + i, complete=False) for i in range(3)]
    coord = _coordinator(days, config=BATTERY_CONFIG)
    result = payback_reading(coord, "payback_battery", TODAY)
    assert (result.value, result.reason) == (None, "insufficient_history")
    attrs = payback_attributes(coord, "payback_battery", TODAY)
    # The window count (complete days), not the sealed-day count.
    assert attrs["sample_days"] == complete
    assert attrs["sealed_days"] == complete + 3
    assert attrs["needed_days"] == MIN_DAYS == 30


def _gap_day(index, minutes, reasons=None):
    return replace(
        _day(index, complete=False),
        incomplete_minutes=minutes,
        incomplete_reasons=reasons,
    )


def test_insufficient_history_lists_incomplete_days_with_their_reason():
    days = [_day(i) for i in range(3)]
    days += [
        _gap_day(3, 100.0, {"measurement_gap": 100.0}),
        _gap_day(4, 15.0, {"unpriced_quarter": 15.0}),
        _gap_day(5, 90.0, None),  # sealed before the reasons were stored
    ]
    coord = _coordinator(days, config=BATTERY_CONFIG)
    attrs = payback_attributes(coord, "payback_battery", TODAY)
    assert attrs["complete_days"] == attrs["sample_days"] == 3
    assert attrs["needed_days"] == 30
    assert attrs["incomplete_day_details"] == [
        {
            "date": days[i].date,
            "incomplete_minutes": m,
            "reason": r,
            "covered_share": round(1 - m / 1440.0, 4),
            "counts_for_payback": False,
        }
        for i, m, r in (
            (3, 100.0, "measurement_gap"),
            (4, 15.0, "unpriced_quarter"),
            (5, 90.0, "unattributed"),
        )
    ]
    # The existing sealed-day integer count keeps its name and meaning.
    assert attrs["sealed_days"] == 6


def test_pv_payback_publishes_the_same_progress_attributes(monkeypatch):
    # The attributes come from the generic per-device branch: PV (a device with
    # a realised-day source) gets them too. The boiler has no source yet.
    days = [_day(i) for i in range(2)] + [
        _gap_day(2, 200.0, {"measurement_gap": 200.0})
    ]
    monkeypatch.setitem(
        sensor_provider._REALISED_DAY_SOURCES, "pv", lambda coordinator: tuple(days)
    )
    coord = _coordinator(
        days, config={"pv_investment_eur": 9000.0, "pv_investment_date": BOUGHT}
    )
    attrs = payback_attributes(coord, "payback_pv", TODAY)
    assert attrs["complete_days"] == attrs["sample_days"] == 2
    assert attrs["needed_days"] == 30
    assert [d["reason"] for d in attrs["incomplete_day_details"]] == ["measurement_gap"]


def test_incomplete_day_details_are_capped_at_the_last_31_days():
    days = [_gap_day(i, 100.0, {"measurement_gap": 100.0}) for i in range(40)]
    coord = _coordinator(days, config=BATTERY_CONFIG)
    details = payback_attributes(coord, "payback_battery", TODAY)[
        "incomplete_day_details"
    ]
    assert len(details) == 31
    assert details[0]["date"] == days[9].date
    assert details[-1]["date"] == days[39].date


def test_incomplete_day_details_main_cause_is_the_largest_share():
    days = [_gap_day(0, 50.0, {"unpriced_quarter": 15.0, "measurement_gap": 30.0})]
    coord = _coordinator(days, config=BATTERY_CONFIG)
    details = payback_attributes(coord, "payback_battery", TODAY)[
        "incomplete_day_details"
    ]
    assert details[0]["reason"] == "measurement_gap"


def test_enough_history_has_a_value_and_no_progress_attributes():
    coord = _coordinator([_day(i) for i in range(MIN_DAYS)], config=BATTERY_CONFIG)
    assert payback_reading(coord, "payback_battery", TODAY).value is not None
    attrs = payback_attributes(coord, "payback_battery", TODAY)
    assert "sample_days" not in attrs and "needed_days" not in attrs
    assert "complete_days" not in attrs and "incomplete_day_details" not in attrs


@pytest.mark.parametrize("key", ["payback_battery", PAYBACK_TOTAL_KEY])
@pytest.mark.parametrize("complete", [1, MIN_DAYS - 1])
def test_insufficient_history_carries_an_explicit_status(key, complete):
    days = [_day(i) for i in range(complete)]
    coord = _coordinator(days, config=BATTERY_CONFIG)
    attrs = payback_attributes(coord, key, TODAY)
    assert attrs["history_status"] == "insufficient_history"
    assert attrs["history_days_collected"] == complete
    assert attrs["history_days_needed"] == MIN_DAYS
    assert not [k for k in attrs if "month" in k and k.startswith("history")]
    assert payback_reading(coord, key, TODAY).value is None


def test_seasonal_reason_alone_carries_the_history_days():
    from custom_components.alpha_ems_manager.sensor_provider import (
        _add_history_status,
    )

    empty = SimpleNamespace(value=None, reason=REASON_NO_REALISED_BENEFIT)
    attrs = {"payback_seasonal_reason": "insufficient_history"}
    _add_history_status(attrs, empty, 7)
    assert attrs["history_status"] == "insufficient_history"
    assert (attrs["history_days_collected"], attrs["history_days_needed"]) == (
        7,
        MIN_DAYS,
    )
    other = {"payback_seasonal_reason": "no_positive_rate"}
    _add_history_status(other, empty, 7)
    assert "history_status" not in other


def test_a_payback_number_has_no_history_status():
    coord = _coordinator([_day(i) for i in range(MIN_DAYS)], config=BATTERY_CONFIG)
    for key in ("payback_battery", PAYBACK_TOTAL_KEY):
        assert payback_reading(coord, key, TODAY).value is not None
        attrs = payback_attributes(coord, key, TODAY)
        assert not [k for k in attrs if k.startswith("history_")]


def test_the_payback_descriptions_keep_unit_and_device_class():
    description = PAYBACK_DEVICE_SENSORS["battery"]
    assert description.native_unit_of_measurement == "y"


def test_days_before_the_investment_date_are_left_out():
    config = {**BATTERY_CONFIG, "battery_investment_date": "2026-03-11"}
    days = [_day(i) for i in range(MIN_DAYS + 9)]  # 2026-03-01 .. 2026-04-08
    coord = _coordinator(days, config=config)
    # Only 29 days on or after the purchase date: below the minimum.
    assert payback_reading(coord, "payback_battery", TODAY).reason == (
        "insufficient_history"
    )
    coord = _coordinator([_day(i) for i in range(MIN_DAYS + 10)], config=config)
    expected = (6000.0 - 1.5 * MIN_DAYS) / 1.5
    result = payback_reading(coord, "payback_battery", TODAY)
    assert result.value == pytest.approx(expected / DAYS_PER_YEAR)


def test_battery_investment_is_net_of_subsidy_and_credit():
    config = {**BATTERY_CONFIG, "battery_subsidy_eur": 500.0}
    config["other_one_time_credit_eur"] = 500.0
    coord = _coordinator([_day(0)], config=config)
    attrs = payback_attributes(coord, "payback_battery", TODAY)
    assert attrs["investment_eur"] == 5000.0


@pytest.mark.parametrize("sealed", [0, 1, MIN_DAYS])
@pytest.mark.parametrize("amount", ["zero", "configured", "unset_default"])
def test_payback_over_zero_one_and_n_sealed_days(sealed, amount):
    config = {
        "zero": NO_BATTERY_AMOUNT,
        "configured": BATTERY_CONFIG,
        "unset_default": {},
    }[amount]
    coord = _coordinator([_day(i) for i in range(sealed)], config=config)
    for key in ("payback_battery", PAYBACK_TOTAL_KEY):
        result = payback_reading(coord, key, TODAY)
        if amount == "zero":
            assert (result.value, result.reason) == (None, REASON_NO_INVESTMENT)
        elif sealed == 0:
            assert (result.value, result.reason) == (None, REASON_NO_DAY_DATA)
        elif sealed < MIN_DAYS:
            assert (result.value, result.reason) == (None, "insufficient_history")
        else:
            assert result.value is not None and result.reason is None


def test_first_day_in_progress_is_the_reason_before_any_sealed_day():
    coord = _coordinator([], config=BATTERY_CONFIG, first_day=True)
    assert payback_reading(coord, "payback_battery", TODAY).reason == (
        REASON_FIRST_DAY_IN_PROGRESS
    )
    assert net_return_after_wear_reading(coord).reason == REASON_FIRST_DAY_IN_PROGRESS


def _with_learned_history(monkeypatch):
    monkeypatch.setattr(
        "custom_components.alpha_ems_manager.sensor_provider.learned_history_exists",
        lambda _coordinator: True,
    )


@pytest.mark.parametrize("key", ["payback_total", "payback_battery"])
def test_lp_payback_reports_no_finalised_days_with_learned_history(monkeypatch, key):
    _with_learned_history(monkeypatch)
    coord = _coordinator([], config=BATTERY_CONFIG, first_day=True)
    coord.entry = SimpleNamespace(options={"steering": "ems_lp"})
    assert payback_reading(coord, key, TODAY).reason == "sealing_pending"
    assert unavailable_reason(coord, key)["code"] == "sealing_pending"


@pytest.mark.parametrize("key", ["payback_total", "payback_battery"])
def test_lp_payback_keeps_first_day_without_learned_history(monkeypatch, key):
    monkeypatch.setattr(
        "custom_components.alpha_ems_manager.sensor_provider.learned_history_exists",
        lambda _coordinator: False,
    )
    coord = _coordinator([], config=BATTERY_CONFIG, first_day=True)
    coord.entry = SimpleNamespace(options={"steering": "ems_lp"})
    assert payback_reading(coord, key, TODAY).reason == REASON_FIRST_DAY_IN_PROGRESS


@pytest.mark.parametrize("steering", ["alphaess_own", "ems_lp"])
def test_savings_and_net_return_report_sealing_pending_with_learned_history(
    monkeypatch, steering
):
    _with_learned_history(monkeypatch)
    coord = _coordinator([], config=BATTERY_CONFIG, first_day=True)
    coord.entry = SimpleNamespace(options={"steering": steering})
    assert net_return_after_wear_reading(coord).reason == "sealing_pending"
    for key in ("savings_vs_no_battery", "savings_versus_self_consumption"):
        assert realised_savings(coord, key).reason == "sealing_pending"


def test_savings_and_net_return_keep_first_day_without_learned_history(monkeypatch):
    monkeypatch.setattr(
        "custom_components.alpha_ems_manager.sensor_provider.learned_history_exists",
        lambda _coordinator: False,
    )
    coord = _coordinator([], config=BATTERY_CONFIG, first_day=True)
    assert net_return_after_wear_reading(coord).reason == REASON_FIRST_DAY_IN_PROGRESS
    for key in ("savings_vs_no_battery", "savings_versus_self_consumption"):
        assert realised_savings(coord, key).reason == REASON_FIRST_DAY_IN_PROGRESS


@pytest.mark.parametrize(("imp", "exp"), [(0.2, 0.0), (0.0, 0.0)])
def test_no_positive_rate_gives_a_reason_never_a_number(imp, exp):
    # 0.2 import saving against 0.5 wear: a negative running rate.
    coord = _coordinator(
        [_day(i, imp=imp, exp=exp) for i in range(MIN_DAYS)], config=BATTERY_CONFIG
    )
    result = payback_reading(coord, "payback_battery", TODAY)
    assert result.value is None
    assert result.reason == REASON_NO_REALISED_BENEFIT


def test_a_missing_purchase_date_counts_the_whole_ledger():
    config = {**BATTERY_CONFIG, "battery_investment_date": None}
    coord = _coordinator([_day(i) for i in range(MIN_DAYS)], config=config)
    result = payback_reading(coord, "payback_battery", TODAY)
    assert result.value == pytest.approx(
        (6000.0 - 1.5 * MIN_DAYS) / 1.5 / DAYS_PER_YEAR
    )


def test_cumulative_return_at_or_above_the_investment_pays_back_in_zero_years():
    config = {**BATTERY_CONFIG, "battery_investment_eur": 1.5 * MIN_DAYS}
    coord = _coordinator([_day(i) for i in range(MIN_DAYS)], config=config)
    for key in ("payback_battery", PAYBACK_TOTAL_KEY):
        assert payback_reading(coord, key, TODAY).value == 0.0
    assert payback_attributes(coord, "payback_battery", TODAY)["recovered"] is True


def test_devices_without_a_measured_return_say_so_and_stay_out_of_the_total():
    config = {
        **BATTERY_CONFIG,
        "boiler_investment_eur": 800.0,
        "pv_investment_eur": 9000.0,
    }
    coord = _coordinator([_day(i) for i in range(MIN_DAYS)], config=config)
    assert payback_reading(coord, "payback_boiler", TODAY).reason == (
        REASON_NO_REALISED_SOURCE
    )
    assert payback_reading(coord, "payback_heat_pump", TODAY).reason == (
        REASON_NO_INVESTMENT
    )
    attrs = payback_attributes(coord, PAYBACK_TOTAL_KEY, TODAY)
    assert attrs["devices_included"] == ["battery"]
    assert attrs["devices_without_measured_return"] == ["boiler", "pv"]
    assert attrs["devices_without_investment"] == ["heat_pump"]
    # The total equals the battery alone: devices without a measured return
    # neither add investment nor benefit.
    battery = payback_reading(coord, "payback_battery", TODAY)
    assert payback_reading(coord, PAYBACK_TOTAL_KEY, TODAY).value == pytest.approx(
        battery.value
    )


def test_total_without_any_known_amount_has_the_no_investment_reason():
    coord = _coordinator(
        [_day(0)], config={**NO_BATTERY_AMOUNT, "boiler_investment_eur": 800.0}
    )
    result = payback_reading(coord, PAYBACK_TOTAL_KEY, TODAY)
    assert (result.value, result.reason) == (None, REASON_NO_INVESTMENT)


@pytest.mark.parametrize(
    "key", [NET_RETURN_AFTER_WEAR_KEY, *PAYBACK_DEVICE_KEYS.values(), PAYBACK_TOTAL_KEY]
)
def test_sensors_without_a_value_carry_a_catalogue_reason(key):
    coord = _coordinator([], config={"boiler_investment_eur": 800.0, **BATTERY_CONFIG})
    sensor = SENSOR_BY_KEY.get(key) or _device_description(key)
    assert sensor.value_fn(coord) is None
    attrs = sensor.attributes_fn(coord)
    assert attrs["unavailable_reason"] in REASON_CODES
    assert attrs["unavailable_reason"] in UNAVAILABLE_REASONS
    assert attrs["unavailable_reason_text"]
    assert unavailable_reason(coord, key)["code"] == attrs["unavailable_reason"]


def _device_description(key):
    from custom_components.alpha_ems_manager.sensor import PAYBACK_DEVICE_SENSORS

    return next(d for d in PAYBACK_DEVICE_SENSORS.values() if d.key == key)


def test_payback_descriptions_exist_only_for_devices_with_an_amount():
    none = _payback_descriptions(_coordinator(config=NO_BATTERY_AMOUNT))
    assert none == ()
    # Unset options: only the battery, from its default net investment.
    default = _payback_descriptions(_coordinator(config={}))
    assert [d.key for d in default] == ["payback_battery"]
    some = _payback_descriptions(
        _coordinator(
            config={
                **NO_BATTERY_AMOUNT,
                "boiler_investment_eur": 800.0,
                "heat_pump_investment_eur": 0.0,
            }
        )
    )
    assert [d.key for d in some] == ["payback_boiler"]
    everything = _payback_descriptions(
        _coordinator(
            config={
                **BATTERY_CONFIG,
                "boiler_investment_eur": 1.0,
                "pv_investment_eur": 1.0,
                "heat_pump_investment_eur": 1.0,
            }
        )
    )
    assert {d.key for d in everything} == set(PAYBACK_DEVICE_KEYS.values())


def test_reasons_come_from_the_catalogue_and_have_en_and_nl_texts():
    for code in (
        REASON_NO_INVESTMENT,
        REASON_NO_REALISED_BENEFIT,
        REASON_FIRST_DAY_IN_PROGRESS,
        REASON_NO_DAY_DATA,
        "no_finalised_days",
        "sealing_pending",
        "insufficient_history",
    ):
        assert code in REASON_CODES
        for language in ("en", "nl"):
            tree = json.loads(
                (TRANSLATIONS / "translations" / f"{language}.json").read_text()
            )
            text = tree["selector"]["unavailable_reason"]["options"][code]
            assert isinstance(text, str) and text.strip()


async def test_per_device_sensors_are_created_only_for_configured_amounts(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    registry = er.async_get(hass)
    entry_id = setup_integration.entry_id

    def unique_ids() -> set[str]:
        return {
            e.unique_id for e in er.async_entries_for_config_entry(registry, entry_id)
        }

    # A fresh install has only the battery sensor, from the default net
    # investment; one device sensor creates no total.
    assert f"{entry_id}_payback_total" not in unique_ids()
    assert f"{entry_id}_net_return_after_wear" in unique_ids()
    assert {u for u in unique_ids() if u.startswith(f"{entry_id}_payback_")} == {
        f"{entry_id}_payback_battery"
    }

    hass.config_entries.async_update_entry(
        setup_integration,
        options={
            **setup_integration.options,
            "battery_investment_eur": 5000.0,
            "boiler_investment_eur": 700.0,
        },
    )
    await hass.config_entries.async_reload(entry_id)
    await hass.async_block_till_done()
    ids = unique_ids()
    assert f"{entry_id}_payback_battery" in ids
    assert f"{entry_id}_payback_boiler" in ids
    # The boiler has no measured-return source: battery + boiler gives no total.
    assert f"{entry_id}_payback_total" not in ids
    assert f"{entry_id}_payback_pv" not in ids
    assert f"{entry_id}_payback_heat_pump" not in ids

    await _reload(hass, setup_integration, pv_investment_eur=8000.0)
    ids = unique_ids()
    assert f"{entry_id}_payback_pv" in ids
    assert f"{entry_id}_payback_boiler" in ids
    assert f"{entry_id}_payback_total" in ids


@pytest.mark.parametrize("steering", ["alphaess_own", "ems_lp"])
def test_payback_and_net_return_sensors_share_the_sealing_pending_reason(
    monkeypatch, steering
):
    _with_learned_history(monkeypatch)
    coord = _coordinator([], config=BATTERY_CONFIG, first_day=True)
    coord.entry = SimpleNamespace(options={"steering": steering})
    coord.insight = SimpleNamespace(net_today=None)
    reasons = {
        payback_reading(coord, "payback_battery", TODAY).reason,
        net_return_after_wear_reading(coord).reason,
        unavailable_reason(coord, "payback_total")["code"],
        unavailable_reason(coord, "ng_net_return_today")["code"],
        unavailable_reason(coord, "ng_net_return_month")["code"],
    }
    assert reasons == {"sealing_pending"}


def _ids(hass, entry):
    registry = er.async_get(hass)
    return {
        e.unique_id for e in er.async_entries_for_config_entry(registry, entry.entry_id)
    }


async def _reload(hass, entry, **options):
    hass.config_entries.async_update_entry(entry, options={**entry.options, **options})
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()


async def test_total_is_removed_silently_with_one_investment(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    from homeassistant.helpers import issue_registry as ir

    registry = er.async_get(hass)
    entry_id = setup_integration.entry_id
    # Seed a stale total entry, as left by an earlier version.
    registry.async_get_or_create(
        "sensor",
        "alpha_ems_manager",
        f"{entry_id}_payback_total",
        config_entry=setup_integration,
        suggested_object_id="alpha_ems_payback_total",
    )
    assert f"{entry_id}_payback_total" in _ids(hass, setup_integration)
    issues_before = set(ir.async_get(hass).issues)
    await _reload(hass, setup_integration, battery_investment_eur=5000.0)
    ids = _ids(hass, setup_integration)
    assert f"{entry_id}_payback_battery" in ids
    assert f"{entry_id}_payback_total" not in ids
    assert registry.async_get("sensor.alpha_ems_payback_total") is None
    assert set(ir.async_get(hass).issues) == issues_before


async def test_total_appears_at_next_setup_after_a_late_second_investment(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    entry_id = setup_integration.entry_id
    await _reload(hass, setup_integration, battery_investment_eur=5000.0)
    ids = _ids(hass, setup_integration)
    assert f"{entry_id}_payback_total" not in ids
    await _reload(hass, setup_integration, pv_investment_eur=8000.0)
    ids = _ids(hass, setup_integration)
    assert f"{entry_id}_payback_battery" in ids
    assert f"{entry_id}_payback_pv" in ids
    assert f"{entry_id}_payback_total" in ids


def _season_days(start: date, count: int):
    return [
        replace(_day(i), date=(start + timedelta(days=i)).isoformat())
        for i in range(count)
    ]


def test_payback_attributes_seasonal_winter_series_is_a_number_with_basis():
    days = _season_days(date(2026, 9, 20), 90)  # winter-ish window ending Dec 18
    coord = _coordinator(days, config=BATTERY_CONFIG)
    attrs = payback_attributes(coord, "payback_battery", TODAY)
    basis = attrs["payback_seasonal_basis"]
    assert basis["label"] == "estimate"
    assert basis["factor_source"] == "static_pv_yield_profile"
    assert basis["months_covered"] >= 3
    assert attrs["payback_seasonal_reason"] is None
    plain_days = payback_reading(coord, "payback_battery", TODAY).value * DAYS_PER_YEAR
    assert attrs["payback_seasonal_days"] == pytest.approx(plain_days / basis["factor"])


def test_payback_attributes_seasonal_has_a_reason_below_the_month_minimum():
    days = _season_days(date(2026, 12, 1), MIN_DAYS)  # one month only
    coord = _coordinator(days, config=BATTERY_CONFIG)
    attrs = payback_attributes(coord, "payback_battery", TODAY)
    assert attrs["payback_seasonal_days"] is None
    assert attrs["payback_seasonal_reason"] == "insufficient_history"
    assert attrs["payback_seasonal_basis"]["months_covered"] == 1


def test_payback_total_attributes_carry_the_seasonal_estimate():
    days = _season_days(date(2026, 9, 20), 90)
    coord = _coordinator(days, config=BATTERY_CONFIG)
    attrs = payback_attributes(coord, PAYBACK_TOTAL_KEY, TODAY)
    assert "payback_seasonal_basis" in attrs


def test_payback_reading_value_is_independent_of_the_seasonal_attribute():
    # AC-1/AC-4: the plain payback and the investment basis stay as before.
    coord = _coordinator([_day(i) for i in range(MIN_DAYS)], config=BATTERY_CONFIG)
    assert payback_reading(coord, "payback_battery", TODAY).value == pytest.approx(
        (6000.0 - 1.5 * MIN_DAYS) / 1.5 / DAYS_PER_YEAR
    )
    assert payback_attributes(coord, "payback_battery", TODAY)["investment_eur"] == (
        6000.0
    )


@pytest.mark.parametrize(
    ("days", "investment", "expected"),
    [
        (1, 6000.0, 0.03),  # 1 day, cumulative 1.5 EUR -> 0.025 %
        (MIN_DAYS, 6000.0, 0.75),  # 45 / 6000
        (MIN_DAYS, 30.0, 150.0),  # above 100 %, not clamped
        (MIN_DAYS, 0.0, None),  # unknown / zero investment
    ],
)
def test_recovered_pct_is_cumulative_net_over_investment(days, investment, expected):
    config = {**BATTERY_CONFIG, "battery_investment_eur": investment}
    coord = _coordinator([_day(i) for i in range(days)], config=config)
    for key in ("payback_battery", PAYBACK_TOTAL_KEY):
        assert payback_attributes(coord, key, TODAY)["recovered_pct"] == expected


def test_recovered_pct_is_none_for_a_device_without_realised_benefit():
    coord = _coordinator([_day(i) for i in range(MIN_DAYS)], config=BATTERY_CONFIG)
    for key in PAYBACK_DEVICE_KEYS.values():
        if key != "payback_battery":
            assert payback_attributes(coord, key, TODAY)["recovered_pct"] is None


@pytest.mark.parametrize(
    "key", sorted({PAYBACK_TOTAL_KEY, *PAYBACK_DEVICE_KEYS.values()})
)
def test_every_unknown_payback_key_has_a_reason(key):
    # No investment amounts and no history: every payback key, including the
    # total, must be unknown and say why (the dashboard prints the reason).
    coord = _coordinator([], config={})
    description = {
        **SENSOR_BY_KEY,
        **{d.key: d for d in PAYBACK_DEVICE_SENSORS.values()},
    }[key]
    assert description.value_fn(coord) is None
    payload = unavailable_reason(coord, key)
    assert payload is not None and payload["code"]
    attrs = description.attributes_fn(coord)
    assert attrs["unavailable_reason"] == payload["code"]


def test_realised_net_saving_counts_only_days_from_the_purchase_date():
    config = {**BATTERY_CONFIG, "battery_investment_date": "2026-03-11"}
    coord = _coordinator([_day(i) for i in range(MIN_DAYS + 10)], config=config)
    attrs = payback_attributes(coord, "payback_battery", TODAY)
    # 30 days on/after 2026-03-11, 1.5 EUR net each; the 10 earlier days left out.
    assert attrs["realised_net_saving_eur"] == pytest.approx(1.5 * MIN_DAYS)
    assert attrs["investment_eur"] == 6000.0


@pytest.mark.parametrize(
    ("count", "has_number"), [(1, False), (MIN_DAYS - 1, False), (MIN_DAYS, True)]
)
def test_annual_return_needs_the_minimum_complete_days(count, has_number):
    coord = _coordinator([_day(i) for i in range(count)], config=BATTERY_CONFIG)
    attrs = payback_attributes(coord, "payback_battery", TODAY)
    if has_number:
        assert attrs["annual_return_reason"] is None
        # 45 EUR over 30 days on 6000 EUR, per 365 days.
        assert attrs["annual_return_pct_realised"] == pytest.approx(
            45.0 / 6000.0 * 365.0 / 30.0 * 100.0, abs=0.05
        )
    else:
        assert attrs["annual_return_pct_realised"] is None
        assert attrs["annual_return_reason"] == "insufficient_history"
    assert attrs["realised_net_saving_eur"] == pytest.approx(1.5 * count)


def test_existing_payback_attributes_and_state_are_unchanged_by_the_roi_keys():
    coord = _coordinator([_day(i) for i in range(MIN_DAYS)], config=BATTERY_CONFIG)
    attrs = payback_attributes(coord, "payback_battery", TODAY)
    assert attrs["recovered_pct"] == round(1.5 * MIN_DAYS / 6000.0 * 100.0, 2)
    assert attrs["recovered"] is False
    expected = (6000.0 - 1.5 * MIN_DAYS) / 1.5 / DAYS_PER_YEAR
    assert payback_reading(coord, "payback_battery", TODAY).value == pytest.approx(
        expected
    )


def test_total_carries_the_realised_roi_keys_summed_over_included_devices():
    config = {**BATTERY_CONFIG, "boiler_investment_eur": 800.0}
    coord = _coordinator([_day(i) for i in range(MIN_DAYS)], config=config)
    attrs = payback_attributes(coord, PAYBACK_TOTAL_KEY, TODAY)
    assert attrs["devices_included"] == ["battery"]
    assert attrs["investment_eur"] == 6000.0
    assert attrs["realised_net_saving_eur"] == pytest.approx(1.5 * MIN_DAYS)
    assert attrs["annual_return_reason"] is None
    assert attrs["annual_return_pct_realised"] is not None


def test_total_without_included_device_has_none_keys_and_no_investment_reason():
    coord = _coordinator(
        [_day(0)], config={**NO_BATTERY_AMOUNT, "boiler_investment_eur": 800.0}
    )
    attrs = payback_attributes(coord, PAYBACK_TOTAL_KEY, TODAY)
    assert attrs["realised_net_saving_eur"] is None
    assert attrs["annual_return_pct_realised"] is None
    assert attrs["annual_return_reason"] == REASON_NO_INVESTMENT


def test_boiler_shows_no_realised_source_and_its_investment():
    config = {**BATTERY_CONFIG, "boiler_investment_eur": 800.0}
    coord = _coordinator([_day(i) for i in range(MIN_DAYS)], config=config)
    assert payback_reading(coord, "payback_boiler", TODAY).value is None
    attrs = payback_attributes(coord, "payback_boiler", TODAY)
    assert attrs["investment_eur"] == 800.0
    assert attrs["realised_net_saving_eur"] is None
    assert attrs["annual_return_reason"] == REASON_NO_REALISED_SOURCE
    reading_ = payback_reading(coord, "payback_boiler", TODAY)
    assert reading_.reason == REASON_NO_REALISED_SOURCE


def test_heat_pump_with_an_amount_shows_no_realised_source():
    config = {**BATTERY_CONFIG, "heat_pump_investment_eur": 5000.0}
    coord = _coordinator([_day(i) for i in range(MIN_DAYS)], config=config)
    reading_ = payback_reading(coord, "payback_heat_pump", TODAY)
    assert reading_.value is None
    assert reading_.reason == REASON_NO_REALISED_SOURCE
    attrs = payback_attributes(coord, "payback_heat_pump", TODAY)
    assert attrs["investment_eur"] == 5000.0
    assert attrs["realised_net_saving_eur"] is None
    assert attrs["annual_return_reason"] == REASON_NO_REALISED_SOURCE
    assert attrs["forecast_reason"] == REASON_NO_REALISED_SOURCE
    total = payback_attributes(coord, PAYBACK_TOTAL_KEY, TODAY)
    assert "heat_pump" in total["devices_without_measured_return"]
    assert "heat_pump" not in total["devices_included"]
    battery = payback_reading(coord, "payback_battery", TODAY)
    assert payback_reading(coord, PAYBACK_TOTAL_KEY, TODAY).value == pytest.approx(
        battery.value
    )


@pytest.mark.parametrize(
    ("key", "option", "amount"),
    [
        ("payback_boiler", "boiler_investment_eur", 800.0),
        ("payback_heat_pump", "heat_pump_investment_eur", 5000.0),
    ],
)
def test_entity_level_payback_without_a_source_never_leaks_no_realised_benefit(
    key, option, amount
):
    # Investment set, no realised source, sealed battery days present: the
    # sensor state, the unavailable_reason payload and every attribute must say
    # no_realised_source, never the old no_realised_benefit.
    config = {**BATTERY_CONFIG, option: amount}
    coord = _coordinator([_day(i) for i in range(MIN_DAYS)], config=config)
    description = {d.key: d for d in PAYBACK_DEVICE_SENSORS.values()}[key]
    assert description.value_fn(coord) is None
    payload = unavailable_reason(coord, key)
    assert payload is not None
    assert payload["code"] == REASON_NO_REALISED_SOURCE
    attrs = description.attributes_fn(coord)
    assert attrs["unavailable_reason"] == REASON_NO_REALISED_SOURCE
    assert attrs["investment_eur"] == amount
    assert attrs["annual_return_reason"] == REASON_NO_REALISED_SOURCE
    assert attrs["forecast_reason"] == REASON_NO_REALISED_SOURCE
    assert REASON_NO_REALISED_BENEFIT not in json.dumps(
        [payload, attrs, payback_reading(coord, key, TODAY).reason], default=str
    )


def test_device_realised_days_seam_wraps_the_battery_ledger():
    days = [_day(i) for i in range(5)]
    coord = _coordinator(days, config=BATTERY_CONFIG)
    assert device_realised_days(coord, "battery") == measured_sealed_days(coord)
    assert device_realised_days(coord, "pv") is None
    assert device_realised_days(coord, "boiler") is None
    assert measured_return_devices() == frozenset({"battery", "pv"})


def test_pv_without_metered_days_and_boiler_keep_no_realised_benefit():
    config = {
        **BATTERY_CONFIG,
        "pv_investment_eur": 8000.0,
        "boiler_investment_eur": 3000.0,
    }
    coord = _coordinator([_day(i) for i in range(MIN_DAYS)], config=config)
    returns, _sealed, _reason = _device_returns(coord, TODAY)
    assert set(returns) == {"battery"}
    pv = payback_reading(coord, "payback_pv", TODAY)
    assert pv.value is None
    assert pv.reason == REASON_NO_REALISED_BENEFIT
    boiler = payback_reading(coord, "payback_boiler", TODAY)
    assert boiler.value is None
    assert boiler.reason == REASON_NO_REALISED_SOURCE
    total = payback_attributes(coord, PAYBACK_TOTAL_KEY, TODAY)
    assert {"pv", "boiler"} <= set(total["devices_without_measured_return"])


def test_a_registered_pv_source_is_included_and_removal_restores_the_default():
    config = {**BATTERY_CONFIG, "pv_investment_eur": 8000.0}
    coord = _coordinator([_day(i) for i in range(MIN_DAYS)], config=config)
    real_source = _REALISED_DAY_SOURCES.pop("pv")
    try:
        # Without a PV source the panels have no registered realised source.
        returns, _sealed, _reason = _device_returns(coord, TODAY)
        assert set(returns) == {"battery"}
        assert (
            payback_reading(coord, "payback_pv", TODAY).reason
            == REASON_NO_REALISED_SOURCE
        )
        _REALISED_DAY_SOURCES["pv"] = lambda _c: tuple(_day(i) for i in range(MIN_DAYS))
        returns, _sealed, _reason = _device_returns(coord, TODAY)
        assert set(returns) == {"battery", "pv"}
        assert payback_reading(coord, "payback_pv", TODAY).value is not None
    finally:
        _REALISED_DAY_SOURCES["pv"] = real_source


FORECAST_KEYS = {
    "forecast",
    "forecast_remaining_payback_years",
    "forecast_annual_return_pct",
    "forecast_basis",
    "forecast_reason",
}
ALL_PAYBACK_KEYS = [*PAYBACK_DEVICE_KEYS.values(), PAYBACK_TOTAL_KEY]


def _forecast_coord(count=MIN_DAYS, **day_kwargs):
    config = {
        **BATTERY_CONFIG,
        "boiler_investment_eur": 800.0,
        "pv_investment_eur": 9000.0,
    }
    days = [_day(i, **day_kwargs) for i in range(count)]
    return _coordinator(days, config=config)


@pytest.mark.parametrize("key", ALL_PAYBACK_KEYS)
def test_every_payback_sensor_carries_exactly_the_five_forecast_keys(key):
    attrs = payback_attributes(_forecast_coord(), key, TODAY)
    assert {k for k in attrs if k.startswith("forecast")} == FORECAST_KEYS
    assert attrs["forecast"] is True
    # Only the five forecast keys carry a forecast value or marker.
    assert [k for k in attrs if "forecast" in k and k not in FORECAST_KEYS] == []


@pytest.mark.parametrize("key", ALL_PAYBACK_KEYS)
def test_forecast_attribute_set_is_the_realised_set_plus_five(key):
    with_forecast = set(payback_attributes(_forecast_coord(), key, TODAY))
    realised = {
        "realised_net_saving_eur",
        "annual_return_pct_realised",
        "annual_return_reason",
    }
    assert realised <= with_forecast
    assert with_forecast >= FORECAST_KEYS
    assert len(with_forecast & FORECAST_KEYS) == 5


def test_forecast_values_come_from_the_trailing_mean():
    attrs = payback_attributes(_forecast_coord(), "payback_battery", TODAY)
    assert attrs["forecast_reason"] is None
    assert attrs["forecast_basis"] == "trailing_mean"
    assert attrs["forecast_remaining_payback_years"] == pytest.approx(
        (6000.0 - 1.5 * MIN_DAYS) / (1.5 * 365.0), abs=0.01
    )
    assert attrs["forecast_annual_return_pct"] == pytest.approx(
        1.5 * 365.0 / 6000.0 * 100.0, abs=0.05
    )
    total = payback_attributes(_forecast_coord(), PAYBACK_TOTAL_KEY, TODAY)
    assert total["forecast_annual_return_pct"] == attrs["forecast_annual_return_pct"]
    assert total["forecast_remaining_payback_years"] == pytest.approx(
        attrs["forecast_remaining_payback_years"]
    )


@pytest.mark.parametrize("key", ["payback_battery", PAYBACK_TOTAL_KEY])
def test_forecast_below_the_minimum_days_is_insufficient_history(key):
    attrs = payback_attributes(_forecast_coord(MIN_DAYS - 1), key, TODAY)
    assert attrs["forecast_remaining_payback_years"] is None
    assert attrs["forecast_annual_return_pct"] is None
    assert attrs["forecast_reason"] == "insufficient_history"


@pytest.mark.parametrize("key", ["payback_battery", PAYBACK_TOTAL_KEY])
def test_forecast_with_a_non_positive_mean_is_no_realised_benefit(key):
    attrs = payback_attributes(_forecast_coord(imp=0.0, wear=-0.5), key, TODAY)
    assert attrs["forecast_remaining_payback_years"] is None
    assert attrs["forecast_annual_return_pct"] is None
    assert attrs["forecast_reason"] == "no_realised_benefit"


def test_forecast_unknown_amount_is_no_investment():
    coord = _coordinator(
        [_day(i) for i in range(MIN_DAYS)], config={**NO_BATTERY_AMOUNT}
    )
    for key in ("payback_battery", "payback_heat_pump", PAYBACK_TOTAL_KEY):
        attrs = payback_attributes(coord, key, TODAY)
        assert attrs["forecast_reason"] == REASON_NO_INVESTMENT
        assert attrs["forecast_annual_return_pct"] is None
        assert attrs["forecast"] is True


@pytest.mark.parametrize("key", ["payback_boiler", "payback_heat_pump"])
def test_forecast_of_a_device_without_a_measured_return(key):
    config = {
        **BATTERY_CONFIG,
        "boiler_investment_eur": 800.0,
        "heat_pump_investment_eur": 5000.0,
    }
    coord = _coordinator([_day(i) for i in range(MIN_DAYS)], config=config)
    attrs = payback_attributes(coord, key, TODAY)
    assert attrs["forecast_reason"] == REASON_NO_REALISED_SOURCE
    assert attrs["forecast_remaining_payback_years"] is None


def test_realised_and_seasonal_values_are_unchanged_by_the_forecast_group():
    coord = _forecast_coord()
    attrs = payback_attributes(coord, "payback_battery", TODAY)
    assert attrs["realised_net_saving_eur"] == pytest.approx(1.5 * MIN_DAYS)
    assert attrs["annual_return_pct_realised"] == pytest.approx(
        45.0 / 6000.0 * 365.0 / 30.0 * 100.0, abs=0.05
    )
    returns, _s, _r = _device_returns(coord, TODAY)
    one = returns["battery"]
    expected = payback_seasonal(
        6000.0,
        one.cumulative_net_eur,
        one.trailing_mean_eur_per_day,
        one.sample_days,
        one.window_dates,
    )
    assert attrs["payback_seasonal_days"] == expected.value
    assert attrs["payback_seasonal_reason"] == expected.reason
    assert attrs["payback_seasonal_basis"] == expected.basis


# --- PV realised benefit source (shadow, reporting only) ---------------------


def _pv_row(index, *, pv=8.0, no_solar=1.5, without=-0.3):
    # Hand-computed day: load 5 kWh, PV 8 kWh, import price 0.30, export 0.10.
    # Self-consumed 5 kWh x 0.30 = 1.50; exported 3 kWh x 0.10 = 0.30.
    # Cash without panels and battery: 5 x 0.30 = 1.50 cost.
    # Cash with the panels: no import, 0.30 export revenue = -0.30 cost.
    day = (date(2026, 3, 1) + timedelta(days=index)).isoformat()
    return {
        "date": day,
        "pv_kwh": pv,
        "cost_no_solar_no_battery_eur": no_solar,
        "cost_without_battery_eur": without,
    }


def _pv_coordinator(rows, config=None):
    coord = _coordinator([_day(i) for i in range(MIN_DAYS)], config=config)
    coord.finance_day_store = SimpleNamespace(rows=lambda: list(rows))
    return coord


def test_pv_day_saving_is_self_consumed_at_import_plus_export_at_export_price():
    coord = _pv_coordinator([_pv_row(0)])
    (day,) = pv_sealed_days(coord)
    assert day.realized_eur == pytest.approx(5.0 * 0.30 + 3.0 * 0.10)
    assert day.complete is True


def test_pv_days_without_a_measured_meter_or_cost_are_not_counted():
    rows = [
        _pv_row(0),
        _pv_row(1, pv=None),
        _pv_row(2, no_solar=None),
        _pv_row(3, without=None),
    ]
    days = pv_sealed_days(_pv_coordinator(rows))
    assert [d.date for d in days] == ["2026-03-01"]
    assert pv_sealed_days(_pv_coordinator(rows[1:])) is None
    assert pv_sealed_days(_coordinator()) is None


def test_pv_payback_needs_an_investment_and_enough_measured_days():
    rows = [_pv_row(i) for i in range(MIN_DAYS)]
    config = {**BATTERY_CONFIG, "pv_investment_eur": 8000.0}
    coord = _pv_coordinator(rows, config)
    returns, _sealed, _reason = _device_returns(coord, TODAY)
    assert set(returns) == {"battery", "pv"}
    # 1.8 EUR per day: (8000 - 1.8 * MIN_DAYS) / 1.8 days.
    value = payback_reading(coord, "payback_pv", TODAY).value
    assert value == pytest.approx((8000.0 - 1.8 * MIN_DAYS) / 1.8 / DAYS_PER_YEAR)
    # One day short of the minimum: a reason, no number.
    short = _pv_coordinator(rows[: MIN_DAYS - 1], config)
    reading_ = payback_reading(short, "payback_pv", TODAY)
    assert reading_.value is None
    assert reading_.reason == "insufficient_history"
    # No configured investment.
    none = _pv_coordinator(rows, BATTERY_CONFIG)
    assert payback_reading(none, "payback_pv", TODAY).reason == REASON_NO_INVESTMENT


def test_pv_total_counts_only_devices_with_a_measured_return():
    config = {**BATTERY_CONFIG, "pv_investment_eur": 8000.0}
    metered = _pv_coordinator([_pv_row(i) for i in range(MIN_DAYS)], config)
    attrs = payback_attributes(metered, PAYBACK_TOTAL_KEY, TODAY)
    assert attrs["devices_included"] == ["battery", "pv"]
    unmetered = _pv_coordinator([_pv_row(i, pv=None) for i in range(3)], config)
    attrs = payback_attributes(unmetered, PAYBACK_TOTAL_KEY, TODAY)
    assert attrs["devices_included"] == ["battery"]
    assert "pv" in attrs["devices_without_measured_return"]


def test_battery_payback_is_identical_with_and_without_the_pv_source():
    config = {**BATTERY_CONFIG, "pv_investment_eur": 8000.0}
    with_pv = _pv_coordinator([_pv_row(i) for i in range(MIN_DAYS)], config)
    without = _coordinator([_day(i) for i in range(MIN_DAYS)], config=config)
    assert (
        payback_reading(with_pv, "payback_battery", TODAY).value
        == payback_reading(without, "payback_battery", TODAY).value
    )


async def test_total_is_removed_silently_with_battery_and_boiler(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    from homeassistant.helpers import issue_registry as ir

    registry = er.async_get(hass)
    entry_id = setup_integration.entry_id
    registry.async_get_or_create(
        "sensor",
        "alpha_ems_manager",
        f"{entry_id}_payback_total",
        config_entry=setup_integration,
        suggested_object_id="alpha_ems_payback_total",
    )
    issues_before = set(ir.async_get(hass).issues)
    await _reload(
        hass,
        setup_integration,
        battery_investment_eur=5000.0,
        boiler_investment_eur=700.0,
    )
    ids = _ids(hass, setup_integration)
    assert f"{entry_id}_payback_battery" in ids
    assert f"{entry_id}_payback_boiler" in ids
    assert registry.async_get("sensor.alpha_ems_payback_total") is None
    assert set(ir.async_get(hass).issues) == issues_before


async def test_total_follows_the_measured_return_set_at_call_time(
    hass: HomeAssistant, setup_integration: MockConfigEntry, monkeypatch
) -> None:
    from custom_components.alpha_ems_manager import sensor_provider

    entry_id = setup_integration.entry_id
    await _reload(
        hass,
        setup_integration,
        battery_investment_eur=5000.0,
        boiler_investment_eur=700.0,
    )
    assert f"{entry_id}_payback_total" not in _ids(hass, setup_integration)
    monkeypatch.setattr(
        sensor_provider,
        "measured_return_devices",
        lambda: frozenset({"battery", "boiler"}),
    )
    await _reload(hass, setup_integration)
    ids = _ids(hass, setup_integration)
    assert f"{entry_id}_payback_total" in ids
    assert f"{entry_id}_payback_battery" in ids
    assert f"{entry_id}_payback_boiler" in ids


# --- Restart round trip and the finance-row fallback (#4889, #4890) ----------

TZ = ZoneInfo("Europe/Amsterdam")
MARCH = datetime(2026, 3, 20, 12, 0, tzinfo=TZ)
APRIL = datetime(2026, 4, 2, 12, 0, tzinfo=TZ)


def _ledger(days):
    accumulator = NetReturnAccumulator()
    accumulator._sealed_days = list(days)
    return accumulator


def _restored_coordinator(document, now, rows=None):
    accumulator = NetReturnAccumulator()
    accumulator.restore(document, now, TZ)
    coord = SimpleNamespace(
        ems_shadow=SimpleNamespace(net_return=accumulator),
        config=SimpleNamespace(**BATTERY_CONFIG),
    )
    if rows is not None:
        coord.finance_day_store = SimpleNamespace(rows=lambda: list(rows))
    return coord, accumulator


def _closed_row(index, *, cash=2.0, wear=0.5, stored=0.0):
    day = (date(2026, 3, 1) + timedelta(days=index)).isoformat()
    return {
        "date": day,
        "actual_net_cost_eur": -(cash - wear),
        "cost_without_battery_eur": 5.0,
        "plain_self_consumption_cost_eur": 4.0,
        "planned_net_cost_eur": -1.0,
        "wear_eur": wear,
        "cycles": 1.0,
        "missed_eur": 0.0,
        "cash_saving_eur": cash,
        "stored_value_eur": stored,
        "net_result_eur": cash - wear + stored,
    }


def test_payback_after_a_same_month_restart_equals_the_value_before():
    days = [_day(i) for i in range(MIN_DAYS)]
    before = payback_reading(
        _coordinator(days, config=BATTERY_CONFIG), "payback_battery", TODAY
    )
    document = _ledger(days).to_dict(MARCH, TZ)
    coord, accumulator = _restored_coordinator(document, MARCH)
    assert accumulator.restore_info["sealed_days_restored"] == MIN_DAYS
    after = payback_reading(coord, "payback_battery", TODAY)
    assert after.value is not None
    assert after.value == pytest.approx(before.value)


def test_sealed_days_survive_a_restore_in_the_next_month():
    days = [_day(i) for i in range(MIN_DAYS)]
    document = _ledger(days).to_dict(MARCH, TZ)
    coord, accumulator = _restored_coordinator(document, APRIL)
    assert accumulator.restore_info["reason"] == "other_month"
    assert payback_reading(coord, "payback_battery", TODAY).value is not None


def test_payback_without_a_document_falls_back_to_the_finance_rows():
    rows = [_closed_row(i) for i in range(MIN_DAYS)]
    coord, accumulator = _restored_coordinator(None, MARCH, rows)
    assert accumulator.restore_info["reason"] == "no_document"
    assert measured_sealed_days(coord) == ()
    result = payback_reading(coord, "payback_battery", TODAY)
    assert result.value is not None
    # 2.0 cash - 0.5 wear = 1.5 EUR per day, as the ledger case above.
    assert result.value == pytest.approx(
        payback_reading(
            _coordinator([_day(i) for i in range(MIN_DAYS)], config=BATTERY_CONFIG),
            "payback_battery",
            TODAY,
        ).value
    )


def test_unknown_version_document_also_falls_back():
    rows = [_closed_row(i) for i in range(MIN_DAYS)]
    coord, accumulator = _restored_coordinator({"version": 99}, MARCH, rows)
    assert accumulator.restore_info["reason"] == "unknown_version"
    assert payback_reading(coord, "payback_battery", TODAY).value is not None


def test_the_fallback_is_not_used_when_the_ledger_has_days():
    days = [_day(i) for i in range(MIN_DAYS)]
    coord = _coordinator(days, config=BATTERY_CONFIG)
    coord.finance_day_store = SimpleNamespace(
        rows=lambda: [_closed_row(i, cash=9.0) for i in range(MIN_DAYS)]
    )
    assert device_realised_days(coord, "battery") == tuple(days)


def test_fallback_skips_open_or_partial_rows_and_stays_unknown():
    partial = _closed_row(0)
    del partial["net_result_eur"]
    no_cycles = _closed_row(1)
    del no_cycles["cycles"]
    coord, _ = _restored_coordinator(None, MARCH, [partial, no_cycles])
    assert device_realised_days(coord, "battery") == ()
    assert payback_reading(coord, "payback_battery", TODAY).value is None


def test_fallback_day_totals_equal_the_row_net_result():
    rows = [_closed_row(0, cash=2.0, wear=0.5, stored=0.25)]
    coord, _ = _restored_coordinator(None, MARCH, rows)
    (day,) = device_realised_days(coord, "battery")
    assert day.total_eur == pytest.approx(1.75)
    assert day.realized_eur == pytest.approx(1.5)
    assert day.complete is True


# --- payback_window diagnostics block (#4937) ---


def test_payback_window_complete_days_equal_the_sensor_sample_days():
    from custom_components.alpha_ems_manager.diagnostics import _payback_window_block

    config = {**BATTERY_CONFIG, "battery_investment_date": "2026-03-04"}
    days = [_day(i) for i in range(6)]
    days += [_day(6 + i, complete=False) for i in range(3)]
    coord = _coordinator(days, config=config)
    before = (
        payback_reading(coord, "payback_battery", TODAY),
        payback_attributes(coord, "payback_battery", TODAY),
    )
    block = _payback_window_block(coord)
    after = (
        payback_reading(coord, "payback_battery", TODAY),
        payback_attributes(coord, "payback_battery", TODAY),
    )
    assert before == after  # the block never changes the sensor output
    assert block["complete_days"] == block["sample_days"]
    assert block["complete_days"] == after[1]["sample_days"] == 3
    assert block["needed_days"] == after[1]["needed_days"]
    assert block["invested_on"] == "2026-03-04"
    assert block["days"][0]["date"] == "2026-03-04"
    assert len(block["days"]) == 6  # days before the purchase date left out


def test_payback_window_caps_at_the_trailing_window():
    from custom_components.alpha_ems_manager.const import ROI_TRAILING_LONG_DAYS
    from custom_components.alpha_ems_manager.diagnostics import _payback_window_block

    days = [_day(i) for i in range(ROI_TRAILING_LONG_DAYS + 5)]
    block = _payback_window_block(_coordinator(days, config=BATTERY_CONFIG))
    assert block["complete_days"] == ROI_TRAILING_LONG_DAYS
    assert len(block["days"]) == ROI_TRAILING_LONG_DAYS


# --- Payback counts across the local day change (#5112) -----------------------

_AMS = ZoneInfo("Europe/Amsterdam")
_BUSY = SimpleNamespace(
    house_load_w=1000.0,
    pv_w=400.0,
    grid_import_w=300.0,
    grid_export_w=0.0,
    battery_charge_w=0.0,
    battery_discharge_w=300.0,
)
_PRICE = (0.3, 0.1)


def _live_coordinator(acc):
    """A coordinator whose sealed days are read live from the accumulator."""
    return (
        _coordinator(config=BATTERY_CONFIG)
        if acc is None
        else SimpleNamespace(
            ems_shadow=SimpleNamespace(
                net_return=SimpleNamespace(
                    sealed_days=acc.sealed_days,
                    no_soc_source=False,
                    snapshot_fields=lambda: {"net_today": None},
                )
            ),
            config=SimpleNamespace(**BATTERY_CONFIG),
        )
    )


def _counts(acc, today):
    attrs = payback_attributes(_live_coordinator(acc), "payback_battery", today)
    return (
        attrs["sample_days"],
        attrs["sealed_days"],
        attrs.get("incomplete_day_details"),
    )


def _feed(acc, utc_start, minutes, step=10):
    """Refreshes at fixed UTC instants, ``step`` minutes apart."""
    at = utc_start
    for i in range(minutes // step + 1):
        at = utc_start + timedelta(minutes=step * i)
        acc.add(at, _BUSY, 5.0, _PRICE, _AMS, 0.02)
    return at


def _day_with_gap(acc, utc_start):
    """A complete earlier day, then a local evening with a 50 minute gap.

    ``utc_start`` is 21:00Z (22:00 local); the earlier day is sealed by its own
    midnight refresh, so the payback sensor already shows its progress counts.
    Returns the last refresh (UTC).
    """
    first = utc_start - timedelta(days=1)
    _feed(acc, first, 0)
    # An install that had been running since that day's local midnight (#5114).
    acc._before_first.clear()
    _feed(acc, first, 150)  # crosses local midnight
    _feed(acc, utc_start, 20)
    gap = utc_start + timedelta(minutes=70)
    return _feed(acc, gap, 30)


def test_payback_counts_are_stable_at_the_first_update_after_local_midnight():
    from datetime import UTC

    acc = NetReturnAccumulator()
    # 30-12 local evening 22:00 CET = 21:00Z, last refresh 22:50Z (23:50 local).
    last = _day_with_gap(acc, datetime(2026, 12, 30, 21, 0, tzinfo=UTC))
    assert last == datetime(2026, 12, 30, 22, 40, tzinfo=UTC)
    midnight = datetime(2026, 12, 30, 23, 0, tzinfo=UTC)  # 00:00 local 31-12
    today = date(2026, 12, 31)
    before = _counts(acc, today)
    # A sensor update at local midnight, before the accumulator saw the day change.
    assert _counts(acc, today) == before
    acc.add(midnight, _BUSY, 5.0, _PRICE, _AMS, 0.02)  # seals 30-12 (incomplete)
    sealed = _counts(acc, today)
    assert (sealed[0], sealed[1]) == (before[0], before[1] + 1) == (1, 2)
    # Further updates in the new day (no sealed row of its own yet) change nothing.
    for minutes in (10, 20, 30):
        acc.add(midnight + timedelta(minutes=minutes), _BUSY, 5.0, _PRICE, _AMS, 0.02)
        assert _counts(acc, today) == sealed
    assert [d.date for d in acc.sealed_days()] == ["2026-12-29", "2026-12-30"]


def _year_change_run(restart):
    from datetime import UTC

    acc = NetReturnAccumulator()
    # 31-12 local evening with a gap, last refresh 22:40Z = 23:40 local.
    last = _day_with_gap(acc, datetime(2026, 12, 31, 21, 0, tzinfo=UTC))
    today = date(2027, 1, 1)
    old = _counts(acc, today)
    if restart:
        doc = json.loads(json.dumps(acc.to_dict(last, _AMS)))
        acc = NetReturnAccumulator()
        assert acc.restore(doc, last, _AMS) is True
    assert _counts(acc, today) == old
    # First refresh of 2027 (00:00 local = 23:00Z) seals 31-12, drops the month.
    acc.add(datetime(2026, 12, 31, 23, 0, tzinfo=UTC), _BUSY, 5.0, _PRICE, _AMS, 0.02)
    acc.add(datetime(2026, 12, 31, 23, 10, tzinfo=UTC), _BUSY, 5.0, _PRICE, _AMS, 0.02)
    return acc, today


def test_payback_counts_and_reasons_survive_a_restart_across_31_12_to_1_1():
    control, today = _year_change_run(restart=False)
    restarted, _ = _year_change_run(restart=True)
    assert [d.date for d in restarted.sealed_days()] == [
        "2026-12-30",
        "2026-12-31",
    ]
    sample, sealed, details = _counts(restarted, today)
    assert (sample, sealed) == (1, 2)
    assert details is not None and len(details) == 1
    assert details[0]["date"] == "2026-12-31"
    assert details[0]["reason"] == "measurement_gap"
    # The idle hours before the evening plus the 50 minute gap, as without restart.
    assert details[0]["incomplete_minutes"] == 1340.0
    assert _counts(restarted, today) == _counts(control, today)


# --- payback day coverage (#5113) ---------------------------------------------


@pytest.mark.parametrize(
    ("minutes", "reasons", "counts"),
    [
        (0.0, {}, True),
        (58.0, {"measurement_gap": 58.0}, True),  # 96%
        (72.0, {"measurement_gap": 72.0}, True),  # exactly 95%
        (86.0, {"measurement_gap": 86.0}, False),  # 94%
        (5.0, {"unpriced_quarter": 5.0}, False),  # any unpriced minute
        (60.0, {"measurement_gap": 55.0, "unpriced_quarter": 5.0}, False),
    ],
)
def test_day_counts_for_payback_from_coverage(minutes, reasons, counts):
    day = _day(0) if minutes == 0 else _gap_day(0, minutes, reasons)
    assert sensor_provider.day_counts_for_payback(day) is counts
    assert sensor_provider.payback_day_coverage(day) == pytest.approx(
        1 - minutes / 1440.0
    )


def test_gap_day_realized_eur_and_mean_over_measured_minutes():
    full = _day(0, imp=2.0, wear=-0.5)
    gap = replace(
        _day(1, imp=1.8, wear=-0.4, complete=False),
        incomplete_minutes=58.0,
        incomplete_reasons={"measurement_gap": 58.0},
    )
    # realized_eur of a gap day = measured import saving + export gain + wear
    # (the wear already carries the estimated gap discharge); the gap itself
    # adds no import saving or export gain.
    assert gap.realized_eur == pytest.approx(1.8 + 0.0 - 0.4)
    coverage = 1.0 + (1 - 58.0 / 1440.0)
    expected = (full.realized_eur + gap.realized_eur) / coverage
    assert sensor_provider.payback_window_mean([full, gap]) == pytest.approx(
        expected, abs=1e-12
    )
    assert sensor_provider.payback_window_mean([]) is None


@pytest.mark.parametrize("device", ["battery", "boiler"])
def test_window_helper_and_counts_agree_for_a_device(monkeypatch, device):
    days = [_day(0), _gap_day(1, 58.0, {"measurement_gap": 58.0})]
    days += [_gap_day(2, 86.0, {"measurement_gap": 86.0})]
    days += [_gap_day(3, 10.0, {"unpriced_quarter": 10.0})]
    monkeypatch.setitem(
        sensor_provider._REALISED_DAY_SOURCES, device, lambda coordinator: tuple(days)
    )
    coord = _coordinator(days, config=BATTERY_CONFIG)
    assert sensor_provider._counted_complete_days(coord, device) == 2
    details = sensor_provider._incomplete_day_details(coord, device)
    assert [(d["date"], d["counts_for_payback"]) for d in details] == [
        (days[1].date, True),
        (days[2].date, False),
        (days[3].date, False),
    ]
    assert details[0]["covered_share"] == round(1 - 58 / 1440, 4)
    assert all(d["date"] != days[0].date for d in details)


def test_sensor_window_counts_gap_days_in_sample_and_mean():
    days = [_day(i) for i in range(MIN_DAYS - 1)]
    days.append(_gap_day(MIN_DAYS - 1, 58.0, {"measurement_gap": 58.0}))
    days.append(_gap_day(MIN_DAYS, 86.0, {"measurement_gap": 86.0}))
    coord = _coordinator(days, config=BATTERY_CONFIG)
    returns, _sealed, _reason = sensor_provider._device_returns(coord, TODAY)
    one = returns["battery"]
    assert one.sample_days == MIN_DAYS
    window = days[:MIN_DAYS]
    assert one.trailing_mean_eur_per_day == pytest.approx(
        math.fsum(d.realized_eur for d in window)
        / math.fsum(sensor_provider.payback_day_coverage(d) for d in window)
    )


def test_complete_days_equals_sample_days_beyond_the_trailing_window():
    from custom_components.alpha_ems_manager.diagnostics import _payback_window_block

    days = [_day(i) for i in range(100)]
    days.append(_gap_day(100, 58.0, {"measurement_gap": 58.0}))
    coord = _coordinator(days, config=BATTERY_CONFIG)
    returns, _sealed, _reason = sensor_provider._device_returns(coord, TODAY)
    sample = returns["battery"].sample_days
    assert sample == 90
    assert sensor_provider._counted_complete_days(coord, "battery") == sample
    assert _payback_window_block(coord)["complete_days"] == sample


def test_year_boundary_gap_day_keeps_counts_and_coverage_stable():
    days = _year_end_days()
    on = days[27].date  # 2026-12-31
    assert on == "2026-12-31"
    days[27] = replace(
        days[27],
        complete=False,
        incomplete_minutes=58.0,
        incomplete_reasons={"measurement_gap": 58.0},
    )
    coord = _coordinator(days, config=BATTERY_CONFIG)
    returns, _sealed, _reason = sensor_provider._device_returns(coord, YEAR_END_TODAY)
    assert returns["battery"].sample_days == 30
    assert sensor_provider._counted_complete_days(coord, "battery") == 30
    details = sensor_provider._incomplete_day_details(coord, "battery")
    assert [(d["date"], d["counts_for_payback"]) for d in details] == [(on, True)]
    assert details[0]["covered_share"] == round(1 - 58 / 1440, 4)
    # Same result with only the 2027 days left in the ledger window.
    shorter = _coordinator(days[1:], config=BATTERY_CONFIG)
    assert sensor_provider._incomplete_day_details(shorter, "battery") == details


# --- 'Not applicable (device in shadow)' state (#5313) -----------------------


def _shadow_coordinator():
    return _coordinator(
        [_day(0)],
        config={
            **NO_BATTERY_AMOUNT,
            "boiler_investment_eur": 800.0,
            "heat_pump_investment_eur": 5000.0,
        },
    )


def test_payback_boiler_and_heat_pump_are_enum_without_a_source():
    from homeassistant.components.sensor import SensorDeviceClass

    coordinator = _shadow_coordinator()
    descriptions = {d.key: d for d in _payback_descriptions(coordinator)}
    for key in ("payback_boiler", "payback_heat_pump"):
        description = descriptions[key]
        assert description.device_class == SensorDeviceClass.ENUM
        assert description.native_unit_of_measurement is None
        assert description.options == ["not_applicable_shadow"]
        # Real payback_reading output carries the reason.
        assert payback_reading(coordinator, key).reason == "no_realised_source"
        assert description.value_fn(coordinator) == "not_applicable_shadow"
        attrs = description.attributes_fn(coordinator)
        assert attrs["unavailable_reason"] == "no_realised_source"
        assert attrs["unavailable_reason_text"]
        assert attrs["status"] == "not_applicable_shadow"


@pytest.mark.parametrize(
    ("permit", "expected"),
    [(True, "not_executed"), (False, "shadow"), (None, "shadow")],
)
def test_payback_boiler_control_state_follows_the_boiler_permit(permit, expected):
    coordinator = _shadow_coordinator()
    options = {} if permit is None else {"permit_boiler": permit}
    coordinator.entry = SimpleNamespace(data={}, options=options)
    descriptions = {d.key: d for d in _payback_descriptions(coordinator)}
    boiler = descriptions["payback_boiler"].attributes_fn(coordinator)
    assert boiler["control_state"] == expected
    # The state key is unchanged, whatever the permit says.
    assert descriptions["payback_boiler"].value_fn(coordinator) == (
        "not_applicable_shadow"
    )
    # The heat pump has no permit key, so no control line.
    assert "control_state" not in descriptions["payback_heat_pump"].attributes_fn(
        coordinator
    )


def test_payback_translations_carry_the_shadow_state_in_en_and_nl():
    texts = {}
    for language in ("en", "nl"):
        tree = json.loads(
            (TRANSLATIONS / "translations" / f"{language}.json").read_text()
        )
        for key in ("payback_boiler", "payback_heat_pump"):
            texts[language, key] = tree["entity"]["sensor"][key]["state"][
                "not_applicable_shadow"
            ]
    for key in ("payback_boiler", "payback_heat_pump"):
        assert texts["en", key] and texts["nl", key]
        assert texts["en", key] != texts["nl", key]


def test_payback_descriptions_switch_variant_on_the_measured_devices(monkeypatch):
    monkeypatch.setattr(
        sensor_provider,
        "measured_return_devices",
        lambda: frozenset({"battery", "pv", "boiler"}),
    )
    coordinator = _coordinator(
        [_day(0)],
        config={
            **BATTERY_CONFIG,
            "boiler_investment_eur": 800.0,
            "pv_investment_eur": 1.0,
            "heat_pump_investment_eur": 1.0,
        },
    )
    by_key = {d.key: d for d in _payback_descriptions(coordinator)}
    for key in ("payback_battery", "payback_pv", "payback_boiler"):
        assert by_key[key].native_unit_of_measurement == "y"
        assert by_key[key].device_class is None
    # Heat pump has no source: the enum variant.
    assert by_key["payback_heat_pump"].native_unit_of_measurement is None
    assert by_key["payback_heat_pump"].options == ["not_applicable_shadow"]
    # Total unchanged: two measured devices with an amount.
    assert sensor._payback_total_possible(tuple(by_key.values())) is True
    monkeypatch.setattr(
        sensor_provider, "measured_return_devices", lambda: frozenset({"battery"})
    )
    shadow = _payback_descriptions(coordinator)
    assert sensor._payback_total_possible(shadow) is False
    # Battery and PV never get the enum variant, even without a source.
    by_key = {d.key: d for d in shadow}
    assert by_key["payback_pv"].native_unit_of_measurement == "y"
    assert by_key["payback_battery"].native_unit_of_measurement == "y"


def test_a_payback_device_with_a_source_keeps_the_unknown_reason_path(monkeypatch):
    monkeypatch.setattr(
        sensor_provider,
        "measured_return_devices",
        lambda: frozenset({"battery", "boiler"}),
    )
    coordinator = _coordinator(
        [], config={**BATTERY_CONFIG, "boiler_investment_eur": 8.0}
    )
    description = next(
        d for d in _payback_descriptions(coordinator) if d.key == "payback_boiler"
    )
    assert description.value_fn(coordinator) is None
    assert "status" not in description.attributes_fn(coordinator)
