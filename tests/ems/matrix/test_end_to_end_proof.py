"""End-to-end proof: discovery, wizard, optimizer, shadow steering, dashboard.

One synthetic full installation (every hardware flag, fresh install) walks
through the five stages. A compact aggregate summary (stage names, pass/fail,
counts; no entity ids) is written to the path in ``B62_PROOF_OUT`` when that
env var is set, never into the repo.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant

from custom_components.alpha_ems_manager.const import CONTROL_MODE_SHADOW
from custom_components.alpha_ems_manager.dashboard.generator import build_dashboard
from custom_components.alpha_ems_manager.ems.discovery.classify import (
    run_classifiers,
)
from tests.tariff_fixtures import confirmed_tariffs  # noqa: F401

from . import scenarios_adapter
from .cases import Case
from .test_matrix import (
    FULL_CASE,
    _dashboard_profile,
    _drive_charge_campaign,
    _expected_views,
    assert_no_writes,
    surface,  # noqa: F401
    writes,  # noqa: F401
)

PROOF_ENV = "B62_PROOF_OUT"
STAGES = ("discovery", "wizard", "optimizer", "shadow", "dashboard")
_ENTITY_ID = re.compile(
    r"\b(sensor|number|switch|select|binary_sensor|climate)\.[a-z0-9_]+"
)

pytestmark = pytest.mark.usefixtures("confirmed_tariffs")


def write_summary(summary: dict[str, Any]) -> Path | None:
    """Write ``summary`` to ``$B62_PROOF_OUT``; do nothing when it is unset."""
    target = os.environ.get(PROOF_ENV)
    if not target:
        return None
    path = Path(target)
    path.write_text(json.dumps(summary, indent=2, sort_keys=True), encoding="utf-8")
    return path


async def run_proof(
    hass: HomeAssistant,
    case: Case,
    base_entry,
    recorded: list[tuple[Any, ...]],
    frank,
    surface,  # noqa: F811
) -> tuple[dict[str, Any], Any]:
    """Walk ``case`` through the five stages; return (summary, entry)."""
    stages: list[dict[str, Any]] = []

    def record(name: str, ok: bool, **counts: int) -> None:
        stages.append({"stage": name, "passed": ok, **counts})

    # 1. Discovery: classify the registry snapshot of the scenario.
    scenario = scenarios_adapter.scenario_for(case)
    found = run_classifiers(scenario.snapshot)
    record(
        "discovery",
        bool(found.pv and found.batteries and found.chargers),
        pv=len(found.pv),
        batteries=len(found.batteries),
        chargers=len(found.chargers),
    )

    # 2. Wizard: the guided flow creates an entry from the discovery profile.
    wizard_data = await scenarios_adapter.run_wizard(hass, case)
    record("wizard", bool(wizard_data), data_keys=len(wizard_data))

    # 3. Optimizer: the entry sets up and the coordinator produces a plan.
    entry = await scenarios_adapter.setup_installation(hass, case, base_entry)
    coordinator = entry.runtime_data
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    record("optimizer", entry.state is ConfigEntryState.LOADED)

    # 4. Shadow steering: decisions are computed, nothing is written.
    recorded.clear()
    await _drive_charge_campaign(hass, entry, frank, surface, CONTROL_MODE_SHADOW)
    coordinator = entry.runtime_data  # the campaign reloads the entry
    assert_no_writes(recorded)
    record(
        "shadow",
        coordinator.control_mode == CONTROL_MODE_SHADOW,
        writes=len(recorded),
    )

    # 5. Dashboard: the managed dashboard renders every view of the install.
    config = build_dashboard(_dashboard_profile(case), resolve=lambda key: key)
    views = {view["path"] for view in config["views"]}
    record("dashboard", views == _expected_views(case), views=len(views))

    summary = {
        "case": case.id,
        "stages": stages,
        "passed": all(s["passed"] for s in stages),
    }
    return summary, entry


@pytest.fixture
async def proof(hass, writes, source_entities, frank, surface, mock_config_entry):  # noqa: F811
    await hass.config.async_set_time_zone("Europe/Amsterdam")
    return await run_proof(hass, FULL_CASE, mock_config_entry, writes, frank, surface)


async def test_proof_passes_all_five_stages(proof, writes) -> None:  # noqa: F811
    summary, _entry = proof
    assert [s["stage"] for s in summary["stages"]] == list(STAGES)
    assert all(s["passed"] for s in summary["stages"]), summary
    assert summary["passed"]
    assert summary["stages"][3]["writes"] == 0
    assert not writes


async def test_proof_summary_contains_no_entity_ids(
    proof, tmp_path, monkeypatch
) -> None:
    summary, entry = proof
    out = tmp_path / "proof.json"
    monkeypatch.setenv(PROOF_ENV, str(out))
    assert write_summary(summary) == out
    text = out.read_text(encoding="utf-8")
    assert json.loads(text)["passed"] is True
    assert not _ENTITY_ID.search(text)
    assert entry.entry_id not in text


async def test_proof_summary_is_skipped_without_env(
    proof, tmp_path, monkeypatch
) -> None:
    summary, _entry = proof
    monkeypatch.delenv(PROOF_ENV, raising=False)
    monkeypatch.chdir(tmp_path)
    assert write_summary(summary) is None
    assert list(tmp_path.iterdir()) == []
