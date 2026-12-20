"""The export margin option reaches the Problem through the live runner path.

Synthetic data only.
"""

from __future__ import annotations

import pytest

from custom_components.alpha_ems_manager import ems_runner
from custom_components.alpha_ems_manager.const import (
    DEFAULT_BATTERY_EXPORT_MARGIN_EUR_PER_KWH,
)
from tests.test_ems_shadow_runner import NOW, _coordinator, _view


def _problem_margin(margin: float | None) -> tuple[float, float]:
    coord = _coordinator()
    if margin is None:
        assert not hasattr(coord.config, "battery_export_margin_eur_per_kwh") or (
            delattr(coord.config, "battery_export_margin_eur_per_kwh") is None
        )
    else:
        object.__setattr__(coord.config, "battery_export_margin_eur_per_kwh", margin)
    snap = ems_runner.snapshot_from_refresh(coord, NOW, _view())
    result = ems_runner.build_problem_inputs(snap)
    assert result.reason == "ok"
    return snap.battery_export_margin_eur_per_kwh, (
        result.inputs.problem.export_margin_eur_kwh
    )


@pytest.mark.parametrize("margin", [0.02, 0.0])
def test_runner_snapshot_carries_the_margin_into_the_problem(margin) -> None:
    assert _problem_margin(margin) == (margin, margin)


def test_runner_snapshot_without_the_attribute_gives_the_default_margin() -> None:
    default = DEFAULT_BATTERY_EXPORT_MARGIN_EUR_PER_KWH
    assert default == 0.02
    assert _problem_margin(None) == (default, default)
