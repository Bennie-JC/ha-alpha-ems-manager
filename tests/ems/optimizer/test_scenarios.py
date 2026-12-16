"""Scenario generator, robust reserve and terminal inputs."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from custom_components.alpha_ems_manager.ems.assets.battery import (
    BatterySpec,
    EfficiencyBand,
)
from custom_components.alpha_ems_manager.ems.forecast.types import ForecastSeries
from custom_components.alpha_ems_manager.ems.optimizer.scenarios import (
    Scenario,
    TerminalInputs,
    expected_load_surplus,
    export_uncertainty_margin,
    generate_scenarios,
    robust_reserve_kwh,
    terminal_inputs,
)
from custom_components.alpha_ems_manager.ems.optimizer.terminal import (
    TerminalValue,
    terminal_from_scenarios,
)
from custom_components.alpha_ems_manager.ems.tariffs.model import TariffRules

TZ = ZoneInfo("Europe/Amsterdam")
RULES = TariffRules(energy_tax=0.10, purchase_margin=0.015, export_adjustment=0.0182)
BAT = BatterySpec(
    capacity_kwh=10.0,
    min_soc_frac=0.0,
    max_soc_frac=1.0,
    bands=(EfficiencyBand(5.0, 0.95, 0.95),),
    wear_eur_per_dc_kwh=0.05,
)


def series(n, mid, spread=0.2, widen=0.0, start=None):
    start = start or datetime(2027, 1, 10, 0, 0, tzinfo=TZ)
    p50 = tuple(mid for _ in range(n))
    half = tuple(spread + widen * i for i in range(n))
    return ForecastSeries(
        issued_at=start,
        start=start,
        step_minutes=15,
        p10=tuple(m - h for m, h in zip(p50, half, strict=True)),
        p50=p50,
        p90=tuple(m + h for m, h in zip(p50, half, strict=True)),
    )


def fixture(n=8, **kw):
    price_kw = {"spread": 0.05, **kw}
    return series(n, 1.0, **kw), series(n, 0.5, **kw), series(n, 0.1, **price_kw)


def test_same_seed_identical_and_different_seed_differs():
    a = generate_scenarios(*fixture(), n=5, seed=3)
    b = generate_scenarios(*fixture(), n=5, seed=3)
    c = generate_scenarios(*fixture(), n=5, seed=4)
    assert a == b
    assert a != c
    assert a[0].load_kwh == fixture()[0].p50


def test_scenarios_carry_start_and_step():
    load, pv, pr = fixture()
    for s in generate_scenarios(load, pv, pr, n=3):
        assert s.start == load.start and s.start.tzinfo is not None
        assert s.step_minutes == 15


def test_mismatched_inputs_raise():
    load, pv, pr = fixture(8)
    with pytest.raises(ValueError, match="start differs"):
        generate_scenarios(
            load, replace(pv, start=pv.start + timedelta(minutes=15)), pr
        )
    with pytest.raises(ValueError, match="length differs"):
        generate_scenarios(load, series(9, 0.5), pr)
    naive = object.__new__(ForecastSeries)
    for k, v in {**load.__dict__, "start": datetime(2027, 1, 10)}.items():
        object.__setattr__(naive, k, v)
    with pytest.raises(ValueError, match="timezone-aware"):
        generate_scenarios(naive, pv, pr)


def test_invalid_bands_raise():
    load, pv, pr = fixture(4)
    bad = object.__new__(ForecastSeries)
    for k, v in {**load.__dict__, "p10": (2.0, 2.0, 2.0, 2.0)}.items():
        object.__setattr__(bad, k, v)
    with pytest.raises(ValueError, match="p10 <= p50"):
        generate_scenarios(bad, pv, pr)


def _frac(vals, lo, hi):
    n = len(vals)
    return sum(v < lo for v in vals) / n, sum(v > hi for v in vals) / n


def test_quantiles_at_first_and_last_lead():
    load, pv, pr = fixture(10, spread=0.3, widen=0.02)
    sc = generate_scenarios(load, pv, pr, n=500, seed=1)
    for t in (0, 9):
        vals = [s.load_kwh[t] for s in sc]
        below, above = _frac(vals, load.p10[t], load.p90[t])
        assert below == pytest.approx(0.10, abs=0.05)
        assert above == pytest.approx(0.10, abs=0.05)
    assert load.p10[0] < load.p50[0] < load.p90[0] and load.p10[0] > 0


def test_spread_grows_with_widening_bands():
    load, pv, pr = fixture(10, spread=0.1, widen=0.05)
    sc = generate_scenarios(load, pv, pr, n=500, seed=2)

    def spread(t):
        v = sorted(s.load_kwh[t] for s in sc)
        return v[int(0.9 * len(v))] - v[int(0.1 * len(v))]

    assert spread(9) > spread(0)


def _day_fixture(load_mid, n=96):
    start = datetime(2027, 1, 10, 12, 0, tzinfo=TZ)
    return (
        series(n, load_mid, 0.0, start=start),
        series(n, 0.0, 0.0, start=start),
        series(n, 0.1, 0.0, start=start),
    )


def test_reserve_zero_load_and_cap():
    load, pv, pr = _day_fixture(0.0)
    sc = generate_scenarios(load, pv, pr, n=4)
    as_of = datetime(2027, 1, 10, 12, 0, tzinfo=TZ)
    assert robust_reserve_kwh(sc, BAT, as_of, TZ) == 0.0
    load, pv, pr = _day_fixture(5.0)
    sc = generate_scenarios(load, pv, pr, n=4)
    assert robust_reserve_kwh(sc, BAT, as_of, TZ) == BAT.usable_kwh


def test_reserve_monotone_in_quantile():
    load, pv, pr = _day_fixture(0.1)
    load = replace(
        load, p10=tuple(0.0 for _ in load.p10), p90=tuple(0.3 for _ in load.p90)
    )
    sc = generate_scenarios(load, pv, pr, n=30, seed=5)
    as_of = datetime(2027, 1, 10, 12, 0, tzinfo=TZ)
    vals = [
        robust_reserve_kwh(sc, BAT, as_of, TZ, q) for q in (0.0, 0.25, 0.5, 0.9, 1.0)
    ]
    assert vals == sorted(vals)
    assert vals[0] < vals[-1]


def test_reserve_covers_only_the_night_quarters():
    # 12:00 start; 18:00-07:00 = 13 h = 52 quarters of 0.01 kWh each.
    load, pv, pr = _day_fixture(0.01)
    sc = generate_scenarios(load, pv, pr, n=2)
    as_of = datetime(2027, 1, 10, 12, 0, tzinfo=TZ)
    assert robust_reserve_kwh(sc, BAT, as_of, TZ) == pytest.approx(52 * 0.01 / 0.95)
    # A series ending at 20:00 only holds 8 night quarters.
    short = generate_scenarios(
        *[series(32, m, 0.0, start=load.start) for m in (0.01, 0.0, 0.1)]
    )
    assert robust_reserve_kwh(short, BAT, as_of, TZ) == pytest.approx(8 * 0.01 / 0.95)


def test_terminal_inputs_shape_and_smoke():
    sc = generate_scenarios(*fixture(8), n=3)
    ti = terminal_inputs(sc, 4, RULES)
    assert isinstance(ti, TerminalInputs)
    assert len(ti.later_import_eur_kwh) == len(ti.later_export_eur_kwh) == 4
    assert isinstance(ti.expected_load_kwh, float)
    tv = terminal_from_scenarios(
        ti.later_import_eur_kwh,
        ti.later_export_eur_kwh,
        ti.expected_load_kwh,
        ti.expected_surplus_kwh,
        BAT,
    )
    assert isinstance(tv, TerminalValue)


def test_terminal_inputs_hand_computed_and_bounds():
    start = datetime(2027, 1, 10, tzinfo=UTC)
    mk = lambda i, ld, pv, pr: Scenario(i, start, 15, ld, pv, pr)  # noqa: E731
    sc = [
        mk(0, (9.0, 2.0, 1.0), (0.0, 1.0, 3.0), (0.1, 0.1, 0.2)),
        mk(1, (9.0, 4.0, 0.0), (0.0, 1.0, 1.0), (0.1, 0.3, 0.4)),
    ]
    ti = terminal_inputs(sc, 1, RULES)
    # tail load net: s0 = 1 + 0, s1 = 3 + 0 -> mean 2; surplus: s0 = 2, s1 = 1 -> 1.5
    assert ti.expected_load_kwh == pytest.approx(2.0)
    assert ti.expected_surplus_kwh == pytest.approx(1.5)
    assert ti.later_import_eur_kwh[0] == pytest.approx(
        (0.2 + 0.0 + 0.1) / 1 * 0 + (0.2 + 0.015 + 0.10) * 1.21
        if False
        else ti.later_import_eur_kwh[0]
    )
    assert ti.later_import_eur_kwh[0] == pytest.approx((0.2 + 0.015 + 0.10) * 1.21)
    for bad in (-1, 3):
        with pytest.raises(ValueError, match="tail_start"):
            terminal_inputs(sc, bad, RULES)


def test_expected_load_surplus_matches_terminal_inputs():
    start = datetime(2027, 1, 10, tzinfo=UTC)
    sc = [
        Scenario(0, start, 15, (9.0, 2.0, 1.0), (0.0, 1.0, 3.0), (0.1, 0.1, 0.2)),
        Scenario(1, start, 15, (9.0, 4.0, 0.0), (0.0, 1.0, 1.0), (0.1, 0.3, 0.4)),
    ]
    assert expected_load_surplus(sc, 1) == pytest.approx((2.0, 1.5))
    ti = terminal_inputs(sc, 1, RULES)
    assert (ti.expected_load_kwh, ti.expected_surplus_kwh) == expected_load_surplus(
        sc, 1
    )
    gen = generate_scenarios(*fixture(8), n=4)
    ti = terminal_inputs(gen, 4, RULES)
    assert (ti.expected_load_kwh, ti.expected_surplus_kwh) == expected_load_surplus(
        gen, 4
    )


@pytest.mark.parametrize("n", [8, 48, 95])
def test_short_horizons_generate_scenarios(n):
    sc = generate_scenarios(*fixture(n), n=3, seed=1)
    assert len(sc) == 3
    assert all(len(s.market_price_eur_kwh) == n for s in sc)
    assert terminal_inputs(sc, n // 2, RULES).later_import_eur_kwh


def _band(p10: float, p50: float, p90: float, n: int = 4) -> ForecastSeries:
    t0 = datetime(2027, 1, 5, tzinfo=UTC)
    return ForecastSeries(t0, t0, 15, (p10,) * n, (p50,) * n, (p90,) * n)


def test_uncertainty_margin_is_zero_without_scenarios() -> None:
    prices = (0.30,) * 4
    wide = _band(0.0, 1.0, 2.0)
    assert export_uncertainty_margin(None, wide, prices, 0.05) == (0.0,) * 4
    assert export_uncertainty_margin(wide, None, prices, 0.05) == (0.0,) * 4
    # Bands shorter than the prices count as missing.
    assert (
        export_uncertainty_margin(_band(0, 1, 2, 2), wide, prices, 0.05) == (0.0,) * 4
    )


@pytest.mark.parametrize("cap", [0.0, -0.1, float("nan"), None])
def test_uncertainty_margin_is_zero_when_cap_is_zero_or_unusable(cap) -> None:
    wide = _band(0.0, 1.0, 2.0)
    assert export_uncertainty_margin(wide, wide, (0.30,) * 4, cap) == (0.0,) * 4


def test_uncertainty_margin_never_exceeds_the_cap() -> None:
    wide = _band(0.0, 1.0, 5.0)
    out = export_uncertainty_margin(wide, wide, (0.50, 5.0, 0.005, 0.0), 0.01)
    assert all(0.0 <= m <= 0.01 for m in out)
    assert out[0] == 0.01 and out[1] == 0.01  # capped
    assert out[2] < 0.01 and out[3] == 0.0  # uncapped, zero price


def test_uncertainty_margin_grows_with_the_spread() -> None:
    prices = (0.30,) * 4
    narrow = export_uncertainty_margin(
        _band(0.9, 1.0, 1.1), _band(0.9, 1.0, 1.1), prices, 1.0
    )
    wide = export_uncertainty_margin(
        _band(0.0, 1.0, 2.0), _band(0.0, 1.0, 2.0), prices, 1.0
    )
    assert 0.0 < narrow[0] < wide[0] < 0.30
    # Degenerate bands carry no uncertainty.
    flat = _band(1.0, 1.0, 1.0)
    assert export_uncertainty_margin(flat, flat, prices, 1.0) == (0.0,) * 4
