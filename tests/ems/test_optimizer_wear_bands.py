"""Wear once per DC kWh and piecewise efficiency bands in the base LP."""

from __future__ import annotations

import numpy as np
import pytest

from custom_components.alpha_ems_manager.ems.assets.battery import (
    BatterySpec,
    EfficiencyBand,
)
from custom_components.alpha_ems_manager.ems.assets.pv import InverterSpec
from custom_components.alpha_ems_manager.ems.optimizer import Problem, build_and_solve
from custom_components.alpha_ems_manager.ems.optimizer import model as model_mod
from custom_components.alpha_ems_manager.ems.tariffs.model import (
    breakeven_later_price,
)

INV = InverterSpec(max_ac_kw=10.0, curtail_supported=False)
DT = 0.25
N = 48
ONE_BAND = (EfficiencyBand(5.0, 0.95, 0.95),)


def _battery(wear=0.0, bands=ONE_BAND, **kw):
    kw.setdefault("capacity_kwh", 10.0)
    return BatterySpec(bands=bands, wear_eur_per_dc_kwh=wear, **kw)


def _problem(imp, load, battery, soc0=1.0, n=N, exp=0.0):
    return Problem(
        steps=n,
        step_h=DT,
        import_price=imp,
        export_price=[exp] * n,
        load_kwh=load,
        pv_kwh=[0.0] * n,
        battery=battery,
        inverter=INV,
        soc0_kwh=soc0,
    )


def test_more_wear_never_increases_discharge() -> None:
    imp = [0.10] * 16 + [0.15] * 8 + [0.35] * 8 + [0.10] * 16
    load = [0.0] * 16 + [0.5] * 16 + [0.0] * 16
    out = [
        build_and_solve(
            _problem(imp, load, _battery(w), exp=-0.2)
        ).discharge_ac_kwh.sum()
        for w in (0.0, 0.02, 0.07)
    ]
    assert out[1] <= out[0] + 1e-9
    assert out[2] <= out[1] + 1e-9
    assert out[2] < out[0]


@pytest.mark.parametrize(("delta", "cycles"), [(-0.01, False), (0.01, True)])
def test_breakeven_with_wear(delta: float, cycles: bool) -> None:
    p, wear = 0.10, 0.05
    be = breakeven_later_price(p, 0.95 * 0.95, 0.95 * wear)
    imp = [p] * 32 + [be + delta] * 16
    load = [0.0] * 32 + [1.0] * 16
    b = _battery(wear)
    s = build_and_solve(_problem(imp, load, b, soc0=b.capacity_kwh * 0.1))
    assert bool(s.charge_ac_kwh[:32].sum() > 1e-6) is cycles


def test_higher_band_only_after_lower_band_full() -> None:
    bands = (EfficiencyBand(2.0, 0.97, 0.97), EfficiencyBand(5.0, 0.90, 0.90))
    b = _battery(bands=bands)
    low = b.discharge_segments(DT)[0].max_ac_kwh
    assert low == pytest.approx(0.5)
    p = _problem([0.5] * 4, [3.0] * 4, b, soc0=9.0, n=4, exp=-0.2)
    s = build_and_solve(p)
    idx = model_mod._index(p)
    x_low = s.discharge_ac_kwh.max()
    assert x_low > low + 1e-6  # high request: second band in use
    # light request: band one alone
    light = build_and_solve(_problem([0.5] * 4, [0.4] * 4, b, soc0=9.0, n=4, exp=-0.2))
    assert light.discharge_ac_kwh.max() <= low + 1e-9
    assert idx["discharge_ac"].shape == (2, 4)


def test_wear_vector_only_on_discharge_segments() -> None:
    bands = (EfficiencyBand(2.0, 0.97, 0.96), EfficiencyBand(5.0, 0.90, 0.88))
    b = _battery(0.05, bands=bands)
    p = _problem([0.1] * 4, [0.0] * 4, b, n=4)
    idx = model_mod._index(p)
    wear = model_mod._objective(p, idx)["wear"]
    mask = np.zeros(wear.shape, dtype=bool)
    for k, seg in enumerate(b.discharge_segments(DT)):
        cols = idx["discharge_ac"][k]
        mask[cols] = True
        assert np.allclose(wear[cols], 0.05 / seg.eta_discharge)
    assert np.all(wear[~mask] == 0.0)
    assert mask.any()


def test_no_simultaneous_with_positive_prices_and_wear() -> None:
    imp = [0.10] * 16 + [0.20] * 16 + [0.35] * 16
    load = [0.0] * 32 + [1.0] * 16
    s = build_and_solve(_problem(imp, load, _battery(0.03)))
    assert s.simultaneous_steps == ()
    assert s.discharge_ac_kwh.sum() > 0


def test_negative_import_price_without_wear_solves() -> None:
    imp = [-0.10] * 8 + [0.2] * 8
    load = [0.0] * 8 + [0.5] * 8
    s = build_and_solve(_problem(imp, load, _battery(0.0), n=16, soc0=5.0, exp=-0.2))
    assert s.status == "Optimal"
    assert isinstance(s.simultaneous_steps, tuple)
