"""Seed content for the real-HA harness: synthetic config entry and sources only.

Standard library only. Every entity id is invented (``sensor.test_*``); nothing
here comes from a real installation.
"""

from __future__ import annotations

import json
import shutil
import sys
import uuid
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tests.fixtures import beta58_seed as fixture  # noqa: E402

DOMAIN = "alpha_ems_manager"
#: The working-tree integration that gets copied into the temp config dir.
INTEGRATION_SOURCE = ROOT / "custom_components" / DOMAIN
ENTRY_TITLE = "Test EMS"

#: Synthetic ids only: a pin test asserts every id starts with ``sensor.test_``.
SOURCE_ENTITY_IDS = tuple(row[0] for row in fixture.SOURCE_STATES)


def _template_sensor(row: tuple) -> dict[str, Any]:
    entity_id, state, unit, device_class, state_class = row
    return {
        "name": entity_id.split(".", 1)[1].replace("_", " ").title(),
        "unique_id": entity_id.split(".", 1)[1],
        "state": str(state),
        "unit_of_measurement": unit,
        "device_class": device_class,
        "state_class": state_class,
    }


def configuration_yaml(port: int) -> str:
    """The HA ``configuration.yaml``: a minimal stack plus template sources.

    JSON is valid YAML, so the template block is dumped with ``json.dumps``.
    """
    sensors = [_template_sensor(row) for row in fixture.SOURCE_STATES]
    return (
        "homeassistant:\n"
        f"  time_zone: {fixture.SEED_TIMEZONE}\n"
        "http:\n"
        f"  server_port: {port}\n"
        "  server_host: 127.0.0.1\n"
        "api:\nauth:\nonboarding:\nfrontend:\nlovelace:\nconfig:\nenergy:\nrecorder:\n"
        "websocket_api:\n"
        f"template: {json.dumps([{'sensor': sensors}])}\n"
    )


def _entry(entry_id: str, domain: str, title: str, **fields: Any) -> dict:
    return {
        "created_at": "2026-08-01T00:00:00+00:00",
        "data": {},
        "disabled_by": None,
        "discovery_keys": {},
        "domain": domain,
        "entry_id": entry_id,
        "minor_version": 1,
        "modified_at": "2026-08-01T00:00:00+00:00",
        "options": {},
        "pref_disable_new_entities": False,
        "pref_disable_polling": False,
        "source": "user",
        "subentries": [],
        "title": title,
        "unique_id": None,
        "version": 1,
        **fields,
    }


def config_entries_store(entry_id: str, frank_id: str) -> dict:
    """The ``core.config_entries`` document with the synthetic EMS entry."""
    merged = {**fixture.BETA58_OPTIONS_FIXTURE, "frank_entry_id": frank_id}
    entries = [
        _entry(
            entry_id,
            DOMAIN,
            ENTRY_TITLE,
            data={k: v for k, v in merged.items() if k in fixture.DATA_KEYS},
            options={k: v for k, v in merged.items() if k not in fixture.DATA_KEYS},
            version=2,
            minor_version=1,
        ),
        _entry(
            frank_id,
            fixture.FRANK_DOMAIN,
            fixture.FRANK_TITLE,
            data=dict(fixture.FRANK_DATA),
            unique_id=fixture.FRANK_UNIQUE_ID,
        ),
    ]
    return {
        "version": 1,
        "minor_version": 5,
        "key": "core.config_entries",
        "data": {"entries": entries},
    }


def copy_integration(config_dir: Path) -> Path:
    """Copy the working-tree integration into ``config_dir/custom_components``."""
    target = config_dir / "custom_components" / DOMAIN
    if target.exists():
        shutil.rmtree(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(
        INTEGRATION_SOURCE, target, ignore=shutil.ignore_patterns("__pycache__")
    )
    return target


def seed_config_dir(config_dir: Path, port: int) -> str:
    """Write configuration, entries, stores and integration; return the entry id."""
    entry_id = uuid.uuid4().hex.upper()[:26]
    frank_id = uuid.uuid4().hex.upper()[:26]
    storage = config_dir / ".storage"
    storage.mkdir(parents=True, exist_ok=True)
    documents = {
        "core.config_entries": config_entries_store(entry_id, frank_id),
        **fixture.plant_documents(entry_id),
    }
    for key, document in documents.items():
        (storage / key).write_text(json.dumps(document))
    copy_integration(config_dir)
    (config_dir / "configuration.yaml").write_text(configuration_yaml(port))
    return entry_id
