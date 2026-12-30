"""Execution progress compares AC with AC (issue #3740), through the coordinator."""

from __future__ import annotations

from dataclasses import replace
from datetime import timedelta
from types import SimpleNamespace

import pytest
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager.const import (
    CONTROL_MODE_TRIAL,
)
from custom_components.alpha_ems_manager.execution import QuarterRow, measure_progress

from .test_beta23_lifecycle_reporting import (
    TARGET_KWH,
    WINDOW_END,
    WINDOW_START,
    charge_publication,
    stage_b_coordinator,
)

pytestmark = pytest.mark.usefixtures("control_surface")

ONE_WAY = 0.9425


def _plan() -> SimpleNamespace:
    return SimpleNamespace(
        state=SimpleNamespace(
            energy_kwh=10.0, limits=SimpleNamespace(charge_efficiency=ONE_WAY)
        ),
        resumed=False,
    )


async def _progress_block(
    hass: HomeAssistant, entry: MockConfigEntry, monkeypatch, *, plan
) -> dict:
    coordinator = await stage_b_coordinator(hass, entry)
    half = WINDOW_START + (WINDOW_END - WINDOW_START) / 2
    dc = TARGET_KWH / 2 * ONE_WAY
    monkeypatch.setattr(
        coordinator,
        "_execution_progress",
        lambda run_id, plan: measure_progress(accumulated_kwh=dc, soc_delta_kwh=None),
    )
    monkeypatch.setattr(coordinator, "_objective_progress", lambda plan: None)
    monkeypatch.setattr(coordinator, "_execution_actuals", lambda plan: None)
    coordinator.execution_targets = (charge_publication(WINDOW_START),)
    coordinator._stage_b_report(
        plan=None,
        snapshot=None,
        now=WINDOW_START - timedelta(minutes=5),
        mode=CONTROL_MODE_TRIAL,
    )
    coordinator.execution_targets = (
        charge_publication(WINDOW_START + timedelta(minutes=15)),
    )
    report = coordinator._stage_b_report(
        plan=plan, snapshot=None, now=half, mode=CONTROL_MODE_TRIAL
    )
    return report["progress"]


async def test_an_on_plan_run_reports_no_shortfall_and_names_the_basis(
    hass: HomeAssistant, setup_integration: MockConfigEntry, monkeypatch
) -> None:
    block = await _progress_block(hass, setup_integration, monkeypatch, plan=_plan())
    assert block["ahead_or_behind_basis"] == "ac_from_dc"
    assert abs(block["ahead_or_behind_kwh"]) < 0.01


async def test_without_a_plan_efficiency_the_basis_says_unconverted(
    hass: HomeAssistant, setup_integration: MockConfigEntry, monkeypatch
) -> None:
    block = await _progress_block(hass, setup_integration, monkeypatch, plan=None)
    assert block["ahead_or_behind_basis"] == "unconverted"
    assert block["ahead_or_behind_kwh"] < -0.1


async def test_the_stage_b_report_shows_the_single_authority_option(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    """The report carries the option: True by default (D-0513), False once set."""
    coordinator = await stage_b_coordinator(hass, setup_integration)

    def run() -> dict:
        return coordinator._stage_b_report(
            plan=None, snapshot=None, now=WINDOW_START, mode=CONTROL_MODE_TRIAL
        )

    assert run()["execution_single_authority"] is True
    coordinator.config = replace(coordinator.config, execution_single_authority=False)
    assert run()["execution_single_authority"] is False


# ---------------------------------------------------------------------------
# #4989: power.running_row_kw, through the real call site and the helper
# ---------------------------------------------------------------------------


def _export_row_plan(kwh: float = 1.75, intent: str = "net_export") -> SimpleNamespace:
    """A plan whose one row covers the first quarter; a real QuarterRow."""
    row = QuarterRow(
        start=WINDOW_START,
        end=WINDOW_START + timedelta(minutes=15),
        battery_kwh=kwh,
        grid_authorised_kwh=0.0,
        grid_export_target_kwh=kwh,
        grid_export_caused_kwh=0.0,
        desired_grid_kw=-kwh * 4,
    )
    return SimpleNamespace(
        intent=intent, row_covering=lambda moment: row if row.covers(moment) else None
    )


def _helper(plan, now):
    from custom_components.alpha_ems_manager.coordinator import (
        AlphaEmsCoordinator,
    )

    return AlphaEmsCoordinator._running_row_export_kw(SimpleNamespace(_plan=plan), now)


def test_the_running_row_helper_returns_the_row_export_power() -> None:
    inside = WINDOW_START + timedelta(minutes=5)
    assert _helper(_export_row_plan(1.75), inside) == 7.0


def test_the_running_row_helper_is_none_without_an_open_row() -> None:
    after = WINDOW_START + timedelta(minutes=20)
    assert _helper(_export_row_plan(1.75), after) is None


def test_the_running_row_helper_is_none_for_other_intents_and_no_plan() -> None:
    inside = WINDOW_START + timedelta(minutes=5)
    assert _helper(_export_row_plan(1.75, intent="grid_charge"), inside) is None
    assert _helper(None, inside) is None


async def test_the_stage_b_report_publishes_the_helper_value(
    hass: HomeAssistant, setup_integration: MockConfigEntry, monkeypatch
) -> None:
    """The call site hands the helper's value (for ``now``) to the report."""
    coordinator = await stage_b_coordinator(hass, setup_integration)
    seen = []
    monkeypatch.setattr(
        coordinator,
        "_running_row_export_kw",
        lambda now: seen.append(now) or 7.0,
    )
    coordinator.execution_targets = (charge_publication(WINDOW_START),)
    now = WINDOW_START + timedelta(minutes=5)
    report = coordinator._stage_b_report(
        plan=None, snapshot=None, now=now, mode=CONTROL_MODE_TRIAL
    )
    assert seen == [now]
    assert report["power"]["running_row_kw"] == 7.0
    # The un-patched helper has no plan here: the report says 0.0, not null.
    monkeypatch.undo()
    coordinator._plan = None
    again = coordinator._stage_b_report(
        plan=None, snapshot=None, now=now, mode=CONTROL_MODE_TRIAL
    )
    assert again["power"]["running_row_kw"] == 0.0
