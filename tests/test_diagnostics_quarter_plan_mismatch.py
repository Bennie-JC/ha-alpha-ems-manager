"""Diagnostics flag ``quarter_plan_mismatch`` (#4971).

Mode: shadow. The block only reads the plan publication log and the frozen
quarter decision. The night case proves the executed plan is unchanged.
"""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace

import numpy as np
import pytest

from custom_components.alpha_ems_manager.diagnostics import _quarter_plan_mismatch
from custom_components.alpha_ems_manager.ems.execution.decision import (
    QuarterDecision,
)
from custom_components.alpha_ems_manager.ems.insight.plan_publication_log import (
    PlanPublicationLog,
)
from custom_components.alpha_ems_manager.ems.optimizer import build_and_solve

from .test_investment_plan_unchanged import _night_problem, _wear

START = datetime(2026, 12, 29, 19, 15, tzinfo=UTC)


def _decision(action="self_consume", refusal=None, hold_reason=None, start=START):
    return QuarterDecision(
        start, action, 0.0, None, None, 0.0, None, refusal, hold_reason
    )


def _coordinator(rows):
    log = PlanPublicationLog()
    log.record(START, [], rows)
    return SimpleNamespace(plan_publication_log=log)


def _row(action, start=START):
    return {"start": start.isoformat(), "action": action, "battery_kw": -7.0}


def test_export_row_with_self_consume_decision_is_a_mismatch() -> None:
    got = _quarter_plan_mismatch(_coordinator([_row("export")]), _decision())
    assert got == {
        "mismatch": True,
        "plan_action": "export",
        "decision_action": "self_consume",
        "reason": "unknown",
    }


@pytest.mark.parametrize(
    ("kwargs", "reason"),
    [
        ({"refusal": "purchase_refused"}, "decision_refusal"),
        ({"hold_reason": "hold_not_executable"}, "decision_hold"),
        ({"refusal": "x", "hold_reason": "y"}, "decision_refusal"),
        ({}, "unknown"),
    ],
)
def test_reason_follows_the_decision(kwargs, reason) -> None:
    got = _quarter_plan_mismatch(
        _coordinator([_row("discharge")]), _decision("hold", **kwargs)
    )
    assert got["mismatch"] is True
    assert got["reason"] == reason


def test_matching_plan_and_decision_is_no_mismatch() -> None:
    same = _quarter_plan_mismatch(_coordinator([_row("export")]), _decision("export"))
    assert same["mismatch"] is False
    calm = _quarter_plan_mismatch(
        _coordinator([_row("self_consume")]), _decision("self_consume")
    )
    assert calm["mismatch"] is False


def test_other_quarter_row_gives_no_plan_row() -> None:
    other = datetime(2026, 12, 29, 19, 30, tzinfo=UTC)
    got = _quarter_plan_mismatch(_coordinator([_row("export", other)]), _decision())
    assert got["mismatch"] is False
    assert got["reason"] == "no_plan_row"


def test_start_offsets_are_normalised() -> None:
    local = START.astimezone(datetime.now().astimezone().tzinfo)
    row = {"start": local.isoformat(), "action": "export", "battery_kw": -7.0}
    got = _quarter_plan_mismatch(_coordinator([row]), _decision())
    assert got["mismatch"] is True


@pytest.mark.parametrize(
    "coordinator",
    [
        SimpleNamespace(),
        SimpleNamespace(plan_publication_log=None),
        SimpleNamespace(
            plan_publication_log=SimpleNamespace(
                as_dict=lambda: (_ for _ in ()).throw(RuntimeError("boom"))
            )
        ),
    ],
)
def test_missing_or_broken_log_never_raises(coordinator) -> None:
    got = _quarter_plan_mismatch(coordinator, _decision())
    assert got["mismatch"] is False
    assert got["reason"] == "no_plan_row"


def test_decision_without_a_start_never_raises() -> None:
    got = _quarter_plan_mismatch(_coordinator([_row("export")]), SimpleNamespace())
    assert got["mismatch"] is False
    assert got["reason"] == "no_plan_row"


def test_night_plan_identical_with_the_mismatch_block() -> None:
    wear = _wear({}).eur_per_dc_kwh
    before = build_and_solve(_night_problem(wear))
    flagged = _quarter_plan_mismatch(_coordinator([_row("export")]), _decision())
    assert flagged["mismatch"] is True
    after = build_and_solve(_night_problem(wear))
    assert float(before.charge_ac_kwh.sum()) > 0.0
    assert np.array_equal(before.charge_ac_kwh, after.charge_ac_kwh)
    assert np.array_equal(before.discharge_ac_kwh, after.discharge_ac_kwh)
    assert np.array_equal(before.soc_kwh, after.soc_kwh)
    assert before.emergency_floor_kwh == after.emergency_floor_kwh
    assert before.physical_floor_kwh == after.physical_floor_kwh
