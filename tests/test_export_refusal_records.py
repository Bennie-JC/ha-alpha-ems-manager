"""First export refusal per published net_export quarter (#2730)."""

from __future__ import annotations

from datetime import timedelta
from types import SimpleNamespace
from typing import Any

import pytest

from custom_components.alpha_ems_manager.const import (
    EXECUTION_INTENT_GRID_CHARGE,
    EXECUTION_INTENT_NET_EXPORT,
)
from custom_components.alpha_ems_manager.coordinator import AlphaEmsCoordinator
from custom_components.alpha_ems_manager.execution import (
    ADMISSION_REFUSED_ABANDONED,
    ADMISSION_REFUSED_INTENT_NOT_EXECUTABLE,
    carry_plan_verbose,
)
from custom_components.alpha_ems_manager.safety import (
    EXPORT_REFUSE_NOT_EXPORT_INTENT,
    authorize_export,
)
from custom_components.alpha_ems_manager.storage import (
    MAX_PERSISTED_DIAGNOSTIC_RECORDS,
    sanitise_diagnostics_counters,
)

from .forecast_helpers import NORMAL, local
from .test_beta27_live_export import authorised
from .test_diagnostics import _counters_coordinator, _FakeStore

NOW = local(NORMAL, 10, 30)
START = NOW + timedelta(minutes=15)


def _coordinator() -> Any:
    coordinator = _counters_coordinator(_FakeStore())
    coordinator._carried = None
    return coordinator


def _run(intent: str) -> Any:
    return SimpleNamespace(
        intent=intent, target=SimpleNamespace(intent=intent, window_start=START)
    )


def test_admission_refusal_of_a_net_export_is_recorded_once() -> None:
    coordinator = _coordinator()
    coordinator._carried = _run(EXECUTION_INTENT_NET_EXPORT)
    # The real admission, with net_export not executable: no quarter exists.
    plan, refusal = carry_plan_verbose(
        None, [], NOW, run=coordinator._carried, executable_intents=frozenset()
    )
    assert plan is None and refusal == ADMISSION_REFUSED_INTENT_NOT_EXECUTABLE

    coordinator._note_admission_export_refusal(refusal, NOW)
    coordinator._note_admission_export_refusal(refusal, NOW + timedelta(seconds=30))

    assert list(coordinator._export_refusals) == [START.isoformat()]
    record = coordinator._export_refusals[START.isoformat()]
    assert record == {
        "kind": "export_not_armed",
        "quarter_start": START.isoformat(),
        "reason": ADMISSION_REFUSED_INTENT_NOT_EXECUTABLE,
        "source": "admission",
        "first_seen": NOW.isoformat(),
    }


def test_admission_refusal_of_another_intent_is_not_recorded() -> None:
    coordinator = _coordinator()
    coordinator._carried = _run(EXECUTION_INTENT_GRID_CHARGE)
    coordinator._note_admission_export_refusal("whatever", NOW)
    coordinator._carried = None
    coordinator._note_admission_export_refusal("whatever", NOW)
    coordinator._carried = _run(EXECUTION_INTENT_NET_EXPORT)
    coordinator._note_admission_export_refusal(None, NOW)
    assert coordinator._export_refusals == {}


