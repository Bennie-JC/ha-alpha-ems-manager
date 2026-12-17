"""Per-case assertions of the install-type matrix (minimal, pairwise, full).

Every case checks five things: setup succeeds (an upgrade first runs the
migration from a synthetic beta.61 entry), only the relevant option steps,
fields and dashboard views exist, the LP solves a day, nothing is written while
shadow mode is on, and the health check reports no unexpected problem.
Installations come from ``scenarios_adapter`` only; data is synthetic.
"""

from __future__ import annotations

from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant, ServiceRegistry

from custom_components.alpha_ems_manager.config_flow import (
    _ALWAYS_SOURCE_PAGES,
    ADVANCED_MENU_STEPS,
    options_menu_steps,
)
from custom_components.alpha_ems_manager.const import (
    CONF_AIRCO_PLANNING_ENABLED,
    CONF_BOILER_PLANNING_ENABLED,
    CONF_EV_PLANNING_ENABLED,
    CONF_STEERING,
    CONFIG_ENTRY_MINOR_VERSION,
    CONTROL_MODE_ACTIVE,
    CONTROL_MODE_TRIAL,
    STEERING_EMS_LP,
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
from tests.tariff_fixtures import confirmed_tariffs  # noqa: F401

from ...forecast_helpers import NORMAL, history_before, local, refresh_at, seed
from ...frank_capture import synthetic_day
from ...test_beta24_live_charge import LiveSurface, charge_now_price, install_lp_targets
from ...test_economic_published import allow_trading
from .cases import FLAGS, PATH_FRESH, PATH_UPGRADE, Case, select
from .conftest import case_id
from .scenarios_adapter import BETA61_MINOR_VERSION, scenario_for, wizard_profile

# Steering tests are about the plan, not the tariff safeguard (lesson 78157751).
pytestmark = pytest.mark.usefixtures("confirmed_tariffs")


@pytest.fixture(autouse=True)
def _confirmed_health_terms(monkeypatch):
    """Report the synthetic tariffs as confirmed in the health inputs too.

    The ``confirmed_tariffs`` fixture confirms what the runner derives; the health
    check reads the bundled registry, whose profile stays unconfirmed (#1206). The
    problem it raises is covered by ``tests/test_tariff_notice.py``; this matrix is
    about the install types, not the tariff safeguard.
    """
    from custom_components.alpha_ems_manager.ems_runtime import health_collect

    original = health_collect.registry_health
    monkeypatch.setattr(
        health_collect,
        "registry_health",
        lambda *a, **k: {**original(*a, **k), "uncertain": ()},
    )


#: Entity-selection keys that exist only for one kind of hardware. The grid,
#: solar and battery pages are always listed (#1580, f69b188), so only the
#: hardware-dependent EV page is pinned here.
#: The charger write target lives on the always-present control targets page.
_HARDWARE_KEYS = {"ev": {CONF_EV_PLANNING_ENABLED}}
#: Options-menu step that exists only when the hardware is present.
_STEP_OF_FLAG = {"ev": "ev"}


def assert_no_writes(writes: list[tuple[Any, ...]]) -> None:
    """Fail when a service call was recorded (shadow mode must not write)."""
    assert not writes, f"service calls in shadow mode: {writes}"


def _expected_steps(case: Case) -> list[str]:
    # #1580 made the grid, solar and battery pages unconditional.
    categories = set(_ALWAYS_SOURCE_PAGES)
    if case.has("ev"):
        categories.add("ev")
    if case.has("boiler") or case.has("heat_pump"):
        categories.add("heating")
    # A UPS case stores the emergency settings, which lists the outage pages.
    if case.has("ups"):
        categories.add("outage")
    return [
        sub
        for step in options_menu_steps(categories)
        for sub in (ADVANCED_MENU_STEPS if step == "advanced_menu" else (step,))
    ]


def _dashboard_profile(case: Case) -> DashboardProfile:
    return DashboardProfile(
        has_pv=case.has("pv"),
        has_battery=case.has("battery"),
        has_ev=case.has("ev"),
        has_heating_cooling=case.has("heat_pump"),
        has_boiler=case.has("boiler"),
        has_boiler_plan=case.has("boiler"),
        has_outage_management=case.has("ups"),
    )


def _expected_views(case: Case) -> set[str]:
    views = {"plan", "flows", "expectations", "prices", "financial", "learning"}
    views.add("status")
    # The reserve view shows the reserve floor and rule (needs a battery, #1966)
    # and the outage-management cards (needs a UPS).
    if case.has("battery") or case.has("ups"):
        views.add("reserve")
    for flag, view in (("pv", "solar"), ("battery", "battery"), ("ev", "ev")):
        if case.has(flag):
            views.add(view)
    if case.has("heat_pump") or case.has("boiler"):
        views.add("thermal")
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
def surface(hass: HomeAssistant, control_surface: None) -> LiveSurface:
    """A control surface that answers writes, so a campaign can own a run."""
    return LiveSurface(hass)


@pytest.fixture
def writes(hass: HomeAssistant):
    """Record every service call made through ``hass.services.async_call``."""
    recorded: list[tuple[Any, ...]] = []

    real = ServiceRegistry.async_call

    async def record(registry, domain, service, data=None, *args, **kwargs):
        recorded.append((domain, service, data))
        # The call goes on, so a surface that answers writes keeps working.
        return await real(registry, domain, service, data, *args, **kwargs)

    with patch.object(ServiceRegistry, "async_call", autospec=True, side_effect=record):
        yield recorded


async def _option_steps(hass: HomeAssistant, entry) -> tuple[list[str], set[str]]:
    """Return the offered menu steps and every field key of those steps."""
    flows = hass.config_entries.options
    result = await flows.async_init(entry.entry_id)
    top = list(result["menu_options"])
    flows.async_abort(result["flow_id"])
    keys: set[str] = set()
    steps: list[str] = []
    for step in top:
        result = await flows.async_init(entry.entry_id)
        group = [step]
        if step == "advanced_menu":
            result = await flows.async_configure(
                result["flow_id"], {"next_step_id": step}
            )
            group = list(result["menu_options"])
            flows.async_abort(result["flow_id"])
        for sub in group:
            steps.append(sub)
            result = await flows.async_init(entry.entry_id)
            if step == "advanced_menu":
                result = await flows.async_configure(
                    result["flow_id"], {"next_step_id": step}
                )
            result = await flows.async_configure(
                result["flow_id"], {"next_step_id": sub}
            )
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
        assert not {"boiler", "airco"} & set(steps)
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


async def _drive_charge_campaign(
    hass: HomeAssistant, entry, frank, surface, mode: str, *, quarters: int = 5
) -> None:
    """Drive a charge campaign on the case's own entry in ``mode``.

    The situation is armed on purpose: command sending is enabled, grid charging
    is allowed, the day has a deep trough now and a dear evening, and the LP
    targets ask for a charge. Only the control mode differs between a run that
    writes and a run that must not.
    """
    # The LP steering publishes the targets. Changing the options reloads the
    # entry, so wait for the reload and only then take the new coordinator.
    options = {**entry.options, CONF_STEERING: STEERING_EMS_LP}
    hass.config_entries.async_update_entry(entry, options=options)
    await hass.async_block_till_done(wait_background_tasks=True)
    coordinator = entry.runtime_data
    coordinator.set_control_mode(mode)
    install_lp_targets(coordinator)
    # The targets come from the stubbed LP hook, so the runner never completes
    # a reserve attempt here (its inputs are not built). A UPS case has the
    # reserve on, and since #2522 the reserve gate holds the plan and the
    # floor-hold write until one attempt is done: mark it done, as it would be
    # after the first planning run of a live system.
    coordinator.ems_shadow._emergency._reserve_attempted = True
    seed(coordinator, history_before(NORMAL))
    frank.publish(today=synthetic_day(NORMAL, price_at=charge_now_price), tomorrow=None)
    allow_trading(
        coordinator,
        control_execution_enabled=True,
        allow_grid_charging=True,
        allow_battery_export=True,
        own_price_source_enabled=True,
        supplier_id="frank-energie",
        contract_id="dynamic",
    )
    for quarter in range(quarters):
        moment = local(NORMAL, 10 + quarter // 4, (quarter % 4) * 15)
        surface.at(moment)
        await refresh_at(coordinator, moment)
        await hass.async_block_till_done()
        assert coordinator.control_report["mode"] == mode


def _check_health(entry) -> None:
    coordinator = entry.runtime_data
    run_health(coordinator)
    results = coordinator.health_results
    assert results is not None
    problems = [r for r in results if r.severity == SEVERITY_PROBLEM]
    assert not problems, [(r.group, r.check_id) for r in problems]


async def _assert_case(
    hass: HomeAssistant,
    entry,
    case: Case,
    writes: list[tuple[Any, ...]],
    frank,
    surface,
) -> None:
    _check_setup(entry, case)
    await _check_options(hass, entry, case)
    _check_dashboard(case)
    _check_lp(case)
    await _drive_charge_campaign(hass, entry, frank, surface, CONTROL_MODE_TRIAL)
    assert_no_writes(writes)
    _check_health(entry)


async def test_minimal_case(
    hass, matrix_case, writes, source_entities, frank, surface, matrix_entry
) -> None:
    await _assert_case(hass, matrix_entry, matrix_case, writes, frank, surface)


@pytest.mark.parametrize("matrix_case", select("pairwise"), ids=case_id)
async def test_pairwise_case(
    hass, matrix_case, writes, source_entities, frank, surface, matrix_entry
) -> None:
    await _assert_case(hass, matrix_entry, matrix_case, writes, frank, surface)


@pytest.mark.slow
@pytest.mark.parametrize("matrix_case", select("full"), ids=case_id)
async def test_full_case(
    hass, matrix_case, writes, source_entities, frank, surface, matrix_entry
) -> None:
    await _assert_case(hass, matrix_entry, matrix_case, writes, frank, surface)


FULL_CASE = next(
    c for c in select("full") if c.path == PATH_FRESH and len(c.flags) == len(FLAGS)
)


def _arms_in_active_mode(case: Case) -> bool:
    """Whether the driven campaign writes in active mode: any battery.

    Since #2360 the charge load guard reduces the charge power when the house load
    is above the plan instead of dropping the row, so a case without PV (house load
    above the planned grid import) still arms, at the reduced power.
    """
    return case.has("battery")


@pytest.mark.parametrize("matrix_case", select("full"), ids=case_id)
@pytest.mark.slow
async def test_active_mode_arms_exactly_where_shadow_is_guarded(
    hass, matrix_case, writes, source_entities, frank, surface, matrix_entry
) -> None:
    """Arming proof: the same campaign writes in active mode where it can arm.

    The per-case shadow assertion is only meaningful for these cases, because
    only the mode keeps them from writing; the others are armed by nothing.
    """
    await _drive_charge_campaign(
        hass, matrix_entry, frank, surface, CONTROL_MODE_ACTIVE
    )
    assert bool(writes) == _arms_in_active_mode(matrix_case), writes
    if writes:
        with pytest.raises(AssertionError):
            assert_no_writes(writes)


@pytest.mark.parametrize("matrix_case", [FULL_CASE], ids=case_id)
async def test_shadow_guard_detects_a_write(
    hass, matrix_case, writes, source_entities, frank, surface, matrix_entry
) -> None:
    """A write inside shadow mode makes ``assert_no_writes`` fail."""
    await _drive_charge_campaign(hass, matrix_entry, frank, surface, CONTROL_MODE_TRIAL)
    assert_no_writes(writes)
    hass.services.async_register("number", "set_value", AsyncMock())
    await hass.services.async_call(
        "number",
        "set_value",
        {"entity_id": "number.synthetic_target", "value": 1},
    )
    assert writes
    with pytest.raises(AssertionError):
        assert_no_writes(writes)
