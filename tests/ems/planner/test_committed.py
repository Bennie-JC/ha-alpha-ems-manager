from __future__ import annotations

from datetime import UTC, datetime, timedelta

import numpy as np
import pytest

from custom_components.alpha_ems_manager.ems.assets.battery import (
    BatterySpec,
    EfficiencyBand,
)
from custom_components.alpha_ems_manager.ems.assets.pv import InverterSpec
from custom_components.alpha_ems_manager.ems.insight.accounting import (
    StepFlow,
    net_return,
)
from custom_components.alpha_ems_manager.ems.insight.ledger import LedgerSample
from custom_components.alpha_ems_manager.ems.optimizer import Problem
from custom_components.alpha_ems_manager.ems.optimizer import model as model_mod
from custom_components.alpha_ems_manager.ems.optimizer.margins import (
    wear_dc_from_ac_option,
)
from custom_components.alpha_ems_manager.ems.planner.committed import (
    CommittedInputs,
    SequencedSample,
    baseline_committed,
    committed_steps,
    dedupe_samples,
)
from custom_components.alpha_ems_manager.ems.planner.compare import PlanSummary

T0 = datetime(2026, 1, 5, 12, 0, tzinfo=UTC)


def _inp(**kw) -> CommittedInputs:
    base = {
        "slot_start": T0,
        "dt_h": 0.25,
        "load_kwh": 0.5,
        "pv_kwh": 0.0,
        "import_price_eur_kwh": 0.30,
        "export_price_eur_kwh": 0.05,
        "wear_eur_per_dc_kwh": 0.02,
        "capacity_kwh": 10.0,
        "soc_min_kwh": 1.0,
        "soc_max_kwh": 9.0,
        "max_charge_kw": 4.0,
        "max_discharge_kw": 4.0,
        "eta_charge": 1.0,
        "eta_discharge": 0.9,
        "soc_start_kwh": 5.0,
        "soc_value_eur_per_kwh": 0.2,
    }
    base.update(kw)
    return CommittedInputs(**base)


def _sum(imp=0.0, exp=0.0, ch=0.0, dis=0.0, soc=5.0, soc_list=None) -> PlanSummary:
    return PlanSummary(
        (imp,), (exp,), (ch,), (dis,), soc, (soc,) if soc_list is None else soc_list
    )


def _by_source(items):
    return {x.sample.source: x.sample for x in items}


def test_wear_uses_dc_energy_for_dp_and_lp() -> None:
    inp = _inp(soc_value_eur_per_kwh=0.0, load_kwh=0.0)
    s = _sum(dis=0.9, soc=4.0)
    out = _by_source(committed_steps(inp, dp=s, lp=s, sequence=1))
    assert out["dp"].net_eur == pytest.approx(-0.02 * 1.0)
    assert out["lp"].net_eur == pytest.approx(-0.02 * 1.0)


def test_wear_is_consistent_across_lp_committed_and_net_return() -> None:
    eta, option = 0.9, 0.04
    wear_dc = wear_dc_from_ac_option(option, eta, eta)
    # One invented cycle: 1 kWh DC discharged = 0.9 kWh AC.
    battery = BatterySpec(
        capacity_kwh=10.0,
        bands=(EfficiencyBand(5.0, eta, eta),),
        wear_eur_per_dc_kwh=wear_dc,
    )
    problem = Problem(
        steps=1,
        step_h=1.0,
        import_price=[0.3],
        export_price=[0.0],
        load_kwh=[0.0],
        pv_kwh=[0.0],
        battery=battery,
        inverter=InverterSpec(max_ac_kw=10.0, curtail_supported=False),
        soc0_kwh=3.0,
    )
    idx = model_mod._index(problem)
    coeff = model_mod._objective(problem, idx)["wear"]
    cols = idx["discharge_ac"][0]
    lp_wear = float(np.sum(coeff[cols] * np.full(len(np.atleast_1d(cols)), 0.9)))

    inp = _inp(
        soc_value_eur_per_kwh=0.0,
        load_kwh=0.0,
        wear_eur_per_dc_kwh=wear_dc,
        eta_discharge=eta,
        import_price_eur_kwh=0.0,
        export_price_eur_kwh=0.0,
    )
    s = _sum(dis=0.9, soc=5.0 - 1.0)
    committed_wear = -_by_source(committed_steps(inp, dp=s, lp=None, sequence=1))[
        "dp"
    ].net_eur

    flow = StepFlow(T0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 2.0, discharge_dc_kwh=1.0)
    nr_wear = -net_return([flow], [(0.0, 0.0)], wear_dc, 3.0, 0.0).wear_eur

    assert lp_wear == pytest.approx(wear_dc, abs=1e-4)
    assert committed_wear == pytest.approx(wear_dc, abs=1e-4)
    assert nr_wear == pytest.approx(wear_dc, abs=1e-4)
    assert wear_dc != pytest.approx(option * 2, abs=1e-4)


