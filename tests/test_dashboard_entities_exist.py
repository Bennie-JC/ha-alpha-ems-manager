"""Guard: every entity in the shipped dashboard exists on a fresh install.

The created id set comes from ``scripts/export_dashboard.default_entity_ids``
(every ``*SENSORS`` description in ``sensor.py`` plus the problem binary
sensor), not from the hand-kept ``tests/entity_ids.py``.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest
import yaml
from homeassistant.helpers import entity_registry as er
from homeassistant.util import slugify

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from custom_components.alpha_ems_manager import async_migrate_entry  # noqa: E402
from custom_components.alpha_ems_manager.const import (  # noqa: E402
    CONFIG_ENTRY_MINOR_VERSION,
    DEFAULT_INSTANCE_NAME,
    PLATFORMS,
)
from custom_components.alpha_ems_manager.ems_runtime.deprecation_notices import (  # noqa: E402
    RETIRED_SENSORS,
)
from scripts.dashboard_registry_check import collect_entities  # noqa: E402
from scripts.export_dashboard import default_entity_ids  # noqa: E402
from tests import upgrade_fixtures as uf  # noqa: E402
from tests.entity_ids import EXPORT_SAMPLE_DEVICE_ENTITY_IDS  # noqa: E402
from tests.test_dashboard_yaml import (  # noqa: E402
    DASHBOARD,
    ENTITY_ID,
    ENTITY_ID_DOMAINS,
)

# Ids the shipped dashboard may still reference although the integration no
# longer creates them. Empty means the dashboard is clean.
EXPECTED_MISSING_IDS: frozenset[str] = frozenset()


def created_ids() -> set[str]:
    """Entity ids a fresh install creates (full equipment profile)."""
    return set(default_entity_ids().values())


def referenced_ids(text: str) -> set[str]:
    """Entity ids in structural entity keys plus every id inside templates."""
    found = {e for e in collect_entities(yaml.safe_load(text)) if "." in e}
    return found | set(ENTITY_ID.findall(text))


def missing_ids(text: str) -> set[str]:
    # The devices view lists other integrations' entities (from the discovery
    # snapshot); the export's sample ids are pinned in their own tuple.
    return referenced_ids(text) - created_ids() - set(EXPORT_SAMPLE_DEVICE_ENTITY_IDS)


def _fail_message(path: Path, ids: set[str]) -> str:
    return f"{path} references entities a fresh install does not create: " + ", ".join(
        sorted(ids)
    )


def test_every_dashboard_entity_exists_on_fresh_install():
    text = DASHBOARD.read_text(encoding="utf-8")
    assert len(referenced_ids(text)) >= 20
    offending = missing_ids(text) - EXPECTED_MISSING_IDS
    assert not offending, _fail_message(DASHBOARD, offending)


@pytest.mark.xfail(
    bool(EXPECTED_MISSING_IDS),
    strict=True,
    reason="EXPECTED_MISSING_IDS must be emptied (P-1008)",
)
def test_expected_missing_ids_is_empty():
    assert not EXPECTED_MISSING_IDS


def test_expected_missing_ids_are_really_missing():
    """A stale entry (entity exists now, or no longer referenced) fails."""
    actual = missing_ids(DASHBOARD.read_text(encoding="utf-8"))
    assert actual.issuperset(EXPECTED_MISSING_IDS), sorted(
        EXPECTED_MISSING_IDS - actual
    )


def test_made_up_id_is_reported():
    text = (
        "views:\n- sections:\n  - cards:\n"
        "    - type: entities\n      entities:\n      - sensor.alpha_ems_made_up_xyz\n"
        "    - type: markdown\n"
        "      content: \"{{ states('sensor.alpha_ems_made_up_tpl') }}\"\n"
    )
    assert missing_ids(text) == {
        "sensor.alpha_ems_made_up_xyz",
        "sensor.alpha_ems_made_up_tpl",
    }
    message = _fail_message(DASHBOARD, {"sensor.x"})
    assert "alpha-ems.yaml" in message
    assert "sensor.x" in message


def test_entity_id_regex_domains_equal_platforms():
    assert set(ENTITY_ID_DOMAINS) == set(PLATFORMS)
    assert len(ENTITY_ID_DOMAINS) == len(PLATFORMS)
    for domain in PLATFORMS:
        assert ENTITY_ID.findall(f"x {domain}.alpha_ems_abc y") == [
            f"{domain}.alpha_ems_abc"
        ]


def test_switch_id_not_created_is_reported():
    text = _card_text("switch.alpha_ems_nonexistent")
    assert missing_ids(text) == {"switch.alpha_ems_nonexistent"}


def test_default_id_prefix_is_slug_of_default_instance_name():
    prefix = slugify(DEFAULT_INSTANCE_NAME) + "_"
    ids = created_ids()
    assert any(i.startswith("sensor.") for i in ids)
    assert any(i.startswith("binary_sensor.") for i in ids)
    for entity_id in ids:
        assert entity_id.split(".", 1)[1].startswith(prefix), entity_id


@pytest.mark.parametrize("lang", ["en", "nl"])
def test_docs_keep_renamed_device_prefix_note(lang):
    text = (ROOT / "docs" / lang / "dashboard.md").read_text(encoding="utf-8")
    assert "Alpha EMS Manager" in text
    assert "alpha_ems_manager_" in text


# --- upgraded installs (synthetic beta.63 / beta.64 fixtures, #1884) --------
# A synthetic install has no EV or outage equipment, so an id is only judged
# when a fresh install of the same synthetic config creates it.

BUILDERS = [uf.beta63_entry, uf.beta64_entry]


def _key_to_id() -> dict[str, str]:
    return default_entity_ids()


async def _registered_keys(hass, entry) -> set[str]:
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    prefix = f"{entry.entry_id}_"
    return {
        row.unique_id[len(prefix) :]
        for row in er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
        if row.unique_id.startswith(prefix)
    }


async def upgraded_and_fresh_keys(hass, builder, config_data):
    """(keys after the 2.8 -> 2.9 upgrade, keys of a fresh install, same config)."""
    await hass.config.async_set_time_zone("Europe/Amsterdam")
    entry = builder(hass, config_data)
    assert entry.minor_version == 8
    assert await async_migrate_entry(hass, entry)
    assert entry.minor_version == CONFIG_ENTRY_MINOR_VERSION
    upgraded = await _registered_keys(hass, entry)
    await hass.config_entries.async_unload(entry.entry_id)
    await hass.config_entries.async_remove(entry.entry_id)
    fresh_entry = builder(hass, config_data)
    hass.config_entries.async_update_entry(
        fresh_entry, minor_version=CONFIG_ENTRY_MINOR_VERSION
    )
    return upgraded, await _registered_keys(hass, fresh_entry)


def missing_after_upgrade(text: str, upgraded: set[str], fresh: set[str]) -> set[str]:
    """Dashboard ids whose sensor a fresh install creates but the upgrade lacks."""
    id_to_key = {v: k for k, v in _key_to_id().items()}
    out = set()
    for entity_id in referenced_ids(text):
        key = id_to_key.get(entity_id)
        if key is not None and key in fresh and key not in upgraded:
            out.add(entity_id)
    return out


@pytest.mark.parametrize("builder", BUILDERS, ids=["beta63", "beta64"])
async def test_every_dashboard_entity_exists_after_upgrade(
    hass, config_data, source_entities, builder
):
    upgraded, fresh = await upgraded_and_fresh_keys(hass, builder, config_data)
    text = DASHBOARD.read_text(encoding="utf-8")
    assert fresh, "fresh synthetic install registered nothing"
    offending = missing_after_upgrade(text, upgraded, fresh) - EXPECTED_MISSING_IDS
    assert not offending, _fail_message(DASHBOARD, offending)


def _card_text(entity_id: str) -> str:
    return f"views:\n- cards:\n  - type: entities\n    entities:\n    - {entity_id}\n"


def test_upgrade_check_reports_a_lost_sensor():
    """Mutation: a key the upgrade lost is reported by its dashboard id."""
    text = _card_text("sensor.alpha_ems_made_up")
    assert missing_after_upgrade(text, set(), set()) == set()
    key = next(iter(_key_to_id()))
    entity_id = _key_to_id()[key]
    text = _card_text(entity_id)
    assert missing_after_upgrade(text, set(), {key}) == {entity_id}
    assert missing_after_upgrade(text, {key}, {key}) == set()


# --- retired and renamed tables --------------------------------------------


def retired_key_ids() -> set[str]:
    """Entity ids of every retired sensor key and old side of a rename.

    Tables read: ``deprecation_notices.RETIRED_SENSORS`` and the 2.8 -> 2.9
    ``_RETIRED_SENSOR_KEYS_2_9``. A key without a sensor maps to the default id
    pattern ``sensor.alpha_ems_<key>``.
    """
    from custom_components.alpha_ems_manager import _RETIRED_SENSOR_KEYS_2_9

    keys = set(RETIRED_SENSORS) | set(_RETIRED_SENSOR_KEYS_2_9)
    mapping = _key_to_id()
    return {mapping.get(k, f"sensor.alpha_ems_{k}") for k in keys}


def on_retired_tables(text: str, retired: set[str]) -> set[str]:
    return referenced_ids(text) & retired


def test_dashboard_does_not_use_retired_or_renamed_ids():
    retired = retired_key_ids()
    assert retired, "retired tables are unexpectedly empty"
    offending = on_retired_tables(DASHBOARD.read_text(encoding="utf-8"), retired)
    offending -= EXPECTED_MISSING_IDS
    assert not offending, "dashboard uses retired or renamed entities: " + ", ".join(
        sorted(offending)
    )


def test_retired_id_in_dashboard_is_reported():
    """Mutation: a synthetic retired id that the dashboard references fails."""
    text = _card_text("sensor.alpha_ems_gone_xyz")
    assert on_retired_tables(text, {"sensor.alpha_ems_gone_xyz"}) == {
        "sensor.alpha_ems_gone_xyz"
    }
    assert on_retired_tables(text, retired_key_ids()) == set()
