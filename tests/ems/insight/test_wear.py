"""Equivalent full cycles helper."""

from __future__ import annotations

import pytest

from custom_components.alpha_ems_manager.ems.insight.accounting import (
    equivalent_cycles,
)


def test_two_cycles() -> None:
    assert equivalent_cycles(20.0, 5.0) == 2.0


def test_zero_throughput_is_zero_cycles() -> None:
    assert equivalent_cycles(0.0, 5.0) == 0.0


@pytest.mark.parametrize(
    ("throughput", "capacity"),
    [(None, 5.0), (20.0, None), (20.0, 0.0), (20.0, -1.0), (None, None)],
)
def test_missing_or_non_positive_inputs_give_none(throughput, capacity) -> None:
    assert equivalent_cycles(throughput, capacity) is None


def test_measured_and_planned_wear_share_the_dc_discharge_basis() -> None:
    """Planned wear is ``wear * discharge / eta`` (committed.py); that quotient
    is the DC energy leaving the battery, the same quantity the measured side
    gets as ``discharge_dc_kwh``. Both therefore price DC discharge."""
    from datetime import UTC, datetime

    from custom_components.alpha_ems_manager.ems.insight.accounting import (
        StepFlow,
        net_return,
    )

    wear, eta, delivered = 0.05, 0.9, 0.9
    dc = delivered / eta
    planned = wear * (delivered / eta)
    t = datetime(2026, 1, 1, tzinfo=UTC)
    flow = StepFlow(t, 0.25, 0.0, 0.0, 0.0, 0.0, dc, 4.0 - dc, discharge_dc_kwh=dc)
    # Prices are zero, so the net return is the wear plus the SoC adjustment (0).
    result = net_return([flow], [(0.0, 0.0)], wear, 4.0, 0.0)
    assert result.wear_eur == pytest.approx(-planned)


def test_consumers_read_the_wear_from_one_resolver() -> None:
    """Fallback and override both reach every consumer through ``resolve_wear_dc``."""
    from custom_components.alpha_ems_manager.ems.optimizer.margins import (
        wear_dc_from_ac_option,
    )
    from custom_components.alpha_ems_manager.ems.optimizer.wear_derivation import (
        resolve_wear_dc,
    )

    no_cost = {"battery_investment_eur": 0.0}
    fallback = resolve_wear_dc(no_cost, 10.0, "option", 0.9, 0.9)
    assert (fallback.eur_per_dc_kwh, fallback.source) == (0.06, "fallback")
    override = resolve_wear_dc(
        {**no_cost, "battery_throughput_cost_eur_per_kwh": 0.005},
        10.0,
        "option",
        0.9,
        0.9,
    )
    # 0.005 is below the fallback, so it is only a floor that does not bind.
    assert (override.eur_per_dc_kwh, override.source) == (0.06, "fallback")
    assert override.inputs["floor_eur_per_dc_kwh"] == pytest.approx(
        wear_dc_from_ac_option(0.005, 0.9, 0.9)
    )
    floor = resolve_wear_dc(
        {**no_cost, "battery_throughput_cost_eur_per_kwh": 0.5},
        10.0,
        "option",
        0.9,
        0.9,
    )
    assert floor.source == "floor"
    assert floor.eur_per_dc_kwh == pytest.approx(0.5 * (0.9 + 1 / 0.9))
