"""Per-case assertions of the install-type matrix (minimal, pairwise, full).

Every case checks five things: setup succeeds (an upgrade first runs the
migration from a synthetic beta.61 entry), only the relevant option steps,
fields and dashboard views exist, the LP solves a day, nothing is written while
shadow mode is on, and the health check reports no unexpected problem.
Installations come from ``scenarios_adapter`` only; data is synthetic.
"""

from __future__ import annotations

from typing import Any
from unittest.mock import patch

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant, ServiceRegistry

from custom_components.alpha_ems_manager.config_flow import options_menu_steps
from custom_components.alpha_ems_manager.const import (
    CONF_AIRCO_PLANNING_ENABLED,
    CONF_BATTERY_POWER_ENTITY,
    CONF_BATTERY_SOC_ENTITY,
    CONF_BOILER_PLANNING_ENABLED,
    CONF_EV_CHARGER_ENTITY,
    CONF_PV_POWER_ENTITY,
    CONFIG_ENTRY_MINOR_VERSION,
    CONTROL_MODE_SHADOW,
)
from custom_components.alpha_ems_manager.dashboard.generator import build_dashboard
from custom_components.alpha_ems_manager.dashboard.profile_stub import (
    InstallationProfile as DashboardProfile,
)
from custom_components.alpha_ems_manager.ems.assets.battery import (
    BatterySpec,
    EfficiencyBand,
)
from custom_components.alpha_ems_manager.ems.assets.pv import InverterSpec
from custom_components.alpha_ems_manager.ems.health import SEVERITY_PROBLEM
from custom_components.alpha_ems_manager.ems.optimizer import Problem, solve_plan
from custom_components.alpha_ems_manager.ems.optimizer.solver import highspy_available
from custom_components.alpha_ems_manager.ems_runtime.health_collect import run_health
from custom_components.alpha_ems_manager.setup_profile import set_profile_provider

from .cases import PATH_UPGRADE, Case, select
from .conftest import case_id
from .scenarios_adapter import BETA61_MINOR_VERSION, scenario_for, wizard_profile

#: Entity-selection keys that exist only for one kind of hardware.
_HARDWARE_KEYS = {
    "battery": {CONF_BATTERY_SOC_ENTITY, CONF_BATTERY_POWER_ENTITY},
    "pv": {CONF_PV_POWER_ENTITY},
    "ev": {CONF_EV_CHARGER_ENTITY},
}
#: Options-menu step that exists only when the hardware is present.
_STEP_OF_FLAG = {"battery": "battery", "pv": "solar", "ev": "ev"}


def assert_no_writes(writes: list[tuple[Any, ...]]) -> None:
    """Fail when a service call was recorded (shadow mode must not write)."""
    assert not writes, f"service calls in shadow mode: {writes}"


def _expected_steps(case: Case) -> list[str]:
    categories = {"grid"}
    for flag, category in (
        ("pv", "solar"),
        ("battery", "battery"),
        ("ev", "ev"),
    ):
        if case.has(flag):
            categories.add(category)
    if case.has("boiler") or case.has("heat_pump"):
        categories.add("heating")
    return options_menu_steps(categories)


def _dashboard_profile(case: Case) -> DashboardProfile:
    return DashboardProfile(
        has_pv=case.has("pv"),
        has_battery=case.has("battery"),
        has_ev=case.has("ev"),
        has_heating_cooling=case.has("heat_pump"),
        has_boiler=case.has("boiler"),
        has_outage_management=case.has("ups"),
    )


def _expected_views(case: Case) -> set[str]:
    views = {"plan", "flows", "expectations", "prices", "financial", "learning"}
    views.add("status")
    for flag, view in (("pv", "solar"), ("battery", "battery"), ("ev", "ev")):
        if case.has(flag):
            views.add(view)
    if case.has("heat_pump") or case.has("boiler"):
        views.add("thermal")
    if case.has("battery") or case.has("ups"):
        views.add("reserve")
    return views


def _lp_problem(case: Case) -> Problem:
    """One synthetic day (96 quarters) shaped by the case's hardware."""
    n = 96
    prices = [0.30 if 68 <= q < 84 else 0.10 for q in range(n)]
    pv = (
        [0.4 if 32 <= q < 64 else 0.0 for q in range(n)]
        if case.has("pv")
        else [0.0] * n
    )
    load = [0.15 + (0.2 if case.has("ev") and q < 24 else 0.0) for q in range(n)]
    # An absent battery is a negligible one: the model needs a positive capacity.
    capacity = 10.0 if case.has("battery") else 0.01
    return Problem(
        steps=n,
        step_h=0.25,
        import_price=prices,
        export_price=[0.05] * n,
        load_kwh=load,
        pv_kwh=pv,
        battery=BatterySpec(
            capacity_kwh=capacity,
            min_soc_frac=0.1,
            max_soc_frac=0.9,
            bands=(EfficiencyBand(5.0, 0.95, 0.95),),
        ),
        inverter=InverterSpec(max_ac_kw=10.0, curtail_supported=False),
        soc0_kwh=0.5 * capacity,
    )


@pytest.fixture(params=select("minimal"), ids=case_id)
def matrix_case(request: pytest.FixtureRequest) -> Case:
    return request.param


