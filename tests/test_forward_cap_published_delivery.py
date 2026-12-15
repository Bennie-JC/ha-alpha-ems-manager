"""The forward cap publishes the delivery it binds on, not its build default.

Synthetic values only. ``delivered_since_forward_kwh`` is the forward cap's
accumulator: objective battery energy delivered since the latest affirming
publication's boundary. The cap itself is measured through ``_forward_now``, but
the diagnostics published the stored cap, which still carries the ``0.0`` it was
built with -- so the field read 0.0 while the run delivered (#2113).

It stays ``None`` when no forward cap is in force: it measures from a
publication boundary, not from the start of a run, so a quarter-authority run or
an ended run has no figure for it.
"""

from __future__ import annotations

import pytest
from homeassistant.core import HomeAssistant

from tests.tariff_fixtures import confirmed_tariffs  # noqa: F401

from .test_beta24_live_charge import LiveSurface, owned_live_charge

pytestmark = pytest.mark.usefixtures("control_surface", "confirmed_tariffs")

#: A synthetic objective delivered in the quarter that opens at the boundary.
DELIVERED_KWH = 0.4


@pytest.fixture
def live_surface(hass: HomeAssistant, control_surface: None) -> LiveSurface:
    """Return a control surface that responds to writes."""
    return LiveSurface(hass)


async def test_the_published_delivery_is_the_measured_one(
    hass: HomeAssistant,
    config_data: dict,
    source_entities: None,
    frank,
    live_surface: LiveSurface,
) -> None:
    """Red on main: the block published the stored cap's 0.0."""
    coordinator = await owned_live_charge(hass, config_data, frank, live_surface)
    forward = coordinator._forward
    assert forward is not None
    assert forward.delivered_since_kwh == 0.0  # as built
    # The quarter that opens at the boundary has been recorded with delivery.
    coordinator._completed_quarters.append(
        {
            "quarter_start": forward.forward_from.isoformat(),
            "objective_battery_kwh": DELIVERED_KWH,
            "realized_battery_kwh": DELIVERED_KWH,
        }
    )
    measured = coordinator._forward_now().delivered_since_kwh
    assert measured == pytest.approx(DELIVERED_KWH)

    block = coordinator._authorisation_block()

    assert block["delivered_since_forward_kwh"] == pytest.approx(measured)
    assert block["forward_from"] == forward.forward_from.isoformat()
    assert block["forward_authorised_kwh"] == pytest.approx(forward.authorised_kwh)
    # Publishing is read-only: the stored cap is not rewritten.
    assert coordinator._forward is forward


async def test_without_a_forward_cap_the_delivery_is_none(
    hass: HomeAssistant,
    config_data: dict,
    source_entities: None,
    frank,
    live_surface: LiveSurface,
) -> None:
    """No cap in force: nothing is measured from a boundary, so ``None``."""
    coordinator = await owned_live_charge(hass, config_data, frank, live_surface)
    coordinator._forward = None

    block = coordinator._authorisation_block()

    assert block["delivered_since_forward_kwh"] is None
    assert block["forward_authorised_kwh"] is None
    assert block["forward_from"] is None
