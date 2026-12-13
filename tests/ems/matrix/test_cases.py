"""Unit tests of the matrix case generator and a smoke test of the fixture."""

from __future__ import annotations

from pathlib import Path

import pytest
from homeassistant.config_entries import ConfigEntryState

from custom_components.alpha_ems_manager.const import CONF_BATTERY_CAPACITY_KWH
from custom_components.alpha_ems_manager.ems.discovery.classify import (
    run_classifiers,
)
from tests.ems.discovery.scenarios import find_denied

from .cases import (
    FLAGS,
    PATH_FRESH,
    PATH_UPGRADE,
    PATHS,
    Case,
    all_pairs,
    covered_pairs,
    full_cases,
    minimal_cases,
    pairwise_cases,
    select,
)
from .conftest import case_id
from .scenarios_adapter import has_ups, run_wizard, scenario_for


def test_set_sizes_and_determinism() -> None:
    assert len(minimal_cases()) == len(PATHS)
    assert len(full_cases()) == 2 ** len(FLAGS) * len(PATHS) == 128
    for name in ("minimal", "pairwise", "full"):
        assert select(name) == select(name)
    assert len(pairwise_cases()) < 40


def test_unknown_set_is_rejected() -> None:
    with pytest.raises(ValueError, match="unknown case set"):
        select("nope")


@pytest.mark.parametrize("path", PATHS)
def test_pairwise_covers_every_flag_pair(path: str) -> None:
    assert len(all_pairs()) == 15 * 4
    assert covered_pairs(pairwise_cases(), path) == all_pairs()


def test_case_ids_are_unique_stable_and_readable() -> None:
    ids = [c.id for c in full_cases()]
    assert len(set(ids)) == len(ids)
    assert ids[0] == "fresh-none"
    assert ids[-1] == "upgrade61-bat+pv+ev+boiler+hp+ups"
    assert [c.id for c in minimal_cases()] == ["fresh-none", "upgrade61-none"]
    # Pairwise ids are a subset of the full ids.
    assert {c.id for c in pairwise_cases()} <= set(ids)
    assert len({c.id for c in pairwise_cases()}) == len(pairwise_cases())


def test_adapter_is_the_only_installation_builder() -> None:
    # Fragments are joined so this file does not match itself.
    markers = ("Mock" + "ConfigEntry(", "add_to_" + "hass", ".async_" + "set(")
    package = Path(__file__).parent
    scanned = [p for p in package.glob("*.py") if p.name != "scenarios_adapter.py"]
    assert {p.name for p in scanned} >= {"cases.py", "conftest.py", "test_cases.py"}
    for path in scanned:
        text = path.read_text()
        for marker in markers:
            assert marker not in text, f"{path.name} builds an installation"


@pytest.mark.parametrize("matrix_case", full_cases()[::17], ids=case_id)
async def test_fixture_sets_up_an_entry_for_a_case(matrix_entry) -> None:
    assert matrix_entry.state is ConfigEntryState.LOADED


def _discovered_flags(case) -> set[str]:
    scenario = scenario_for(case)
    found = run_classifiers(scenario.snapshot)
    flags = {
        "battery": bool(found.batteries),
        "pv": bool(found.pv),
        "ev": bool(found.evs and found.chargers),
        "boiler": bool(found.boilers),
        "heat_pump": bool(found.climate),
        "ups": has_ups(scenario),
    }
    return {name for name, on in flags.items() if on}


@pytest.mark.parametrize("case", full_cases(), ids=case_id)
def test_every_case_id_resolves_to_a_library_scenario(case) -> None:
    scenario = scenario_for(case)
    assert scenario.snapshot.entities
    assert _discovered_flags(case) == set(case.flags)
    # Library data only: no real-home names, addresses or URLs.
    texts = [e.entity_id for e in scenario.snapshot.entities]
    texts += [d.name for d in scenario.snapshot.devices]
    assert all(find_denied(t) == [] for t in texts)


def test_catalog_scenarios_are_used_where_flags_match() -> None:
    assert scenario_for(Case(PATH_FRESH, frozenset())).name == "grid_only"
    assert scenario_for(Case(PATH_FRESH, frozenset(FLAGS))).name == "full"
    assert scenario_for(Case(PATH_UPGRADE, frozenset({"pv"}))).name == "no_battery"
    composed = scenario_for(Case(PATH_FRESH, frozenset({"battery", "ev"})))
    assert composed.name == "fresh-bat+ev"


@pytest.mark.parametrize("case", [c for c in full_cases() if c.path == PATH_FRESH][::9])
async def test_fresh_install_completes_the_wizard(hass, case) -> None:
    data = await run_wizard(hass, case)
    assert data["grid_connection_kw"] == 17.0
    assert ("pv_peak_kw" in data) == case.has("pv")
    assert (CONF_BATTERY_CAPACITY_KWH in data) is True
