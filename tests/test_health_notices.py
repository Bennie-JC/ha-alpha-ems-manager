"""Repair issues for failed health checks."""

from __future__ import annotations

import json
import re
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager.const import DOMAIN
from custom_components.alpha_ems_manager.ems.health.types import (
    CHECK_FAILED_FIX_KEY,
    GROUP_INPUTS,
    GROUP_SYSTEM,
    SEVERITY_OK,
    SEVERITY_PROBLEM,
    SEVERITY_WARNING,
    CheckResult,
)
from custom_components.alpha_ems_manager.ems_runtime import health_notices
from custom_components.alpha_ems_manager.ems_runtime.health_notices import (
    clear_health_issues,
    health_translation_key,
    sync_health_issues,
)

ROOT = Path(__file__).resolve().parents[1] / "custom_components" / "alpha_ems_manager"
SRC = ROOT / "ems" / "health"


@pytest.fixture
def spies():
    with (
        patch.object(health_notices.ir, "async_create_issue") as create,
        patch.object(health_notices.ir, "async_delete_issue") as delete,
        patch.object(health_notices.ir, "async_get", return_value=_registry({})),
    ):
        yield create, delete


def _registry(active_by_key: dict[tuple[str, str], bool]) -> MagicMock:
    reg = MagicMock()
    reg.issues = {k: MagicMock(active=a) for k, a in active_by_key.items()}
    return reg


def _stale(role: str) -> CheckResult:
    return CheckResult(
        "sensors_available",
        GROUP_INPUTS,
        SEVERITY_PROBLEM,
        "health.sensor_stale",
        {"role": role},
    )


def _ok() -> CheckResult:
    return CheckResult(
        "sensors_available", GROUP_INPUTS, SEVERITY_OK, "health.sensors_ok"
    )


def test_a_failing_check_creates_one_issue(spies):
    create, _ = spies
    hass = MagicMock(data={})
    sync_health_issues(hass, "e1", [_stale("grid"), _stale("solar")])
    assert create.call_count == 1
    args, kwargs = create.call_args
    assert args == (hass, DOMAIN, "health_inputs_sensors_available")
    assert kwargs["translation_key"] == "health_sensor_stale"
    assert kwargs["translation_placeholders"] == {"role": "grid, solar"}
    assert kwargs["is_fixable"] is False
    assert kwargs["severity"] == health_notices.ir.IssueSeverity.ERROR


def test_a_warning_gets_warning_severity(spies):
    create, _ = spies
    r = CheckResult(
        "tariff_catalogue",
        GROUP_SYSTEM,
        SEVERITY_WARNING,
        "health.terms_unconfirmed",
        {"terms": "a, b"},
    )
    sync_health_issues(MagicMock(data={}), "e1", [r])
    kwargs = create.call_args.kwargs
    assert kwargs["severity"] == health_notices.ir.IssueSeverity.WARNING
    assert create.call_args.args[2] == "health_system_tariff_catalogue"


def test_raw_codes_are_not_passed_as_placeholders(spies):
    create, _ = spies
    r = CheckResult(
        "solver",
        GROUP_SYSTEM,
        SEVERITY_WARNING,
        "health.solve_fallback",
        {"reason": "solver_exception"},
    )
    sync_health_issues(MagicMock(data={}), "e1", [r])
    assert create.call_args.kwargs["translation_placeholders"] == {}


def test_a_passing_check_removes_its_issue(spies):
    create, delete = spies
    hass = MagicMock(data={})
    sync_health_issues(hass, "e1", [_stale("grid")])
    sync_health_issues(hass, "e1", [_ok()])
    assert [c.args[2] for c in delete.call_args_list] == [
        "health_inputs_sensors_available"
    ]
    assert create.call_count == 1


def test_a_check_that_stops_reporting_loses_its_issue(spies):
    _, delete = spies
    hass = MagicMock(data={})
    sync_health_issues(hass, "e1", [_stale("grid")])
    sync_health_issues(hass, "e1", [])
    assert delete.call_count == 1


def test_all_ok_creates_nothing_and_deletes_nothing(spies):
    create, delete = spies
    sync_health_issues(MagicMock(data={}), "e1", [_ok()])
    assert create.call_count == 0
    assert delete.call_count == 0


def test_clear_removes_every_health_issue_and_forgets_them(spies):
    _, delete = spies
    hass = MagicMock(data={})
    other = CheckResult("solver", GROUP_SYSTEM, SEVERITY_PROBLEM, "health.solve_stale")
    sync_health_issues(hass, "e1", [_stale("grid"), other])
    clear_health_issues(hass, "e1")
    assert {c.args[2] for c in delete.call_args_list} == {
        "health_inputs_sensors_available",
        "health_system_solver",
    }
    delete.reset_mock()
    clear_health_issues(hass, "e1")
    assert delete.call_count == 0


