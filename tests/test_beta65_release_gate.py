"""Release gate: an upgrade from beta.63 and beta.64 leaves no leftovers.

Both synthetic fixtures are seeded with a registry row for every retired sensor
key (taken from the migration table itself), migrated, set up and restarted.
Afterwards no retired row, no retired option key and no ``economic_plan``
diagnostics section may remain, and the install is healthy.
"""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

import pytest
from homeassistant.helpers import entity_registry as er

from custom_components.alpha_ems_manager import (
    _RETIRED_OPTION_KEYS_2_9,
    _RETIRED_SENSOR_KEYS_2_9,
)
from custom_components.alpha_ems_manager.const import DOMAIN
from custom_components.alpha_ems_manager.diagnostics import (
    async_get_config_entry_diagnostics,
)

from . import upgrade_fixtures as uf

TESTS = Path(__file__).parent

#: Test modules that make up the beta.65 release gate. Each one must exist; the
#: gate is red when one is renamed or removed (see the learned-data gate test).
GATE_TESTS: tuple[str, ...] = (
    "tests/test_beta65_release_gate.py",
    "tests/test_upgrade_fixtures.py",
    "tests/test_migration_2_9.py",
    "tests/test_learned_data_guard.py",
    "tests/test_learned_data_upgrade.py",
    "tests/test_learned_data_in_use.py",
    "tests/test_learned_data_release_gate.py",
)

BUILDERS = [uf.beta63_entry, uf.beta64_entry]
#: Kept on purpose (always created, not option-gated); never a leftover.
KEPT_SENSOR_KEY = "system_status"


@pytest.fixture(autouse=True)
def _before_price_burst_end(freezer) -> None:
    """Run in the morning: with no price source the notice only fires after 15:00."""
    freezer.move_to("2026-08-19 07:00:00+00:00")


def _contains_key(node: object, key: str) -> bool:
    if isinstance(node, dict):
        return key in node or any(_contains_key(v, key) for v in node.values())
    if isinstance(node, list):
        return any(_contains_key(v, key) for v in node)
    return False


async def assert_no_leftovers(hass, entry) -> None:
    """Assert that no retired registry row, option key or diagnostics block is left."""
    registry = er.async_get(hass)
    unique_ids = {
        row.unique_id
        for row in er.async_entries_for_config_entry(registry, entry.entry_id)
    }
    for key in _RETIRED_SENSOR_KEYS_2_9:
        assert f"{entry.entry_id}_{key}" not in unique_ids, f"registry row {key}"
    for key in _RETIRED_OPTION_KEYS_2_9:
        assert key not in entry.options, f"option {key}"
    dropped = [d["key"] for d in entry.options["migration_backup"]["dropped"]]
    for key in _RETIRED_OPTION_KEYS_2_9:
        assert key in dropped, f"{key} not recorded in migration_backup"
    payload = json.loads(
        json.dumps(await async_get_config_entry_diagnostics(hass, entry), default=str)
    )
    assert not _contains_key(payload, "economic_plan")


def test_gate_list_files_exist() -> None:
    for path in GATE_TESTS:
        assert (TESTS.parent / path).is_file(), path


@pytest.mark.parametrize("builder", BUILDERS)
async def test_upgrade_leaves_no_leftovers(
    hass, builder, config_data, source_entities, caplog
) -> None:
    await hass.config.async_set_time_zone("Europe/Amsterdam")
    entry = builder(hass, config_data)
    assert _RETIRED_SENSOR_KEYS_2_9
    for key in _RETIRED_SENSOR_KEYS_2_9:
        uf.register_sensor(hass, entry, key)
    kept = uf.register_sensor(hass, entry, KEPT_SENSOR_KEY)

    await uf.assert_healthy_after_restart(hass, entry, caplog)

    await assert_no_leftovers(hass, entry)
    registry = er.async_get(hass)
    assert registry.async_get(kept.entity_id) is not None
    assert any(
        row.unique_id == f"{entry.entry_id}_{KEPT_SENSOR_KEY}"
        for row in er.async_entries_for_config_entry(registry, entry.entry_id)
    )
    assert entry.domain == DOMAIN


async def test_broken_sensor_removal_turns_the_gate_red(
    hass, config_data, source_entities, caplog
) -> None:
    await hass.config.async_set_time_zone("Europe/Amsterdam")
    entry = uf.beta63_entry(hass, config_data)
    for key in _RETIRED_SENSOR_KEYS_2_9:
        uf.register_sensor(hass, entry, key)

    async def _no_removal(*args, **kwargs) -> None:
        return None

    with (
        patch(
            "custom_components.alpha_ems_manager.remove_sensor_registry_entries",
            lambda *args, **kwargs: None,
        ),
        patch(
            "custom_components.alpha_ems_manager.remove_retired_sensor_entries",
            _no_removal,
        ),
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    with pytest.raises(AssertionError, match="registry row"):
        await assert_no_leftovers(hass, entry)
