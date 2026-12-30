"""One invented day through the net-return sensor and the realised window.

Shared reconciliation fixture (#4623). Both paths get the same quarter-hour
flows and prices; the per-item differences are printed (run with ``-s``) and
pinned. Every pinned number is CURRENT behaviour, not the target: a later fix
changes a pin on purpose. All inputs are invented round numbers.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from custom_components.alpha_ems_manager.ems.assets.battery import BatterySpec
from custom_components.alpha_ems_manager.net_return import NetReturnAccumulator
from custom_components.alpha_ems_manager.normalization import PowerFlows
from custom_components.alpha_ems_manager.realized import realized_window

TZ = UTC
START = datetime(2027, 1, 5, 22, 0, tzinfo=TZ)
WEAR = 0.1
ETA = 0.95
CAPACITY = 10.0
SOC_START = 5.0
H = 0.25

# (load W, PV W, import W, export W, charge W (AC), discharge W (AC), SoC after kWh,
#  buy EUR/kWh, sell EUR/kWh or None)
QUARTERS = [
    (1000.0, 0.0, 1000.0, 0.0, 0.0, 0.0, 5.0, 0.30, 0.10),  # flat import
    (1000.0, 4000.0, 0.0, 1000.0, 2000.0, 0.0, 5.475, 0.20, 0.05),  # PV charge
    (1000.0, 4000.0, 0.0, 3000.0, 0.0, 0.0, 5.475, 0.15, -0.02),  # negative sell
    (2000.0, 0.0, 0.0, 0.0, 0.0, 2000.0, 4.975, 0.40, 0.35),  # price spike
    (1000.0, 2000.0, 0.0, 1000.0, 0.0, 0.0, 4.975, 0.25, None),  # no sell price
    (1000.0, 0.0, 1000.0, 0.0, 0.0, 0.0, 4.975, 0.25, 0.10),
    (1000.0, 0.0, 1000.0, 0.0, 0.0, 0.0, 4.975, 0.25, 0.10),
    (1000.0, 0.0, 1000.0, 0.0, 0.0, 0.0, 4.975, 0.25, 0.10),
]
NAMES = (
    "house_load_w",
    "pv_w",
    "grid_import_w",
    "grid_export_w",
    "battery_charge_w",
    "battery_discharge_w",
)


def _sensor_day():
    quarter_prices = {
        START + timedelta(minutes=15 * i): (q[7], q[8])
        for i, q in enumerate(QUARTERS)
        if q[8] is not None
    }
    acc = NetReturnAccumulator()
    battery = BatterySpec(capacity_kwh=CAPACITY, wear_eur_per_dc_kwh=WEAR)
    acc.add(START, PowerFlows(), SOC_START, (0.30, 0.10), TZ, WEAR, quarter_prices)
    # Model an install that was already running since local midnight (#5114).
    acc._before_first.clear()
    for i, q in enumerate(QUARTERS):
        now = START + timedelta(minutes=15 * (i + 1))
        flows = PowerFlows(**dict(zip(NAMES, q[:6], strict=True)))
        acc.add(
            now,
            flows,
            q[6],
            (q[7], q[8] if q[8] is not None else 0.0),
            TZ,
            WEAR,
            quarter_prices,
            lambda: battery,
        )
    # The last refresh lands on midnight and seals the day.
    return acc


def _realised_day():
    soc = [SOC_START] + [q[6] for q in QUARTERS]
    return realized_window(
        grid_import_kwh=[q[2] * H / 1000 for q in QUARTERS],
        grid_export_kwh=[q[3] * H / 1000 for q in QUARTERS],
        import_price_eur_kwh=[q[7] for q in QUARTERS],
        export_price_eur_kwh=[q[8] for q in QUARTERS],
        load_kwh=[q[0] * H / 1000 for q in QUARTERS],
        production_kwh=[q[1] * H / 1000 for q in QUARTERS],
        stored_energy_kwh=soc,
        capacity_kwh=CAPACITY,
        charge_efficiency=ETA,
        discharge_efficiency=ETA,
    )


def _items():
    """Per-item sensor and realised figures, and their difference."""
    (day,) = _sensor_day().sealed_days()
    win = _realised_day()
    realised_import_leg = (
        win.realized_no_battery_cost_eur - win.realized_import_cost_eur
    )
    realised_export_leg = (
        win.realized_export_revenue_eur - win.realized_no_battery_export_revenue_eur
    )
    rows = {
        # name: (sensor, realised)
        "import_leg_eur": (day.import_saving_eur, realised_import_leg),
        "sell_revenue_leg_eur": (day.export_gain_eur, realised_export_leg),
        "wear_eur": (day.wear_eur, 0.0),
        "stored_value_eur": (day.soc_adjust_eur, 0.0),
        "conversion_loss_kwh": (0.0, win.realized_conversion_loss_kwh),
    }
    return day, win, rows


def test_one_day_through_both_paths_lists_and_pins_the_differences() -> None:
    day, win, rows = _items()
    diffs = {k: s - r for k, (s, r) in rows.items()}
    for name, (s, r) in rows.items():
        print(f"{name:24s} sensor={s:+.4f} realised={r:+.4f} diff={diffs[name]:+.4f}")

    # Both paths drop the one quarter without a sell price (CURRENT behaviour).
    assert day.steps == 7 and day.incomplete_minutes == pytest.approx(15.0)
    assert win.intervals_priced == 7 and win.intervals_skipped == 1

    # CURRENT behaviour, not target: zero reference. Import side agrees.
    assert rows["import_leg_eur"][0] == pytest.approx(0.2)
    assert diffs["import_leg_eur"] == pytest.approx(0.0, abs=1e-9)
    # Both paths curtail the no-battery export at a negative sell price.
    assert rows["sell_revenue_leg_eur"][0] == pytest.approx(
        rows["sell_revenue_leg_eur"][1]
    )
    assert diffs["sell_revenue_leg_eur"] == pytest.approx(0.0, abs=1e-9)
    # CURRENT behaviour, not target: only the sensor charges wear (1.0 kWh DC).
    assert diffs["wear_eur"] == pytest.approx(-0.05)
    # CURRENT behaviour, not target: only the sensor values the stored energy
    # change (-0.025 kWh at the last sell price 0.10).
    assert diffs["stored_value_eur"] == pytest.approx(-0.0025)
    assert win.closing_inventory_value_eur is None
    # CURRENT behaviour, not target: only the realised window reports the
    # conversion loss (as kWh, not EUR); the sensor has no such item.
    assert diffs["conversion_loss_kwh"] == pytest.approx(-0.049)
    # CURRENT behaviour, not target: the sensor total.
    assert day.total_eur == pytest.approx(0.1075)


def _multi_day_sensor(first_day_offset=-10, days=16, open_quarters=0):
    """The fixture day repeated across a month change, one accumulator.

    Returns ``(accumulator, last (today, month) return)``. ``open_quarters`` adds
    a final, unsealed day with that many quarters.
    """
    battery = BatterySpec(capacity_kwh=CAPACITY, wear_eur_per_dc_kwh=WEAR)
    acc = NetReturnAccumulator()
    last = (None, None)
    for d in range(days + (1 if open_quarters else 0)):
        st = START + timedelta(days=first_day_offset + d)
        quarters = QUARTERS if d < days else QUARTERS[:open_quarters]
        prices = {
            st + timedelta(minutes=15 * i): (q[7], q[8])
            for i, q in enumerate(QUARTERS)
            if q[8] is not None
        }
        acc.add(st, PowerFlows(), SOC_START, (0.30, 0.10), TZ, WEAR, prices)
        for i, q in enumerate(quarters):
            flows = PowerFlows(**dict(zip(NAMES, q[:6], strict=True)))
            last = acc.add(
                st + timedelta(minutes=15 * (i + 1)),
                flows,
                q[6],
                (q[7], q[8] if q[8] is not None else 0.0),
                TZ,
                WEAR,
                prices,
                lambda: battery,
            )
    return acc, last


def _finance_rows(sealed, missing_wear_on=None):
    from dataclasses import replace

    from custom_components.alpha_ems_manager.ems.insight.day_history import FinanceDay

    rows = []
    for s in sealed:
        row = FinanceDay(
            date=s.date,
            cash_saving_eur=s.import_saving_eur + s.export_gain_eur,
            wear_eur=s.wear_eur,
            stored_value_eur=s.soc_adjust_eur,
            net_result_eur=s.total_eur,
        )
        if s.date == missing_wear_on:
            row = replace(row, wear_eur=None)
        rows.append(row)
    return rows


def test_sum_of_days_is_month_and_months_are_year_over_a_month_change() -> None:
    from custom_components.alpha_ems_manager.ems.insight.day_history import aggregate

    acc, (_today, sensor_month) = _multi_day_sensor()
    sealed = acc.sealed_days()
    assert len(sealed) == 16  # 2026-12-26 .. 2027-01-10, one month change
    missing = "2027-01-04"
    rows = _finance_rows(sealed, missing_wear_on=missing)

    months = aggregate(rows, "month")
    year = aggregate(rows, "year")
    assert set(months) == {"2026-12", "2027-01"}
    assert set(year) == {"2026", "2027"}
    for key in ("net_result_eur", "cash_saving_eur"):
        by_day = {}
        for r in rows:
            by_day.setdefault(r.date[:7], []).append(getattr(r, key))
        for m, vals in by_day.items():
            assert months[m][key] == pytest.approx(sum(vals))
        for y in year:
            assert year[y][key] == pytest.approx(
                sum(g[key] for m, g in months.items() if m.startswith(y))
            )
    # A day without a value is skipped in the sum but visible in field_days.
    jan = months["2027-01"]
    assert jan["days"] == 10 and jan["field_days"]["wear_eur"] == 9
    assert jan["wear_eur"] == pytest.approx(9 * -0.05)
    assert months["2026-12"]["field_days"]["wear_eur"] == months["2026-12"]["days"]
    assert year["2027"]["field_days"]["wear_eur"] == 9
    assert year["2027"]["days"] == 10
    # A field no day has is None, never 0 (and has zero contributing days).
    assert jan["conversion_loss_eur"] is None
    assert jan["field_days"]["conversion_loss_eur"] == 0

    # Sensor month total (import + export gain + wear of the current month)
    # equals the aggregate of the sealed rows of that month: net_result minus
    # the stored-value change, which the sensor keeps apart.
    expected = sum(
        r.cash_saving_eur + (r.wear_eur or 0.0) for r in rows if r.date >= "2027-01"
    )
    expected += -0.05  # the day whose wear was blanked above
    assert sensor_month == pytest.approx(expected)
    # CURRENT behaviour, not target: the sensor month holds only the current
    # local month, so there is no sensor figure for 2026-12 or for the year.


def test_open_day_is_in_the_sensor_month_but_not_in_the_sealed_aggregate() -> None:
    from custom_components.alpha_ems_manager.ems.insight.day_history import aggregate

    acc, (_today, sensor_month) = _multi_day_sensor(open_quarters=4)
    sealed = acc.sealed_days()
    assert [s.date for s in sealed][-1] == "2027-01-10"  # the open day is not sealed
    rows = _finance_rows(sealed)
    jan = aggregate(rows, "month")["2027-01"]
    assert jan["days"] == 10  # the open day is not counted
    # CURRENT behaviour, not target: the sensor month also holds the open
    # day's flows so far, the aggregate of sealed rows does not.
    sealed_jan = sum(
        r.cash_saving_eur + r.wear_eur for r in rows if r.date >= "2027-01"
    )
    assert sensor_month > sealed_jan
