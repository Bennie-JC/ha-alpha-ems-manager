"""The single import point between the matrix and an installation builder.

Installations come from workstream A's synthetic scenario library
(``tests/ems/discovery/scenarios``). A case maps to the named catalog scenario
when its flags match one exactly, otherwise to a scenario composed from the
library's own builders (``add_battery``, ``add_pv`` ...). Every one of the 64
flag combinations therefore has a scenario and no stub fallback is left. The
discovery classifiers turn the scenario into a profile; a fresh install then
completes the beta.62 setup wizard on that profile (detected, safety, missing,
supplier, preferences and summary steps). An upgraded install keeps the
beta.61 shape (flat data, no wizard). Nothing else in the package builds
installations (a test enforces that). Synthetic data only, no network.
"""

from __future__ import annotations

from typing import Any

from homeassistant.config_entries import SOURCE_USER
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager.const import (
    CONF_AIRCO_PLANNING_ENABLED,
    CONF_BATTERY_CAPACITY_KWH,
    CONF_BATTERY_MAX_CHARGE_KW,
    CONF_BATTERY_MAX_DISCHARGE_KW,
    CONF_BATTERY_MIN_SOC_PERCENT,
    CONF_BATTERY_POWER_ENTITY,
    CONF_BATTERY_POWER_SIGN,
    CONF_BATTERY_SOC_ENTITY,
    CONF_BOILER_PLANNING_ENABLED,
    CONF_EMERGENCY_BACKUP_MAX_KW,
    CONF_EMERGENCY_CRITICAL_LOAD_KW,
    CONF_EMERGENCY_HAS_BACKUP,
    CONF_EMERGENCY_RESERVE_ENABLED,
    CONF_EV_CHARGER_ENTITY,
    CONF_GRID_POWER_ENTITY,
    CONF_GRID_POWER_SIGN,
    CONF_HAS_PV,
    CONF_PV_POWER_ENTITY,
    CONFIG_ENTRY_MINOR_VERSION,
    DEFAULT_BATTERY_MIN_SOC_PERCENT,
    DEFAULT_BATTERY_POWER_SIGN,
    DEFAULT_GRID_POWER_SIGN,
    DOMAIN,
)
from custom_components.alpha_ems_manager.ems.discovery import RegistrySnapshot
from custom_components.alpha_ems_manager.ems.discovery.classify import (
    run_classifiers,
)
from custom_components.alpha_ems_manager.setup_profile import (
    InstallationProfile,
    ProfileItem,
    set_profile_provider,
)
from tests.conftest import GRID_POWER
from tests.ems.discovery.scenarios import ALL_SCENARIOS, Scenario
from tests.ems.discovery.scenarios.builders import (
    Builder,
    add_battery,
    add_climate,
    add_ev,
    add_grid_meter,
    add_inverter,
    add_pv,
    add_ups,
)

from .cases import PATH_UPGRADE, Case

#: Minor version a beta.61 entry carries; setup migrates it to the current one.
BETA61_MINOR_VERSION = 5

CHARGER_ENTITY = "sensor.synthetic_charger"
_PV_POWER = "sensor.synthetic_pv_power"
_BATTERY_SOC = "sensor.synthetic_battery_soc"
_BATTERY_POWER = "sensor.synthetic_battery_power"

#: Catalog scenario name -> the flag set it is the ground truth for.
_CATALOG_FLAGS: dict[str, frozenset[str]] = {
    "grid_only": frozenset(),
    "full": frozenset({"battery", "pv", "ev", "boiler", "heat_pump", "ups"}),
    "no_battery": frozenset({"pv"}),
    "no_pv": frozenset({"battery"}),
    "ev_only": frozenset({"ev"}),
    "boiler_only": frozenset({"boiler"}),
    "heat_pump": frozenset({"heat_pump"}),
    "ups_only": frozenset({"ups"}),
}

#: Round synthetic answers of the safety step (the user confirms them).
_SAFETY_ANSWERS: dict[str, Any] = {
    CONF_BATTERY_CAPACITY_KWH: 10.0,
    CONF_BATTERY_MAX_CHARGE_KW: 5.0,
    CONF_BATTERY_MAX_DISCHARGE_KW: 5.0,
    "grid_connection_kw": 17.0,
    CONF_BATTERY_MIN_SOC_PERCENT: DEFAULT_BATTERY_MIN_SOC_PERCENT,
    CONF_BATTERY_POWER_SIGN: DEFAULT_BATTERY_POWER_SIGN,
    CONF_GRID_POWER_SIGN: DEFAULT_GRID_POWER_SIGN,
}


def scenario_for(case: Case) -> Scenario:
    """Return the library scenario of ``case`` (catalog or composed)."""
    for name, flags in _CATALOG_FLAGS.items():
        if flags == case.flags:
            return ALL_SCENARIOS[name]()
    b = Builder()
    if case.has("battery") or case.has("pv"):
        inv = add_inverter(b, hybrid=case.has("battery") and case.has("pv"))
        if case.has("pv"):
            add_pv(b, inv)
        if case.has("battery"):
            add_battery(b, inv)
    add_grid_meter(b)
    if case.has("ev"):
        add_ev(b)
    if case.has("heat_pump"):
        add_climate(b, "heat_pump")
    if case.has("boiler"):
        add_climate(b, "boiler", boiler=True)
    if case.has("ups"):
        add_ups(b)
    return b.build(case.id)


def has_ups(scenario: Scenario) -> bool:
    """Return whether the scenario holds a UPS.

    Discovery has no UPS classifier yet (``profile.ups`` stays empty), so the
    scenario's own ground-truth counts decide.
    """
    return scenario.expected_counts.get("ups", 0) > 0


