"""Legionella element efficiency through ``boiler_from_options`` (issue 3866)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from custom_components.alpha_ems_manager import ems_runner as r
from custom_components.alpha_ems_manager.const import (
    CONF_BOILER_PLANNING_ENABLED,
    CONF_BOILER_POWER_MAX_KW,
    CONF_BOILER_T_MAX_C,
    CONF_BOILER_T_MIN_C,
    CONF_BOILER_TEMPERATURE_ENTITY,
    CONF_BOILER_VOLUME_L,
)
from custom_components.alpha_ems_manager.ems.assets import BoilerBufferLoad
from custom_components.alpha_ems_manager.ems.assets.battery import (
    BatterySpec,
    EfficiencyBand,
)
from custom_components.alpha_ems_manager.ems.assets.boiler_legionella import (
    LegionellaTracker,
)
from custom_components.alpha_ems_manager.ems.assets.pv import InverterSpec
from custom_components.alpha_ems_manager.ems.optimizer import (
    Problem,
    build_and_solve,
)

T0 = datetime(2027, 1, 5, 0, 0, tzinfo=UTC)
N = 48
OPTIONS = {
    CONF_BOILER_PLANNING_ENABLED: True,
    CONF_BOILER_TEMPERATURE_ENTITY: "sensor.tank",
    CONF_BOILER_POWER_MAX_KW: 2.0,
    CONF_BOILER_VOLUME_L: 200,
    CONF_BOILER_T_MIN_C: 40,
    CONF_BOILER_T_MAX_C: 65,
}


def _coord(last_cycle, start="47.0"):
    states = {"sensor.tank": start}

    def get(eid):
        if eid not in states:
            return None
        return SimpleNamespace(state=states[eid], attributes={})

    tracker = LegionellaTracker()
    tracker.last_cycle = last_cycle
    return SimpleNamespace(
        hass=SimpleNamespace(states=SimpleNamespace(get=get)),
        legionella_tracker=tracker,
    )


def _build(last_cycle, monkeypatch=None, extra=None, start="47.0"):
    if extra is not None:
        monkeypatch.setattr(r, "BOILER_LEGIONELLA_EXTRA_KWH", extra)
    inp = r.boiler_from_options(_coord(last_cycle, start), OPTIONS, N, now=T0)
    assert inp is not None
    return inp


DUE_IN_HORIZON = T0 - timedelta(days=7) + timedelta(hours=12)
OVERDUE = T0 - timedelta(days=10)


def _solve(inp):
    load = BoilerBufferLoad(
        steps=N,
        step_hours=0.25,
        power_max_kw=inp.power_max_kw,
        volume_l=inp.volume_l,
        t_min_c=inp.t_min_c,
        t_max_c=inp.t_max_c,
        start_temp_c=inp.start_temp_c,
        loss_per_step=inp.loss_per_step,
        t_amb_c=inp.t_amb_c,
        draw_kwh_th=inp.draw_kwh_th,
        legionella_min_c=inp.legionella_min_c,
        legionella_by_step=inp.legionella_by_step,
        power_max_kw_by_step=inp.power_max_kw_by_step,
        heat_kwh_el_per_k=inp.heat_kwh_el_per_k,
        element_steps=inp.element_steps,
        name="boiler",
    )
    bat = BatterySpec(
        capacity_kwh=10.0,
        min_soc_frac=0.0,
        max_soc_frac=1.0,
        bands=(EfficiencyBand(5.0, 0.95, 0.95),),
        wear_eur_per_dc_kwh=0.02,
    )
    raw = build_and_solve(
        Problem(
            steps=N,
            step_h=0.25,
            import_price=[0.1] * N,
            export_price=[0.05] * N,
            load_kwh=[0.2] * N,
            pv_kwh=[0.0] * N,
            battery=bat,
            inverter=InverterSpec(max_ac_kw=10.0, curtail_supported=False),
            soc0_kwh=2.0,
            loads=[load],
        )
    )
    return raw, load


def test_due_day_plans_no_element_steps_and_no_reachability_check(monkeypatch):
    # The boiler runs its own cycle: no element steps, no forced bound, and the
    # reachability search is no longer part of the runner.
    assert not hasattr(r, "earliest_reachable_step")
    inp = _build(DUE_IN_HORIZON)
    assert len(r._legionella_due_steps(DUE_IN_HORIZON, T0, N)) > 0
    assert inp.element_steps == frozenset()
    assert inp.legionella_by_step is None


def test_due_day_extra_energy_is_expected_load_on_the_due_steps(monkeypatch):
    with_run = _build(DUE_IN_HORIZON, monkeypatch, extra=1.6)
    no_run = _build(DUE_IN_HORIZON, monkeypatch, extra=0.0)
    due = set(r._legionella_due_steps(DUE_IN_HORIZON, T0, N))
    diff = [
        a - b for a, b in zip(with_run.draw_kwh_th, no_run.draw_kwh_th, strict=True)
    ]
    assert all((d > 0) == (i in due) for i, d in enumerate(diff))
    assert with_run.legionella_expected_source == "default"


@pytest.mark.parametrize("last_cycle", [None, OVERDUE], ids=["unknown", "overdue"])
def test_overdue_or_unknown_plans_no_heat_up_and_adds_no_load(
    monkeypatch, last_cycle
) -> None:
    inp = _build(last_cycle, monkeypatch, extra=3.0)
    assert inp.legionella_by_step is None
    assert inp.element_steps == frozenset()
    base = _build(last_cycle, monkeypatch, extra=0.0)
    assert inp.draw_kwh_th == base.draw_kwh_th  # no predicted due step in horizon
    raw, _ = _solve(inp)
    assert raw.status.lower() == "optimal"  # the LP is feasible without a bound


def test_unreached_due_day_far_in_the_future_has_no_element_steps():
    inp = _build(T0 + timedelta(days=1))  # due 6 days after the horizon end
    assert inp.element_steps == frozenset()
    assert inp.legionella_by_step is None
