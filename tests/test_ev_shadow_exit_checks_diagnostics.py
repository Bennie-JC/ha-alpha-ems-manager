"""``ev_shadow_exit_checks`` through the real diagnostics and runner hook."""

from __future__ import annotations

import json

from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager.diagnostics import (
    async_get_config_entry_diagnostics,
)


async def test_checks_in_payload_from_real_runner(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    hass.config_entries.async_update_entry(
        setup_integration,
        options={**setup_integration.options, "ev_grid_import_limit_kw": 9.0},
    )
    setup_integration.runtime_data.ems_shadow._ev_plan_restore_outcome = "restored"
    payload = await async_get_config_entry_diagnostics(hass, setup_integration)
    checks = {c["name"]: c for c in payload["ev_shadow_exit_checks"]}
    assert set(checks) == {
        "charger_write_readback",
        "plan_restore_after_restart",
        "import_limit_known",
    }
    assert checks["plan_restore_after_restart"]["status"] == "ok"
    assert checks["import_limit_known"]["status"] == "ok"
    assert checks["import_limit_known"]["evidence"] == {"import_limit_kw": 9.0}
    # No verdict exists yet: never ``ok``.
    assert checks["charger_write_readback"]["status"] == "unknown"
    json.dumps(payload["ev_shadow_exit_checks"])


async def test_readback_check_ok_once_a_verdict_is_persisted(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    from datetime import UTC, datetime

    write = setup_integration.runtime_data.ems_shadow.ev_write
    write.last_written = 10.0
    write.written_at = datetime.now(UTC)
    write.readback_matches_write = True
    payload = await async_get_config_entry_diagnostics(hass, setup_integration)
    checks = {c["name"]: c for c in payload["ev_shadow_exit_checks"]}
    assert checks["charger_write_readback"]["status"] == "ok"


async def test_checks_unknown_when_runner_lacks_hook(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    shadow = setup_integration.runtime_data.ems_shadow
    shadow.ev_exit_check_inputs = lambda: 1 / 0
    payload = await async_get_config_entry_diagnostics(hass, setup_integration)
    statuses = {c["name"]: c["status"] for c in payload["ev_shadow_exit_checks"]}
    assert statuses["charger_write_readback"] == "unknown"
    assert statuses["plan_restore_after_restart"] == "unknown"


async def test_switch_over_names_the_blocking_check(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    hass.config_entries.async_update_entry(
        setup_integration,
        options={**setup_integration.options, "ev_grid_import_limit_kw": 9.0},
    )
    shadow = setup_integration.runtime_data.ems_shadow
    shadow._ev_plan_restore_outcome = "restored"
    payload = await async_get_config_entry_diagnostics(hass, setup_integration)
    block = payload["ev_switch_over"]
    assert block["ready_for_live"] is False
    assert block["blocking_check"] == "charger_write_readback"
    assert block["blocking_status"] == "unknown"
    assert block["order"][0] == "exit_checks_green"
    assert block["dead_man_ttl_min"] == 30
    json.dumps(block)


async def test_switch_over_ready_when_every_check_is_ok(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    from datetime import UTC, datetime

    hass.config_entries.async_update_entry(
        setup_integration,
        options={**setup_integration.options, "ev_grid_import_limit_kw": 9.0},
    )
    shadow = setup_integration.runtime_data.ems_shadow
    shadow._ev_plan_restore_outcome = "restored"
    shadow.ev_write.last_written = 10.0
    shadow.ev_write.written_at = datetime.now(UTC)
    shadow.ev_write.readback_matches_write = True
    block = (await async_get_config_entry_diagnostics(hass, setup_integration))[
        "ev_switch_over"
    ]
    assert block["ready_for_live"] is True
    assert block["blocking_check"] is None


def test_switch_over_builder_edge_cases() -> None:
    from custom_components.alpha_ems_manager.ems.ev.switch_over import (
        build_switch_over,
    )

    assert build_switch_over("shadow", None, 30)["ready_for_live"] is False
    assert build_switch_over(None, [], 30)["blocking_check"] is None
    block = build_switch_over(
        "live", [{"name": "a", "status": "ok"}, {"name": "b", "status": "missing"}], 30
    )
    assert (block["blocking_check"], block["blocking_status"]) == ("b", "missing")


async def test_switch_over_reports_the_write_gate(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    off = (await async_get_config_entry_diagnostics(hass, setup_integration))[
        "ev_switch_over"
    ]
    assert off["write_gate_enabled"] is False
    assert off["write_gate_blocker"] is None
    hass.config_entries.async_update_entry(
        setup_integration,
        options={**setup_integration.options, "ev_require_exit_checks": True},
    )
    on = (await async_get_config_entry_diagnostics(hass, setup_integration))[
        "ev_switch_over"
    ]
    assert on["write_gate_enabled"] is True
    # The first non-green check other than the exempt read-back is named.
    assert on["write_gate_blocker"] in {
        "plan_restore_after_restart",
        "import_limit_known",
    }


def test_write_gate_blocker_exempts_readback_and_handles_empty() -> None:
    from custom_components.alpha_ems_manager.ems.ev.switch_over import (
        write_gate_blocker,
    )

    only_readback = [
        {"name": "charger_write_readback", "status": "unknown"},
        {"name": "plan_restore_after_restart", "status": "ok"},
    ]
    assert write_gate_blocker(only_readback) is None
    assert write_gate_blocker([]) == "checks_unavailable"
    assert write_gate_blocker(None) == "checks_unavailable"