def wizard_profile(snapshot: RegistrySnapshot) -> InstallationProfile:
    """Map a scenario's discovered profile to the wizard's item profile.

    Presence comes from the discovery classifiers; the values are round
    synthetic numbers. Confidence is high, so the detected step lists them and
    the missing step only asks what the scenario does not contain.
    """
    found = run_classifiers(snapshot)
    items = [ProfileItem("grid", "connection_kw", 17.0, 0.95, "scenario")]
    if found.pv:
        items.append(ProfileItem("solar", "peak_kw", 5.0, 0.95, "scenario"))
    if found.batteries:
        items.append(ProfileItem("battery", "capacity_kwh", 10.0, 0.95, "scenario"))
    if found.evs or found.chargers:
        items.append(ProfileItem("ev", "present", True, 0.95, "scenario"))
    if found.boilers or found.climate:
        items.append(ProfileItem("heating", "boiler_present", True, 0.95, "scenario"))
    return InstallationProfile(
        tuple(items), sources=((CONF_GRID_POWER_ENTITY, GRID_POWER),)
    )


def build_installation(
    hass: HomeAssistant, case: Case, base_data: dict[str, Any]
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Register the synthetic entities of ``case``; return (data, options).

    ``base_data`` is the always-present config payload. A fresh install carries
    the flag settings as options; an upgraded one has them in its data (the
    shape older releases stored) and starts with empty options. The flags are
    read from the library scenario's discovered profile, not from the case.
    """
    scenario = scenario_for(case)
    found = run_classifiers(scenario.snapshot)
    settings: dict[str, Any] = {}
    states = hass.states
    if found.batteries:
        states.async_set(_BATTERY_SOC, 55, {"unit_of_measurement": "%"})
        states.async_set(_BATTERY_POWER, -664, {"unit_of_measurement": "W"})
        settings[CONF_BATTERY_SOC_ENTITY] = _BATTERY_SOC
        settings[CONF_BATTERY_POWER_ENTITY] = _BATTERY_POWER
    settings[CONF_HAS_PV] = bool(found.pv)
    if found.pv:
        states.async_set(_PV_POWER, 3000, {"unit_of_measurement": "W"})
        settings[CONF_PV_POWER_ENTITY] = _PV_POWER
    if found.chargers:
        states.async_set(CHARGER_ENTITY, 0, {"unit_of_measurement": "W"})
        settings[CONF_EV_CHARGER_ENTITY] = CHARGER_ENTITY
    if found.boilers:
        settings[CONF_BOILER_PLANNING_ENABLED] = True
    if found.climate:
        settings[CONF_AIRCO_PLANNING_ENABLED] = True
    if has_ups(scenario):
        settings[CONF_EMERGENCY_RESERVE_ENABLED] = True
        settings[CONF_EMERGENCY_HAS_BACKUP] = True
        settings[CONF_EMERGENCY_BACKUP_MAX_KW] = 5.0
        settings[CONF_EMERGENCY_CRITICAL_LOAD_KW] = 1.0
    # Keys of an absent device must not leak in from the base payload.
    data = {k: v for k, v in base_data.items() if k not in _flag_keys(found)}
    if case.path == PATH_UPGRADE:
        return {**data, **settings}, {}
    return data, settings


def _flag_keys(found: Any) -> set[str]:
    keys = set()
    if not found.batteries:
        keys |= {CONF_BATTERY_SOC_ENTITY, CONF_BATTERY_POWER_ENTITY}
    if not found.pv:
        keys.add(CONF_PV_POWER_ENTITY)
    return keys


async def run_wizard(hass: HomeAssistant, case: Case) -> dict[str, Any]:
    """Complete the guided wizard on ``case``'s profile; return its entry data."""
    profile = wizard_profile(scenario_for(case).snapshot)
    set_profile_provider(lambda _hass: profile)
    try:
        flows = hass.config_entries.flow
        result = await flows.async_init(DOMAIN, context={"source": SOURCE_USER})
        result = await flows.async_configure(result["flow_id"], {})
        while result["type"] is FlowResultType.FORM:
            step = result["step_id"]
            if step == "safety":
                answers = dict(_SAFETY_ANSWERS)
            elif step == "missing":
                # Only what the scenario lacks: no EV, no PV peak.
                answers = {
                    str(k): (False if str(k) == "ev_present" else 0.1)
                    for k in result["data_schema"].schema
                }
            else:
                answers = {}
            result = await flows.async_configure(result["flow_id"], answers)
    finally:
        set_profile_provider(None)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    # Absent equipment keeps no placeholder answers from the missing step.
    data = dict(result["data"])
    if not wizard_has(profile, "solar"):
        data.pop("pv_peak_kw", None)
    return data


def wizard_has(profile: InstallationProfile, category: str) -> bool:
    return category in profile.categories()


async def setup_installation(
    hass: HomeAssistant, case: Case, base: MockConfigEntry
) -> MockConfigEntry:
    """Build ``case`` and set up its config entry (no network).

    A fresh install goes through the wizard; its answers sit on top of the
    base payload and the flag settings. The entry the wizard created is
    replaced by a fully populated one, so setup runs once, on complete data.
    """
    data, options = build_installation(hass, case, dict(base.data))
    if case.path != PATH_UPGRADE:
        wizard_data = await run_wizard(hass, case)
        for stray in hass.config_entries.async_entries(DOMAIN):
            await hass.config_entries.async_remove(stray.entry_id)
        data = {**data, **wizard_data}
    entry = MockConfigEntry(
        domain=DOMAIN,
        title=base.title,
        data=data,
        options=options,
        version=base.version,
        minor_version=(
            BETA61_MINOR_VERSION
            if case.path == PATH_UPGRADE
            else CONFIG_ENTRY_MINOR_VERSION
        ),
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry
