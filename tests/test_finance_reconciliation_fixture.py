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
    # CURRENT behaviour, not target: the sensor curtails the no-battery export
    # at a negative sell price, the realised window does not (0.75 kWh * -0.02).
    assert rows["sell_revenue_leg_eur"] == (
        pytest.approx(-0.04),
        pytest.approx(-0.025),
    )
    assert diffs["sell_revenue_leg_eur"] == pytest.approx(-0.015)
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
