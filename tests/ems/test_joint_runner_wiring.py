"""The runner's real path builds one joint plan with an intent per device."""

from __future__ import annotations

import asyncio

import pytest

pytest.importorskip("highspy")

from custom_components.alpha_ems_manager import ems_runner
from custom_components.alpha_ems_manager.const import CONF_AIRCO_DEVICES
from tests.test_ems_bridge_airco import _inputs as _airco_inputs
from tests.test_ems_bridge_boiler import _boiler
from tests.test_ems_load_wiring import _coord
from tests.test_ems_shadow_runner import NOW, _view


def _run_default_solver(monkeypatch, devices):
    coord = _coord(None)
    coord.ems_shadow = ems_runner.ShadowRunner()  # the real default solve step
    coord.entry.options = {CONF_AIRCO_DEVICES: devices}
    monkeypatch.setattr(
        ems_runner, "airco_from_options", lambda *a, **k: _airco_inputs(10.0)
    )
    monkeypatch.setattr(ems_runner, "boiler_from_options", lambda *a, **k: _boiler())
    asyncio.run(coord.ems_shadow.async_run(coord, NOW, _view()))
    return coord.ems_shadow.last_plan_view


def test_two_airco_units_and_boiler_get_one_intent_each(monkeypatch):
    view = _run_default_solver(monkeypatch, ["climate.a", "climate.b"])
    assert view is not None
    plan = view.plan
    assert {n for n, i in plan.intents.items() if i.kind == "airco"} == {
        "airco",
        "airco_2",
    }
    assert plan.intents["boiler_buffer"].kind == "boiler"
    assert plan.intents["airco_2"].kw == plan.loads["airco_2"]


def test_one_airco_unit_keeps_a_single_airco_load(monkeypatch):
    view = _run_default_solver(monkeypatch, ["climate.a"])
    names = [n for n, i in view.plan.intents.items() if i.kind == "airco"]
    assert names == ["airco"]


def test_ev_joins_the_same_plan_through_with_ev(monkeypatch):
    from types import SimpleNamespace

    from custom_components.alpha_ems_manager.ems.assets.ev import EvCharger

    def spec(*a, steps, **k):
        ev = EvCharger(
            steps=steps,
            plugged_in=True,
            departure_step=steps,
            required_kwh=2.0,
            power_min_kw=0.0,
            power_max_kw=4.0,
        )
        return SimpleNamespace(
            spec=ev,
            reason=None,
            source="soc",
            target_source=None,
            power_cap_source=None,
            power_cap_w=None,
            window_source="none",
            need_kwh_per_pct=None,
        )

    # Only the live stage adds the EV to the LP; shadow is LP-neutral (#3550).
    monkeypatch.setattr(
        ems_runner, "ev_options", lambda c: {"ev_control_stage": "live"}
    )
    monkeypatch.setattr(ems_runner, "read_ev_state", lambda *a: None)
    monkeypatch.setattr(ems_runner, "import_limit_kw", lambda o: None)
    monkeypatch.setattr(ems_runner, "_soc_fraction", lambda o, s: (None, None))
    monkeypatch.setattr(ems_runner, "ev_spec_from_state", spec)
    coord = _coord(None)
    coord.data = None
    captured = {}
    real = ems_runner.ShadowRunner._with_ev

    def spy(self, c, now, inputs):
        out = real(self, c, now, inputs)
        captured["problem"] = out.problem
        return out

    monkeypatch.setattr(ems_runner.ShadowRunner, "_with_ev", spy)
    coord.ems_shadow = ems_runner.ShadowRunner()
    coord.entry.options = {CONF_AIRCO_DEVICES: ["climate.a", "climate.b"]}
    monkeypatch.setattr(
        ems_runner, "airco_from_options", lambda *a, **k: _airco_inputs(10.0)
    )
    asyncio.run(coord.ems_shadow.async_run(coord, NOW, _view()))
    names = [x.spec.name for x in captured["problem"].loads]
    assert names == ["airco", "airco_2", "ev"]
    plan = coord.ems_shadow.last_plan_view.plan
    assert set(plan.intents) == {"airco", "airco_2", "ev"}
    assert plan.intents["ev"].kind == "ev"
