"""The minimum-buy guard, proven through the coordinator's Stage B refresh (#1324).

``carry_forward`` is tested on its own in ``test_stage_b_carry_forward``. What that
cannot show is the wiring: that the coordinator works out the reserve breach from
the SoC entity and the plan limits and hands it on. These tests drive the real
``_stage_b_report`` so dropping the keyword, or flipping the comparison, goes red.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager.coordinator import AlphaEmsCoordinator
from custom_components.alpha_ems_manager.execution import (
    CARRY_REFUSED_BELOW_MINIMUM,
)

from .test_beta23_lifecycle_reporting import (
    ADMITTED,
    WINDOW_END,
    WINDOW_START,
    report_at,
    stage_b_coordinator,
)
from .test_stage_b_carry_forward import published

pytestmark = pytest.mark.usefixtures("control_surface")

#: ``raw_target`` publishes a 4.25 kWh reserve floor; a 10 kWh pack makes 40 % sit
#: below it and 60 % above it.
CAPACITY_KWH = 10.0
ROUNDED_FLOOR_KWH = 2.1


def _tiny(**overrides) -> dict:
    start = WINDOW_START
    payload = published(start, WINDOW_END, battery_target_kwh=0.1, **overrides)
    return payload


def _pack(monkeypatch: pytest.MonkeyPatch, coordinator, soc_percent) -> None:
    """Give the coordinator a SoC reading and a plan whose limits convert it."""
    plan = SimpleNamespace(
        state=SimpleNamespace(
            limits=SimpleNamespace(
                energy_for_soc=lambda percent: percent / 100.0 * CAPACITY_KWH
            ),
            # Protection 20 % rounds to the device stop at 21 %.
            write_floor_energy_kwh=ROUNDED_FLOOR_KWH,
        )
    )
    monkeypatch.setattr(
        AlphaEmsCoordinator, "battery_plan", property(lambda self: plan)
    )
    monkeypatch.setattr(coordinator, "_read_soc_percent", lambda: soc_percent)


@pytest.mark.parametrize(
    ("soc_percent", "admitted"),
    [(40.0, True), (42.5, True), (60.0, False), (None, False)],
)
async def test_the_coordinator_derives_the_breach_for_a_tiny_buy(
    hass: HomeAssistant,
    setup_integration: MockConfigEntry,
    monkeypatch: pytest.MonkeyPatch,
    soc_percent: float | None,
    admitted: bool,
) -> None:
    coordinator = await stage_b_coordinator(hass, setup_integration)
    _pack(monkeypatch, coordinator, soc_percent)

    report_at(coordinator, ADMITTED, [_tiny()])

    assert (coordinator._carried is not None) is admitted
    expected = None if admitted else CARRY_REFUSED_BELOW_MINIMUM
    assert coordinator._carry_refusal == expected
    state = {40.0: "yes", 42.5: "yes", 60.0: "no", None: "unknown"}[soc_percent]
    assert coordinator._reserve_breach == state


async def test_a_compelled_tiny_buy_is_admitted_without_a_breach(
    hass: HomeAssistant,
    setup_integration: MockConfigEntry,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    coordinator = await stage_b_coordinator(hass, setup_integration)
    _pack(monkeypatch, coordinator, 60.0)

    report_at(coordinator, ADMITTED, [_tiny(compelled_kwh=0.05)])

    assert coordinator._carried is not None
    assert coordinator._carry_refusal is None


async def test_soc_between_protection_and_reserve_is_a_breach(
    hass: HomeAssistant,
    setup_integration: MockConfigEntry,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Capacity 10 kWh, protection 20 %, reserve 40 %: the target carries 4 kWh."""
    coordinator = await stage_b_coordinator(hass, setup_integration)
    _pack(monkeypatch, coordinator, 30.0)

    report_at(coordinator, ADMITTED, [_tiny(reserve_floor_kwh=4.0)])

    assert coordinator._reserve_breach == "yes"
    assert coordinator._carried is not None


async def test_soc_above_the_reserve_floor_is_no_breach(
    hass: HomeAssistant,
    setup_integration: MockConfigEntry,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    coordinator = await stage_b_coordinator(hass, setup_integration)
    _pack(monkeypatch, coordinator, 50.0)

    report_at(coordinator, ADMITTED, [_tiny(reserve_floor_kwh=4.0)])

    assert coordinator._reserve_breach == "no"
    assert coordinator._carry_refusal == CARRY_REFUSED_BELOW_MINIMUM


@pytest.mark.parametrize(("soc_percent", "breach"), [(21.0, "yes"), (22.0, "no")])
async def test_the_rounded_write_floor_bounds_the_breach_from_below(
    hass: HomeAssistant,
    setup_integration: MockConfigEntry,
    monkeypatch: pytest.MonkeyPatch,
    soc_percent: float,
    breach: str,
) -> None:
    """A target floor below the device stop (21 %) still counts the stop as breach."""
    coordinator = await stage_b_coordinator(hass, setup_integration)
    _pack(monkeypatch, coordinator, soc_percent)

    report_at(coordinator, ADMITTED, [_tiny(reserve_floor_kwh=0.0)])

    assert coordinator._reserve_breach == breach
