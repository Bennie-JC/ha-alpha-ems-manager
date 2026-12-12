"""compare_contracts: read-only service with a response, plus the diagnostics block."""

from __future__ import annotations

import json
from datetime import date
from unittest.mock import patch

from homeassistant.core import HomeAssistant

from custom_components.alpha_ems_manager.const import (
    DOMAIN,
    SERVICE_COMPARE_CONTRACTS,
    SERVICE_RELEASE,
    SERVICE_TAKE_OVER,
)
from custom_components.alpha_ems_manager.diagnostics import (
    async_get_config_entry_diagnostics,
)
from custom_components.alpha_ems_manager.ems.comparison.report import DISCLAIMERS
from custom_components.alpha_ems_manager.ems.tariffs.registry import (
    Component,
    Profile,
    Registry,
    Source,
)

N = 96


def _registry() -> Registry:
    comp = Component("purchase_markup", 0.02, "eur_per_kwh", True, None, True, None)
    src = Source("https://example.invalid", date(2027, 1, 5), date(2027, 1, 2))
    profiles = tuple(
        Profile("demo", cid, date(2000, 1, 1), None, 1, src, "quarter", "no", (comp,))
        for cid in ("own", "other")
    )
    return Registry(1, 1, None, profiles)  # type: ignore[arg-type]


def _inputs():
    flows = {f"demo/{c}": ([0.3] * N, [0.1] * N) for c in ("own", "other")}
    return {"market": [0.08] * N, "years": [2027] * N, "flows": flows}


async def _call(hass: HomeAssistant):
    return await hass.services.async_call(
        DOMAIN, SERVICE_COMPARE_CONTRACTS, {}, blocking=True, return_response=True
    )


async def test_service_returns_report_and_writes_nothing(
    hass: HomeAssistant, setup_integration
) -> None:
    coordinator = setup_integration.runtime_data
    object.__setattr__(coordinator.config, "supplier_id", "demo")
    object.__setattr__(coordinator.config, "contract_id", "own")
    object.__setattr__(
        coordinator.config, "user_terms", {"confirmed_profile_version": 1}
    )
    coordinator.comparison_inputs = _inputs
    owner_before = coordinator.battery_owner.state
    with (
        patch(
            "custom_components.alpha_ems_manager.services.load_bundled",
            return_value=_registry(),
        ),
        patch("custom_components.alpha_ems_manager.services.dt_util.now") as now,
    ):
        now.return_value.date.return_value = date(2027, 3, 1)
        out = await _call(hass)
    assert out["disclaimer"] == DISCLAIMERS
    assert [r["contract"] for r in out["contracts"]] == ["demo/own", "demo/other"]
    assert out["rules_reference_date"] == "2027-03-01"
    assert coordinator.battery_owner.state == owner_before
    json.dumps(out)


async def test_service_without_inputs_returns_reason(
    hass: HomeAssistant, setup_integration
) -> None:
    out = await _call(hass)
    assert out["contracts"] == []
    assert out["unavailable_reason"] == "no_supplier_selected"
    assert out["disclaimer"] == DISCLAIMERS


async def test_service_is_unregistered_after_last_entry_unloads(
    hass: HomeAssistant, setup_integration
) -> None:
    assert hass.services.has_service(DOMAIN, SERVICE_COMPARE_CONTRACTS)
    assert await hass.config_entries.async_unload(setup_integration.entry_id)
    await hass.async_block_till_done()
    assert not hass.services.has_service(DOMAIN, SERVICE_COMPARE_CONTRACTS)
    assert not hass.services.has_service(DOMAIN, SERVICE_TAKE_OVER)
    assert not hass.services.has_service(DOMAIN, SERVICE_RELEASE)


async def test_diagnostics_block_is_present(
    hass: HomeAssistant, setup_integration
) -> None:
    payload = await async_get_config_entry_diagnostics(hass, setup_integration)
    block = payload["contract_comparison"]
    assert set(block) >= {"disclaimer", "contracts", "rules_reference_date"}
    assert block["disclaimer"] == DISCLAIMERS
