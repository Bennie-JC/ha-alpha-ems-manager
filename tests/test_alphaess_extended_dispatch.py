"""Boundary tests for the extended AlphaESS dispatch (gate, limits, dwell, restore).

Every number here is invented. The tests run on pure functions and on a fake
coordinator, never on installation data.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from custom_components.alpha_ems_manager import alphaess_adapter as adapter
from custom_components.alpha_ems_manager import const
from custom_components.alpha_ems_manager import coordinator as coord_mod
from custom_components.alpha_ems_manager.alphaess_device import (
    BOOLEAN_EXECUTION_OWNER,
    DISPATCH_CUTOFF_SOC,
    DISPATCH_DURATION,
    DISPATCH_ENABLE,
    DISPATCH_MODE_SELECT,
    DISPATCH_POWER,
    DISPATCH_PV_SWITCH,
    device_charge_cutoff_percent,
    device_cutoff_percent,
    device_power_kw,
    plan_dispatch_cleanup,
    plan_dispatch_floor_hold,
    plan_dispatch_stop,
)
from custom_components.alpha_ems_manager.ems.execution.executability import (
    PlanLimits,
    ViolationCode,
    check_plan,
)
from custom_components.alpha_ems_manager.ems.execution.translate import (
    ISSUE_DIRECT,
    ISSUE_DWELL,
    battery_transition_issues,
)
from custom_components.alpha_ems_manager.ems.optimizer.result import (
    ObjectiveBreakdown,
    PlanResult,
    StepPlan,
)
from tests.test_dispatch_surface import _gate_snapshot

NOW = datetime(2027, 1, 5, 10, 7, tzinfo=UTC)
DT = 0.25
ALLOW = adapter.parse_extended_allowlist("G3-T10|1.2.3")


# -- the gate -----------------------------------------------------------------


def test_the_gate_ships_closed() -> None:
    result = adapter.extended_dispatch_gate(_gate_snapshot(), frozenset(), True)
    assert result == adapter.GateResult(False, "allowlist_empty")


def test_the_gate_opens_only_when_every_condition_holds() -> None:
    result = adapter.extended_dispatch_gate(_gate_snapshot(), ALLOW, True)
    assert result == adapter.GateResult(True, "open")


@pytest.mark.parametrize(
    ("snapshot", "allow", "last_pv", "reason"),
    [
        (_gate_snapshot(), frozenset(), True, "allowlist_empty"),
        (None, ALLOW, True, "snapshot_unavailable"),
        (_gate_snapshot(inverter_model=None), ALLOW, True, "model_unreadable"),
        (_gate_snapshot(inverter_firmware=""), ALLOW, True, "firmware_unreadable"),
        (
            _gate_snapshot(inverter_firmware="9.9"),
            ALLOW,
            True,
            "model_firmware_not_allowlisted",
        ),
        (_gate_snapshot(dispatch_enabled=None), ALLOW, True, "helper_entity_missing"),
        (
            _gate_snapshot(dispatch_pv_enabled=None),
            ALLOW,
            True,
            "helper_entity_missing",
        ),
        (_gate_snapshot(owner_marker=None), ALLOW, True, "helper_entity_missing"),
        (_gate_snapshot(), ALLOW, None, "pv_switch_no_command"),
        (
            _gate_snapshot(dispatch_pv_enabled=False),
            ALLOW,
            True,
            "pv_switch_readback_mismatch",
        ),
    ],
)
def test_every_unknown_or_mismatch_refuses(snapshot, allow, last_pv, reason):
    assert adapter.extended_dispatch_gate(snapshot, allow, last_pv) == (
        adapter.GateResult(False, reason)
    )


def test_a_lost_snapshot_closes_a_gate_that_was_open() -> None:
    """Communication loss: no readback means refuse, never reuse the last verdict."""
    assert adapter.extended_dispatch_gate(_gate_snapshot(), ALLOW, True).open
    assert not adapter.extended_dispatch_gate(None, ALLOW, True).open


# -- grid, export and power limits --------------------------------------------

LIMITS = PlanLimits(
    max_charge_kw=8.0,
    max_discharge_kw=8.0,
    soc_min_kwh=2.0,
    soc_max_kwh=18.0,
    max_ac_kw=10.0,
    max_export_kw=4.0,
    battery_min_dwell_steps=None,
)


def _step(i: int, **kw: float) -> StepPlan:
    base: dict[str, float] = {
        "step": i,
        "import_kwh": 0.0,
        "export_kwh": 0.0,
        "charge_ac_kwh": 0.0,
        "discharge_ac_kwh": 0.0,
        "pv_used_kwh": 0.0,
        "curtailed_kwh": 0.0,
        "spill_kwh": 0.0,
        "soc_kwh": 10.0,
        "stored_energy_value_eur_kwh": 0.0,
    }
    base.update(kw)
    return StepPlan(**base)


def _plan(steps: list[StepPlan]) -> PlanResult:
    zero = dict.fromkeys(ObjectiveBreakdown.__dataclass_fields__, 0.0)
    return PlanResult(
        status="optimal",
        objective_eur=0.0,
        breakdown=ObjectiveBreakdown(**zero),
        steps=tuple(steps),
        end_soc_kwh=10.0,
        curtailed_kwh=0.0,
        forced_spill_kwh=0.0,
        simultaneous_steps=(),
    )


def _codes(steps: list[StepPlan], limits: PlanLimits = LIMITS) -> set[ViolationCode]:
    found = check_plan(_plan(steps), limits, [0.1] * len(steps), DT)
    return {v.code for v in found}


def test_a_plan_at_every_limit_is_clean() -> None:
    at_limit = _step(0, export_kwh=1.0, discharge_ac_kwh=2.0, soc_kwh=2.0)
    assert _codes([at_limit]) == set()


def test_export_above_the_export_limit_is_a_violation() -> None:
    assert ViolationCode.EXPORT_LIMIT in _codes([_step(0, export_kwh=1.01)])
    assert ViolationCode.EXPORT_LIMIT not in _codes([_step(0, export_kwh=1.0)])


def test_no_export_limit_means_no_export_check() -> None:
    free = PlanLimits(8.0, 8.0, 2.0, 18.0, 10.0, None)
    assert ViolationCode.EXPORT_LIMIT not in _codes([_step(0, export_kwh=5.0)], free)


def test_ac_power_above_the_inverter_limit_is_a_violation() -> None:
    assert ViolationCode.INVERTER_AC_LIMIT in _codes([_step(0, discharge_ac_kwh=2.6)])


def test_the_device_never_commands_more_than_the_power_ceiling() -> None:
    ceiling = const.CONTROL_MAX_POWER_KW
    assert device_power_kw(ceiling * DT * 3, DT) <= ceiling
    assert device_power_kw(-1.0, DT) == 0.0
    assert device_power_kw(float("nan"), DT) == 0.0


def test_charge_and_discharge_power_limits() -> None:
    assert ViolationCode.BATTERY_CHARGE_LIMIT in _codes([_step(0, charge_ac_kwh=2.1)])
    assert ViolationCode.BATTERY_DISCHARGE_LIMIT in _codes(
        [_step(0, discharge_ac_kwh=2.1)]
    )


# -- state of charge limits ---------------------------------------------------


@pytest.mark.parametrize("soc", [1.9, 18.1])
def test_soc_outside_the_window_is_a_violation(soc: float) -> None:
    assert ViolationCode.SOC_WINDOW in _codes([_step(0, soc_kwh=soc)])


@pytest.mark.parametrize("soc", [2.0, 18.0])
def test_soc_on_the_window_edge_is_allowed(soc: float) -> None:
    assert ViolationCode.SOC_WINDOW not in _codes([_step(0, soc_kwh=soc)])


def test_the_discharge_cutoff_never_stops_below_the_floor() -> None:
    assert device_cutoff_percent(20.0) == 21
    assert device_cutoff_percent(20.4) == 22
    assert device_cutoff_percent(float("nan")) == const.CONTROL_CUTOFF_MAX_PERCENT


def test_the_charge_cutoff_never_passes_the_ceiling() -> None:
    assert device_charge_cutoff_percent(90.9) == 90
    assert device_charge_cutoff_percent(250.0) == const.CONTROL_CUTOFF_MAX_PERCENT
    # No ceiling known: no command, never a substituted value.
    assert device_charge_cutoff_percent(None) is None
    assert device_charge_cutoff_percent(float("nan")) is None


# -- dwell and transitions ----------------------------------------------------

H, C, D, PVOFF = (
    const.BATTERY_STATE_HOLD,
    const.BATTERY_STATE_CHARGE,
    const.BATTERY_STATE_DISCHARGE,
    const.BATTERY_STATE_PV_OFF,
)
PVONLY = const.BATTERY_STATE_PV_ONLY_CHARGE


@pytest.mark.parametrize(
    "states",
    [[D, PVOFF], [D, PVONLY], [PVOFF, D], [PVONLY, D]],
)
def test_the_extended_states_never_jump_to_or_from_discharge(states) -> None:
    issues = battery_transition_issues(states, min_dwell_steps=1)
    assert [issue for _, issue in issues] == [ISSUE_DIRECT]


@pytest.mark.parametrize("states", [[D, H, PVOFF], [C, PVOFF], [PVOFF, H, D]])
def test_the_extended_states_pass_through_hold(states) -> None:
    assert battery_transition_issues(states, min_dwell_steps=1) == []


def test_a_change_inside_the_dwell_is_reported() -> None:
    issues = battery_transition_issues([H, PVOFF, H], min_dwell_steps=2)
    assert ISSUE_DWELL in [issue for _, issue in issues]
    assert battery_transition_issues([H, PVOFF, PVOFF, H], min_dwell_steps=2) == []


# -- restore to normal and communication loss ---------------------------------


def _coordinator(sent: list, intent: str, *, stop_lands: bool = True):
    coord = object.__new__(coord_mod.AlphaEmsCoordinator)
    coord._discharge_cutoff_readback = lambda: 4
    coord.store = SimpleNamespace(
        execution_record={"intent": intent, "action": None},
        floor_hold=None,
        schedule_save=lambda: None,
    )
    results = iter([stop_lands, True] if stop_lands else [False])

    async def send(steps, *, now, verify):
        sent.append(tuple((s.entity_id, s.service) for s in steps))
        return next(results, True)

    coord._async_send_locked = send
    # Every stop is gated on ownership since #1469; this dispatch is ours.
    coord._ownership_now = lambda snapshot, now: const.OWNERSHIP_OWNED
    for name in (
        "_note_lifecycle",
        "_abandon_execution",
        "_note_release_receipt",
        "_clear_execution_record",
        "_lifecycle_stopped",
        "_close_campaign",
        "_reset_quarter_progress",
    ):
        setattr(coord, name, MagicMock())
    return coord


@pytest.mark.parametrize(
    "intent",
    [const.EXECUTION_INTENT_PV_ONLY_CHARGE, const.EXECUTION_INTENT_GRID_CHARGE],
)
@pytest.mark.parametrize(
    "reason",
    [
        const.EXECUTION_STOP_WINDOW_ENDED,
        const.EXECUTION_STOP_EXECUTION_ERROR,
        # Communication loss (unavailable device or helper) reaches the stop here.
        const.EXECUTION_STOP_SAFETY,
    ],
)
def test_every_end_restores_normal_mode_with_pv_on(intent, reason) -> None:
    sent: list = []
    coord = _coordinator(sent, intent)
    asyncio.run(
        coord._async_stop_dispatch(
            NOW, MagicMock(), reason, scope=const.STOP_SCOPE_ABORT
        )
    )
    assert len(sent) == 2
    stop, cleanup = sent
    assert stop == ((DISPATCH_ENABLE, "turn_off"),)
    assert cleanup.count((DISPATCH_PV_SWITCH, "turn_on")) == 1
    assert (DISPATCH_PV_SWITCH, "turn_off") not in stop + cleanup
    coord._abandon_execution.assert_called_once()


def test_a_failed_stop_keeps_the_pv_switch_untouched_until_it_lands() -> None:
    """Communication loss during the stop: no cleanup is sent on a failed readback."""
    sent: list = []
    coord = _coordinator(sent, const.EXECUTION_INTENT_GRID_CHARGE, stop_lands=False)
    asyncio.run(
        coord._async_stop_dispatch(
            NOW,
            MagicMock(),
            const.EXECUTION_STOP_EXECUTION_ERROR,
            scope=const.STOP_SCOPE_ABORT,
        )
    )
    assert sent == [((DISPATCH_ENABLE, "turn_off"),)]
    coord._abandon_execution.assert_not_called()


def test_the_restore_plans_are_pure_and_write_no_flash_backed_register() -> None:
    assert plan_dispatch_stop() == plan_dispatch_stop()
    assert plan_dispatch_cleanup(4.0) == plan_dispatch_cleanup(4.0)
    assert plan_dispatch_floor_hold(20, 20) == plan_dispatch_floor_hold(20, 20)
    for step in (
        plan_dispatch_stop()
        + plan_dispatch_cleanup(4.0)
        + plan_dispatch_floor_hold(20, 20)
    ):
        assert not step.entity_id.endswith("max_feed_to_grid")


def _reserve(configured: float, discharge_floor: float | None):
    from custom_components.alpha_ems_manager.battery import BatteryReserve

    return BatteryReserve(
        configured_min_soc_percent=configured,
        effective_min_soc_percent=configured,
        source=const.RESERVE_CONFIGURED,
        discharge_floor_percent=discharge_floor,
    )


# emergency reserve: off (no floor beyond the resting cutoff), on-not-raised
# (the configured floor), on-raised (a higher emergency floor).
_RESERVES = [
    pytest.param(None, None, id="no-plan-reserve-off"),
    pytest.param(_reserve(0, None), None, id="off"),
    pytest.param(_reserve(10, None), 11, id="on-not-raised"),
    pytest.param(_reserve(10, 30), 31, id="on-raised"),
]


@pytest.mark.parametrize("scope", [const.STOP_SCOPE_ROW, const.STOP_SCOPE_CAMPAIGN])
@pytest.mark.parametrize(("reserve", "expected_floor"), _RESERVES)
def test_end_of_row_keeps_a_floor_hold_when_a_floor_applies(
    reserve, expected_floor, scope
) -> None:
    sent: list = []
    coord = _coordinator(sent, const.EXECUTION_INTENT_GRID_CHARGE)
    coord.data = (
        {} if reserve is None else {"battery_plan": SimpleNamespace(reserve=reserve)}
    )
    written: list = []
    base_send = coord._async_send_locked

    async def send(steps, *, now, verify):
        written.append(steps)
        return await base_send(steps, now=now, verify=verify)

    coord._async_send_locked = send
    asyncio.run(
        coord._async_stop_dispatch(
            NOW, MagicMock(dispatch_duration_minutes=20.0), "row", scope=scope
        )
    )
    assert len(written) == 2
    assert written[0] == plan_dispatch_stop()
    second = written[1]
    if expected_floor is None:
        assert second == plan_dispatch_cleanup(4.0)
        return
    # A hold: mode 2, power 0, cutoff at the floor, enable last, volatile only.
    assert second == plan_dispatch_floor_hold(expected_floor, 25)
    by_entity = {s.entity_id: s for s in second}
    assert by_entity[DISPATCH_POWER].value == 0.0
    assert by_entity[DISPATCH_CUTOFF_SOC].value == float(expected_floor)
    assert by_entity[DISPATCH_DURATION].value == 25.0
    assert DISPATCH_MODE_SELECT in by_entity
    assert second[-1].entity_id == DISPATCH_ENABLE
    # The owner marker is claimed first, as every own arm does (#2113).
    assert second[0].entity_id == BOOLEAN_EXECUTION_OWNER
    assert second[0].service == "turn_on"
    assert len(second) <= 7  # bounded writes per stop: the marker plus six
    assert all(not s.entity_id.endswith("max_feed_to_grid") for s in second)


# -- the floor hold is renewed, so it never lapses ---------------------------


def _holding_coordinator(sent: list, reserve):
    coord = _coordinator(sent, const.EXECUTION_INTENT_GRID_CHARGE)
    coord.store = SimpleNamespace(
        execution_record=None, floor_hold=None, schedule_save=lambda: None
    )
    coord._carried = None
    coord._floor_hold = None
    coord.data = (
        {} if reserve is None else {"battery_plan": SimpleNamespace(reserve=reserve)}
    )
    return coord


def _hold_snapshot(*, active: bool, duration: float):
    return SimpleNamespace(
        dispatch_active=active,
        dispatch_duration_minutes=duration,
        dispatch_cutoff_percent=None,
    )


@pytest.mark.parametrize(("reserve", "expected_floor"), _RESERVES)
def test_the_floor_hold_is_renewed_before_it_expires_and_never_lapses(
    reserve, expected_floor
) -> None:
    from datetime import timedelta

    sent: list = []
    coord = _holding_coordinator(sent, reserve)
    asyncio.run(
        coord._async_stop_dispatch(
            NOW,
            _hold_snapshot(active=True, duration=20.0),
            "row",
            scope=const.STOP_SCOPE_ROW,
        )
    )
    del sent[:]
    if expected_floor is None:
        # No floor applies: the cleanup ran, nothing is held and nothing renews.
        assert coord._floor_hold is None
        asyncio.run(
            coord._async_renew_floor_hold(
                NOW + timedelta(minutes=30), _hold_snapshot(active=False, duration=0)
            )
        )
        assert sent == []
        return
    duration = 25.0
    writes_per_quarter = 0
    # Every minute for an hour: the written duration is never allowed to run out.
    expires = NOW + timedelta(minutes=duration)
    for minute in range(1, 61):
        t = NOW + timedelta(minutes=minute)
        before = len(sent)
        asyncio.run(
            coord._async_renew_floor_hold(
                t, _hold_snapshot(active=True, duration=duration)
            )
        )
        if len(sent) > before:
            step_ids = [s[0] for s in sent[-1]]
            assert DISPATCH_DURATION in step_ids
            assert DISPATCH_CUTOFF_SOC in step_ids
            assert DISPATCH_ENABLE not in step_ids  # volatile re-arm only
            # The marker is re-claimed first (#2113), then mode and power.
            assert step_ids[:3] == [
                BOOLEAN_EXECUTION_OWNER,
                DISPATCH_MODE_SELECT,
                DISPATCH_POWER,
            ]
            duration = 20.0 if duration == 25.0 else 25.0
            expires = t + timedelta(minutes=duration)
            if minute <= 15:
                writes_per_quarter += 1
        assert t < expires, "the hold would have lapsed"
    assert 1 <= writes_per_quarter <= 2


def test_an_expired_hold_is_written_again_in_full_at_the_floor() -> None:
    sent: list = []
    coord = _coordinator(sent, const.EXECUTION_INTENT_GRID_CHARGE)
    coord.store = SimpleNamespace(
        execution_record=None, floor_hold=None, schedule_save=lambda: None
    )
    coord._carried = None
    coord.data = {"battery_plan": SimpleNamespace(reserve=_reserve(10, 30))}
    coord._floor_hold = (31, NOW)
    asyncio.run(
        coord._async_renew_floor_hold(NOW, _hold_snapshot(active=False, duration=0.0))
    )
    assert sent == [
        tuple((s.entity_id, s.service) for s in plan_dispatch_floor_hold(31, 20))
    ]


def test_a_run_taking_over_ends_the_hold_without_writing() -> None:
    sent: list = []
    coord = _holding_coordinator(sent, _reserve(10, None))
    coord._floor_hold = (11, NOW)
    coord.store = SimpleNamespace(
        execution_record={"intent": "x"}, floor_hold=None, schedule_save=lambda: None
    )
    asyncio.run(
        coord._async_renew_floor_hold(NOW, _hold_snapshot(active=True, duration=20.0))
    )
    assert coord._floor_hold is None
    assert sent == []


def test_the_hold_ends_with_the_resting_cleanup_once_no_floor_applies() -> None:
    sent: list = []
    # A *known* plan without a floor; a plan still loading keeps the hold.
    coord = _holding_coordinator(sent, _reserve(0, None))
    coord._floor_hold = (31, NOW)
    asyncio.run(
        coord._async_renew_floor_hold(NOW, _hold_snapshot(active=True, duration=20.0))
    )
    assert sent == []  # not due yet: nothing is written
    assert coord._floor_hold is not None
    # due now: floor gone -> stop then cleanup
    from datetime import timedelta

    coord._floor_hold = (31, NOW - timedelta(minutes=11))
    del sent[:]
    asyncio.run(
        coord._async_renew_floor_hold(NOW, _hold_snapshot(active=True, duration=20.0))
    )
    assert sent[0] == ((DISPATCH_ENABLE, "turn_off"),)
    assert sent[1] == tuple(
        (s.entity_id, s.service) for s in plan_dispatch_cleanup(4.0)
    )
    assert coord._floor_hold is None


# -- the PV curtail actuator --------------------------------------------------

from custom_components.alpha_ems_manager.ems.execution.actuator import (  # noqa: E402
    STATUS_DENIED,
    STATUS_FALLBACK,
    STATUS_VERIFIED,
    run_actuation,
)
from custom_components.alpha_ems_manager.ems.execution.permission import (  # noqa: E402
    PermissionSafety,
)
from tests.fakes import FakePvLimit  # noqa: E402


def _no_sleep(_seconds: float) -> None:
    return None


def _pv_actuator(hass, pv: FakePvLimit):
    """Actuator over the fake number entity; the fake services run on hass.loop."""

    def read() -> float | None:
        state = hass.states.get(pv.entity_id)
        return float(state.state) if state else None

    def write(value: float) -> None:
        pv.manual_change(pv.entity_id, value)
        pv.calls.append(("number", "set_value", {"value": value}))

    return adapter.PvCurtailActuator(read, write, 0.0, 5000.0)


# Reserve states: normal (above floor), raised floor (still above), below floor.
RESERVE_STATES = {
    "normal": PermissionSafety(reserve_floor_kwh=3.0, soc_kwh=6.0),
    "raised": PermissionSafety(reserve_floor_kwh=6.0, reserve_raised=True, soc_kwh=6.5),
    "below_floor": PermissionSafety(
        reserve_floor_kwh=6.0, reserve_raised=True, soc_kwh=5.0
    ),
}


def _open_gate(monkeypatch) -> adapter.GateResult:
    return adapter.extended_dispatch_gate(_gate_snapshot(), ALLOW, True)


@pytest.mark.parametrize("state", list(RESERVE_STATES))
def test_curtail_permission_follows_the_reserve_floor(monkeypatch, state) -> None:
    gate = _open_gate(monkeypatch)
    assert gate.open
    perm = adapter.pv_curtail_permission(
        "active", True, "automatic", RESERVE_STATES[state], gate
    )
    assert perm.allowed is (state != "below_floor")
    if state == "below_floor":
        assert perm.blocker_code == "safety_reserve"


@pytest.mark.parametrize(
    ("mode", "permit", "blocker"),
    [
        ("trial", True, "mode_trial"),
        ("off", True, "mode_off"),
        ("active", False, "not_permitted"),
    ],
)
def test_no_curtail_in_trial_off_or_without_permit(
    monkeypatch, mode, permit, blocker
) -> None:
    gate = _open_gate(monkeypatch)
    perm = adapter.pv_curtail_permission(
        mode, permit, "automatic", RESERVE_STATES["normal"], gate
    )
    assert (perm.allowed, perm.blocker_code) == (False, blocker)


@pytest.mark.parametrize(
    "allow",
    [frozenset(), adapter.parse_extended_allowlist("other|9.9.9")],
)
def test_a_model_off_the_allowlist_is_capability_not_available(
    monkeypatch, allow
) -> None:
    gate = adapter.extended_dispatch_gate(_gate_snapshot(), allow, True)
    perm = adapter.pv_curtail_permission(
        "active", True, "automatic", RESERVE_STATES["normal"], gate
    )
    assert (perm.allowed, perm.blocker_code) == (False, "capability_not_available")


def test_the_shipped_closed_gate_refuses_curtail() -> None:
    gate = adapter.extended_dispatch_gate(_gate_snapshot(), frozenset(), True)
    perm = adapter.pv_curtail_permission(
        "active", True, "automatic", RESERVE_STATES["normal"], gate
    )
    assert perm.blocker_code == "capability_not_available"


async def test_curtail_is_written_verified_and_restored(hass, monkeypatch) -> None:
    gate = _open_gate(monkeypatch)
    pv = FakePvLimit(hass)
    act = _pv_actuator(hass, pv)
    perm = adapter.pv_curtail_permission(
        "active", True, "automatic", RESERVE_STATES["normal"], gate
    )
    result = run_actuation(
        act, adapter.PvCurtailIntent(1200.0), perm, tolerance=0.5, clock=_no_sleep
    )
    assert result.status == STATUS_VERIFIED and result.wrote and result.verified
    assert float(hass.states.get(pv.entity_id).state) == 1200.0
    act.restore()
    assert float(hass.states.get(pv.entity_id).state) == 5000.0


async def test_a_limit_that_does_not_land_falls_back_to_the_previous(
    hass, monkeypatch
) -> None:
    gate = _open_gate(monkeypatch)
    pv = FakePvLimit(hass)
    base_write = _pv_actuator(hass, pv)._write
    writes: list[float] = []

    def write(value: float) -> None:
        writes.append(value)
        if value != 5000.0:  # the curtail write is ignored, the restore lands
            return
        base_write(value)

    act = adapter.PvCurtailActuator(
        lambda: float(hass.states.get(pv.entity_id).state), write, 0.0, 5000.0
    )
    perm = adapter.pv_curtail_permission(
        "active", True, "automatic", RESERVE_STATES["normal"], gate
    )
    result = run_actuation(act, adapter.PvCurtailIntent(1200.0), perm, clock=_no_sleep)
    assert result.status == STATUS_FALLBACK and result.reason == "verify_failed"
    assert writes == [1200.0, 1200.0, 5000.0]
    assert float(hass.states.get(pv.entity_id).state) == 5000.0


async def test_a_denied_permission_writes_nothing(hass) -> None:
    pv = FakePvLimit(hass)
    act = _pv_actuator(hass, pv)
    perm = adapter.pv_curtail_permission(
        "trial",
        True,
        "automatic",
        RESERVE_STATES["normal"],
        adapter.GateResult(True, "open"),
    )
    result = run_actuation(act, adapter.PvCurtailIntent(0.0), perm, clock=_no_sleep)
    assert result.status == STATUS_DENIED and not result.wrote
    assert pv.calls == []


async def test_the_limit_is_clamped_into_the_device_range(hass, monkeypatch) -> None:
    gate = _open_gate(monkeypatch)
    pv = FakePvLimit(hass)
    act = _pv_actuator(hass, pv)
    perm = adapter.pv_curtail_permission(
        "active", True, "automatic", RESERVE_STATES["normal"], gate
    )
    run_actuation(act, adapter.PvCurtailIntent(-50.0), perm, clock=_no_sleep)
    assert float(hass.states.get(pv.entity_id).state) == 0.0


# -- per-situation dispatch mode table (docs/en/dispatch-modes.md) ----------


def _apply(fake, steps) -> None:
    """Replay planned steps on the fake the way the services would."""
    for s in steps:
        if s.entity_id == DISPATCH_MODE_SELECT:
            fake.write(s.entity_id, s.option)
        elif s.service == "set_value":
            fake.write(s.entity_id, float(s.value))
        else:
            fake.write(s.entity_id, s.service == "turn_on")


def _arm(fake, situation, floor, power=None):
    from custom_components.alpha_ems_manager import dispatch as d
    from custom_components.alpha_ems_manager.alphaess_device import plan_dispatch_arm

    choice = d.mode_for_situation(situation, floor_percent=floor)
    assert choice.executable and choice.mode == 2
    _apply(
        fake,
        plan_dispatch_arm(
            mode=choice.mode,
            power_kw=choice.power_kw if power is None else power,
            cutoff_soc_percent=choice.cutoff_percent,
            duration_minutes=20,
        ),
    )
    return choice


def test_the_situation_table_selects_mode_two_at_the_floor() -> None:
    from custom_components.alpha_ems_manager import dispatch as d

    hold = d.mode_for_situation(d.SITUATION_HOLD, floor_percent=15)
    assert (hold.mode, hold.power_kw, hold.cutoff_percent) == (2, 0.0, 15)
    dis = d.mode_for_situation(d.SITUATION_DISCHARGE_TO_FLOOR, floor_percent=15)
    assert (dis.mode, dis.cutoff_percent, dis.executable) == (2, 15, True)
    assert d.mode_for_situation(d.SITUATION_GRID_CHARGE, floor_percent=None).mode == 2


def test_self_consumption_above_the_floor_stays_unconfirmed() -> None:
    from custom_components.alpha_ems_manager import dispatch as d

    c = d.mode_for_situation(d.SITUATION_SELF_CONSUME, floor_percent=15)
    assert c.mode is None and c.executable is False
    assert "unconfirmed" in c.reason
    assert frozenset({2}) == const.CONTROL_EXECUTABLE_DISPATCH_MODES


def test_no_floor_or_unknown_situation_selects_nothing() -> None:
    from custom_components.alpha_ems_manager import dispatch as d

    assert d.mode_for_situation(d.SITUATION_HOLD, floor_percent=None).mode is None
    assert d.mode_for_situation("bogus", floor_percent=15).mode is None
    assert d.mode_for_situation(None, floor_percent=15).executable is False


async def test_hold_commands_zero_power_so_the_house_uses_the_grid(hass) -> None:
    from custom_components.alpha_ems_manager import dispatch as d
    from tests.fakes import FakeAlphaEss

    fake = FakeAlphaEss(hass)
    _arm(fake, d.SITUATION_HOLD, 15)
    regs = fake.read_back()
    # Dispatching at zero battery power: the battery neither charges nor
    # discharges, so the house load is served by the grid (and PV).
    assert fake.inverter_mode() == "dispatch"
    assert regs[DISPATCH_POWER] == 0.0
    assert regs[DISPATCH_CUTOFF_SOC] == 15.0


async def test_discharge_never_goes_below_the_floor_cutoff(hass) -> None:
    from custom_components.alpha_ems_manager import dispatch as d
    from tests.fakes import FakeAlphaEss

    fake = FakeAlphaEss(hass)
    _arm(fake, d.SITUATION_DISCHARGE_TO_FLOOR, 20, power=2.0)
    regs = fake.read_back()
    assert regs[DISPATCH_POWER] == 2.0
    assert regs[DISPATCH_CUTOFF_SOC] >= 20.0
    # Every cutoff ever written stays at or above the floor.
    cutoffs = [v for e, v in fake.write_log if e == DISPATCH_CUTOFF_SOC]
    assert cutoffs and min(cutoffs) >= 20.0
