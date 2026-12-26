"""Health checks wired into the integration: triggers, status sensor, diagnostics."""

from __future__ import annotations

from datetime import UTC, datetime
from unittest.mock import patch

from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager.const import DOMAIN
from custom_components.alpha_ems_manager.diagnostics import (
    async_get_config_entry_diagnostics,
)
from custom_components.alpha_ems_manager.ems.health import (
    SEVERITY_OK,
    SEVERITY_PROBLEM,
    SEVERITY_WARNING,
    CheckResult,
)
from custom_components.alpha_ems_manager.ems_runtime.health_collect import (
    _sensor_snapshots,
    summarize,
    worst_severity,
)

from .conftest import HOUSE_LOAD

STATUS_ENTITY = "sensor.alpha_ems_system_status"


def _r(check: str, severity: str) -> CheckResult:
    return CheckResult(check, "inputs", severity, f"health.{check}")


def test_the_worst_result_decides_the_status() -> None:
    assert worst_severity([]) == SEVERITY_OK
    assert worst_severity([_r("a", SEVERITY_OK), _r("b", SEVERITY_WARNING)]) == (
        SEVERITY_WARNING
    )
    assert worst_severity(
        [_r("a", SEVERITY_WARNING), _r("b", SEVERITY_PROBLEM), _r("c", SEVERITY_OK)]
    ) == (SEVERITY_PROBLEM)


def test_the_summary_counts_and_lists_only_failing_checks() -> None:
    summary = summarize(
        [_r("a", SEVERITY_OK), _r("b", SEVERITY_WARNING), _r("b", SEVERITY_WARNING)]
    )
    assert summary == {
        "status": "warning",
        "ok": 1,
        "warning": 2,
        "problem": 0,
        "failing": [
            {
                "group": "inputs",
                "check": "b",
                "severity": "warning",
                "reason": "health.b",
                "params": {},
            }
        ],
    }
    assert summarize(None) is None


async def test_checks_run_after_the_first_refresh(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    coordinator = setup_integration.runtime_data
    assert coordinator.health_results is not None
    assert any(r.check_id == "sensors_available" for r in coordinator.health_results)
    assert hass.states.get(STATUS_ENTITY) is not None


async def test_the_status_sensor_reflects_the_worst_result(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    coordinator = setup_integration.runtime_data
    unique = f"{setup_integration.entry_id}_system_status"
    assert er.async_get(hass).async_get_entity_id("sensor", DOMAIN, unique)

    coordinator.health_results = (_r("a", SEVERITY_OK), _r("b", SEVERITY_WARNING))
    coordinator.async_update_listeners()
    await hass.async_block_till_done()
    state = hass.states.get(STATUS_ENTITY)
    assert state.state == "warning"
    assert state.attributes["warning"] == 1
    assert state.attributes["failing"] == [
        {
            "group": "inputs",
            "check": "b",
            "severity": "warning",
            "reason": "health.b",
            "params": {},
        }
    ]

    coordinator.health_results = (_r("b", SEVERITY_WARNING), _r("c", SEVERITY_PROBLEM))
    coordinator.async_update_listeners()
    await hass.async_block_till_done()
    assert hass.states.get(STATUS_ENTITY).state == "problem"


async def test_a_missing_source_sensor_becomes_a_problem_and_a_repair_issue(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    from custom_components.alpha_ems_manager.ems_runtime.health_collect import (
        run_health,
    )

    coordinator = setup_integration.runtime_data
    hass.states.async_remove(HOUSE_LOAD)
    run_health(coordinator)
    await hass.async_block_till_done()

    assert hass.states.get(STATUS_ENTITY).state == "problem"
    issue = ir.async_get(hass).async_get_issue(
        DOMAIN, "health_inputs_sensors_available"
    )
    assert issue is not None
    assert issue.translation_placeholders == {"role": "house load"}


async def test_the_hourly_quarter_tick_runs_the_checks_and_the_others_do_not(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    coordinator = setup_integration.runtime_data
    target = "custom_components.alpha_ems_manager.coordinator.run_health"
    with patch(target) as run:
        coordinator._handle_quarter_boundary(datetime(2026, 6, 1, 12, 15, tzinfo=UTC))
        coordinator._handle_quarter_boundary(datetime(2026, 6, 1, 12, 45, tzinfo=UTC))
        assert run.call_count == 0
        coordinator._handle_quarter_boundary(datetime(2026, 6, 1, 13, 0, tzinfo=UTC))
        assert run.call_count == 1
    await hass.async_block_till_done()


async def test_an_options_change_reruns_the_checks_through_the_reload(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    target = "custom_components.alpha_ems_manager.run_health"
    with patch(target) as run:
        hass.config_entries.async_update_entry(
            setup_integration, options={**setup_integration.options, "x": 1}
        )
        await hass.async_block_till_done()
    assert run.call_count == 1


async def test_diagnostics_carry_the_health_block(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    payload = await async_get_config_entry_diagnostics(hass, setup_integration)
    health = payload["health"]
    assert health["status"] in ("ok", "warning", "problem")
    assert set(health) == {"status", "ok", "warning", "problem", "failing"}


async def test_the_status_sensor_has_a_translated_name_and_an_english_id(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    source_entities: None,
) -> None:
    from .test_translations import bundle

    hass.config.language = "nl"
    mock_config_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(mock_config_entry.entry_id)
    await hass.async_block_till_done()

    registry = er.async_get(hass)
    unique = f"{mock_config_entry.entry_id}_system_status"
    assert registry.async_get_entity_id("sensor", DOMAIN, unique) == STATUS_ENTITY
    nl = await bundle(hass, "nl", "entity")
    en = await bundle(hass, "en", "entity")
    name = f"component.{DOMAIN}.entity.sensor.system_status.name"
    assert nl[name] and nl[name] != en[name]
    for state in ("ok", "warning", "problem"):
        path = f"component.{DOMAIN}.entity.sensor.system_status.state.{state}"
        assert nl[path] and en[path]


def test_sensor_snapshots_fill_last_reported_from_the_state() -> None:
    from types import SimpleNamespace

    updated = datetime(2026, 1, 1, 2, tzinfo=UTC)
    reported = datetime(2026, 1, 1, 12, tzinfo=UTC)
    state = SimpleNamespace(
        state="0",
        attributes={"unit_of_measurement": "W"},
        last_updated=updated,
        last_reported=reported,
    )
    coordinator = SimpleNamespace(
        entry=SimpleNamespace(data={"pv_power_entity": "sensor.pv"}, options={}),
        hass=SimpleNamespace(states=SimpleNamespace(get=lambda _e: state)),
    )
    (snap,) = _sensor_snapshots(coordinator)
    assert snap.role == "solar power"
    assert snap.last_updated == updated
    assert snap.last_reported == reported
    del state.last_reported  # older HA: no attribute, no crash
    (snap,) = _sensor_snapshots(coordinator)
    assert snap.last_reported is None