@pytest.fixture
def writes(hass: HomeAssistant):
    """Record every service call made through ``hass.services.async_call``."""
    recorded: list[tuple[Any, ...]] = []

    async def record(_registry, domain, service, data=None, *args, **kwargs):
        recorded.append((domain, service, data))

    with patch.object(ServiceRegistry, "async_call", autospec=True, side_effect=record):
        yield recorded


async def _option_steps(hass: HomeAssistant, entry) -> tuple[list[str], set[str]]:
    """Return the offered menu steps and every field key of those steps."""
    flows = hass.config_entries.options
    result = await flows.async_init(entry.entry_id)
    steps = list(result["menu_options"])
    flows.async_abort(result["flow_id"])
    keys: set[str] = set()
    for step in steps:
        result = await flows.async_init(entry.entry_id)
        result = await flows.async_configure(result["flow_id"], {"next_step_id": step})
        schema = result.get("data_schema")
        keys |= {str(k) for k in (schema.schema if schema else {})}
        flows.async_abort(result["flow_id"])
    return steps, keys


def _check_setup(entry, case: Case) -> None:
    assert entry.state is ConfigEntryState.LOADED
    # An upgrade started below the current minor version and was migrated.
    assert entry.minor_version == CONFIG_ENTRY_MINOR_VERSION
    if case.path == PATH_UPGRADE:
        assert BETA61_MINOR_VERSION < CONFIG_ENTRY_MINOR_VERSION


async def _check_options(hass: HomeAssistant, entry, case: Case) -> None:
    # The wizard reset the provider; offer the case's own profile to the flow.
    profile = wizard_profile(scenario_for(case).snapshot)
    set_profile_provider(lambda _hass: profile)
    try:
        steps, keys = await _option_steps(hass, entry)
    finally:
        set_profile_provider(None)
    assert steps == _expected_steps(case)
    for flag, step in _STEP_OF_FLAG.items():
        if not case.has(flag):
            assert step not in steps
            assert not (_HARDWARE_KEYS[flag] & keys), flag
    if not (case.has("boiler") or case.has("heat_pump")):
        assert "heating" not in steps
        assert not ({CONF_BOILER_PLANNING_ENABLED, CONF_AIRCO_PLANNING_ENABLED} & keys)


def _check_dashboard(case: Case) -> None:
    config = build_dashboard(
        _dashboard_profile(case), resolve=lambda key: f"sensor.{key}"
    )
    assert {view["path"] for view in config["views"]} == _expected_views(case)


def _check_lp(case: Case) -> None:
    if not highspy_available():
        pytest.skip("highspy is not available")
    plan = solve_plan(_lp_problem(case))
    assert plan.status == "Optimal"
    assert len(plan.steps) == 96
    if not case.has("battery"):
        assert all(
            step.charge_ac_kwh + step.discharge_ac_kwh < 0.01 for step in plan.steps
        )


async def _run_shadow_cycle(hass: HomeAssistant, entry) -> None:
    coordinator = entry.runtime_data
    coordinator.set_control_mode(CONTROL_MODE_SHADOW)
    await coordinator.async_refresh()
    await hass.async_block_till_done()


def _check_health(entry) -> None:
    coordinator = entry.runtime_data
    run_health(coordinator)
    results = coordinator.health_results
    assert results is not None
    problems = [r for r in results if r.severity == SEVERITY_PROBLEM]
    assert not problems, [(r.group, r.check_id) for r in problems]


async def _assert_case(
    hass: HomeAssistant, entry, case: Case, writes: list[tuple[Any, ...]]
) -> None:
    _check_setup(entry, case)
    await _check_options(hass, entry, case)
    _check_dashboard(case)
    _check_lp(case)
    await _run_shadow_cycle(hass, entry)
    assert_no_writes(writes)
    _check_health(entry)


async def test_minimal_case(
    hass, matrix_case, writes, source_entities, matrix_entry
) -> None:
    await _assert_case(hass, matrix_entry, matrix_case, writes)


@pytest.mark.parametrize("matrix_case", select("pairwise"), ids=case_id)
async def test_pairwise_case(
    hass, matrix_case, writes, source_entities, matrix_entry
) -> None:
    await _assert_case(hass, matrix_entry, matrix_case, writes)


@pytest.mark.slow
@pytest.mark.parametrize("matrix_case", select("full"), ids=case_id)
async def test_full_case(
    hass, matrix_case, writes, source_entities, matrix_entry
) -> None:
    await _assert_case(hass, matrix_entry, matrix_case, writes)


@pytest.mark.parametrize("matrix_case", [select("full")[-1]], ids=case_id)
async def test_shadow_guard_detects_a_write(
    hass, matrix_case, writes, source_entities, matrix_entry
) -> None:
    """A write inside shadow mode makes ``assert_no_writes`` fail."""
    await _run_shadow_cycle(hass, matrix_entry)
    assert_no_writes(writes)
    await hass.services.async_call(
        "number",
        "set_value",
        {"entity_id": "number.synthetic_target", "value": 1},
    )
    assert writes
    with pytest.raises(AssertionError):
        assert_no_writes(writes)
