"""A fault while building one flexible device never stops the whole plan."""

from __future__ import annotations

import asyncio
import dataclasses
from types import SimpleNamespace

import pytest

pytest.importorskip("highspy")

from custom_components.alpha_ems_manager import ems_bridge, ems_runner
from custom_components.alpha_ems_manager.const import CONF_AIRCO_DEVICES
from custom_components.alpha_ems_manager.diagnostics import _boiler_plan_report
from custom_components.alpha_ems_manager.ems.assets.ev import EvCharger
from custom_components.alpha_ems_manager.ems.optimizer.model import build_and_solve
from tests.test_ems_bridge_airco import _inputs as _airco_inputs
from tests.test_ems_bridge_boiler import _boiler
from tests.test_ems_bridge_boiler import _snap as _bridge_snap
from tests.test_ems_load_wiring import _coord
from tests.test_ems_shadow_runner import NOW, _view


def _ev_result(*a, steps, **k):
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


def _setup(monkeypatch):
    """Coordinator with airco, boiler and a live EV; returns it and the spy."""
    monkeypatch.setattr(
        ems_runner, "ev_options", lambda c: {"ev_control_stage": "live"}
    )
    monkeypatch.setattr(ems_runner, "read_ev_state", lambda *a: None)
    monkeypatch.setattr(ems_runner, "import_limit_kw", lambda o: None)
    monkeypatch.setattr(ems_runner, "_soc_fraction", lambda o, s: (None, None))
    monkeypatch.setattr(ems_runner, "ev_spec_from_state", _ev_result)
    monkeypatch.setattr(
        ems_runner, "airco_from_options", lambda *a, **k: _airco_inputs(10.0)
    )
    monkeypatch.setattr(ems_runner, "boiler_from_options", lambda *a, **k: _boiler())
    coord = _coord(None)
    coord.data = None
    coord.entry.options = {CONF_AIRCO_DEVICES: ["climate.a"]}
    coord.ems_shadow = ems_runner.ShadowRunner()
    seen: dict = {}
    real = ems_runner.ShadowRunner._with_ev

    def spy(self, c, now, inputs):
        out = real(self, c, now, inputs)
        seen["in"], seen["out"] = inputs, out
        return out

    monkeypatch.setattr(ems_runner.ShadowRunner, "_with_ev", spy)
    return coord, seen


def _round(coord):
    asyncio.run(coord.ems_shadow.async_run(coord, NOW, _view()))
    return coord.ems_shadow.last_boiler_plan_summary()


def _names(problem):
    return [x.spec.name for x in problem.loads]


def _boom(*a, **k):
    raise RuntimeError("boom")


def test_baseline_all_devices_present(monkeypatch):
    coord, seen = _setup(monkeypatch)
    summary = _round(coord)
    assert _names(seen["out"].problem) == ["airco", "boiler_buffer", "ev"]
    assert summary["input_build_failed"] == []
    assert coord.hass.services.calls == [] if hasattr(coord.hass, "services") else True


def test_boiler_build_fault_keeps_airco_and_ev(monkeypatch):
    coord, seen = _setup(monkeypatch)
    monkeypatch.setattr(ems_bridge, "_boiler_load", _boom)
    summary = _round(coord)
    assert _names(seen["out"].problem) == ["airco", "ev"]
    assert summary["input_build_failed"] == ["boiler"]
    assert _boiler_plan_report(coord)["input_build_failed"] == ["boiler"]
    assert coord.ems_shadow._bridge_build_failed == ("boiler",)


def test_boiler_fault_bridge_result_lists_boiler():
    snap = _bridge_snap(boiler=_boiler())
    import custom_components.alpha_ems_manager.ems_bridge as b

    orig = b._boiler_load
    b._boiler_load = _boom
    try:
        result = b.build_problem_inputs(snap)
    finally:
        b._boiler_load = orig
    assert result.device_build_failed == ("boiler",)
    assert result.inputs is not None
    assert result.inputs.problem.loads == ()


def test_airco_build_fault_keeps_boiler_and_ev(monkeypatch):
    coord, seen = _setup(monkeypatch)
    monkeypatch.setattr(ems_bridge, "_airco_load", _boom)
    summary = _round(coord)
    assert _names(seen["out"].problem) == ["boiler_buffer", "ev"]
    assert summary["input_build_failed"] == ["airco"]
    assert _boiler_plan_report(coord)["input_build_failed"] == ["airco"]


def test_airco_input_fault_keeps_boiler_and_ev(monkeypatch):
    coord, seen = _setup(monkeypatch)
    monkeypatch.setattr(ems_runner, "airco_room_inputs", _boom)
    summary = _round(coord)
    assert coord.ems_shadow._snapshot_build_failed == ("airco",)
    assert _names(seen["out"].problem) == ["boiler_buffer", "ev"]
    assert summary["input_build_failed"] == ["airco"]


