"""Guard: every entity in the shipped dashboard exists on a fresh install.

The created id set comes from ``scripts/export_dashboard.default_entity_ids``
(every ``*SENSORS`` description in ``sensor.py`` plus the problem binary
sensor), not from the hand-kept ``tests/entity_ids.py``.
"""

from __future__ import annotations

import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts.dashboard_registry_check import collect_entities  # noqa: E402
from scripts.export_dashboard import default_entity_ids  # noqa: E402
from tests.test_dashboard_yaml import DASHBOARD, ENTITY_ID  # noqa: E402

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
    return referenced_ids(text) - created_ids()


def _fail_message(path: Path, ids: set[str]) -> str:
    return f"{path} references entities a fresh install does not create: " + ", ".join(
        sorted(ids)
    )


def test_every_dashboard_entity_exists_on_fresh_install():
    text = DASHBOARD.read_text(encoding="utf-8")
    assert len(referenced_ids(text)) >= 20
    offending = missing_ids(text) - EXPECTED_MISSING_IDS
    assert not offending, _fail_message(DASHBOARD, offending)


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
