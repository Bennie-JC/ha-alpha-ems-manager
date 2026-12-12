"""Beta.58 must accept a config entry written by the program build (2, 2)."""

from __future__ import annotations

import ast
import importlib.util
import logging
import re
import sys
from pathlib import Path

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

import custom_components.alpha_ems_manager as program_pkg

DOMAIN = "alpha_ems_manager"
FIXTURE = Path(__file__).parent / "fixtures" / "beta58"
GUIDE = Path(__file__).parent.parent / "docs" / "ems-ng" / "BACKUP_AND_ROLLBACK.md"


def _load():
    spec = importlib.util.spec_from_file_location(
        "beta58_pkg",
        FIXTURE / "__init__.py",
        submodule_search_locations=[str(FIXTURE)],
    )
    pkg = importlib.util.module_from_spec(spec)
    sys.modules["beta58_pkg"] = pkg
    spec.loader.exec_module(pkg)
    return importlib.import_module("beta58_pkg.migrate")


@pytest.fixture
def beta58():
    try:
        yield _load()
    finally:
        for name in [n for n in sys.modules if n.split(".")[0] == "beta58_pkg"]:
            del sys.modules[name]


def _entry(hass, **kwargs):
    entry = MockConfigEntry(domain=DOMAIN, **kwargs)
    entry.add_to_hass(hass)
    return entry


async def test_beta58_accepts_an_entry_written_by_the_program_build(hass, beta58):
    data = {"name": "Home", "house_load_entity": "sensor.load"}
    options = {"steering": "legacy_dp", "control_horizon_minutes": 35}
    entry = _entry(
        hass, version=2, minor_version=2, data=dict(data), options=dict(options)
    )

    assert await beta58.async_migrate_entry(hass, entry) is True
    assert dict(entry.data) == data
    assert dict(entry.options) == options
    assert (entry.version, entry.minor_version) == (2, 2)


async def test_beta58_refuses_a_version_1_entry_and_a_version_3_entry(
    hass, beta58, caplog
):
    legacy = _entry(
        hass,
        version=1,
        data={"cumulative_house_load_sensor": "sensor.counter"},
    )
    with caplog.at_level(logging.ERROR):
        assert await beta58.async_migrate_entry(hass, legacy) is False
    assert "still selects a cumulative daily house-load counter" in caplog.text

    future = _entry(hass, version=3, data={"name": "Home"})
    assert await beta58.async_migrate_entry(hass, future) is False


def test_the_fixture_is_loaded_as_beta58_pkg_and_does_not_shadow_the_integration(
    beta58,
):
    assert "beta58_pkg" in sys.modules
    assert beta58.__name__ == "beta58_pkg.migrate"
    assert program_pkg.__name__ == "custom_components.alpha_ems_manager"
    assert sys.modules["custom_components.alpha_ems_manager"] is program_pkg
    assert hasattr(program_pkg, "async_setup_entry")


def test_beta58_pkg_is_removed_after_the_test():
    assert "beta58_pkg" not in sys.modules


def test_the_readme_names_source_sha_and_imports():
    readme = (FIXTURE / "README.md").read_text()
    assert re.search(r"\b[0-9a-f]{40}\b", readme)
    for name in ("CONFIG_ENTRY_VERSION", "LEGACY_CONF_MARKER", "module logger"):
        assert name in readme

    tree = ast.parse((FIXTURE / "migrate.py").read_text())
    relative = [
        (node.module, sorted(a.name for a in node.names))
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom) and node.level > 0
    ]
    assert relative == [("const", ["CONFIG_ENTRY_VERSION", "LEGACY_CONF_MARKER"])]


def test_the_guide_names_only_stores_beta58_has():
    text = GUIDE.read_text()
    assert "alpha_ems_manager.<entry_id>.learning" in text
    assert "alpha_ems_manager.<entry_id>.forecast_index" in text
    assert "alpha_ems_manager.<entry_id>.forecast.<month>" in text
    assert "core.config_entries" in text

    # The beta.59 section (added with the beta.60 storage migration) lists the
    # program's own files on purpose; the beta.58 part must name them once.
    beta58_part = text.split("## Storage migration and rollback to beta.59")[0]
    mentions = [
        line for line in beta58_part.splitlines() if ".ems" in line or ".ledger" in line
    ]
    assert len(mentions) == 1
    assert "Beta.58 ignores" in mentions[0]
