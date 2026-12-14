"""Learned stores survive migration, setup and a restart of a beta.63/64 install.

The seeds come from ``tests/fixtures/learned_seed.py``. After the config entry is
migrated to 2.9, set up with every cleanup active and reloaded, each seeded key
path must still be present with an equal value. Whole documents are NOT
compared: setup may legitimately add fields (``LearnedState.to_dict`` adds a
``version``, a store may add bookkeeping), and that must not fail the test. What
must never happen is that a seeded key disappears or changes.
"""

from __future__ import annotations

import logging
import re
from typing import Any

import pytest
from homeassistant.core import HomeAssistant

from custom_components.alpha_ems_manager import async_migrate_entry
from custom_components.alpha_ems_manager.const import (
    CONF_EMERGENCY_RESERVE_ENABLED,
    CONF_EMERGENCY_RESERVE_OVERRIDE_PERCENT,
    CONFIG_ENTRY_MINOR_VERSION,
    DOMAIN,
)

from . import upgrade_fixtures as uf
from .fixtures import learned_seed

#: The three emergency-reserve states (lesson 7f243f0f): off; on with a floor
#: below the manual minimum (not raised); on with a high floor (raised).
RESERVE_STATES = {
    "off": {CONF_EMERGENCY_RESERVE_ENABLED: False},
    "on_not_raised": {
        CONF_EMERGENCY_RESERVE_ENABLED: True,
        CONF_EMERGENCY_RESERVE_OVERRIDE_PERCENT: 1,
    },
    "on_raised": {
        CONF_EMERGENCY_RESERVE_ENABLED: True,
        CONF_EMERGENCY_RESERVE_OVERRIDE_PERCENT: 90,
    },
}


@pytest.fixture(autouse=True)
def _inside_seeded_month(freezer) -> None:
    freezer.move_to("2026-08-19 07:00:00+00:00")


def missing_or_changed(seed: Any, actual: Any, path: str = "") -> list[str]:
    """List every seeded key path that is absent or differs in ``actual``."""
    if isinstance(seed, dict):
        if not isinstance(actual, dict):
            return [f"{path or '.'}: expected a mapping, got {actual!r}"]
        out: list[str] = []
        for key, value in seed.items():
            if key not in actual:
                out.append(f"{path}/{key}: missing")
            else:
                out += missing_or_changed(value, actual[key], f"{path}/{key}")
        return out
    return [] if seed == actual else [f"{path}: {seed!r} != {actual!r}"]


def test_comparison_detects_loss_and_change() -> None:
    seed = {"a": {"b": 1, "c": [1, 2]}}
    assert missing_or_changed(seed, {"a": {"b": 1, "c": [1, 2]}, "new": 1}) == []
    assert missing_or_changed(seed, {"a": {"c": [1, 2]}})
    assert missing_or_changed(seed, {"a": {"b": 2, "c": [1, 2]}})
    assert missing_or_changed(seed, {"a": {"b": 1, "c": [1]}})
    assert missing_or_changed(seed, {})


def test_seed_covers_every_learned_store() -> None:
    keys = set(learned_seed.learned_documents("E"))
    for suffix in (
        ".learning",
        ".ems",
        ".outage",
        ".ledger",
        ".prices",
        ".runtime",
        ".forecast_index",
        f".forecast.{learned_seed.MONTH}",
        f".q.{learned_seed.MONTH}",
        f".learning.{learned_seed.MONTH}",
        ".learned",
    ):
        assert f"{DOMAIN}.E{suffix}" in keys, suffix
    assert "alpha_ems_manager.net_return.E" in keys


async def _flush(hass: HomeAssistant, entry) -> None:
    """Write every pending delayed save, as Home Assistant does at shutdown."""
    await hass.async_block_till_done()
    await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()


@pytest.mark.parametrize("reserve", list(RESERVE_STATES))
@pytest.mark.parametrize("builder", [uf.beta63_entry, uf.beta64_entry])
async def test_seeded_learned_data_survives_upgrade_and_restart(
    hass: HomeAssistant,
    hass_storage,
    builder,
    reserve: str,
    config_data,
    source_entities,
    caplog,
) -> None:
    await hass.config.async_set_time_zone("Europe/Amsterdam")
    entry = builder(hass, {**config_data})
    hass.config_entries.async_update_entry(
        entry, options={**entry.options, **RESERVE_STATES[reserve]}
    )
    caplog.set_level(logging.WARNING)
    seeds = learned_seed.seed_learned(hass_storage, entry.entry_id)
    options_before = dict(entry.options)

    assert await async_migrate_entry(hass, entry) is True
    assert entry.minor_version == CONFIG_ENTRY_MINOR_VERSION

    assert await hass.config_entries.async_setup(entry.entry_id)
    await _flush(hass, entry)
    assert await hass.config_entries.async_setup(entry.entry_id)  # the restart
    await _flush(hass, entry)

    # A seed a loader rejects would be left untouched and pass for the wrong
    # reason, so no store may report an unreadable document.
    unreadable = [
        r.getMessage()
        for r in caplog.records
        if r.levelno >= logging.WARNING
        and re.search(r"could not be read|invalid|unreadable", r.getMessage())
    ]
    assert not unreadable, unreadable

    problems = {
        key: missing_or_changed(envelope["data"], hass_storage[key]["data"])
        if key in hass_storage
        else ["store removed"]
        for key, envelope in seeds.items()
    }
    problems = {key: found for key, found in problems.items() if found}
    assert not problems, problems

    # Options outside the retired set are untouched by migration and setup.
    for key, value in options_before.items():
        assert dict(entry.options).get(key) == value, key
