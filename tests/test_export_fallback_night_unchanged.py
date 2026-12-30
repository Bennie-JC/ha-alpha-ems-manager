"""2026 night fixture: fallback_export_prices must not change netting output."""

from custom_components.alpha_ems_manager import ems_bridge as b
from custom_components.alpha_ems_manager.ems.optimizer import solve_plan
from custom_components.alpha_ems_manager.ems.tariffs.marginal_export import (
    marginal_export_prices,
)
from custom_components.alpha_ems_manager.ems.tariffs.year_totals import YearTotals

from .test_ems_bridge import _problem, _snap

N = 32  # a night: 8 hours of quarters, all netting, feed-in present
IMP = [0.30 + 0.01 * (k % 4) for k in range(N)]
FEED = [0.05 + 0.005 * (k % 3) for k in range(N)]
FALLBACK = [0.11] * N


def _marginal(**kw):
    return marginal_export_prices(
        IMP, FEED, [True] * N, [3.0] * N, 6.0, 0.0, **kw
    ).prices


def test_night_marginal_prices_identical_with_and_without_fallback_export_prices():
    base = _marginal()
    assert _marginal(fallback_export_prices=None) == base
    assert _marginal(fallback_export_prices=FALLBACK) == base


def test_night_netting_exports_and_battery_rows_unchanged(monkeypatch):
    snap = _snap(
        year_totals=YearTotals(8.0, 0.0, "statistics", False),
        feed_in_prices=tuple(FEED),
        netting_quarters=(True,) * N,
    )
    exports = [0.20] * N
    new = b._netting_exports(snap, IMP, exports, 0, 12.0)
    p1 = _problem(snap)
    plan1 = solve_plan(p1)

    real = b.marginal_export_prices

    def old(*a, **kw):
        kw.pop("fallback_export_prices", None)
        return real(*a, **kw)

    monkeypatch.setattr(b, "marginal_export_prices", old)
    ref = b._netting_exports(snap, IMP, exports, 0, 12.0)
    p2 = _problem(snap)
    plan2 = solve_plan(p2)
    assert new == ref
    assert p1.export_price == p2.export_price
    rows1 = [(s.charge_ac_kwh, s.discharge_ac_kwh) for s in plan1.steps]
    rows2 = [(s.charge_ac_kwh, s.discharge_ac_kwh) for s in plan2.steps]
    assert rows1 == rows2
    assert p1.battery.min_soc_frac == p2.battery.min_soc_frac
