"""The estimated-cap shadow figure is read-only (#5664).

Mode: shadow. The night fixture's plan rows and reserve are identical with the
shadow builder present and with it stubbed out.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import numpy as np
import pytest

from custom_components.alpha_ems_manager import ems_runner
from custom_components.alpha_ems_manager.ems.forecast.state import LearnedState
from custom_components.alpha_ems_manager.ems.optimizer import build_and_solve

from .test_ems_price_fill import TARIFF, _view_with_supplier
from .test_ems_shadow_runner import (
    CONFIG_FIELDS,
    NOW,
    _coordinator,
    no_registry_cache,  # noqa: F401
)


def _run(monkeypatch, stub: bool):
    if stub:
        monkeypatch.setattr(ems_runner, "estimated_cap_shadow", lambda *a, **k: None)
    coord = _coordinator()
    coord.entry = SimpleNamespace(entry_id="test-entry", data={}, options={})
    coord.config = SimpleNamespace(**{**CONFIG_FIELDS, **TARIFF})
    coord.ems_learned = LearnedState()
    monkeypatch.setattr(ems_runner, "async_call_later", lambda *a, **k: lambda: None)
    runner = coord.ems_shadow
    view = _view_with_supplier(150)
    asyncio.run(runner.async_run(coord, NOW, view))
    snap = ems_runner.snapshot_from_refresh(
        SimpleNamespace(config=coord.config), NOW, view
    )
    result = ems_runner.build_problem_inputs(snap)
    return runner, build_and_solve(result.inputs.problem)


@pytest.mark.usefixtures("no_registry_cache")
def test_plan_rows_and_reserve_equal_with_the_shadow_stubbed_out(monkeypatch) -> None:
    with monkeypatch.context() as m:
        real, real_plan = _run(m, stub=False)
    with monkeypatch.context() as m:
        stubbed, stub_plan = _run(m, stub=True)
    assert real.price_fill["estimated_cap_shadow"] is not None
    assert stubbed.price_fill["estimated_cap_shadow"] is None
    for name in (
        "charge_ac_kwh",
        "discharge_ac_kwh",
        "soc_kwh",
        "emergency_floor_kwh",
        "physical_floor_kwh",
    ):
        assert np.array_equal(getattr(real_plan, name), getattr(stub_plan, name)), name
    assert real.last_solve_status == stubbed.last_solve_status
    assert repr(real.last_plan_view) == repr(stubbed.last_plan_view)
    assert real.price_fill == {
        **stubbed.price_fill,
        "estimated_cap_shadow": real.price_fill["estimated_cap_shadow"],
    }
