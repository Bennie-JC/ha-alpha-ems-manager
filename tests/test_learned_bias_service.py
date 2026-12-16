"""The reset_learned_bias admin service: clears the chosen quantity, admin only."""

from __future__ import annotations

import inspect
from datetime import date

import pytest
from homeassistant.core import Context, HomeAssistant
from homeassistant.exceptions import Unauthorized
from voluptuous import Invalid

from custom_components.alpha_ems_manager import services
from custom_components.alpha_ems_manager.const import (
    DOMAIN,
    SERVICE_RESET_LEARNED_BIAS,
)
from custom_components.alpha_ems_manager.ems.forecast.error_trend import BiasCorrection


def _prime(coordinator) -> None:
    for q in ("load", "pv"):
        coordinator.bias_correction.items[q] = BiasCorrection(
            factor=0.95, evidence_days=9, evidence_day=date.today().isoformat()
        )


async def _reset(hass: HomeAssistant, **data) -> None:
    await hass.services.async_call(
        DOMAIN, SERVICE_RESET_LEARNED_BIAS, data, blocking=True
    )


@pytest.mark.parametrize(
    ("quantity", "cleared"),
    [("load", {"load"}), ("pv", {"pv"}), ("all", {"load", "pv"})],
)
async def test_reset_clears_only_the_chosen_quantity(
    hass: HomeAssistant, setup_integration, quantity, cleared
) -> None:
    coordinator = setup_integration.runtime_data
    _prime(coordinator)
    await _reset(hass, quantity=quantity)
    for q in ("load", "pv"):
        expected = BiasCorrection() if q in cleared else None
        got = coordinator.bias_correction.items[q]
        assert (got == expected) if expected else got.factor == 0.95
    stored = coordinator.runtime_store.get("bias_correction")
    assert (stored["load"]["factor"] == 1.0) == ("load" in cleared)


async def test_unknown_quantity_is_refused(
    hass: HomeAssistant, setup_integration
) -> None:
    with pytest.raises(Invalid):
        await _reset(hass, quantity="cop")


async def test_service_is_admin_only(
    hass: HomeAssistant, setup_integration, hass_read_only_user
) -> None:
    user = hass_read_only_user
    with pytest.raises(Unauthorized):
        await hass.services.async_call(
            DOMAIN,
            SERVICE_RESET_LEARNED_BIAS,
            {"quantity": "all"},
            blocking=True,
            context=Context(user_id=user.id),
        )


async def test_service_is_removed_on_unload(
    hass: HomeAssistant, setup_integration
) -> None:
    assert hass.services.has_service(DOMAIN, SERVICE_RESET_LEARNED_BIAS)
    services.async_unregister_services(hass)
    assert not hass.services.has_service(DOMAIN, SERVICE_RESET_LEARNED_BIAS)


def test_service_calls_no_other_service() -> None:
    source = inspect.getsource(services._async_reset_learned_bias)
    assert "async_call" not in source
