"""Import and export are mutually exclusive where import < export (else unbounded)."""

import numpy as np
import pytest
from twin.battery import BatteryParams
from twin.strategies.lp import solve_schedule
from twin.tariff import TariffParams

TARIFF = TariffParams.scenario("2027")
BATTERY = BatteryParams(
    capacity_kwh=10.0,
    max_charge_kw=4.0,
    max_discharge_kw=4.0,
    standby_w=0.0,
    soc_min_frac=0.0,
    soc_max_frac=1.0,
    initial_soc_frac=0.5,
    degradation_eur_kwh=0.0,
)


def solve(p_imp, p_exp):
    n = len(p_imp)
    return solve_schedule(
        np.full(n, 0.5),
        np.zeros(n),
        np.array(p_imp),
        np.array(p_exp),
        np.full(n, 2025),
        BATTERY.initial_soc_kwh,
        BATTERY,
        TARIFF,
    )


def test_import_below_export_is_bounded_without_simultaneous_grid_flow():
    # step 1: import 0.05 < export 0.30; before the fix this LP was unbounded
    c, d, info = solve([0.30, 0.05, 0.30, 0.30], [0.02, 0.30, 0.02, 0.02])
    assert info["status"] == "Optimal"
    assert np.isfinite(info["objective"])
    # net grid flow per step from the balance: imp - exp = load - pv + c - d (standby 0)
    grid = 0.5 + c - d
    assert np.all(np.isfinite(grid))
    assert np.all(np.abs(c) <= BATTERY.max_charge_kw + 1e-9)


def test_import_never_overlaps_export(monkeypatch):
    captured = {}
    import highspy

    real = highspy.Highs.run

    def spy(self):
        out = real(self)
        captured["sol"] = np.asarray(self.getSolution().col_value)
        return out

    monkeypatch.setattr(highspy.Highs, "run", spy)
    n = 4
    solve([0.30, 0.05, 0.30, 0.30], [0.02, 0.30, 0.02, 0.02])
    sol = captured["sol"]
    imp, exp = sol[2 * n : 3 * n], sol[3 * n : 4 * n]
    assert np.all(np.minimum(imp, exp) <= 1e-7)
    assert imp[1] > 1.0  # the cheap-import step charges the battery at full power


def test_unchanged_when_import_not_below_export():
    c, d, info = solve([0.30, 0.20, 0.30, 0.30], [0.02, 0.10, 0.02, 0.02])
    assert info["status"] == "Optimal"
    assert not np.any((c > 1e-6) & (d > 1e-6))


def test_netting_room_raises_the_first_year_cap():
    """``netting_room_kwh`` lets exports net before any import in the solve."""
    n = 4
    args = (
        np.zeros(n),  # no load
        np.full(n, 2.0),  # PV exports, nothing is ever imported
        np.full(n, 0.30),
        np.full(n, 0.10),
        np.full(n, 2025),
        BATTERY.initial_soc_kwh,
        BATTERY,
        TariffParams.scenario("2026"),
    )
    _, _, without = solve_schedule(*args)
    _, _, with_room = solve_schedule(*args, netting_room_kwh=0.5)
    assert without["status"] == with_room["status"] == "Optimal"
    # 0.5 kWh of exports now net at import price minus export price (0.20 EUR/kWh).
    assert without["objective"] - with_room["objective"] == pytest.approx(
        0.5 * 0.20, abs=1e-6
    )
