"""Boiler buffer inside the shared LP (synthetic scenarios, no write path)."""

from __future__ import annotations

import ast
from pathlib import Path

import numpy as np
import pytest

from custom_components.alpha_ems_manager.ems.assets import BoilerBufferLoad
from custom_components.alpha_ems_manager.ems.assets.battery import (
    BatterySpec,
    EfficiencyBand,
)
from custom_components.alpha_ems_manager.ems.assets.pv import InverterSpec
from custom_components.alpha_ems_manager.ems.forecast.thermal import (
    DEFAULT_COP_HEATING,
    cop_heating,
)
from custom_components.alpha_ems_manager.ems.optimizer import (
    Problem,
    build_and_solve,
)

N = 48
DT = 0.25
BAT = BatterySpec(
    capacity_kwh=10.0,
    min_soc_frac=0.0,
    max_soc_frac=1.0,
    bands=(EfficiencyBand(5.0, 0.95, 0.95),),
    wear_eur_per_dc_kwh=0.02,
)
BOILER_SOURCE = (
    Path(__file__).resolve().parents[2]
    / "custom_components/alpha_ems_manager/ems/assets/boiler_buffer.py"
)


def boiler(**kw) -> BoilerBufferLoad:
    base = {
        "steps": N,
        "step_hours": DT,
        "power_max_kw": 2.0,
        "volume_l": 200.0,
        "t_min_c": 45.0,
        "t_max_c": 65.0,
        "start_temp_c": 50.0,
        "loss_per_step": 0.0,
        "t_amb_c": (15.0,) * N,
        "draw_kwh_th": (0.0,) * N,
        "name": "boiler",
    }
    base.update(kw)
    return BoilerBufferLoad(**base)


def solve(load):
    problem = Problem(
        steps=N,
        step_h=DT,
        import_price=[0.1] * 24 + [0.5] * 24,
        export_price=[0.05] * N,
        load_kwh=[0.2] * N,
        pv_kwh=[0.0] * N,
        battery=BAT,
        inverter=InverterSpec(max_ac_kw=10.0, curtail_supported=False),
        soc0_kwh=2.0,
        loads=[load],
    )
    return build_and_solve(problem)


def split(raw):
    values = raw.load_values["boiler"]
    return (
        np.asarray(raw.load_kw["boiler"]),
        values[N : 2 * N + 1],
        values[2 * N + 1 : 3 * N + 2],
    )


def test_closed_form_energy_and_cheap_quarters_only() -> None:
    draw = [0.0] * N
    draw[5], draw[30], draw[40] = 0.1, 0.2, 0.2
    load = boiler(draw_kwh_th=tuple(draw), legionella_by_step=47, legionella_min_c=60.0)
    raw = solve(load)
    assert raw.status.lower() == "optimal"
    p, temp, _ = split(raw)
    cop = cop_heating(15.0, DEFAULT_COP_HEATING)
    expected = (sum(draw[:47]) + (60.0 - 50.0) * load.heat_capacity_kwh_per_k) / cop
    assert float((p * DT).sum()) == pytest.approx(expected, abs=1e-6)
    assert float(p[24:].max()) <= 1e-9
    assert float(p[:24].sum()) > 0
    assert temp[47] >= 60.0 - 1e-6


def test_trajectory_matches_dynamics_with_loss() -> None:
    amb = tuple(10.0 + 5.0 * np.sin(2 * np.pi * t / N) for t in range(N))
    draw = [0.0] * N
    draw[10], draw[28], draw[44] = 0.3, 0.4, 0.3
    load = boiler(
        loss_per_step=0.004,
        t_amb_c=amb,
        draw_kwh_th=tuple(draw),
        legionella_by_step=47,
    )
    raw = solve(load)
    assert raw.status.lower() == "optimal"
    p, temp, slack = split(raw)
    assert temp[0] == pytest.approx(50.0, abs=1e-9)
    for t in range(N):
        again = (
            temp[t]
            - 0.004 * (temp[t] - amb[t])
            + (cop_heating(amb[t], DEFAULT_COP_HEATING) * p[t] * DT - draw[t])
            / load.heat_capacity_kwh_per_k
        )
        assert temp[t + 1] == pytest.approx(again, abs=1e-6)
    assert temp[47] >= 60.0 - 1e-6
    assert float(slack.max()) <= 1e-9


def test_unreachable_band_is_soft() -> None:
    draw = [0.0] * N
    draw[10] = 20.0  # far more than full power can replace in one step
    load = boiler(draw_kwh_th=tuple(draw), legionella_by_step=None)
    raw = solve(load)
    assert raw.status.lower() == "optimal"
    _, _, slack = split(raw)
    assert float(slack.sum()) > 0


def ast_violations(source: str) -> list[str]:
    found: list[str] = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            names = [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom):
            names = [node.module or ""]
        else:
            names = []
        for name in names:
            if name.split(".")[0] in {"homeassistant", "hass"}:
                found.append(f"import {name}")
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef) and (
            node.name.startswith(("async_", "write", "set_", "call_"))
            or isinstance(node, ast.AsyncFunctionDef)
        ):
            found.append(f"def {node.name}")
    return found


def test_module_has_no_write_path() -> None:
    source = BOILER_SOURCE.read_text()
    assert ast_violations(source) == []
    assert ast_violations("import homeassistant\n" + source)
    assert ast_violations(source + "\ndef set_temperature(x):\n    pass\n")
