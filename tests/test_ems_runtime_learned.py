"""Tests for the learned-state COP gate wiring (invented data only)."""

from __future__ import annotations

import dataclasses
from datetime import date, timedelta
from types import SimpleNamespace
from unittest.mock import patch

from custom_components.alpha_ems_manager.ems.forecast.cop_learn import CopSample
from custom_components.alpha_ems_manager.ems.forecast.state import LearnedState
from custom_components.alpha_ems_manager.ems_runtime import learned


def _samples() -> list[CopSample]:
    out = []
    for i, t in enumerate((-3.0, -1.0, 1.0, 3.0)):
        for d in range(12):
            out.append(CopSample(date(2026, 1, 1) + timedelta(days=i * 50 + d), t, 5.0))
    return out


def test_apply_cop_gate_writes_thermal_cop():
    state = LearnedState(
        load={"x": 1}, pv={"y": 2}, thermal={"rc": {"status": "default"}}
    )
    coord = SimpleNamespace(ems_learned=state, ems_cop_samples=_samples())
    with patch.object(learned, "persist_learned") as persist:
        result = learned.apply_cop_gate(coord)
    assert result is None  # plain sync function, nothing to await
    persist.assert_called_once_with(coord)
    new = coord.ems_learned
    assert new is not state
    assert new.load == {"x": 1} and new.pv == {"y": 2}
    assert new.thermal["rc"] == {"status": "default"}
    cop = new.thermal["cop"]
    assert cop["heating"]["status"] == "learned"
    assert cop["cooling"]["status"] == "default"
    assert cop["status"] == "partial"
    assert dataclasses.is_dataclass(new)


def test_apply_cop_gate_without_samples_keeps_prior():
    coord = SimpleNamespace(ems_learned=LearnedState())
    with patch.object(learned, "persist_learned") as persist:
        learned.apply_cop_gate(coord)
    persist.assert_called_once_with(coord)
    assert coord.ems_learned.thermal["cop"]["status"] == "default"
