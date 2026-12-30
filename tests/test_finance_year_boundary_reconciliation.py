"""Sensor == stored period record == day report across the 2026/2027 boundary.

Four invented sealed days (2026-12-30 .. 2027-01-02) go through the real row
constructor (``build_day_row``), the real finance store (``put_row``, flush,
reload) and the real period rebuild (``_rebuild_finance_periods``). The three
readers are then compared figure by figure:

* sensor: ``six_figures_attributes`` (the flat attributes, per-regime keys);
* stored: the store's day rows and ``period_records`` (month and year);
* day report: the diagnostics ``_finance_days_block`` (rows, aggregates,
  ``six_figures``).

Realised figures (bill saving, wear, net return, feed-in) and theoretical
figures (solar benefit, battery benefit, EMS extra) are asserted separately.
The only allowed gap is the named SoC revaluation: battery benefit =
net return + stored value. All numbers are invented round numbers.
"""

from __future__ import annotations

from datetime import date, datetime
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util

from custom_components.alpha_ems_manager.coordinator import AlphaEmsCoordinator
from custom_components.alpha_ems_manager.diagnostics import _finance_days_block
from custom_components.alpha_ems_manager.ems.insight.day_history import (
    build_day_row,
    encode_row,
)
from custom_components.alpha_ems_manager.ems.optimizer import build_and_solve
from custom_components.alpha_ems_manager.ems.tariffs.gate import (
    REGIME_NETTING,
    REGIME_POST_NETTING,
)
from custom_components.alpha_ems_manager.ems_finance_day_store import FinanceDayStore
from custom_components.alpha_ems_manager.ems_runtime.finance_regime import (
    apply_regime,
)
from custom_components.alpha_ems_manager.sensor_provider import (
    six_figures_attributes,
)
from tests.test_investment_plan_unchanged import _night_problem

NETTING = REGIME_NETTING
POST = REGIME_POST_NETTING

#: day -> invented inputs (EUR). ``stored`` is the SoC revaluation.
DAYS: dict[str, dict[str, float]] = {
    "2026-12-30": {
        "cash": 2.0,
        "wear": 0.5,
        "stored": 0.25,
        "exp": 1.0,
        "nb": 5.0,
        "ns": 8.0,
        "plain": -3.0,
        "actual": -4.0,
    },
    "2026-12-31": {
        "cash": 3.0,
        "wear": 1.0,
        "stored": -0.5,
        "exp": 1.5,
        "nb": 6.0,
        "ns": 9.0,
        "plain": -2.0,
        "actual": -3.5,
    },
    "2027-01-01": {
        "cash": 1.0,
        "wear": 0.25,
        "stored": 0.5,
        "exp": 0.5,
        "nb": 4.0,
        "ns": 7.0,
        "plain": -1.0,
        "actual": -1.5,
    },
    "2027-01-02": {
        "cash": 4.0,
        "wear": 1.5,
        "stored": 1.0,
        "exp": 2.0,
        "nb": 7.0,
        "ns": 10.0,
        "plain": -2.5,
        "actual": -4.0,
    },
}
REGIME = {
    "2026-12-30": NETTING,
    "2026-12-31": NETTING,
    "2027-01-01": POST,
    "2027-01-02": POST,
}
REALISED = ("bill_saving_eur", "wear_cost_eur", "net_return_eur", "feed_in_revenue_eur")
THEORETICAL = ("solar_benefit_eur", "battery_benefit_eur", "ems_extra_eur")


def _expected(days: list[str]) -> dict[str, float]:
    """Figures straight from the invented inputs (independent of production)."""
    s = {k: sum(DAYS[d][k] for d in days) for k in DAYS[days[0]]}
    return {
        "bill_saving_eur": s["cash"],
        "wear_cost_eur": s["wear"],
        "net_return_eur": s["cash"] - s["wear"],
        "feed_in_revenue_eur": s["exp"],
        "solar_benefit_eur": s["ns"] - s["nb"],
        "battery_benefit_eur": s["cash"] - s["wear"] + s["stored"],
        "ems_extra_eur": s["plain"] - s["actual"],
        "stored_value_eur": s["stored"],
    }


def _evaluation(plain: float, actual: float) -> dict[str, Any]:
    return {
        "realised_cost_eur": {"value": actual, "label": "measured"},
        "baseline_cost_eur": {"value": plain, "label": "measured"},
        "regret_eur": {"value": 0.0, "label": "estimated"},
    }


