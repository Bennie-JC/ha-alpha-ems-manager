"""Pin: boiler planning on while boiler control is off, and the legacy load path.

Synthetic data only. Documents current behaviour (issue #2035); no production
change is made here.
"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from custom_components.alpha_ems_manager import ems_runner
from custom_components.alpha_ems_manager.const import (
    CONF_BOILER_PLANNING_ENABLED,
    CONF_BOILER_TEMPERATURE_ENTITY,
    CONF_DEVICE_ROLES,
    CONF_PERMIT_BOILER,
)
from custom_components.alpha_ems_manager.ems.forecast.state import LearnedState
from custom_components.alpha_ems_manager.ems.optimizer.result import solve_plan
from tests.test_ems_shadow_runner import NOW, _coordinator, _view

TANK = "sensor.tank"


def _coord(options: dict, learned_load: dict | None = None):
    coord = _coordinator()
    coord.entry = SimpleNamespace(entry_id="test-entry", data={}, options=options)
    coord.hass.states = SimpleNamespace(
        get=lambda eid: (
            SimpleNamespace(state="50.0", attributes={}) if eid == TANK else None
        )
    )
    coord.store = MagicMock()
    coord.store.learned_days.return_value = []
    coord.ems_learned = LearnedState(load=learned_load or {})
    return coord


def _opts(planning: bool, permit: bool) -> dict:
    return {
        CONF_BOILER_PLANNING_ENABLED: planning,
        CONF_PERMIT_BOILER: permit,
        CONF_BOILER_TEMPERATURE_ENTITY: TANK,
        CONF_DEVICE_ROLES: {"sensor.boiler_energy": "boiler"},
    }


def _snapshot(planning: bool, permit: bool):
    return ems_runner.snapshot_from_refresh(
        _coord(_opts(planning, permit)), NOW, _view()
    )


def _grid(snapshot) -> list[tuple[float, float]]:
    result = ems_runner.build_problem_inputs(snapshot)
    assert result.reason == "ok"
    plan = solve_plan(result.inputs.problem)
    return [(round(s.import_kwh, 6), round(s.export_kwh, 6)) for s in plan.steps]


@pytest.mark.parametrize("permit", [False, True])
def test_planned_boiler_load_is_in_the_grid_target(permit) -> None:
    on = ems_runner.build_problem_inputs(_snapshot(True, permit)).inputs.problem
    off = ems_runner.build_problem_inputs(_snapshot(False, permit)).inputs.problem
    assert len(on.loads) == 1 and off.loads == ()
    kw = solve_plan(on).loads[on.loads[0].name]
    assert sum(kw) > 0.0
    # The boiler energy shows up as extra import in the grid target.
    imported_on = sum(i for i, _ in _grid(_snapshot(True, permit)))
    imported_off = sum(i for i, _ in _grid(_snapshot(False, permit)))
    assert imported_on > imported_off


def test_control_permit_does_not_change_the_plan() -> None:
    assert _grid(_snapshot(True, False)) == _grid(_snapshot(True, True))
    assert _grid(_snapshot(False, False)) == _grid(_snapshot(False, True))


def test_permit_is_not_read_by_the_boiler_planning_state() -> None:
    coord = _coord({})
    assert ems_runner.boiler_planning_state(coord, _opts(True, False)) == "active"
    assert ems_runner.boiler_planning_state(coord, _opts(False, True)) == "off"


@pytest.mark.parametrize("planning", [False, True])
def test_legacy_load_path_returns_the_whole_house_baseline_unchanged(planning) -> None:
    """Trace of LOAD_SOURCE_LEGACY: nothing is subtracted or added for the boiler."""
    sources: dict = {}
    coord = _coord(_opts(planning, False))
    base = ems_runner.snapshot_from_refresh(
        _coord(_opts(False, False)), NOW, _view(), sources=sources
    )
    assert sources["load"] == ems_runner.LOAD_SOURCE_LEGACY
    sources = {}
    snap = ems_runner.snapshot_from_refresh(coord, NOW, _view(), sources=sources)
    assert sources["load"] == ems_runner.LOAD_SOURCE_LEGACY
    assert snap.load_forecast.p50 == base.load_forecast.p50
    assert (snap.boiler is not None) is planning


@pytest.mark.xfail(
    strict=True,
    reason=(
        "legacy source: the whole-house baseline keeps the boiler's own energy "
        "while the planned boiler asset adds it again (double count); follow-up"
    ),
)
def test_legacy_baseline_excludes_the_planned_boiler_energy() -> None:
    with_boiler = _snapshot(True, False).load_forecast.p50
    without = _snapshot(False, False).load_forecast.p50
    assert sum(with_boiler) < sum(without)


def test_legionella_planning_adds_no_write_or_service_call() -> None:
    """The planning rule is arithmetic; the runner's boiler build never calls out."""
    import inspect

    src = inspect.getsource(ems_runner._boiler_build)
    for needle in ("async_call", "async_write", "async_save", "services"):
        assert needle not in src