@pytest.mark.parametrize(
    ("overrides", "expected"),
    [
        ({"intent": EXECUTION_INTENT_GRID_CHARGE}, EXPORT_REFUSE_NOT_EXPORT_INTENT),
        ({"allow_battery_export": False}, "battery_export_not_allowed"),
        ({"quarter_admitted": False}, None),
        ({"quarter_open": False}, None),
        ({"missing_entities": ("input_number.x",)}, None),
        ({"failsafe_available": False}, None),
        ({"conflicting_feature": True}, None),
        ({"foreign_dispatch": True}, None),
        ({"dispatch_active": True, "owned": False}, None),
        ({"dispatch_active": True, "causation_proven": False}, None),
        ({"coherent": False}, None),
        ({"soc_percent": None}, None),
        ({"soc_percent": 20.0}, None),
        ({"reserve_headroom_kwh": 0.0}, None),
        ({"battery_remaining_kwh": 0.0}, None),
        ({"grid_export_remaining_kwh": 0.0}, None),
        ({"inverter_max_discharge_kw": 1.0}, None),
        ({"site_export_limit_kw": 1.0}, None),
        ({"tick_cap_kw": 1.0}, None),
        ({"requested_kw": 0.05}, None),
    ],
)
def test_every_gate_refusal_is_recorded_with_its_exact_constant(
    overrides: dict, expected: str | None
) -> None:
    verdict = authorize_export(authorised(**overrides))
    assert not verdict.safe
    if expected is not None:
        assert verdict.inhibit_reason == expected
    coordinator = _coordinator()

    coordinator._note_export_refusal(START, verdict.inhibit_reason, "export_gate", NOW)

    record = coordinator._export_refusals[START.isoformat()]
    assert record["reason"] == verdict.inhibit_reason
    assert record["source"] == "export_gate"
    assert record["kind"] == "export_not_armed"


def test_abandoned_admission_code_is_recorded() -> None:
    coordinator = _coordinator()
    coordinator._note_export_refusal(
        START, ADMISSION_REFUSED_ABANDONED, "admission", NOW
    )
    assert (
        coordinator._export_refusals[START.isoformat()]["reason"]
        == ADMISSION_REFUSED_ABANDONED
    )


def test_only_the_first_refusal_per_quarter_is_kept() -> None:
    coordinator = _coordinator()
    coordinator._note_export_refusal(START, "first", "admission", NOW)
    coordinator._note_export_refusal(START, "second", "export_gate", NOW)
    assert coordinator._export_refusals[START.isoformat()]["reason"] == "first"
    assert len(coordinator._export_refusals) == 1


def test_the_record_dict_is_bounded_and_drops_the_oldest() -> None:
    coordinator = _coordinator()
    count = MAX_PERSISTED_DIAGNOSTIC_RECORDS + 1
    for index in range(count):
        coordinator._note_export_refusal(
            START + timedelta(minutes=15 * index), f"r{index}", "export_gate", NOW
        )
    assert len(coordinator._export_refusals) == MAX_PERSISTED_DIAGNOSTIC_RECORDS
    assert START.isoformat() not in coordinator._export_refusals
    assert (
        START + timedelta(minutes=15 * (count - 1))
    ).isoformat() in coordinator._export_refusals


def test_the_note_never_raises() -> None:
    coordinator = _coordinator()
    coordinator._note_export_refusal(None, "x", "admission", NOW)
    coordinator._note_export_refusal("not a datetime", "x", "admission", NOW)
    assert coordinator._export_refusals == {}


def test_round_trip_through_the_counters_block() -> None:
    store = _FakeStore()
    first = _counters_coordinator(store)
    first._note_export_refusal(START, "a", "admission", NOW)
    first._note_export_refusal(START + timedelta(minutes=15), "b", "export_gate", NOW)
    block = first._diagnostics_counters_block()
    assert isinstance(block["export_refusals"], list)
    store.diagnostics_counters = block

    second = _counters_coordinator(store)
    second._restore_diagnostics_counters()

    assert second._export_refusals == first._export_refusals


@pytest.mark.parametrize("bad", [None, "x", 5, {"a": 1}, [1, "x"], [{"reason": "r"}]])
def test_corrupt_or_missing_refusals_restore_as_empty(bad: Any) -> None:
    store = _FakeStore()
    store.diagnostics_counters = {"day": None, "export_refusals": bad}
    coordinator = _counters_coordinator(store)
    coordinator._restore_diagnostics_counters()
    assert coordinator._export_refusals == {}
    assert sanitise_diagnostics_counters({})["export_refusals"] == []


def test_refusals_appear_in_the_diagnostics_gap_report() -> None:
    coordinator = _coordinator()
    coordinator._note_dispatch_gap({"kind": "other"})
    coordinator._note_export_refusal(START, "r", "admission", NOW)
    kinds = [
        g["kind"] for g in AlphaEmsCoordinator.dispatch_gap_report.fget(coordinator)
    ]
    assert kinds == ["other", "export_not_armed"]