async def test_async_unload_entry_deletes_the_health_issues(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry, source_entities: None
):
    with (
        patch.object(health_notices.ir, "async_create_issue"),
        patch.object(health_notices.ir, "async_delete_issue") as delete,
    ):
        mock_config_entry.add_to_hass(hass)
        assert await hass.config_entries.async_setup(mock_config_entry.entry_id)
        await hass.async_block_till_done()
        sync_health_issues(hass, mock_config_entry.entry_id, [_stale("grid")])
        delete.reset_mock()
        assert await hass.config_entries.async_unload(mock_config_entry.entry_id)
        assert "health_inputs_sensors_available" in {
            c.args[2] for c in delete.call_args_list
        }
        assert not hass.data[health_notices._TRACKED_KEY].get(
            mock_config_entry.entry_id
        )


SOLVER = "health_system_solver"


def _solver_failing() -> CheckResult:
    return CheckResult("solver", GROUP_SYSTEM, SEVERITY_PROBLEM, "health.solve_stale")


def _deleted(delete) -> list[str]:
    return [c.args[2] for c in delete.call_args_list]


@pytest.mark.parametrize("active", [False, True])
def test_restart_sweep_deletes_a_stale_health_issue(spies, active):
    _, delete = spies
    with patch.object(
        health_notices.ir,
        "async_get",
        return_value=_registry({(DOMAIN, SOLVER): active}),
    ):
        sync_health_issues(MagicMock(data={}), "e1", [_ok()])
    assert _deleted(delete) == [SOLVER]


def test_restart_sweep_keeps_a_check_that_still_fails(spies):
    create, delete = spies
    with patch.object(
        health_notices.ir,
        "async_get",
        return_value=_registry({(DOMAIN, SOLVER): False}),
    ):
        sync_health_issues(MagicMock(data={}), "e1", [_solver_failing()])
    assert delete.call_count == 0
    assert create.call_args.args[2] == SOLVER


def test_restart_sweep_ignores_other_domains_and_other_ids(spies):
    _, delete = spies
    reg = _registry(
        {
            ("other", SOLVER): False,
            (DOMAIN, "device_function_x"): False,
            (DOMAIN, "tariff_y"): True,
        }
    )
    with patch.object(health_notices.ir, "async_get", return_value=reg):
        sync_health_issues(MagicMock(data={}), "e1", [_ok()])
    assert delete.call_count == 0


def test_sweep_runs_only_on_the_first_sync_and_again_after_unload(spies):
    _, delete = spies
    hass = MagicMock(data={})
    reg = _registry({(DOMAIN, SOLVER): False})
    with patch.object(health_notices.ir, "async_get", return_value=reg):
        sync_health_issues(hass, "e1", [])
        assert _deleted(delete) == [SOLVER]
        delete.reset_mock()
        sync_health_issues(hass, "e1", [])  # empty results: entry stays tracked
        assert delete.call_count == 0
        clear_health_issues(hass, "e1")
        sync_health_issues(hass, "e1", [])
        assert _deleted(delete) == [SOLVER]


def test_first_sync_of_one_entry_sweeps_an_id_another_entry_reports(spies):
    create, delete = spies
    hass = MagicMock(data={})
    reg = _registry({(DOMAIN, SOLVER): True})
    with patch.object(health_notices.ir, "async_get", return_value=reg):
        sync_health_issues(hass, "eB", [_solver_failing()])
        delete.reset_mock()
        # Intended: entry A's first sync is integration-wide; B recreates it later.
        sync_health_issues(hass, "eA", [_ok()])
        assert _deleted(delete) == [SOLVER]
        create.reset_mock()
        sync_health_issues(hass, "eB", [_solver_failing()])
        assert create.call_args.args[2] == SOLVER


def _fix_keys() -> set[str]:
    keys = set(CHECK_FAILED_FIX_KEY.split())
    for path in SRC.glob("*.py"):
        keys |= set(re.findall(r'"(health\.[a-z_]+)"', path.read_text("utf-8")))
    return keys


def test_every_failing_fix_key_has_a_translation_with_a_fix_step():
    # ``*_ok`` keys are for passing results and never become issues.
    failing = {k for k in _fix_keys() if not k.endswith("_ok")}
    failing -= {"health.sensors_ok", "health.writers_ok"}
    assert failing
    for lang in ("en", "nl"):
        issues = json.loads(
            (ROOT / "translations" / f"{lang}.json").read_text("utf-8")
        )["issues"]
        for key in failing:
            entry = issues[health_translation_key(key)]
            assert entry["title"].strip()
            assert len(entry["description"].split(". ")) >= 2, key
            # Plain text: no code, traceback or raw error marker.
            assert not re.search(r"Traceback|Exception|Error\b|_error|0x", str(entry))
            # Only placeholders the notice can fill.
            for ph in re.findall(r"{(\w+)}", entry["description"]):
                assert ph in health_notices._PLACEHOLDERS, (key, ph)
