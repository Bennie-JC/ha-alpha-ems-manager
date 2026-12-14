"""The removed backup/UPS settings are ignored on load and never come back."""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from homeassistant.helpers import issue_registry as ir

from custom_components.alpha_ems_manager.const import DOMAIN

from . import upgrade_fixtures as uf

PACKAGE = Path(__file__).parents[1] / "custom_components" / "alpha_ems_manager"
REMOVED_KEYS = (
    "emergency_has_backup",
    "emergency_backup_max_kw",
    "outage_detect_ups_bypass",
)
REMOVED_NAMES = (
    "CONF_EMERGENCY_HAS_BACKUP",
    "DEFAULT_EMERGENCY_HAS_BACKUP",
    "CONF_EMERGENCY_BACKUP_MAX_KW",
    "DEFAULT_EMERGENCY_BACKUP_MAX_KW",
    "CONF_OUTAGE_DETECT_UPS_BYPASS",
)
#: The only place the key strings may appear: the 2.9 migration table.
TABLE = re.compile(
    r"^_RETIRED_OPTION_KEYS_2_9: tuple\[str, \.\.\.\] = \(.*?^\)\n",
    re.DOTALL | re.MULTILINE,
)


@pytest.fixture(autouse=True)
def _before_price_burst_end(freezer) -> None:
    """Run in the morning: with no price source the notice only fires after 15:00."""
    freezer.move_to("2026-08-19 07:00:00+00:00")


def _package_text() -> dict[Path, str]:
    files = [*PACKAGE.rglob("*.py"), *PACKAGE.rglob("*.json")]
    return {p: p.read_text(encoding="utf-8") for p in files}


async def test_entry_with_the_old_keys_loads_cleanly(
    hass, config_data, source_entities, caplog
) -> None:
    await hass.config.async_set_time_zone("Europe/Amsterdam")
    entry = uf.beta64_entry(hass, config_data)
    for key in REMOVED_KEYS:
        assert key in entry.options
    await uf.assert_healthy_after_restart(hass, entry, caplog)
    assert not [
        i
        for i in ir.async_get(hass).issues.values()
        if i.domain == DOMAIN and "backup" in i.issue_id
    ]
    for key in REMOVED_KEYS:
        assert key not in entry.options


def test_the_package_never_names_the_removed_settings() -> None:
    texts = _package_text()
    hits = []
    for path, text in texts.items():
        if path.name == "__init__.py" and path.parent == PACKAGE:
            text = TABLE.sub("", text)
        for needle in (*REMOVED_KEYS, *REMOVED_NAMES):
            if needle in text:
                hits.append((str(path.relative_to(PACKAGE)), needle))
    assert hits == []


def test_the_migration_table_is_the_only_allowed_place() -> None:
    init = (PACKAGE / "__init__.py").read_text(encoding="utf-8")
    match = TABLE.search(init)
    assert match is not None
    for key in REMOVED_KEYS:
        assert match.group(0).count(f'"{key}"') == 1
