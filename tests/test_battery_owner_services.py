"""The take_over and release admin services drive the battery owner model."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from homeassistant.core import Context, HomeAssistant
from homeassistant.exceptions import ServiceValidationError, Unauthorized
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager.const import (
    BATTERY_OWNER_MAX_TAKEOVER_SECONDS,
    BATTERY_OWNER_MIN_TAKEOVER_SECONDS,
    DOMAIN,
    SERVICE_RELEASE,
    SERVICE_TAKE_OVER,
)

PACKAGE = Path(__file__).parent.parent / "custom_components" / "alpha_ems_manager"


async def _take_over(hass: HomeAssistant, **data) -> None:
    await hass.services.async_call(DOMAIN, SERVICE_TAKE_OVER, data, blocking=True)


async def test_take_over_sets_manual_with_an_expiry(
    hass: HomeAssistant, setup_integration
) -> None:
    owner = setup_integration.runtime_data.battery_owner
    now = hass.loop.time()
    await _take_over(hass, duration=600)
    assert owner.state == "manual"
    assert owner.manual_until == pytest.approx(now + 600, abs=5)


@pytest.mark.parametrize(
    "duration",
    [BATTERY_OWNER_MIN_TAKEOVER_SECONDS - 1, BATTERY_OWNER_MAX_TAKEOVER_SECONDS + 1],
)
async def test_out_of_range_duration_is_refused(
    hass: HomeAssistant, setup_integration, duration: float
) -> None:
    with pytest.raises(ServiceValidationError) as err:
        await _take_over(hass, duration=duration)
    assert err.value.translation_key == "takeover_duration_out_of_range"
    assert setup_integration.runtime_data.battery_owner.state == "automatic"


@pytest.mark.parametrize(
    "duration",
    [BATTERY_OWNER_MIN_TAKEOVER_SECONDS, BATTERY_OWNER_MAX_TAKEOVER_SECONDS],
)
async def test_duration_bounds_come_from_the_model_constants(
    hass: HomeAssistant, setup_integration, duration: float
) -> None:
    await _take_over(hass, duration=duration)
    assert setup_integration.runtime_data.battery_owner.state == "manual"


async def test_release_ends_a_takeover_early(
    hass: HomeAssistant, setup_integration
) -> None:
    owner = setup_integration.runtime_data.battery_owner
    await _take_over(hass, duration=600)
    await hass.services.async_call(DOMAIN, SERVICE_RELEASE, {}, blocking=True)
    assert owner.state == ("external" if owner.sources else "returning")
    assert owner.manual_until is None


async def test_unknown_entry_id_is_a_validation_error(
    hass: HomeAssistant, setup_integration
) -> None:
    with pytest.raises(ServiceValidationError) as err:
        await _take_over(hass, duration=600, entry_id="does-not-exist")
    assert err.value.translation_key == "entry_not_found"


async def test_omitted_entry_id_with_two_entries_is_refused(
    hass: HomeAssistant, setup_integration, config_data
) -> None:
    second = MockConfigEntry(
        domain=DOMAIN,
        title="Alpha EMS 2",
        data=config_data,
        options={},
        version=setup_integration.version,
    )
    second.add_to_hass(hass)
    assert await hass.config_entries.async_setup(second.entry_id)
    await hass.async_block_till_done()
    with pytest.raises(ServiceValidationError) as err:
        await _take_over(hass, duration=600)
    assert err.value.translation_key == "entry_required"
    await _take_over(hass, duration=600, entry_id=second.entry_id)
    assert second.runtime_data.battery_owner.state == "manual"
    assert setup_integration.runtime_data.battery_owner.state == "automatic"


async def test_non_admin_user_is_refused(
    hass: HomeAssistant, setup_integration, hass_read_only_user
) -> None:
    with pytest.raises(Unauthorized):
        await hass.services.async_call(
            DOMAIN,
            SERVICE_TAKE_OVER,
            {"duration": 600},
            blocking=True,
            context=Context(user_id=hass_read_only_user.id),
        )
    assert setup_integration.runtime_data.battery_owner.state == "automatic"


async def test_services_survive_until_the_last_entry_unloads(
    hass: HomeAssistant, setup_integration, config_data
) -> None:
    second = MockConfigEntry(
        domain=DOMAIN,
        title="Alpha EMS 2",
        data=config_data,
        options={},
        version=setup_integration.version,
    )
    second.add_to_hass(hass)
    assert await hass.config_entries.async_setup(second.entry_id)
    await hass.async_block_till_done()

    assert await hass.config_entries.async_unload(setup_integration.entry_id)
    await hass.async_block_till_done()
    assert hass.services.has_service(DOMAIN, SERVICE_TAKE_OVER)
    assert hass.services.has_service(DOMAIN, SERVICE_RELEASE)

    assert await hass.config_entries.async_unload(second.entry_id)
    await hass.async_block_till_done()
    assert not hass.services.has_service(DOMAIN, SERVICE_TAKE_OVER)
    assert not hass.services.has_service(DOMAIN, SERVICE_RELEASE)


async def test_unloaded_entry_is_not_loaded_error(
    hass: HomeAssistant, setup_integration
) -> None:
    entry_id = setup_integration.entry_id
    second = MockConfigEntry(domain=DOMAIN, data={}, title="x")
    second.add_to_hass(hass)
    with pytest.raises(ServiceValidationError) as err:
        await _take_over(hass, duration=600, entry_id=second.entry_id)
    assert err.value.translation_key == "entry_not_loaded"
    assert entry_id


def test_every_raised_translation_key_exists_in_both_languages() -> None:
    source = (PACKAGE / "services.py").read_text()
    import re

    keys = set(re.findall(r'(?:_error\(|translation_key=)\s*"([a-z_]+)"', source))
    assert {
        "takeover_duration_out_of_range",
        "entry_not_found",
        "entry_not_loaded",
        "entry_required",
    } <= keys
    for lang in ("en", "nl"):
        exceptions = json.loads(
            (PACKAGE / "translations" / f"{lang}.json").read_text()
        )["exceptions"]
        assert keys <= set(exceptions), lang
