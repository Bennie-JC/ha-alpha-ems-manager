"""Every resting cleanup keeps the dispatch cutoff while the plan loads (#2113).

Synthetic values only. After an HA restart the plan data is not computed yet,
so there is no known reserve. A resting cleanup in that window must not lower
the active dispatch cutoff: it writes max(dispatch cutoff register, read-back
inverter cutoff). One scenario per call site, each driven through the real
refresh, so reverting one site to the plain read-back turns its own test red:

* the Off reset (``_off_report``);
* the reset branch of the control report (a restart over our own dispatch).

The stop and abort sites are covered in ``test_floor_hold_restart_plan_floor.py``.
"""

from __future__ import annotations

import pytest
from homeassistant.core import HomeAssistant

from custom_components.alpha_ems_manager.alphaess_device import (
    DISPATCH_CUTOFF_SOC,
    NUMBER_DISCHARGE_CUTOFF_SOC,
)
from custom_components.alpha_ems_manager.const import CONTROL_MODE_OFF
from tests.tariff_fixtures import confirmed_tariffs  # noqa: F401

from .test_beta24_live_charge import LiveSurface, owned_live_charge, step_once

pytestmark = pytest.mark.usefixtures("control_surface", "confirmed_tariffs")

READBACK = 10.0


@pytest.fixture
def live_surface(hass: HomeAssistant, control_surface: None) -> LiveSurface:
    """Return a control surface that responds to writes."""
    return LiveSurface(hass)


async def _owned_dispatch_while_the_plan_loads(hass, config_data, frank, surface):
    """An owned running dispatch, the inverter cutoff read back, no plan yet."""
    coordinator = await owned_live_charge(hass, config_data, frank, surface)
    hass.states.async_set(
        NUMBER_DISCHARGE_CUTOFF_SOC, str(READBACK), {"unit_of_measurement": "%"}
    )
    active_cutoff = float(hass.states.get(DISPATCH_CUTOFF_SOC).state)
    # The premise: the active dispatch cutoff is above the read-back, so a
    # cleanup at the read-back would lower it.
    assert active_cutoff > READBACK
    # After a restart the plan is not computed yet: no ``battery_plan``.
    coordinator.data = {
        key: value
        for key, value in (coordinator.data or {}).items()
        if key != "battery_plan"
    }
    assert not coordinator._plan_known()
    surface.calls.clear()
    return coordinator, active_cutoff


def _written_cutoffs(surface) -> list[float]:
    return [
        float(call.data["value"])
        for call in surface.calls
        if call.data.get("entity_id") == DISPATCH_CUTOFF_SOC
    ]


async def test_the_off_reset_never_lowers_the_cutoff_while_the_plan_loads(
    hass, config_data, source_entities, frank, live_surface
) -> None:
    from .test_control_modes import set_mode

    _, active_cutoff = await _owned_dispatch_while_the_plan_loads(
        hass, config_data, frank, live_surface
    )
    await set_mode(hass, CONTROL_MODE_OFF)
    written = _written_cutoffs(live_surface)
    assert written, "the Off reset wrote no cleanup"
    assert min(written) >= max(active_cutoff, READBACK)


async def test_the_restart_reset_never_lowers_the_cutoff_while_the_plan_loads(
    hass, config_data, source_entities, frank, live_surface
) -> None:
    coordinator, active_cutoff = await _owned_dispatch_while_the_plan_loads(
        hass, config_data, frank, live_surface
    )
    # A restart over our own live dispatch: the quarter's progress did not
    # survive the process, which is a reset condition of its own.
    coordinator._quarter_progress_unknown = True
    await step_once(hass, coordinator, live_surface, hour=10, minute=45)
    written = _written_cutoffs(live_surface)
    assert written, "the reset wrote no cleanup"
    assert min(written) >= max(active_cutoff, READBACK)
