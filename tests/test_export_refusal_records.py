"""First export refusal per published net_export quarter (#2730)."""

from __future__ import annotations

from datetime import timedelta
from types import SimpleNamespace
from typing import Any

import pytest

from custom_components.alpha_ems_manager import const
from custom_components.alpha_ems_manager import coordinator as coordinator_module
from custom_components.alpha_ems_manager.const import (
    EXECUTION_INTENT_GRID_CHARGE,
    EXECUTION_INTENT_NET_EXPORT,
)
from custom_components.alpha_ems_manager.coordinator import AlphaEmsCoordinator
from custom_components.alpha_ems_manager.execution import (
    ADMISSION_REFUSED_ABANDONED,
    ADMISSION_REFUSED_INTENT_NOT_EXECUTABLE,
    CarryOutcome,
    carry_plan_verbose,
)
from custom_components.alpha_ems_manager.safety import (
    EXPORT_REFUSE_DISPATCH_FOREIGN,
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
        "reasons": ADMISSION_REFUSED_INTENT_NOT_EXECUTABLE,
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


#: One spoiled field per refusing check of ``authorize_export``, with the constant
#: that check must report. ``EXPORT_REFUSE_SIGN`` is the last check and cannot be
#: reached: ``power >= CONTROL_MIN_POWER_KW`` (> 0) refuses first, see below.
GATE_CASES: tuple[tuple[dict, str], ...] = (
    ({"intent": EXECUTION_INTENT_GRID_CHARGE}, const.EXPORT_REFUSE_NOT_EXPORT_INTENT),
    ({"allow_battery_export": False}, const.EXPORT_REFUSE_NOT_ALLOWED),
    ({"quarter_admitted": False}, const.EXPORT_REFUSE_NO_QUARTER),
    ({"quarter_open": False}, const.EXPORT_REFUSE_QUARTER_NOT_OPEN),
    ({"missing_entities": ("input_number.x",)}, const.EXPORT_REFUSE_MISSING_ENTITY),
    ({"failsafe_available": False}, const.EXPORT_REFUSE_NO_FAILSAFE),
    ({"conflicting_feature": True}, const.EXPORT_REFUSE_CONFLICTING_FEATURE),
    ({"foreign_dispatch": True}, const.EXPORT_REFUSE_DISPATCH_FOREIGN),
    ({"dispatch_active": True, "owned": False}, const.EXPORT_REFUSE_NOT_OWNED),
    (
        {"dispatch_active": True, "causation_proven": False},
        const.EXPORT_REFUSE_RECORD_MISMATCH,
    ),
    ({"coherent": False}, const.EXPORT_REFUSE_INCOHERENT),
    ({"soc_percent": None}, const.EXPORT_REFUSE_SOC_UNUSABLE),
    ({"soc_percent": 20.0}, const.EXPORT_REFUSE_MIN_SOC),
    ({"reserve_headroom_kwh": 0.0}, const.EXPORT_REFUSE_RESERVE_FLOOR),
    ({"battery_remaining_kwh": 0.0}, const.EXPORT_REFUSE_NO_BATTERY_ALLOWANCE),
    ({"grid_export_remaining_kwh": 0.0}, const.EXPORT_REFUSE_NO_EXPORT_TARGET),
    ({"inverter_max_discharge_kw": 1.0}, const.EXPORT_REFUSE_INVERTER_LIMIT),
    ({"site_export_limit_kw": 1.0}, const.EXPORT_REFUSE_SITE_EXPORT_LIMIT),
    ({"tick_cap_kw": 1.0}, const.EXPORT_REFUSE_TICK_HORIZON),
    ({"requested_kw": 0.05}, const.EXPORT_REFUSE_BELOW_DEVICE_MINIMUM),
    (
        {
            "requested_kw": 999.0,
            "inverter_max_discharge_kw": None,
            "tick_cap_kw": None,
        },
        const.EXPORT_REFUSE_ABOVE_DEVICE_MAXIMUM,
    ),
)


@pytest.mark.parametrize(("overrides", "expected"), GATE_CASES)
def test_every_gate_refusal_is_recorded_with_its_exact_constant(
    overrides: dict, expected: str
) -> None:
    verdict = authorize_export(authorised(**overrides))
    # The expected constant is fixed by the case, not read back from the verdict.
    assert not verdict.safe
    assert verdict.inhibit_reason == expected
    coordinator = _coordinator()

    coordinator._note_export_refusal(START, verdict.inhibit_reason, "export_gate", NOW)

    record = coordinator._export_refusals[START.isoformat()]
    assert record["reason"] == expected
    assert record["source"] == "export_gate"
    assert record["kind"] == "export_not_armed"


def test_the_cases_cover_every_refusing_constant() -> None:
    """A new ``EXPORT_REFUSE_*`` constant fails here until a case names it."""
    declared = {
        value
        for name, value in vars(const).items()
        if name.startswith("EXPORT_REFUSE_")
    }
    covered = {expected for _overrides, expected in GATE_CASES}
    # The sign check is shadowed by the device-minimum check right before it.
    assert const.CONTROL_MIN_POWER_KW > 0.0
    assert declared - covered == {const.EXPORT_REFUSE_SIGN}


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


# -- through the real refresh (call sites in the coordinator) ------------------

from dataclasses import replace  # noqa: E402

from homeassistant.core import HomeAssistant  # noqa: E402

from tests.tariff_fixtures import confirmed_tariffs  # noqa: E402, F401

from .test_beta24_live_charge import (  # noqa: E402
    LiveSurface,
    owned_live_charge,
    step_once,
)
from .test_beta27_quarter_execution import install, quarter_at  # noqa: E402


@pytest.mark.usefixtures("control_surface", "confirmed_tariffs")
async def test_gate_hook_fires_through_a_real_refresh(
    hass: HomeAssistant,
    config_data: dict,
    source_entities: None,
    frank,
    live_surface,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The economic decision of the fixture is no export: keep Stage B's intent.
    monkeypatch.setattr(
        coordinator_module, "align_with_decision", lambda intent, *a, **k: intent
    )
    coordinator = await owned_live_charge(hass, config_data, frank, live_surface)
    install(
        coordinator,
        quarter_at(10, 45, intent=EXECUTION_INTENT_NET_EXPORT, battery=1.0, export=0.8),
    )
    coordinator._export_refusals = {}

    await step_once(hass, coordinator, live_surface, hour=10, minute=50)
    assert coordinator._quarter is not None
    records = list(coordinator._export_refusals.values())
    assert len(records) == 1
    assert records[0]["source"] == "export_gate"
    assert records[0]["quarter_start"] == local(NORMAL, 10, 45).isoformat()
    assert records[0]["reason"] == EXPORT_REFUSE_DISPATCH_FOREIGN
    # A later refresh with the same refusal keeps the first record.
    first = dict(records[0])
    await step_once(hass, coordinator, live_surface, hour=10, minute=51)
    assert list(coordinator._export_refusals.values()) == [first]


@pytest.mark.usefixtures("control_surface", "confirmed_tariffs")
async def test_admission_hook_fires_through_a_real_refresh(
    hass: HomeAssistant,
    config_data: dict,
    source_entities: None,
    frank,
    live_surface,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    coordinator = await owned_live_charge(hass, config_data, frank, live_surface)
    coordinator._export_refusals = {}
    coordinator._plan = None
    coordinator._quarter = None
    run = coordinator._carried
    assert run is not None
    export_run = replace(
        run, target=replace(run.target, intent=EXECUTION_INTENT_NET_EXPORT)
    )
    # Keep the published net_export run carried while its intent is not executable.
    monkeypatch.setattr(
        coordinator_module,
        "carry_forward",
        lambda *a, **k: CarryOutcome(carried=export_run),
    )
    monkeypatch.setattr(
        coordinator,
        "_executable_dispatch_intents",
        lambda: frozenset({EXECUTION_INTENT_GRID_CHARGE}),
    )

    await step_once(hass, coordinator, live_surface, hour=10, minute=50)

    assert coordinator._admission_refusal == ADMISSION_REFUSED_INTENT_NOT_EXECUTABLE
    records = list(coordinator._export_refusals.values())
    assert len(records) == 1
    assert records[0]["source"] == "admission"
    assert records[0]["reason"] == ADMISSION_REFUSED_INTENT_NOT_EXECUTABLE
    assert records[0]["quarter_start"] == export_run.target.window_start.isoformat()


@pytest.fixture
def live_surface(hass: HomeAssistant, control_surface: None) -> LiveSurface:
    """Return a control surface that responds to writes."""
    return LiveSurface(hass)


# -- partial delivery, planned/realised kWh, all reasons (#4915, shadow) --------


async def _finish_export(
    hass, config_data, frank, live_surface, *, target, realised, admission=None
):
    coordinator = await owned_live_charge(hass, config_data, frank, live_surface)
    quarter = quarter_at(
        10,
        45,
        intent=EXECUTION_INTENT_NET_EXPORT,
        battery=0.0,
        authorised=0.0,
        export=target,
    )
    install(coordinator, quarter)
    coordinator._quarter_grid_export_kwh = realised
    coordinator._admission_refusal = admission
    coordinator._record_completed_quarter(quarter, "expired")
    return coordinator, quarter


@pytest.mark.usefixtures("control_surface", "confirmed_tariffs")
async def test_partial_delivery_is_recorded_with_both_kwh_figures(
    hass, config_data, source_entities, frank, live_surface
) -> None:
    """AC-1."""
    coordinator, quarter = await _finish_export(
        hass, config_data, frank, live_surface, target=1.2, realised=0.3
    )
    record = coordinator._export_refusals[quarter.quarter_start.isoformat()]
    assert record["kind"] == "export_not_armed"
    assert record["reason"] == "export_undelivered"
    assert record["planned_kwh"] == 1.2
    assert record["realised_kwh"] == 0.3


@pytest.mark.parametrize("realised", [1.2, 1.195, 1.19])
@pytest.mark.usefixtures("control_surface", "confirmed_tariffs")
async def test_a_delivered_quarter_gets_no_record(
    hass, config_data, source_entities, frank, live_surface, realised
) -> None:
    """AC-2: within METER_AUDIT_TOLERANCE_KWH of the target (0.01) is delivered."""
    coordinator, _ = await _finish_export(
        hass, config_data, frank, live_surface, target=1.2, realised=realised
    )
    assert coordinator._export_refusals == {}


@pytest.mark.usefixtures("control_surface", "confirmed_tariffs")
async def test_zero_delivery_keeps_the_code_and_adds_the_kwh(
    hass, config_data, source_entities, frank, live_surface
) -> None:
    """AC-3."""
    coordinator, quarter = await _finish_export(
        hass, config_data, frank, live_surface, target=1.2, realised=0.0
    )
    record = coordinator._export_refusals[quarter.quarter_start.isoformat()]
    assert record["reason"] == "export_undelivered"
    assert record["reasons"] == "export_undelivered"
    assert record["planned_kwh"] == 1.2
    assert record["realised_kwh"] == 0.0


@pytest.mark.usefixtures("control_surface", "confirmed_tariffs")
async def test_an_earlier_refusal_stays_the_reason_and_reasons_has_both(
    hass, config_data, source_entities, frank, live_surface
) -> None:
    """AC-4: first code stays ``reason``; both in ``reasons``, no duplicates."""
    coordinator = await owned_live_charge(hass, config_data, frank, live_surface)
    quarter = quarter_at(
        10,
        45,
        intent=EXECUTION_INTENT_NET_EXPORT,
        battery=0.0,
        authorised=0.0,
        export=1.2,
    )
    install(coordinator, quarter)
    coordinator._note_export_refusal(
        quarter.quarter_start, ADMISSION_REFUSED_ABANDONED, "admission", NOW
    )
    coordinator._quarter_grid_export_kwh = 0.0
    coordinator._admission_refusal = None
    coordinator._record_completed_quarter(quarter, "expired")
    # A second finish (duplicate call) adds nothing.
    coordinator._record_completed_quarter(quarter, "expired")
    record = coordinator._export_refusals[quarter.quarter_start.isoformat()]
    assert record["reason"] == ADMISSION_REFUSED_ABANDONED
    assert record["reasons"] == f"{ADMISSION_REFUSED_ABANDONED},export_undelivered"


def test_reasons_are_bounded() -> None:
    coordinator = _coordinator()
    for index in range(20):
        coordinator._note_export_refusal(START, f"r{index}", "export_gate", NOW)
    record = coordinator._export_refusals[START.isoformat()]
    assert record["reason"] == "r0"
    assert (
        len(record["reasons"].split(","))
        == coordinator_module.EXPORT_REFUSAL_REASONS_MAX
    )


def test_new_fields_survive_the_real_save_and_restore() -> None:
    """AC-5: through sanitise_diagnostics_counters and the counters block."""
    store = _FakeStore()
    first = _counters_coordinator(store)
    first._note_export_refusal(START, "admission_abandoned", "admission", NOW)
    first._note_export_refusal(
        START,
        "export_undelivered",
        "quarter_end",
        NOW,
        planned_kwh=1.2,
        realised_kwh=0.3,
    )
    block = sanitise_diagnostics_counters(first._diagnostics_counters_block())
    store.diagnostics_counters = block
    saved = block["export_refusals"][0]
    assert saved["reasons"] == "admission_abandoned,export_undelivered"
    assert saved["planned_kwh"] == 1.2 and saved["realised_kwh"] == 0.3

    second = _counters_coordinator(store)
    second._restore_diagnostics_counters()
    assert second._export_refusals == first._export_refusals

    # An old record without the new keys restores without error and can be extended.
    old = {
        "kind": "export_not_armed",
        "quarter_start": START.isoformat(),
        "reason": "x",
        "source": "admission",
        "first_seen": NOW.isoformat(),
    }
    store.diagnostics_counters = {"day": None, "export_refusals": [old]}
    third = _counters_coordinator(store)
    third._restore_diagnostics_counters()
    assert third._export_refusals[START.isoformat()]["reason"] == "x"
    third._note_export_refusal(START, "y", "quarter_end", NOW, planned_kwh=1.0)
    assert third._export_refusals[START.isoformat()]["reasons"] == "y"


# --- planned export quarters that never opened as net_export (#4916, shadow) ---

PLANNED_KWH = 0.5


def _lp_view(exporting: bool = True) -> Any:
    from datetime import UTC, datetime

    from custom_components.alpha_ems_manager.ems.optimizer.result import (
        ObjectiveBreakdown,
        PlanResult,
        StepPlan,
    )
    from custom_components.alpha_ems_manager.ems_plan_view import LpPlanView

    anchor = datetime(2026, 12, 9, 10, 0, tzinfo=UTC)
    step = (
        StepPlan(0, 0.0, PLANNED_KWH, 0.0, 1.0, 0.0, 0.0, 0.0, 5.0, 0.0)
        if exporting
        else StepPlan(0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 5.0, 0.0)
    )
    plan = PlanResult(
        "optimal", 0.0, ObjectiveBreakdown(0, 0, 0, 0, 0, 0), (step,), 5.0, 0.0, 0.0
    )
    return anchor, LpPlanView(
        anchor=anchor,
        step_h=0.25,
        plan=plan,
        import_price=(0.2,),
        export_price=(0.05,),
        load_kwh=(0.1,),
        pv_kwh=(0.0,),
        soc0_kwh=3.0,
    )


def _no_row_coordinator(
    *, exporting: bool = True, intent: str | None = None, quarter_intent=None
) -> tuple[Any, Any]:
    anchor, view = _lp_view(exporting)
    coordinator = _coordinator()
    coordinator.config = SimpleNamespace(allow_grid_charging=True)
    coordinator.lp_plan_view = lambda: view
    coordinator._quarter = (
        None if quarter_intent is None else SimpleNamespace(intent=quarter_intent)
    )
    coordinator._plan = (
        None
        if intent is None
        else SimpleNamespace(intent=intent, row_covering=lambda now: object())
    )
    return coordinator, anchor + timedelta(minutes=7)


def test_not_opened_is_recorded_once_with_planned_and_zero_realised() -> None:
    """AC-1: no schedule row at all."""
    coordinator, now = _no_row_coordinator()
    coordinator._note_planned_export_without_row(now)
    coordinator._note_planned_export_without_row(now + timedelta(minutes=1))
    assert len(coordinator._export_refusals) == 1
    record = next(iter(coordinator._export_refusals.values()))
    assert record["kind"] == "export_not_armed"
    assert record["reason"] == record["reasons"] == const.EXPORT_NOT_ARMED_NOT_OPENED
    assert record["planned_kwh"] == PLANNED_KWH
    assert record["realised_kwh"] == 0.0


def test_intent_changed_names_the_other_intent() -> None:
    """AC-2: the schedule has a row, with another intent (a hold quarter runs)."""
    coordinator, now = _no_row_coordinator(intent="hold", quarter_intent="hold")
    coordinator._note_planned_export_without_row(now)
    coordinator._note_planned_export_without_row(now)
    assert len(coordinator._export_refusals) == 1
    record = next(iter(coordinator._export_refusals.values()))
    assert record["reason"] == const.EXPORT_NOT_ARMED_INTENT_CHANGED
    assert record["intent"] == "hold"
    assert record["planned_kwh"] == PLANNED_KWH


def test_an_earlier_reason_stays_first_and_the_new_code_is_appended_once() -> None:
    """AC-3."""
    coordinator, now = _no_row_coordinator()
    start = _lp_view()[0]
    coordinator._note_export_refusal(start, "admission_abandoned", "admission", now)
    coordinator._note_planned_export_without_row(now)
    coordinator._note_planned_export_without_row(now)
    record = coordinator._export_refusals[start.isoformat()]
    assert record["reason"] == "admission_abandoned"
    assert record["reasons"] == "admission_abandoned,not_opened"


def test_no_record_without_planned_export_or_when_net_export_opened() -> None:
    """AC-5."""
    coordinator, now = _no_row_coordinator(exporting=False)
    coordinator._note_planned_export_without_row(now)
    assert coordinator._export_refusals == {}
    opened, now = _no_row_coordinator(
        intent=EXECUTION_INTENT_NET_EXPORT, quarter_intent=EXECUTION_INTENT_NET_EXPORT
    )
    opened._note_planned_export_without_row(now)
    assert opened._export_refusals == {}


def test_a_failing_plan_view_never_raises() -> None:
    coordinator, now = _no_row_coordinator()

    def boom() -> Any:
        raise RuntimeError("x")

    coordinator.lp_plan_view = boom
    coordinator._note_planned_export_without_row(now)
    assert coordinator._export_refusals == {}


def test_refresh_executing_quarter_files_the_record_through_the_call_site() -> None:
    coordinator, now = _no_row_coordinator()
    coordinator._admission_abandoned = lambda plan: False
    coordinator._note_planned_charge_without_row = lambda n: None
    coordinator._refresh_executing_quarter(now)
    assert [r["reason"] for r in coordinator._export_refusals.values()] == [
        "not_opened"
    ]


def test_merged_reasons_survive_the_real_save_and_restore() -> None:
    """AC-4."""
    store = _FakeStore()
    first = _counters_coordinator(store)
    first._note_export_refusal(START, "admission_abandoned", "admission", NOW)
    first._note_export_refusal(
        START, "intent_changed", "intent_changed", NOW, planned_kwh=0.5, intent="hold"
    )
    block = sanitise_diagnostics_counters(first._diagnostics_counters_block())
    store.diagnostics_counters = block
    saved = block["export_refusals"][0]
    assert saved["reasons"] == "admission_abandoned,intent_changed"
    assert saved["intent"] == "hold"
    second = _counters_coordinator(store)
    second._restore_diagnostics_counters()
    assert second._export_refusals == first._export_refusals
