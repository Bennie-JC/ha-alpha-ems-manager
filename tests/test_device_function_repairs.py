"""Device functions: results on the coordinator and one repair issue per device."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import patch

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import issue_registry as ir
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager.const import (
    CONF_DEVICE_ROLES,
    CONF_DEVICE_ROLES_CONFIRMED,
    DEVICE_ROLES,
    DOMAIN,
)
from custom_components.alpha_ems_manager.ems.discovery.classify.appliance import (
    FUNCTIONS,
)
from custom_components.alpha_ems_manager.ems.discovery.confidence import Confidence
from custom_components.alpha_ems_manager.ems.discovery.snapshot import (
    AreaSnap,
    DeviceSnap,
    EntitySnap,
    RegistrySnapshot,
)
from custom_components.alpha_ems_manager.ems_runtime.device_functions import (
    FUNCTION_TO_ROLE,
    DeviceFunction,
    async_apply_device_functions,
    compute_device_functions,
    confirmed_device_ids,
    device_function_results,
    issue_id,
    with_confirmed,
)
from custom_components.alpha_ems_manager.repairs import (
    DeviceFunctionRepairFlow,
    async_create_fix_flow,
)

PLUG = "sensor.synthetic_plug_energy"
WASHER = "sensor.synthetic_washer_energy"
HEAT = "sensor.synthetic_heat_energy"
EXTERNAL = "alpha:external_kwh"


def snapshot(*, with_washer: bool = True) -> RegistrySnapshot:
    devices = [
        DeviceSnap("d_plug", name="Plug", area_id="a_hall"),
        DeviceSnap("d_heat", name="Heat pump", model="Heat pump HP1", area_id="a_hall"),
    ]
    entities = [
        EntitySnap(PLUG, device_id="d_plug", domain="sensor"),
        EntitySnap(HEAT, device_id="d_heat", domain="sensor"),
    ]
    if with_washer:
        devices.append(
            DeviceSnap(
                "d_wm",
                name="Washing machine",
                model="Washing machine WM1",
                area_id="a_kitchen",
            )
        )
        entities.append(EntitySnap(WASHER, device_id="d_wm", domain="sensor"))
    return RegistrySnapshot(
        devices=tuple(devices),
        entities=tuple(entities),
        areas=(AreaSnap("a_hall", "Hall"), AreaSnap("a_kitchen", "Kitchen")),
    )


def options(**roles: str) -> dict:
    return {CONF_DEVICE_ROLES: roles}


def test_mapping_covers_all_functions_with_stored_roles() -> None:
    assert set(FUNCTION_TO_ROLE) == set(FUNCTIONS)
    assert set(FUNCTION_TO_ROLE.values()) <= set(DEVICE_ROLES)
    assert FUNCTION_TO_ROLE["washing_machine"] == "deferrable"
    assert FUNCTION_TO_ROLE["heat_pump"] == "airco"


def test_entity_maps_to_its_device_and_external_id_is_skipped() -> None:
    opts = options(**{PLUG: "base", WASHER: "base", EXTERNAL: "boiler"})
    results = compute_device_functions(snapshot(), opts)
    assert set(results) == {PLUG, WASHER}
    assert results[WASHER].name == "Washing machine"
    assert results[WASHER].area == "Kitchen"
    assert results[WASHER].function == "washing_machine"
    assert results[WASHER].suggested_role == "deferrable"
    assert results[WASHER].confidence is Confidence.LIKELY
    assert results[PLUG].confidence is Confidence.UNCERTAIN
    assert results[PLUG].entity_ids == (PLUG,)
    # The stored role of an external statistic is left alone.
    assert opts[CONF_DEVICE_ROLES][EXTERNAL] == "boiler"


def test_confirmed_ids_upgrade_rule_and_marker() -> None:
    legacy = {CONF_DEVICE_ROLES: {"a": "boiler", "b": "base", "c": "ignore"}}
    assert confirmed_device_ids(legacy) == {"a", "c"}
    marked = {**legacy, CONF_DEVICE_ROLES_CONFIRMED: ["b"]}
    assert confirmed_device_ids(marked) == {"b"}
    assert confirmed_device_ids({}) == frozenset()


def test_with_confirmed_seeds_when_key_absent() -> None:
    opts = {CONF_DEVICE_ROLES: {"A": "boiler", "B": "base"}}
    assert with_confirmed(opts, ["C"]) == ["A", "C"]
    kept = {**opts, CONF_DEVICE_ROLES_CONFIRMED: ["B"]}
    assert with_confirmed(kept, ["C"]) == ["B", "C"]


def test_reader_sorts_and_handles_none() -> None:
    assert device_function_results(SimpleNamespace(device_functions=None)) == ()
    assert device_function_results(SimpleNamespace()) == ()

    def result(name: str, area: str | None) -> DeviceFunction:
        return DeviceFunction(name, area, "other", "base", Confidence.LIKELY, ())

    coordinator = SimpleNamespace(
        device_functions={
            "1": result("Zeta", "Hall"),
            "2": result("Alpha", "Kitchen"),
            "3": result("Beta", "Hall"),
        }
    )
    names = [r.name for r in device_function_results(coordinator)]
    assert names == ["Beta", "Zeta", "Alpha"]


def entry_for(hass: HomeAssistant, opts: dict) -> MockConfigEntry:
    entry = MockConfigEntry(domain=DOMAIN, data={}, options=opts)
    entry.add_to_hass(hass)
    entry.runtime_data = SimpleNamespace(device_functions=None)
    return entry


def issues(hass: HomeAssistant) -> set[str]:
    return {
        i
        for d, i in ir.async_get(hass).issues
        if d == DOMAIN and "device_function" in i
    }


async def apply(hass: HomeAssistant, entry: MockConfigEntry, snap=None) -> None:
    with patch(
        "custom_components.alpha_ems_manager.ems.discovery.reader.async_read_snapshot",
        return_value=snap or snapshot(),
    ):
        await async_apply_device_functions(hass, entry)


def stale_issue(hass: HomeAssistant, entry_id: str, stat_id: str) -> str:
    """Create an issue as beta.65 did and return its id."""
    stale = issue_id(entry_id, stat_id)
    ir.async_create_issue(
        hass,
        DOMAIN,
        stale,
        is_fixable=True,
        data={"entry_id": entry_id, "stat_id": stat_id, "suggested_role": "base"},
        severity=ir.IssueSeverity.WARNING,
        translation_key="device_function_unconfirmed",
        translation_placeholders={"name": "Plug", "area": "Hall"},
    )
    return stale


async def test_uncertain_unconfirmed_device_raises_no_issue(
    hass: HomeAssistant,
) -> None:
    opts = options(**{PLUG: "base", WASHER: "base"})
    entry = entry_for(hass, opts)
    await apply(hass, entry)
    assert issues(hass) == set()
    assert not [i for d, i in ir.async_get(hass).issues if d == DOMAIN]
    results = entry.runtime_data.device_functions
    assert set(results) == {PLUG, WASHER}
    assert results[PLUG].confidence is Confidence.UNCERTAIN
    # Roles and the confirmed marker are untouched; the device stays on base.
    assert entry.options == opts
    assert CONF_DEVICE_ROLES_CONFIRMED not in entry.options
    assert entry.options[CONF_DEVICE_ROLES][PLUG] == "base"


async def test_existing_issues_of_the_entry_are_deleted_on_setup(
    hass: HomeAssistant,
) -> None:
    entry = entry_for(hass, options(**{PLUG: "base"}))
    other = entry_for(hass, options(**{PLUG: "base"}))
    stale_issue(hass, entry.entry_id, PLUG)
    stale_issue(hass, entry.entry_id, "sensor.synthetic_gone_energy")
    kept = stale_issue(hass, other.entry_id, PLUG)
    ir.async_create_issue(
        hass,
        DOMAIN,
        "supplier_profile",
        is_fixable=False,
        severity=ir.IssueSeverity.WARNING,
        translation_key="supplier_profile",
    )
    await apply(hass, entry)
    assert issues(hass) == {kept}
    assert ir.async_get(hass).async_get_issue(DOMAIN, "supplier_profile")


async def test_explicit_non_base_role_raises_no_issue(hass: HomeAssistant) -> None:
    entry = entry_for(hass, options(**{PLUG: "boiler"}))
    await apply(hass, entry)
    assert issues(hass) == set()
    assert entry.options[CONF_DEVICE_ROLES][PLUG] == "boiler"


async def test_explicit_base_in_marker_raises_no_issue(hass: HomeAssistant) -> None:
    opts = {**options(**{PLUG: "base"}), CONF_DEVICE_ROLES_CONFIRMED: [PLUG]}
    entry = entry_for(hass, opts)
    await apply(hass, entry)
    assert issues(hass) == set()


async def test_external_statistic_raises_no_issue(hass: HomeAssistant) -> None:
    entry = entry_for(hass, options(**{EXTERNAL: "base"}))
    await apply(hass, entry)
    assert issues(hass) == set()
    assert entry.runtime_data.device_functions == {}


async def test_failure_never_raises_and_clears(hass: HomeAssistant) -> None:
    entry = entry_for(hass, options(**{PLUG: "base"}))
    stale_issue(hass, entry.entry_id, PLUG)
    with patch(
        "custom_components.alpha_ems_manager.ems.discovery.reader.async_read_snapshot",
        side_effect=RuntimeError("boom"),
    ):
        await async_apply_device_functions(hass, entry)
    assert entry.runtime_data.device_functions is None
    assert issues(hass) == set()


async def test_fix_flow_writes_role_and_marker_and_round_trips(
    hass: HomeAssistant,
) -> None:
    entry = entry_for(hass, options(**{PLUG: "base", WASHER: "boiler"}))
    stale = stale_issue(hass, entry.entry_id, PLUG)
    data = ir.async_get(hass).async_get_issue(DOMAIN, stale).data
    flow = await async_create_fix_flow(hass, stale, data)
    assert isinstance(flow, DeviceFunctionRepairFlow)
    flow.hass = hass
    form = await flow.async_step_init()
    assert form["type"] is FlowResultType.FORM
    selector = form["data_schema"].schema["role"]
    assert list(selector.config["options"]) == list(DEVICE_ROLES)
    assert PLUG not in str(form["description_placeholders"])
    # An out-of-set value is refused and writes nothing.
    bad = await flow.async_step_confirm({"role": "washing_machine"})
    assert bad["type"] is FlowResultType.ABORT
    assert entry.options[CONF_DEVICE_ROLES][PLUG] == "base"
    done = await flow.async_step_confirm({"role": "base"})
    assert done["type"] is FlowResultType.CREATE_ENTRY
    # Explicit base: marker seeded with the other non-base role, plus this id.
    assert set(entry.options[CONF_DEVICE_ROLES_CONFIRMED]) == {PLUG, WASHER}
    assert entry.options[CONF_DEVICE_ROLES][WASHER] == "boiler"
    await apply(hass, entry)
    assert issues(hass) == set()


async def test_fix_flow_preselects_suggested_role(hass: HomeAssistant) -> None:
    entry = entry_for(hass, options(**{HEAT: "base"}))
    await apply(hass, entry)
    result = entry.runtime_data.device_functions[HEAT]
    assert result.suggested_role == "airco"
    data = {"entry_id": entry.entry_id, "stat_id": HEAT, "suggested_role": "airco"}
    flow = DeviceFunctionRepairFlow(data)
    flow.hass = hass
    form = await flow.async_step_init()
    assert next(iter(form["data_schema"].schema)).default() == "airco"
    await flow.async_step_confirm({"role": "airco"})
    assert entry.options[CONF_DEVICE_ROLES][HEAT] == "airco"


async def test_unknown_entry_aborts(hass: HomeAssistant) -> None:
    flow = DeviceFunctionRepairFlow({"entry_id": "nope", "stat_id": PLUG})
    flow.hass = hass
    result = await flow.async_step_init()
    assert result["type"] is FlowResultType.ABORT


async def test_unknown_issue_id_is_still_an_error(hass: HomeAssistant) -> None:
    with pytest.raises(ValueError, match="unknown repair issue"):
        await async_create_fix_flow(hass, "nonsense", None)


async def _manager_start(hass: HomeAssistant, entry: MockConfigEntry, stat_id: str):
    """Start the fix flow the way the repairs panel does: through the manager."""
    from homeassistant.components.repairs.issue_handler import RepairsFlowManager
    from homeassistant.setup import async_setup_component

    from custom_components.alpha_ems_manager import repairs

    assert await async_setup_component(hass, "repairs", {})
    # Register this integration's repairs platform (as HA does on load).
    hass.data["repairs"]["platforms"] = {DOMAIN: repairs}
    manager = RepairsFlowManager(hass)
    result = await manager.async_init(
        DOMAIN, data={"issue_id": issue_id(entry.entry_id, stat_id)}
    )
    return manager, result


async def test_manager_start_shows_the_confirm_form_and_submit_writes(
    hass: HomeAssistant,
) -> None:
    stat = "sensor.test_plug_energy_import_2"
    entry = entry_for(hass, options(**{stat: "base", WASHER: "boiler"}))
    ir.async_create_issue(
        hass,
        DOMAIN,
        issue_id(entry.entry_id, stat),
        is_fixable=True,
        severity=ir.IssueSeverity.WARNING,
        translation_key="device_function_unconfirmed",
        data={"entry_id": entry.entry_id, "stat_id": stat, "suggested_role": "airco"},
    )
    manager, result = await _manager_start(hass, entry, stat)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "confirm"
    # The manager's schema refuses an invalid role before the step runs.
    from homeassistant.data_entry_flow import InvalidData

    with pytest.raises(InvalidData):
        await manager.async_configure(result["flow_id"], {"role": "nonsense"})
    assert entry.options[CONF_DEVICE_ROLES][stat] == "base"
    # A fresh start, then a valid submit.
    result = await manager.async_init(
        DOMAIN, data={"issue_id": issue_id(entry.entry_id, stat)}
    )
    assert result["step_id"] == "confirm"
    done = await manager.async_configure(result["flow_id"], {"role": "airco"})
    assert done["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options[CONF_DEVICE_ROLES][stat] == "airco"
    assert stat in entry.options[CONF_DEVICE_ROLES_CONFIRMED]


async def test_init_ignores_its_user_input(hass: HomeAssistant) -> None:
    entry = entry_for(hass, options(**{PLUG: "base"}))
    flow = DeviceFunctionRepairFlow({"entry_id": entry.entry_id, "stat_id": PLUG})
    flow.hass = hass
    result = await flow.async_step_init({"issue_id": "x"})
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "confirm"