def _row(day: str) -> dict[str, Any]:
    d = DAYS[day]
    return encode_row(
        build_day_row(
            day,
            "1.0.0",
            _evaluation(d["plain"], d["actual"]),
            d["nb"],
            "",
            -1.0,
            d["wear"],
            0.5,
            cash_saving_eur=d["cash"],
            stored_value_eur=d["stored"],
            net_result_eur=d["cash"] - d["wear"] + d["stored"],
            export_revenue_eur=d["exp"],
            no_solar_no_battery_cost=d["ns"],
        )
    )


def _clock(monkeypatch: pytest.MonkeyPatch, day: str) -> date:
    """Pin the local date (fixed clock) and return it."""
    d = date.fromisoformat(day)
    monkeypatch.setattr(
        dt_util, "now", lambda tzinfo=None: datetime(d.year, d.month, d.day, 12, 0)
    )
    return d


def _seal_day(store: FinanceDayStore, day: str) -> None:
    """Store the row, stamp its regime, rebuild the periods (the seal path)."""
    assert store.put_row(day, _row(day))
    assert apply_regime(_coord(store), day)
    AlphaEmsCoordinator._rebuild_finance_periods(store, date.fromisoformat(day))


async def _seal(
    hass: HomeAssistant, upto: str, entry: str = "boundary"
) -> FinanceDayStore:
    """Seal every day up to ``upto`` and rebuild periods, as the seal path does."""
    store = FinanceDayStore(hass, entry)
    await store.async_load()
    for day in DAYS:
        if day <= upto:
            _seal_day(store, day)
    return store


async def _restart(hass: HomeAssistant, store: FinanceDayStore) -> FinanceDayStore:
    await store.async_flush()
    again = FinanceDayStore(hass, "boundary")
    await again.async_load()
    return again


def _coord(store: FinanceDayStore) -> Any:
    return SimpleNamespace(finance_day_store=store)


def _from_fields(src: dict[str, Any]) -> dict[str, float]:
    """The six figures from raw stored fields (a day row or a period record)."""
    out = {
        "bill_saving_eur": src["cash_saving_eur"],
        "wear_cost_eur": src["wear_eur"],
        "net_return_eur": src["cash_saving_eur"] - src["wear_eur"],
        "feed_in_revenue_eur": src["export_revenue_eur"],
        "battery_benefit_eur": src["net_result_eur"],
        "ems_extra_eur": src["plain_self_consumption_cost_eur"]
        - src["actual_net_cost_eur"],
        "stored_value_eur": src["stored_value_eur"],
    }
    ns = src.get("cost_no_solar_no_battery_eur")
    if ns is not None:
        out["solar_benefit_eur"] = ns - src["cost_without_battery_eur"]
    return out


def _sensor(attrs: dict[str, Any], scope: str, regime: str) -> dict[str, float]:
    names = (*REALISED, *THEORETICAL)
    return {n: attrs[f"{scope}_{regime}_{n}"] for n in names}


def _assert_same(got: dict[str, float], want: dict[str, float]) -> None:
    """Realised and theoretical figures in separate assertions, then the gap."""
    for names in (REALISED, THEORETICAL):
        for n in names:
            if n in got:
                assert got[n] == pytest.approx(want[n]), n
    # The one allowed gap, named: battery benefit includes the SoC revaluation.
    assert got["battery_benefit_eur"] - got["net_return_eur"] == pytest.approx(
        want["stored_value_eur"]
    ), "soc_revaluation"


def _sum_rows(rows: list[dict[str, Any]]) -> dict[str, float]:
    keys = (
        "cash_saving_eur",
        "wear_eur",
        "stored_value_eur",
        "net_result_eur",
        "export_revenue_eur",
        "plain_self_consumption_cost_eur",
        "actual_net_cost_eur",
        "cost_no_solar_no_battery_eur",
        "cost_without_battery_eur",
    )
    return {k: sum(r[k] for r in rows) for k in keys}


# ---------------------------------------------------------------- per day (AC-1)


