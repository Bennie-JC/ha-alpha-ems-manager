"""Boiler control status from the writer outcome, not the plan (#5685)."""

from __future__ import annotations

import pytest

from custom_components.alpha_ems_manager.boiler_write import (
    BoilerControlStatus,
    BoilerWriteState,
    WriteResult,
    boiler_control_status,
)
from custom_components.alpha_ems_manager.diagnostics import _boiler_plan_report

from .test_boiler_plan_diagnostics import (  # noqa: F401
    SIGNAL,
    _coord,
    _fresh_tracker,
    _solve,
    confirmed_tariffs,
    no_registry_cache,
)

pytestmark = pytest.mark.usefixtures("confirmed_tariffs", "no_registry_cache")

ROWS = [0.0, 2.0, 2.0, 0.0] + [0.0] * 92


def _planned_coord(last_result=None, last_written_c=None):
    coord = _coord(SIGNAL, boiler=ROWS)
    _solve(coord)
    coord.ems_shadow.boiler_write.last_result = last_result
    coord.ems_shadow.boiler_write.last_written_c = last_written_c
    return coord


def test_never_ran() -> None:
    block = _boiler_plan_report(_planned_coord())
    assert (block["state"], block["reason"]) == ("not_executed", "writer_never_ran")
    assert block["plan_reason"] == "planned"
    assert block["writer_detail"] is None


def test_restored_no_run() -> None:
    block = _boiler_plan_report(_planned_coord(last_written_c=55.0))
    assert (block["state"], block["reason"]) == ("not_executed", "restored_no_run")


@pytest.mark.parametrize(
    "status", ["skipped", "invalid", "yield", "failed", "timeout", "verify_failed"]
)
def test_failed_statuses_are_not_executed_with_detail(status) -> None:
    coord = _planned_coord(WriteResult(status, "some_detail"))
    block = _boiler_plan_report(coord)
    assert (block["state"], block["reason"]) == ("not_executed", status)
    assert block["writer_detail"] == "some_detail"


def test_yield_with_cleared_setpoint_is_yield_not_never_ran() -> None:
    block = _boiler_plan_report(
        _planned_coord(WriteResult("yield", "external_change"), None)
    )
    assert block["reason"] == "yield"


@pytest.mark.parametrize("detail", ["gate_closed", "mode_not_active"])
def test_gate_closed_is_skipped_with_gate_detail(detail) -> None:
    block = _boiler_plan_report(_planned_coord(WriteResult("skipped", detail)))
    assert (block["state"], block["reason"]) == ("not_executed", "skipped")
    assert block["writer_detail"] == detail


@pytest.mark.parametrize("status", ["written", "unchanged"])
def test_written_is_active_planned(status) -> None:
    block = _boiler_plan_report(_planned_coord(WriteResult(status), 55.0))
    assert (block["state"], block["reason"]) == ("active", "planned")


@pytest.mark.parametrize(
    ("planning", "plan_reason"),
    [
        ("off", "planning_off"),
        ("invalid_options", "invalid_options"),
        ("no_temperature_signal", "no_temperature_signal"),
        ("legionella_unreachable", "legionella_unreachable"),
        ("active", "no_solve_yet"),
        ("active", "solver_failed"),
        ("active", "boiler_not_modelled"),
        ("active", "zero_rows"),
    ],
)
def test_helper_passes_through(planning, plan_reason) -> None:
    ws = BoilerWriteState(last_result=WriteResult("failed", "x"))
    assert boiler_control_status(ws, plan_reason, planning) == BoilerControlStatus(
        planning, plan_reason, None
    )


def test_report_passes_through_and_keeps_plan_reason() -> None:
    block = _boiler_plan_report(_coord({}))
    assert (block["state"], block["reason"], block["plan_reason"]) == (
        "off",
        "planning_off",
        "planning_off",
    )


def test_helper_never_raises() -> None:
    assert boiler_control_status(None, "planned", "active") == BoilerControlStatus(
        "active", "planned", None
    )
