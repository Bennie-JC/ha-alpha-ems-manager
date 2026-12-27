"""Fixtures of the year-boundary e2e harness (new code; shared fixtures untouched)."""

from __future__ import annotations

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager.const import (
    CONF_ALLOW_GRID_CHARGING,
    CONF_CONTROL_MODE,
    CONF_MIN_CHARGE_NET_BENEFIT_EUR,
    CONF_PERMIT_BATTERY,
    CONF_SOLCAST_ENTRY_ID,
    CONF_USE_PV_FORECAST,
    CONTROL_MODE_ACTIVE,
)
from tests.conftest import TEST_TIMEZONE
from tests.fakes import FakeAlphaEss
from tests.tariff_fixtures import confirmed_tariffs  # noqa: F401

from . import harness as h

#: Start SoC (%) of the fake inverter: low enough that the planner buys at night.
START_SOC = 15.0
#: The public day-ahead spread is scaled so grid charging pays after losses
#: (documented in the smoke test); a run that wants the raw prices passes 1.0.
PRICE_SCALE = 4.0


@pytest.fixture
async def build_harness(
    hass: HomeAssistant,
    freezer,
    supplier_price_path,
    confirmed_tariffs,  # noqa: F811
    mock_config_entry: MockConfigEntry,
    solcast_config_entry: MockConfigEntry,
    source_entities,
    frank,
):
    """Factory: the integration set up at 31-12-2026 00:00 Amsterdam, with fakes.

    The prices come through ``FakeFrank``, PV through a Solcast fake serving the
    profile, the battery through ``FakeAlphaEss``. Tariffs are confirmed through the
    shared ``confirmed_tariffs`` fixture: the tariff gate is not under test here.
    ``env`` is passed to :func:`harness.load_profile` (``None``: the process env).
    ``start`` sets the harness clock; ``profile`` replaces the loaded profile (the
    env is then not read). A second ``build`` in the same test unloads the first
    entry and sets the integration up again on a fresh config entry (own stores),
    so two independent runs can start on different dates; the clock only moves
    forward, so the second ``start`` must be later than the first run's end.
    """
    built: list[h.YearBoundaryHarness] = []
    base_data = dict(mock_config_entry.data)

    async def build(
        env=None, *, start=h.START, profile=None, **options
    ) -> h.YearBoundaryHarness:
        entry = mock_config_entry
        if built:
            previous = built[-1]
            assert start >= previous.now, "the clock only moves forward"
            assert await hass.config_entries.async_unload(previous.entry.entry_id)
            await hass.async_block_till_done()
            entry = MockConfigEntry(
                domain=mock_config_entry.domain,
                title=mock_config_entry.title,
                data=dict(base_data),
                options={},
                version=mock_config_entry.version,
            )
        await hass.config.async_set_time_zone(TEST_TIMEZONE)
        freezer.move_to(start)
        if profile is None:
            profile, private = h.load_profile(env)
        else:
            private = False
        solcast_config_entry.mock_state(hass, ConfigEntryState.LOADED)
        solcast = h.ProfileSolcast(
            lambda moment: profile["pv_kwh"].get(moment.astimezone(h.UTC), 0.0) * 4.0
        )
        solcast.register(hass)
        inverter = FakeAlphaEss(hass)
        inverter.soc = START_SOC

        entry.add_to_hass(hass)
        hass.config_entries.async_update_entry(
            entry,
            data={
                **base_data,
                CONF_USE_PV_FORECAST: True,
                CONF_SOLCAST_ENTRY_ID: solcast_config_entry.entry_id,
            },
            options={
                CONF_CONTROL_MODE: CONTROL_MODE_ACTIVE,
                CONF_PERMIT_BATTERY: True,
                CONF_ALLOW_GRID_CHARGING: True,
                CONF_MIN_CHARGE_NET_BENEFIT_EUR: 0.0,
            },
        )
        options.setdefault("price_scale", PRICE_SCALE)
        rig = h.YearBoundaryHarness(
            hass,
            freezer,
            entry,
            frank,
            inverter,
            profile,
            private=private,
            start=start,
            **options,
        )
        rig.publish_all()
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        rig.seed_history()
        built.append(rig)
        return rig

    return build


@pytest.fixture
async def harness(build_harness) -> h.YearBoundaryHarness:
    """The harness on the committed inputs (``EMS_E2E_PRIVATE_DIR`` ignored)."""
    return await build_harness(env={})
