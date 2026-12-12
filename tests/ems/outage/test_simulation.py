"""Tests for the deterministic outage simulation."""

from __future__ import annotations

import ast
import json
import re
from dataclasses import replace
from itertools import pairwise
from pathlib import Path

import pytest

from custom_components.alpha_ems_manager.ems.outage import simulation
from custom_components.alpha_ems_manager.ems.outage.detection import SourceState
from custom_components.alpha_ems_manager.ems.outage.simulation import (
    Scenario,
    ScenarioStep,
    SimDevice,
    SimulationConfig,
    simulate,
)

GOLDEN = Path(__file__).parent / "golden_simulation_trace.json"
SIM_SRC = Path(simulation.__file__)
ENTITY_ID = re.compile(r"\b[a-z_]+\.[a-z0-9_]+\b")
GOOD = {"voltage": SourceState.GOOD, "work_mode": SourceState.GOOD}
BAD = {"voltage": SourceState.BAD, "work_mode": SourceState.BAD}

DEVICES = (
    SimDevice("heater", "p4", load_kw=1.0, phase="l1"),
    SimDevice("dryer", "p3", load_kw=0.8, phase="l1"),
    SimDevice("lights", "p2", load_kw=0.2, phase="l2"),
    SimDevice("router", "p1", load_kw=0.05, phase="l3"),
)


def _scenario(n_outage: int = 80, soc_start: float = 1.0) -> Scenario:
    steps = [ScenarioStep(GOOD, 0.8, load_w=900.0, outdoor_temp_c=-2.0)] * 3
    for i in range(n_outage):
        steps.append(
            ScenarioStep(
                BAD,
                max(0.0, soc_start - 0.005 * i),
                load_w=900.0,
                outdoor_temp_c=-2.0,
            )
        )
    steps += [ScenarioStep(GOOD, 0.1, load_w=900.0, outdoor_temp_c=-2.0)] * 3
    return Scenario(tuple(steps), DEVICES, step_s=60.0)


def _strings(obj):
    if isinstance(obj, str):
        yield obj
    elif isinstance(obj, dict):
        for k, v in obj.items():
            yield from _strings(k)
            yield from _strings(v)
    elif isinstance(obj, (list, tuple)):
        for v in obj:
            yield from _strings(v)


def test_two_runs_give_identical_traces() -> None:
    assert simulate(_scenario()) == simulate(_scenario())


def test_trace_follows_the_outage() -> None:
    trace = simulate(_scenario())
    states = [s.state for s in trace.steps]
    assert states[0] == "normal"
    assert "confirmed" in states
    # Confirmed outage with a shrinking budget moves down the modes and sheds.
    modes = [s.mode for s in trace.steps if s.state == "confirmed"]
    assert modes[0] != "normal" or len(set(modes)) > 1
    assert any(s.actions for s in trace.steps)
    assert all(not s.actions for s in trace.steps if s.state == "normal")


def test_step_up_when_energy_is_added() -> None:
    low = [ScenarioStep(BAD, 0.2, load_w=900.0, outdoor_temp_c=5.0)] * 20
    high = [ScenarioStep(BAD, 1.0, load_w=900.0, outdoor_temp_c=5.0)] * 60
    trace = simulate(Scenario(tuple(low + high), DEVICES))
    order = ["normal", "comfort", "saving", "survival", "vital"]
    idx = [order.index(s.mode) for s in trace.steps]
    assert any(b < a for a, b in pairwise(idx))


def test_simulation_calls_live_decision_functions(monkeypatch) -> None:
    names = (
        "compute_budget",
        "select_mode",
        "may_step_up",
        "build_plan",
        "apply_safety_rules",
        "remaining_duration",
        "build_context",
    )
    calls: dict[str, int] = dict.fromkeys(names, 0)
    for name in names:
        real = getattr(simulation, name)

        def spy(*a, _real=real, _name=name, **kw):
            calls[_name] += 1
            return _real(*a, **kw)

        monkeypatch.setattr(simulation, name, spy)
    spy_machine_calls = []
    real_update = simulation.OutageStateMachine.update

    def update(self, now, tri):
        spy_machine_calls.append(now)
        return real_update(self, now, tri)

    monkeypatch.setattr(simulation.OutageStateMachine, "update", update)
    trace = simulate(_scenario())
    assert spy_machine_calls
    assert all(calls[n] > 0 for n in names), calls
    assert calls["build_plan"] == len(trace.steps)


def test_simulation_defines_no_decision_function_of_the_live_modules() -> None:
    tree = ast.parse(SIM_SRC.read_text())
    imported = {
        a.asname or a.name
        for n in ast.walk(tree)
        if isinstance(n, ast.ImportFrom) and n.level == 1
        for a in n.names
    }
    defined = {
        n.name for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.ClassDef))
    }
    live = {
        "compute_budget",
        "select_mode",
        "may_step_up",
        "build_plan",
        "apply_safety_rules",
        "remaining_duration",
        "OutageStateMachine",
    }
    assert live <= imported
    assert not live & defined


def test_simulation_has_no_homeassistant_import() -> None:
    tree = ast.parse(SIM_SRC.read_text())
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            assert not any(a.name.startswith("homeassistant") for a in n.names)
        if isinstance(n, ast.ImportFrom):
            assert not (n.module or "").startswith("homeassistant")


def test_golden_trace() -> None:
    actual = simulate(_scenario()).to_dict()
    assert json.loads(json.dumps(actual)) == json.loads(GOLDEN.read_text())


def test_trace_contains_no_entity_ids() -> None:
    trace = simulate(_scenario()).to_dict()
    for text in (*_strings(trace), *_strings(json.loads(GOLDEN.read_text()))):
        assert not ENTITY_ID.search(text), text


def test_entity_id_pattern_catches_an_entity_id() -> None:
    assert ENTITY_ID.search("switch.kitchen_heater")
    assert not ENTITY_ID.search("0.50 kWh at 2.5 h")


def test_unknown_sources_never_confirm_an_outage() -> None:
    unknown = {"voltage": SourceState.UNKNOWN, "work_mode": SourceState.UNKNOWN}
    trace = simulate(Scenario((ScenarioStep(unknown, 0.5),) * 50, DEVICES))
    assert all(s.state == "normal" and not s.actions for s in trace.steps)


def test_config_changes_the_trace() -> None:
    base = simulate(_scenario())
    small = simulate(_scenario(), replace(SimulationConfig(), capacity_kwh=1.0))
    assert base != small


def test_invalid_balance_profile_in_raises() -> None:
    with pytest.raises(ValueError, match="balance profile"):
        simulate(_scenario(), replace(SimulationConfig(), balance_profile="bogus"))
