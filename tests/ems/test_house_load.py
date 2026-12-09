"""House load: fixed P50 demand in the shared LP, validation and clamping."""

from __future__ import annotations

import math

import pytest

from custom_components.alpha_ems_manager.ems.assets.battery import (
    BatterySpec,
    EfficiencyBand,
)
from custom_components.alpha_ems_manager.ems.assets.house import HouseLoad
from custom_components.alpha_ems_manager.ems.assets.pv import InverterSpec
from custom_components.alpha_ems_manager.ems.optimizer import Problem, solve_plan

N = 8
DT = 0.25
BAT = BatterySpec(
    capacity_kwh=10.0,
    min_soc_frac=0.0,
    max_soc_frac=1.0,
    bands=(EfficiencyBand(5.0, 0.95, 0.95),),
    wear_eur_per_dc_kwh=0.02,
)


def _plan(house: HouseLoad | None, base_kwh: float = 0.0):
    load = house.load_kwh(DT) if house else [0.0] * N
    return solve_plan(
        Problem(
            steps=N,
            step_h=DT,
            import_price=[0.3] * N,
            export_price=[0.05] * N,
            load_kwh=[base_kwh + x for x in load],
            pv_kwh=[0.0] * N,
            battery=BAT,
            inverter=InverterSpec(max_ac_kw=10.0, curtail_supported=False),
            soc0_kwh=0.0,
        )
    )


def test_flat_load_raises_import_by_exactly_its_power() -> None:
    base = _plan(None)
    plan = _plan(HouseLoad((0.5,) * N))
    for a, b in zip(plan.steps, base.steps, strict=True):
        assert (a.import_kwh - b.import_kwh) / DT == pytest.approx(0.5, abs=1e-6)


def test_no_lp_columns_added(monkeypatch) -> None:
    import highspy

    cols: list[int] = []

    class Counting(highspy.Highs):
        def run(self):
            cols.append(self.getNumCol())
            return super().run()

    monkeypatch.setattr(highspy, "Highs", Counting)
    _plan(None)
    _plan(HouseLoad((0.5,) * N))
    assert cols[0] == cols[1]
    house = HouseLoad((0.5,) * N)
    assert house.variables(N) == [] and house.bounds(N) == [] and house.rows(N, 0) == []
    assert house.power_bounds_kw() == [(0.5, 0.5)] * N


@pytest.mark.parametrize("bad", [math.nan, math.inf, -math.inf])
@pytest.mark.parametrize("series", ["p50_kw", "p10_kw", "p90_kw"])
def test_non_finite_values_rejected(series, bad) -> None:
    kwargs = {"p50_kw": (1.0, 1.0), "p10_kw": (0.5, 0.5), "p90_kw": (2.0, 2.0)}
    kwargs[series] = (1.0 if series == "p50_kw" else kwargs[series][0], bad)
    with pytest.raises(ValueError, match="finite"):
        HouseLoad(**kwargs)


def test_negative_values_clamped() -> None:
    h = HouseLoad((0.5, -0.2, 0.3))
    assert h.p50_kw == (0.5, 0.0, 0.3)
    assert h.clamped is True
    assert HouseLoad((0.5, 0.0, 0.3)).clamped is False
    assert HouseLoad((0.5,), p10_kw=(-0.1,), p90_kw=(0.6,)).clamped is True


def test_bands_validated() -> None:
    with pytest.raises(ValueError, match="length"):
        HouseLoad((1.0, 1.0), p10_kw=(0.5,))
    with pytest.raises(ValueError, match="length"):
        HouseLoad((1.0, 1.0), p90_kw=(2.0,) * 3)
    with pytest.raises(ValueError, match="p10_kw"):
        HouseLoad((1.0, 1.0), p10_kw=(0.5, 1.5))
    with pytest.raises(ValueError, match="p90_kw"):
        HouseLoad((1.0, 1.0), p90_kw=(2.0, 0.5))
    with pytest.raises(ValueError, match="p10_kw"):
        HouseLoad((1.0,), p10_kw=(1.5,), p90_kw=(1.2,))
    with pytest.raises(ValueError, match="empty"):
        HouseLoad(())
    ok = HouseLoad((1.0, 1.0))
    assert ok.p10_kw is None and ok.p90_kw is None
    assert HouseLoad((1.0,), p10_kw=(1.0,), p90_kw=(1.0,)).steps == 1


def test_p10_p90_do_not_change_the_plan() -> None:
    p50 = (0.4, 0.5, 0.6, 0.5, 0.4, 0.5, 0.6, 0.5)
    a = _plan(HouseLoad(p50))
    b = _plan(
        HouseLoad(
            p50,
            p10_kw=tuple(x - 0.3 for x in p50),
            p90_kw=tuple(x + 1.0 for x in p50),
        )
    )
    assert a.objective_eur == b.objective_eur
    assert a.steps == b.steps