def test_snapshot_records_airco_input_fault(monkeypatch):
    coord, _ = _setup(monkeypatch)
    monkeypatch.setattr(ems_runner, "airco_room_inputs", _boom)
    failed: list[str] = []
    rooms, airco = ems_runner._airco_inputs_guarded(
        coord, {}, 96, NOW, _view(), [], failed
    )
    assert (rooms, airco, failed) == ([], None, ["airco"])


def test_ev_build_fault_keeps_airco_and_boiler(monkeypatch):
    coord, seen = _setup(monkeypatch)
    monkeypatch.setattr(ems_bridge.JointProblemBuilder, "add_ev", _boom)
    summary = _round(coord)
    assert seen["out"] is seen["in"]
    assert _names(seen["out"].problem) == ["airco", "boiler_buffer"]
    assert summary["input_build_failed"] == ["ev"]
    assert _boiler_plan_report(coord)["input_build_failed"] == ["ev"]


def test_battery_input_fault_still_propagates(monkeypatch):
    def bad_hurdle(snap, battery):
        raise RuntimeError("battery")

    monkeypatch.setattr(ems_bridge, "terminal_for_horizon", bad_hurdle)
    snap = _bridge_snap(boiler=_boiler(), tariffs_confirmed=True, terminal_enabled=True)
    with pytest.raises(RuntimeError, match="battery"):
        ems_bridge.build_problem_inputs(snap)


def test_all_devices_failing_gives_battery_only_problem(monkeypatch):
    coord, seen = _setup(monkeypatch)
    monkeypatch.setattr(ems_bridge, "_boiler_load", _boom)
    monkeypatch.setattr(ems_bridge, "_airco_load", _boom)
    monkeypatch.setattr(ems_bridge.JointProblemBuilder, "add_ev", _boom)
    summary = _round(coord)
    assert seen["out"].problem.loads == ()
    assert summary["input_build_failed"] == ["airco", "boiler", "ev"]
    assert summary["solver_status"] == "ok"
    plan = build_and_solve(seen["out"].problem)
    assert plan.status == "ok"


def test_reset_after_a_clean_round(monkeypatch):
    coord, seen = _setup(monkeypatch)
    with monkeypatch.context() as m:
        m.setattr(ems_bridge, "_boiler_load", _boom)
        assert _round(coord)["input_build_failed"] == ["boiler"]
    assert _round(coord)["input_build_failed"] == []
    assert _boiler_plan_report(coord)["input_build_failed"] == []


def test_fallback_problem_holds_no_boiler_load_after_fault(monkeypatch):
    monkeypatch.setattr(ems_bridge, "_boiler_load", _boom)
    snap = _bridge_snap(
        boiler=_boiler(),
        horizon_steps=ems_bridge.MAX_STEPS_EXTENDED,
        import_prices=(0.3,) * 384,
        export_prices=(0.1,) * 384,
        market_prices=(0.1,) * 384,
        load_forecast=_bridge_snap().load_forecast.__class__(
            NOW, NOW, 15, (0.2,) * 384, (0.2,) * 384, (0.2,) * 384
        ),
        pv_forecast=_bridge_snap().pv_forecast.__class__(
            NOW, NOW, 15, (0.1,) * 384, (0.1,) * 384, (0.1,) * 384
        ),
        prices_start=NOW,
        now=NOW,
    )
    result = ems_bridge.build_problem_inputs(snap)
    assert result.inputs is not None
    assert result.inputs.fallback_problem is not None
    assert result.inputs.problem.loads == ()
    assert result.inputs.fallback_problem.loads == ()
    assert result.device_build_failed == ("boiler",)


def test_ev_fault_on_the_fallback_build_only(monkeypatch):
    coord, seen = _setup(monkeypatch)
    runner = coord.ems_shadow
    real_build = ems_bridge.JointProblemBuilder.build
    calls = {"n": 0}

    def build(self):
        calls["n"] += 1
        if calls["n"] == 2:
            raise ValueError("fallback")
        return real_build(self)

    inputs = SimpleNamespace()
    base = ems_bridge.build_problem_inputs(_bridge_snap()).inputs
    inputs = dataclasses.replace(
        base, fallback_problem=dataclasses.replace(base.problem)
    )
    monkeypatch.setattr(ems_bridge.JointProblemBuilder, "build", build)
    out = runner._with_ev(coord, NOW, inputs)
    assert out is inputs
    assert runner._ev_build_failed is True
