"""The outage_priority_override admin service: bounded, in memory, guarded."""

from __future__ import annotations

from unittest.mock import patch

import pytest
import voluptuous as vol
from homeassistant.core import Context, HomeAssistant
from homeassistant.exceptions import ServiceValidationError, Unauthorized

from custom_components.alpha_ems_manager import services
from custom_components.alpha_ems_manager.const import (
    DOMAIN,
    SERVICE_OUTAGE_PRIORITY_OVERRIDE,
)
from custom_components.alpha_ems_manager.ems.outage.const import (
    ACTION_OFF,
    PRIORITY_P0,
    PRIORITY_P2,
    PRIORITY_P3,
)
from custom_components.alpha_ems_manager.ems.outage.override import PriorityOverrides
from custom_components.alpha_ems_manager.ems.outage.policy_schema import (
    KIND_DEVICE,
    OutagePolicy,
    TargetPolicy,
)
from custom_components.alpha_ems_manager.ems.outage.resolver import ResolvedDevice

DEVICE = "dev_a"
PROTECTED = "dev_protected"
POLICY = OutagePolicy(
    targets=(
        TargetPolicy(DEVICE, KIND_DEVICE, PRIORITY_P2, frozenset({ACTION_OFF})),
        TargetPolicy(
            PROTECTED, KIND_DEVICE, PRIORITY_P2, frozenset({ACTION_OFF}), True
        ),
    )
)


async def _call(hass: HomeAssistant, **data) -> None:
    data.setdefault("priority", PRIORITY_P3)
    data.setdefault("duration", 600)
    with patch.object(services.OutageConfigStore, "async_load", return_value=POLICY):
        await hass.services.async_call(
            DOMAIN, SERVICE_OUTAGE_PRIORITY_OVERRIDE, data, blocking=True
        )


def _overrides(entry) -> PriorityOverrides:
    return entry.runtime_data.outage_priority_overrides


async def test_override_is_stored_with_an_expiry(
    hass: HomeAssistant, setup_integration
) -> None:
    now = hass.loop.time()
    await _call(hass, device_id=DEVICE)
    item = _overrides(setup_integration).active(now)[DEVICE]
    assert item.priority == PRIORITY_P3
    assert item.expires_at == pytest.approx(now + 600, abs=5)


async def test_override_expires_after_the_given_time(
    hass: HomeAssistant, setup_integration
) -> None:
    now = hass.loop.time()
    await _call(hass, device_id=DEVICE)
    overrides = _overrides(setup_integration)
    base = {DEVICE: ResolvedDevice(PRIORITY_P2, frozenset({ACTION_OFF}))}
    assert overrides.apply(base, now + 100)[DEVICE].priority == PRIORITY_P3
    assert overrides.apply(base, now + 700)[DEVICE].priority == PRIORITY_P2
    assert overrides.active(now + 700) == {}


async def test_protected_device_is_refused(
    hass: HomeAssistant, setup_integration
) -> None:
    with pytest.raises(ServiceValidationError) as err:
        await _call(hass, device_id=PROTECTED)
    assert err.value.translation_key == "override_device_protected"
    assert (
        getattr(setup_integration.runtime_data, "outage_priority_overrides", None)
        is None
    )


async def test_extra_protected_category_option_is_not_bypassed(
    hass: HomeAssistant, setup_integration
) -> None:
    # Options may extend the protected set; the service must not drop it.
    with (
        patch.object(services, "is_protected", return_value=True),
        pytest.raises(ServiceValidationError) as err,
    ):
        await _call(hass, device_id=DEVICE)
    assert err.value.translation_key == "override_device_protected"


async def test_unselected_device_is_refused(
    hass: HomeAssistant, setup_integration
) -> None:
    with pytest.raises(ServiceValidationError) as err:
        await _call(hass, device_id="unknown")
    assert err.value.translation_key == "override_device_not_selected"


@pytest.mark.parametrize("duration", [59, 86401])
async def test_duration_out_of_range_is_refused(
    hass: HomeAssistant, setup_integration, duration: float
) -> None:
    with pytest.raises(ServiceValidationError) as err:
        await _call(hass, device_id=DEVICE, duration=duration)
    assert err.value.translation_key == "override_duration_out_of_range"


async def test_unknown_priority_is_refused(
    hass: HomeAssistant, setup_integration
) -> None:
    with pytest.raises(vol.Invalid):
        await _call(hass, device_id=DEVICE, priority="p9")


async def test_p0_override_never_allows_off() -> None:
    overrides = PriorityOverrides()
    overrides.set(DEVICE, PRIORITY_P0, 0.0, 600)
    base = {DEVICE: ResolvedDevice(PRIORITY_P2, frozenset({ACTION_OFF}))}
    result = overrides.apply(base, 1.0)[DEVICE]
    assert result.priority == PRIORITY_P0
    assert ACTION_OFF not in result.allowed_actions


async def test_service_needs_admin_rights(
    hass: HomeAssistant, setup_integration, hass_read_only_user
) -> None:
    with pytest.raises(Unauthorized):
        await hass.services.async_call(
            DOMAIN,
            SERVICE_OUTAGE_PRIORITY_OVERRIDE,
            {"device_id": DEVICE, "priority": PRIORITY_P3, "duration": 600},
            blocking=True,
            context=Context(user_id=hass_read_only_user.id),
        )


async def test_service_makes_no_actuator_call() -> None:
    import inspect

    source = inspect.getsource(services._async_outage_priority_override)
    assert "async_call" not in source
    assert "ApprovedAction" not in source