@pytest.mark.parametrize("day", list(DAYS))
async def test_day_sensor_equals_stored_row_equals_day_report(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch, day: str
) -> None:
    """The day, read on the next local date as ``yesterday``, agrees everywhere."""
    store = await _seal(hass, day)
    store = await _restart(hass, store)
    nxt = date.fromordinal(date.fromisoformat(day).toordinal() + 1)
    _clock(monkeypatch, nxt.isoformat())
    want = _expected([day])
    regime = REGIME[day]

    sensor = _sensor(six_figures_attributes(_coord(store)), "yesterday", regime)
    stored = _from_fields(store.get_row(day))
    block = _finance_days_block(_coord(store))
    report_row = next(r for r in block["rows"] if r["date"] == day)
    report = _from_fields(report_row)
    report_six = {
        n: block["six_figures"]["yesterday"]["by_regime"][regime][n]["value"]
        for n in (*REALISED, *THEORETICAL)
    }

    for got in (sensor, stored, report, report_six):
        _assert_same(got, want)
    for n in sensor:
        assert sensor[n] == pytest.approx(stored[n]) == pytest.approx(report[n])
        assert sensor[n] == pytest.approx(report_six[n])


async def test_card_yesterday_on_new_year_is_the_last_2026_day(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    """On 1-1 ``yesterday`` is 31-12; day, month and year say why they are empty."""
    store = await _seal(hass, "2026-12-31")
    _clock(monkeypatch, "2027-01-01")
    attrs = six_figures_attributes(_coord(store))
    _assert_same(_sensor(attrs, "yesterday", NETTING), _expected(["2026-12-31"]))
    assert attrs["yesterday_regimes"] == [NETTING]
    for scope in ("day", "month", "year"):
        assert attrs[f"{scope}_net_return_eur"] is None
        assert attrs[f"{scope}_net_return_eur_reason"]
        assert attrs[f"{scope}_regimes"] == []
    # 1-1 is sealed, 2-1 is today: yesterday is the 1-1 row, in the new regime.
    store = await _seal(hass, "2027-01-01")
    _clock(monkeypatch, "2027-01-02")
    attrs = six_figures_attributes(_coord(store))
    _assert_same(_sensor(attrs, "yesterday", POST), _expected(["2027-01-01"]))
    assert attrs["yesterday_regimes"] == [POST]


# ------------------------------------------------------- month and year (AC-2)


async def test_month_and_year_sensor_equals_period_record_equals_report(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = await _seal(hass, "2027-01-02")
    store = await _restart(hass, store)
    _clock(monkeypatch, "2027-01-03")
    attrs = six_figures_attributes(_coord(store))
    records = store.period_records(date(2027, 1, 3))
    block = _finance_days_block(_coord(store))
    six = block["six_figures"]

    cases = [
        # (sensor scope, regime, period record, aggregate key, days)
        ("last_month", NETTING, records["months"]["2026-12"], "2026-12"),
        ("month", POST, records["months"]["2027-01"], "2027-01"),
        ("last_year", NETTING, records["years"]["2026"], "2026"),
        ("year", POST, records["years"]["2027"], "2027"),
    ]
    for scope, regime, record, _key in cases:
        days = [d for d in DAYS if d.startswith(_key) and REGIME[d] == regime]
        want = _expected(days)
        sensor = _sensor(attrs, scope, regime)
        assert record["regimes"] == [regime]
        report_six = {n: six[scope]["by_regime"][regime][n]["value"] for n in sensor}
        # realised, then theoretical, per source
        _assert_same(sensor, want)
        _assert_same(report_six, want)
        stored = _from_fields(record)
        stored.pop("solar_benefit_eur", None)  # no-solar cost is not in the record
        _assert_same(stored, want)
        for n in REALISED:
            assert sensor[n] == pytest.approx(stored[n]) == pytest.approx(report_six[n])
        for n in ("battery_benefit_eur", "ems_extra_eur"):
            assert sensor[n] == pytest.approx(stored[n])
    # aggregates of the day report: month and year per calendar key
    for key, days in (
        ("2026-12", ["2026-12-30", "2026-12-31"]),
        ("2027-01", ["2027-01-01", "2027-01-02"]),
    ):
        agg = block["aggregates"]["month"][key]
        want = _expected(days)
        assert agg["cash_saving_eur"] == pytest.approx(want["bill_saving_eur"])
        assert agg["wear_eur"] == pytest.approx(want["wear_cost_eur"])
        assert agg["net_result_eur"] == pytest.approx(want["battery_benefit_eur"])
        assert agg["stored_value_eur"] == pytest.approx(want["stored_value_eur"])
    for key, days in (("2026", list(DAYS)[:2]), ("2027", list(DAYS)[2:])):
        agg = block["aggregates"]["year"][key]
        want = _expected(days)
        assert agg["cash_saving_eur"] == pytest.approx(want["bill_saving_eur"])
        assert agg["net_result_eur"] == pytest.approx(want["battery_benefit_eur"])


async def test_week_53_is_split_by_regime(hass: HomeAssistant) -> None:
    store = await _seal(hass, "2027-01-02")
    block = _finance_days_block(_coord(store))
    weeks = block["aggregates"]["week"]
    assert f"2026-W53:{NETTING}" in weeks and f"2026-W53:{POST}" in weeks
    for regime in (NETTING, POST):
        days = [d for d in DAYS if REGIME[d] == regime]
        want = _expected(days)
        cell = weeks[f"2026-W53:{regime}"]
        assert cell["cash_saving_eur"] == pytest.approx(want["bill_saving_eur"])
        assert cell["wear_eur"] == pytest.approx(want["wear_cost_eur"])
        assert cell["net_result_eur"] == pytest.approx(want["battery_benefit_eur"])


# --------------------------------------------- 2026 survives into 2027 (AC-4)


async def test_2026_regime_totals_unchanged_after_first_2027_day(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    before_store = await _seal(hass, "2026-12-31")
    _clock(monkeypatch, "2027-01-01")
    before = six_figures_attributes(_coord(before_store))
    snap_2026 = _sensor(before, "last_year", NETTING)
    assert before["year_regimes"] == []

    store = await _seal(hass, "2027-01-01")
    _clock(monkeypatch, "2027-01-02")
    after = six_figures_attributes(_coord(store))
    want = _expected(["2026-12-30", "2026-12-31"])
    # 2026 is now ``last_year`` / ``last_month`` / lifetime, same totals.
    for scope in ("last_year", "last_month", "lifetime"):
        assert NETTING in after[f"{scope}_regimes"]
        got = _sensor(after, scope, NETTING)
        _assert_same(got, want)
        assert got == pytest.approx(snap_2026)
    assert POST in after["lifetime_regimes"]
    assert after["month_regimes"] == [POST]
    # the 2026 period records are byte-identical before and after
    rec_before = before_store.period_records(date(2027, 1, 1))["years"]["2026"]
    rec_after = store.period_records(date(2027, 1, 2))["years"]["2026"]
    assert {k: v for k, v in rec_before.items() if k != "days_total"} == {
        k: v for k, v in rec_after.items() if k != "days_total"
    }


# ----------------------------------------------------------- restart (AC-5)


async def test_restart_between_31_12_and_1_1_changes_no_value(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = await _seal(hass, "2026-12-31")
    _clock(monkeypatch, "2027-01-01")
    attrs_before = six_figures_attributes(_coord(store))
    records_before = store.period_records(date(2027, 1, 1))
    report_before = _finance_days_block(_coord(store))

    store = await _restart(hass, store)  # restart at midnight
    assert six_figures_attributes(_coord(store)) == attrs_before
    assert store.period_records(date(2027, 1, 1)) == records_before
    report_after = _finance_days_block(_coord(store))
    assert report_after["rows"] == report_before["rows"]
    assert report_after["aggregates"] == report_before["aggregates"]
    assert report_after["six_figures"] == report_before["six_figures"]

    # sealing 1-1 after the restart gives the same values as without a restart
    for d in ("2027-01-01", "2027-01-02"):
        _seal_day(store, d)
    continuous = await _seal(hass, "2027-01-02", "continuous")
    _clock(monkeypatch, "2027-01-03")
    assert six_figures_attributes(_coord(store)) == six_figures_attributes(
        _coord(continuous)
    )
    assert store.period_records(date(2027, 1, 3)) == continuous.period_records(
        date(2027, 1, 3)
    )


# ------------------------------------------------------------ plan (AC-6)


def test_reconciliation_plan_unchanged() -> None:
    """Reading the three sources never changes the battery plan."""
    before = build_and_solve(_night_problem(0.05))
    store = SimpleNamespace(rows=lambda: [_row(d) for d in DAYS])
    coord = SimpleNamespace(finance_day_store=store)
    assert six_figures_attributes(coord)["six_figures_regime"] is not None
    assert _finance_days_block(coord)["rows"]
    after = build_and_solve(_night_problem(0.05))
    assert float(before.charge_ac_kwh.sum()) > 0.0
    assert np.array_equal(before.charge_ac_kwh, after.charge_ac_kwh)
    assert np.array_equal(before.discharge_ac_kwh, after.discharge_ac_kwh)
    assert np.array_equal(before.soc_kwh, after.soc_kwh)
