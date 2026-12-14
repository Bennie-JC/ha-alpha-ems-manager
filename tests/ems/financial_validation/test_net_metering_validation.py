"""Net metering: safety check and no export arbitrage in the LP (O-0100 pt 6).

(a) ``assess_tariffs`` must not flag ``import_equals_export`` for equal prices
while net metering applies, but must flag them on or after ``netting_ends``.
(b) A problem built through the bridge with net metering has every export price
one haircut below its import price, so the LP plans no grid-to-battery-to-grid
cycle. The ``netting=False`` control proves the same market series does
invite that cycle, so (b) cannot pass on an empty or infeasible plan.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from custom_components.alpha_ems_manager import ems_bridge as b
from custom_components.alpha_ems_manager.ems.forecast.types import ForecastSeries
from custom_components.alpha_ems_manager.ems.optimizer import build_and_solve
from custom_components.alpha_ems_manager.ems.tariffs import (
    TariffOptions,
    assess_tariffs,
)
from custom_components.alpha_ems_manager.ems.tariffs.model import TariffRules

AMS = ZoneInfo("Europe/Amsterdam")
Q = timedelta(minutes=15)
OPTS = TariffOptions(rules_from=date(2027, 1, 1), energy_tax_eur_kwh=0.12)


def _day(d: date) -> list[datetime]:
    """Aware quarter starts of one local day, stepped in UTC."""
    nxt = d + timedelta(days=1)
    t = datetime(d.year, d.month, d.day, tzinfo=AMS).astimezone(UTC)
    stop = datetime(nxt.year, nxt.month, nxt.day, tzinfo=AMS).astimezone(UTC)
    out: list[datetime] = []
    while t < stop:
        out.append(t)
        t += Q
    return out


def _assess(starts: list[datetime], prices: list[float]):
    return assess_tariffs(
        OPTS,
        None,
        starts[0].astimezone(AMS).date(),
        import_prices=prices,
        export_prices=list(prices),
        starts=starts,
        tz=AMS,
    )


def _flat_equal(starts: list[datetime]) -> list[float]:
    return [0.2 + 0.001 * (k % 7) for k in range(len(starts))]


def test_equal_prices_under_net_metering_are_not_flagged() -> None:
    starts = _day(date(2026, 6, 15))
    out = _assess(starts, _flat_equal(starts))
    assert "import_equals_export" not in out.reasons
    assert out.confirmed


def test_equal_prices_after_netting_ends_are_flagged() -> None:
    starts = _day(date(2027, 1, 1))
    out = _assess(starts, _flat_equal(starts))
    assert out.reasons == ("import_equals_export",)
    assert not out.confirmed


# ---- (b) LP through the bridge -------------------------------------------

T0 = datetime(2026, 6, 15, 0, 0, tzinfo=UTC)
NOW = T0 + timedelta(hours=1, minutes=7)


def _fc(n: int, v: float) -> ForecastSeries:
    p = (v,) * n
    return ForecastSeries(T0, T0, 15, p, p, p)


def _spread_market() -> tuple[float, ...]:
    # Cheap block then expensive block, repeated: a real price spread.
    return tuple(0.05 if (i // 16) % 2 == 0 else 0.40 for i in range(400))


def _flat_market() -> tuple[float, ...]:
    # One price all day: under net metering import equals export except for
    # the haircut, so a grid-to-battery-to-grid cycle can only lose money.
    return (0.20,) * 400


def _problem(netting: bool, market: tuple[float, ...]):
    snap = b.BridgeSnapshot(
        now=NOW,
        soc_kwh=5.0,
        battery_capacity_kwh=10.0,
        battery_min_soc_percent=10.0,
        battery_max_charge_kw=5.0,
        battery_max_discharge_kw=5.0,
        battery_round_trip_efficiency_percent=90.0,
        market_prices=market,
        prices_start=T0,
        load_forecast=_fc(400, 0.2),
        pv_forecast=_fc(400, 0.0),
        tariff=TariffRules(
            energy_tax=0.1,
            purchase_margin=0.015,
            export_adjustment=0.0182,
            netting=netting,
        ),
    )
    r = b.build_problem_inputs(snap)
    assert r.reason == "ok" and r.inputs is not None
    return r.inputs.problem


def test_netting_lp_plans_no_grid_export_arbitrage() -> None:
    p = _problem(netting=True, market=_flat_market())
    for i, e in zip(p.import_price, p.export_price, strict=True):
        assert e == pytest.approx(i - b.NETTING_EXPORT_HAIRCUT_EUR_KWH)
    s = build_and_solve(p)
    assert s.status == "Optimal"
    assert float(sum(s.export_kwh)) <= 1e-6
    # Non-empty plan: the load is served (grid and/or battery).
    assert float(sum(s.import_kwh)) + float(sum(s.discharge_ac_kwh)) > 1.0


def test_control_without_netting_plans_the_grid_charge_export_cycle() -> None:
    p = _problem(netting=False, market=_spread_market())
    # No haircut here: the export prices are not tied to the import prices.
    assert any(e != i for i, e in zip(p.import_price, p.export_price, strict=True))
    s = build_and_solve(p)
    assert s.status == "Optimal"
    assert float(sum(s.charge_ac_kwh)) > 1.0
    assert float(sum(s.export_kwh)) > 1.0
