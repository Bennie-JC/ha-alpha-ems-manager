"""The default wizard profile provider is real discovery, never the stub."""

from __future__ import annotations

from unittest.mock import patch

from homeassistant.config_entries import SOURCE_USER
from homeassistant.core import HomeAssistant

from custom_components.alpha_ems_manager import setup_profile
from custom_components.alpha_ems_manager.const import DOMAIN
from custom_components.alpha_ems_manager.ems.discovery.classify import run_classifiers
from custom_components.alpha_ems_manager.ems.discovery.reader import (
    async_read_snapshot,
    read_snapshot,
)
from custom_components.alpha_ems_manager.option_suggestions import (
    detected_source_entities,
)
from custom_components.alpha_ems_manager.setup_profile import (
    DISCOVERY_SOURCE,
    STUB_SOURCE,
    discovery_profile,
    get_profile,
    set_profile_provider,
)
from tests.ems.discovery.scenarios import ALL_SCENARIOS

READER = "custom_components.alpha_ems_manager.ems.discovery.reader.read_snapshot"


def test_default_provider_is_discovery_after_reset() -> None:
    set_profile_provider(None)
    assert setup_profile._provider is discovery_profile


async def test_empty_registry_gives_empty_profile(hass: HomeAssistant) -> None:
    set_profile_provider(None)
    profile = get_profile(hass)
    assert profile.items == ()
    assert profile.categories() == ()


async def test_snapshot_sync_and_async_agree(hass: HomeAssistant) -> None:
    hass.states.async_set("sensor.x", "1")
    assert read_snapshot(hass) == await async_read_snapshot(hass)


def test_battery_and_grid_meter_become_discovery_items(hass: HomeAssistant) -> None:
    set_profile_provider(None)
    snapshot = ALL_SCENARIOS["no_pv"]().snapshot
    with patch(READER, return_value=snapshot):
        profile = get_profile(hass)
    assert "battery" in profile.categories()
    assert "grid" in profile.categories()
    assert profile.items
    assert {i.source for i in profile.items} == {DISCOVERY_SOURCE}
    assert STUB_SOURCE not in {i.source for i in profile.items}
    assert "solar" not in profile.categories()


def test_full_scenario_populates_every_found_category(hass: HomeAssistant) -> None:
    snapshot = ALL_SCENARIOS["full"]().snapshot
    found = run_classifiers(snapshot)
    with patch(READER, return_value=snapshot):
        profile = discovery_profile(hass)
    assert found.ups and found.climate
    assert {"grid", "solar", "battery", "ev", "heating", "outage"} <= set(
        profile.categories()
    )


def test_discovery_error_gives_empty_profile(hass: HomeAssistant) -> None:
    with patch(READER, side_effect=RuntimeError("boom")):
        assert discovery_profile(hass).items == ()


async def test_empty_discovery_skips_detected_step(hass: HomeAssistant) -> None:
    set_profile_provider(None)
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["step_id"] != "detected"


async def test_snapshot_profile_is_the_discovery_type(hass: HomeAssistant) -> None:
    from custom_components.alpha_ems_manager.ems.discovery.profile import (
        InstallationProfile as DiscoveryProfile,
    )

    profile = await setup_profile.async_discovery_snapshot_profile(hass)
    assert isinstance(profile, DiscoveryProfile)


async def test_snapshot_profile_from_a_synthetic_snapshot(
    hass: HomeAssistant,
) -> None:
    snapshot = ALL_SCENARIOS["full"]().snapshot
    with patch(
        "custom_components.alpha_ems_manager.ems.discovery.reader.async_read_snapshot",
        return_value=snapshot,
    ):
        profile = await setup_profile.async_discovery_snapshot_profile(hass)
    assert profile == run_classifiers(snapshot)
    assert profile.batteries


async def test_snapshot_profile_discovery_error_gives_empty_profile(
    hass: HomeAssistant,
) -> None:
    from custom_components.alpha_ems_manager.ems.discovery.profile import (
        InstallationProfile as DiscoveryProfile,
    )

    with patch(
        "custom_components.alpha_ems_manager.ems.discovery.reader.async_read_snapshot",
        side_effect=RuntimeError("boom"),
    ):
        profile = await setup_profile.async_discovery_snapshot_profile(hass)
    assert profile == DiscoveryProfile()


def test_full_scenario_carries_detected_sources(hass: HomeAssistant) -> None:
    snapshot = ALL_SCENARIOS["full"]().snapshot
    expected = detected_source_entities(run_classifiers(snapshot))
    assert expected
    with patch(READER, return_value=snapshot):
        profile = discovery_profile(hass)
    assert dict(profile.sources) == expected


def test_discovery_error_gives_no_sources(hass: HomeAssistant) -> None:
    with patch(READER, side_effect=RuntimeError("boom")):
        assert discovery_profile(hass).sources == ()


async def test_snapshot_profile_fills_history_days_for_price_sources(
    hass: HomeAssistant,
) -> None:
    from custom_components.alpha_ems_manager.ems.discovery.profile import (
        InstallationProfile as DiscoveryProfile,
    )
    from custom_components.alpha_ems_manager.ems.discovery.profile import (
        PriceSourceInfo,
    )

    base = DiscoveryProfile(price_sources=(PriceSourceInfo(ref="sensor.price"),))
    samples = [(k * 300.0, float(k % 7)) for k in range(288)]
    seen: dict[str, object] = {}

    async def fake_read(_hass, ids):
        seen["ids"] = list(ids)
        return {"sensor.price": ("EUR/kWh", samples)}

    class _Now:
        @staticmethod
        def utcnow():
            from datetime import UTC, datetime

            return datetime.fromtimestamp(288 * 300.0, UTC)

    with (
        patch(
            "custom_components.alpha_ems_manager.ems.discovery.reader.async_read_snapshot",
            return_value=object(),
        ),
        patch(
            "custom_components.alpha_ems_manager.ems.discovery.classify.run_classifiers",
            return_value=base,
        ),
        patch(
            "custom_components.alpha_ems_manager.option_suggestions.async_read_history",
            fake_read,
        ),
        patch("homeassistant.util.dt.utcnow", _Now.utcnow),
    ):
        days = await setup_profile._async_history_days(hass, base)
    assert seen["ids"] == ["sensor.price"]
    assert days == {"sensor.price": 1}


async def test_history_failure_gives_no_days(hass: HomeAssistant) -> None:
    from custom_components.alpha_ems_manager.ems.discovery.profile import (
        InstallationProfile as DiscoveryProfile,
    )
    from custom_components.alpha_ems_manager.ems.discovery.profile import (
        PriceSourceInfo,
    )

    base = DiscoveryProfile(price_sources=(PriceSourceInfo(ref="sensor.price"),))
    with patch(
        "custom_components.alpha_ems_manager.option_suggestions.async_read_history",
        side_effect=RuntimeError("boom"),
    ):
        assert await setup_profile._async_history_days(hass, base) == {}