def test_soc_adjustment_against_baseline() -> None:
    inp = _inp(load_kwh=0.0)  # baseline: no flow, soc_end == soc_start == 5
    s = _sum(soc=6.0)
    out = _by_source(committed_steps(inp, dp=s, lp=None, sequence=1))
    assert out["dp"].net_eur == pytest.approx(0.2)
    assert out["baseline"].net_eur == pytest.approx(0.0)
    assert set(out) == {"baseline", "dp"}


def test_empty_soc_raises() -> None:
    with pytest.raises(ValueError, match="soc_kwh"):
        committed_steps(_inp(), dp=None, lp=_sum(soc_list=()), sequence=1)


def test_dedupe_highest_sequence_independent_of_order() -> None:
    def mk(seq, net, src="lp", t=T0):
        return SequencedSample(seq, LedgerSample(src, t, net, 0, 0, 0, 0))

    t1 = T0 + timedelta(minutes=15)
    items = [mk(3, 3.0), mk(1, 1.0), mk(2, 2.0), mk(1, 9.0, "dp"), mk(1, 5.0, t=t1)]
    for order in (items, items[::-1]):
        res = dedupe_samples(order)
        assert len(res) == 3
        got = {(r.sample.source, r.sample.slot_start): r.sequence for r in res}
        assert got[("lp", T0)] == 3
        assert got[("dp", T0)] == 1
        assert got[("lp", t1)] == 1


def test_baseline_deficit_uses_battery() -> None:
    b = baseline_committed(_inp(load_kwh=0.5))
    assert (b.import_kwh, b.charge_kwh) == (pytest.approx(0.0), 0.0)
    assert b.discharge_kwh == pytest.approx(0.5)
    assert b.soc_end_kwh == pytest.approx(5.0 - 0.5 / 0.9)


def test_baseline_surplus_charges_never_grid_charges() -> None:
    b = baseline_committed(_inp(load_kwh=0.0, pv_kwh=0.5))
    assert b.charge_kwh == pytest.approx(0.5)
    assert b.export_kwh == pytest.approx(0.0)
    assert b.import_kwh == 0.0 and b.discharge_kwh == 0.0
    assert b.soc_end_kwh == pytest.approx(5.5)


def test_baseline_empty_battery_imports() -> None:
    b = baseline_committed(_inp(soc_start_kwh=1.0))
    assert b.discharge_kwh == 0.0
    assert b.import_kwh == pytest.approx(0.5)
    assert b.soc_end_kwh == pytest.approx(1.0)


def test_baseline_full_battery_exports_surplus() -> None:
    b = baseline_committed(_inp(load_kwh=0.0, pv_kwh=0.5, soc_start_kwh=9.0))
    assert b.charge_kwh == 0.0 and b.import_kwh == 0.0
    assert b.export_kwh == pytest.approx(0.5)
    assert b.soc_end_kwh == pytest.approx(9.0)


def test_baseline_power_limits() -> None:
    d = baseline_committed(_inp(load_kwh=2.0, max_discharge_kw=2.0))
    assert d.discharge_kwh == pytest.approx(0.5)
    assert d.import_kwh == pytest.approx(1.5)
    c = baseline_committed(_inp(load_kwh=0.0, pv_kwh=2.0, max_charge_kw=2.0))
    assert c.charge_kwh == pytest.approx(0.5)
    assert c.export_kwh == pytest.approx(1.5)
    assert c.import_kwh == 0.0 and c.discharge_kwh == 0.0


@pytest.mark.parametrize("flex", [0.0, 0.3])
def test_flexible_load_is_netted_in_the_baseline(flex):
    plain = baseline_committed(_inp(load_kwh=0.5, pv_kwh=0.0, soc_min_kwh=5.0))
    step = baseline_committed(
        _inp(load_kwh=0.5, flex_load_kwh=flex, pv_kwh=0.0, soc_min_kwh=5.0)
    )
    assert step.import_kwh == pytest.approx(plain.import_kwh + flex)


def test_flexible_load_nets_against_pv_surplus_before_charging():
    step = baseline_committed(_inp(load_kwh=0.1, flex_load_kwh=0.3, pv_kwh=0.6))
    assert step.charge_kwh == pytest.approx(0.2)
    assert step.import_kwh == 0.0


def test_flex_load_omitted_is_identical():
    assert baseline_committed(_inp()) == baseline_committed(_inp(flex_load_kwh=0.0))


def test_boiler_step_baseline_equals_lp_step_net_cost():
    i = _inp(load_kwh=0.2, flex_load_kwh=0.5, soc_min_kwh=5.0)
    out = {
        s.sample.source: s.sample
        for s in committed_steps(i, dp=None, lp=_sum(imp=0.7, soc=5.0), sequence=1)
    }
    assert out["baseline"].net_eur == pytest.approx(out["lp"].net_eur)
