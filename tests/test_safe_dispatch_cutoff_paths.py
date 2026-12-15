"""Start, holding and sustaining run through the real refresh with the cutoff.

Synthetic cutoffs (12, 20). The cutoff entity is the one the control surface
publishes; a known value raises every planned dispatch cutoff to at least that
value, and an entity that is present but unreadable (the restart window) makes
the branch write no cutoff and record ``no_readback`` with its branch name.
"""

from __future__ import annotations

from dataclasses import replace

import pytest
from homeassistant.core import HomeAssistant

from custom_components.alpha_ems_manager import coordinator as coord_mod
from custom_components.alpha_ems_manager.alphaess_device import (
    DISPATCH_CUTOFF_SOC,
    DISPATCH_DURATION,
    DISPATCH_ENABLE,
    NUMBER_DISCHARGE_CUTOFF_SOC,
)
from tests.tariff_fixtures import confirmed_tariffs  # noqa: F401

from .beta36_trace import step_clock
from .test_beta24_live_charge import LiveSurface, step_once
from .test_beta36_lifecycle import start_the_charge_campaign

pytestmark = pytest.mark.usefixtures("control_surface", "confirmed_tariffs")

# The three emergency-reserve states reach the dispatch as the plan floor: off
# and on-not-raised leave the protection floor, on-raised lifts it.
FLOORS = [
    pytest.param(4, id="off"),
    pytest.param(4, id="on-not-raised"),
    pytest.param(30, id="on-raised"),
]


@pytest.fixture
def live_surface(hass, control_surface) -> LiveSurface:
    return LiveSurface(hass)


def _publish_cutoff(hass: HomeAssistant, state: str) -> None:
    hass.states.async_set(
        NUMBER_DISCHARGE_CUTOFF_SOC, state, {"unit_of_measurement": "%"}
    )


def _force(monkeypatch, *, floor: int, holds: bool = False) -> None:
    """Make every built command carry ``floor`` (and optionally rest at zero)."""
    real = coord_mod.build_command

    def build(intent):
        command = real(intent)
        if command is None:
            return None
        changes = {"cutoff_soc_percent": floor}
        if holds:
            changes.update(power_kw=0.0, holds_at_zero=True)
        return replace(command, **changes)

    monkeypatch.setattr(coord_mod, "build_command", build)
    if holds:
        real_intent = coord_mod.quarter_intent_for

        def intent_for(quarter, **kwargs):
            kwargs.update(battery_power_kw=0.0, holds_at_zero=True)
            return real_intent(quarter, **kwargs)

        monkeypatch.setattr(coord_mod, "quarter_intent_for", intent_for)


def _record(hass: HomeAssistant) -> list[dict]:
    """Record every service call from now on (survives surface resets)."""
    seen: list[dict] = []

    def on_call(event) -> None:
        seen.append({"service": event.data["service"], **event.data["service_data"]})

    hass.bus.async_listen("call_service", on_call)
    return seen


def _cutoffs(seen: list[dict]) -> list[float]:
    return [
        float(c["value"]) for c in seen if c.get("entity_id") == DISPATCH_CUTOFF_SOC
    ]


def _branches(coord) -> list[str]:
    return [
        e["branch"] for e in coord._control_events if e.get("state") == "no_readback"
    ]


@pytest.mark.parametrize("known", [12, 20])
async def test_start_writes_a_cutoff_at_or_above_the_known_cutoff(
    hass, config_data, source_entities, frank, live_surface, monkeypatch, known
) -> None:
    _publish_cutoff(hass, str(known))
    seen = _record(hass)
    coord = await start_the_charge_campaign(
        hass, config_data, frank, live_surface, monkeypatch
    )
    cutoffs = _cutoffs(seen)
    assert cutoffs, "the start must have written a cutoff"
    assert all(v >= known for v in cutoffs), cutoffs
    assert _branches(coord) == []


@pytest.mark.parametrize("branch", ["sustaining", "holding"])
@pytest.mark.parametrize("floor", FLOORS)
@pytest.mark.parametrize("known", [12, 20])
async def test_running_branches_never_plan_below_the_known_cutoff(
    hass,
    config_data,
    source_entities,
    frank,
    live_surface,
    monkeypatch,
    branch,
    floor,
    known,
) -> None:
    _publish_cutoff(hass, str(known))
    seen = _record(hass)
    coord = await start_the_charge_campaign(
        hass, config_data, frank, live_surface, monkeypatch
    )
    seen.clear()
    # The planned cutoff is the plan floor (4 or 30): without the guard the
    # write would be below the known cutoff whenever floor < known.
    _force(monkeypatch, floor=floor, holds=branch == "holding")
    await step_once(hass, coord, live_surface, **step_clock(0))
    cutoffs = _cutoffs(seen)
    assert cutoffs, f"the {branch} branch must re-assert the cutoff"
    assert all(v >= known for v in cutoffs), cutoffs
    assert max(cutoffs) == max(floor, known)
    assert DISPATCH_DURATION in [c.get("entity_id") for c in seen]
    assert _branches(coord) == []


@pytest.mark.parametrize("state", ["unavailable", "unknown"])
async def test_a_pending_readback_arms_nothing_at_start(
    hass, config_data, source_entities, frank, live_surface, monkeypatch, state
) -> None:
    seen = _record(hass)
    _publish_cutoff(hass, state)
    _force(monkeypatch, floor=4)
    coord = object.__new__(coord_mod.AlphaEmsCoordinator)  # noqa: F841
    from .test_beta24_live_charge import live_coordinator

    coordinator = await live_coordinator(hass, config_data)
    from .beta36_trace import charging_site, publishing
    from .forecast_helpers import NORMAL as NORMAL_DAY
    from .forecast_helpers import history_before, seed
    from .frank_capture import synthetic_day
    from .test_beta24_live_charge import charge_now_price
    from .test_economic_published import allow_trading

    seed(coordinator, history_before(NORMAL_DAY))
    frank.publish(
        today=synthetic_day(NORMAL_DAY, price_at=charge_now_price), tomorrow=None
    )
    allow_trading(coordinator, allow_grid_charging=True, allow_battery_export=True)
    publishing(coordinator, monkeypatch)
    charging_site(hass)
    seen.clear()
    await step_once(hass, coordinator, live_surface, **step_clock(0))
    written = [c.get("entity_id") for c in seen]
    assert DISPATCH_ENABLE not in written
    assert _cutoffs(seen) == []
    assert "start" in _branches(coordinator)


@pytest.mark.parametrize("branch", ["sustaining", "holding"])
async def test_a_pending_readback_writes_no_cutoff_in_a_running_run(
    hass, config_data, source_entities, frank, live_surface, monkeypatch, branch
) -> None:
    _publish_cutoff(hass, "12")
    seen = _record(hass)
    coord = await start_the_charge_campaign(
        hass, config_data, frank, live_surface, monkeypatch
    )
    _publish_cutoff(hass, "unavailable")
    coord.store.last_inverter_cutoff_percent = None
    _force(monkeypatch, floor=4, holds=branch == "holding")
    seen.clear()
    await step_once(hass, coord, live_surface, **step_clock(0))
    assert _cutoffs(seen) == []
    assert branch in _branches(coord)
    # The re-arm of the dead-man is still sent: only the cutoff is withheld.
    assert DISPATCH_DURATION in [c.get("entity_id") for c in seen]
