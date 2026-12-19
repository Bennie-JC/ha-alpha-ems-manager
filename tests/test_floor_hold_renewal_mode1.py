"""The PV-storing floor hold in mode 1: arm, renewal and read-back (#2878).

Synthetic values only. The send site is replaced by a recorder, so the tests see
the mode, power, cutoff and intent each write carries.
"""

from __future__ import annotations

from datetime import timedelta
from types import SimpleNamespace

import pytest

from custom_components.alpha_ems_manager import const
from custom_components.alpha_ems_manager import coordinator as coord_mod
from custom_components.alpha_ems_manager.alphaess_adapter import dispatch_mode_of
from custom_components.alpha_ems_manager.alphaess_device import (
    DISPATCH_CUTOFF_SOC,
    DISPATCH_MODE_PV_ONLY_CHARGE,
    DISPATCH_MODE_SOC_CONTROL,
    DISPATCH_POWER,
    dispatch_refusal,
    plan_dispatch_arm,
    plan_dispatch_floor_hold,
    planning_mode_labels,
)
from custom_components.alpha_ems_manager.battery import BatteryReserve
from custom_components.alpha_ems_manager.const import (
    CONTROL_GATED_DISPATCH_SIGNS,
    CONTROL_REFUSE_DISPATCH_MODE,
    CONTROL_REFUSE_DISPATCH_SIGN,
    EXECUTION_INTENT_PV_ONLY_CHARGE,
)
from custom_components.alpha_ems_manager.ems.execution.hold_execution import (
    DECISION_WRITE_HOLD,
    HoldExecutionRecord,
    HoldQuarterLog,
    hold_is_held,
)
from custom_components.alpha_ems_manager.ems_runner import SOURCE_LP

from .test_floor_enforcement_own_mode import NOW

LABELS = planning_mode_labels(None)
SOC = 60.0
FLOOR = 11


def _reserve(configured: float, floor: float | None) -> BatteryReserve:
    return BatteryReserve(
        configured_min_soc_percent=configured,
        effective_min_soc_percent=configured,
        source=const.RESERVE_CONFIGURED,
        discharge_floor_percent=floor,
    )


# off / on-not-raised carry the same floor; on-raised a higher one.
STATES = [
    pytest.param(_reserve(10, None), id="off"),
    pytest.param(_reserve(10, None), id="on-not-raised"),
    pytest.param(_reserve(10, 30), id="on-raised"),
]


def _coord(reserve, *, gate: bool, row="hold", reason=None, soc=SOC, held_mode=None):
    coord = object.__new__(coord_mod.AlphaEmsCoordinator)
    coord.hass = None
    coord.config = SimpleNamespace(dry_run=False)
    coord.store = SimpleNamespace(
        execution_record=None, floor_hold=None, schedule_save=lambda: None
    )
    coord._mode1_open = gate
    coord._outage_active = False
    coord._outage_confirmed = False
    coord._explicit_hold_row_now = row == "hold"
    coord.ems_live = SimpleNamespace(
        source=SOURCE_LP, current_row_action=row, current_row_reason=reason
    )
    plan = SimpleNamespace(
        reserve=SimpleNamespace(
            rounded_write_floor_percent=_floor_of(reserve),
        ),
        state=SimpleNamespace(limits=SimpleNamespace(max_soc_percent=95.0)),
    )
    coord.data = {"battery_plan": plan}
    coord._soc = soc
    coord._read_soc_percent = lambda: coord._soc
    coord._planning_mode_labels = lambda: LABELS
    coord._floor_hold = None
    coord._floor_hold_written_mode = held_mode or DISPATCH_MODE_SOC_CONTROL
    coord.sent = []

    async def send(steps, *, now, verify, intent=None):
        coord.sent.append((tuple(steps), intent))
        return True

    coord._async_send_locked = send
    return coord


def _floor_of(reserve) -> int:
    return 31 if reserve.discharge_floor_percent else FLOOR


@pytest.fixture(autouse=True)
def _cutoff_readback(monkeypatch):
    monkeypatch.setattr(coord_mod, "read_discharge_cutoff_percent", lambda hass: 10.0)
    monkeypatch.setattr(
        coord_mod.AlphaEmsCoordinator, "reserve_gate_state", "open", raising=False
    )


def _mode_of(steps) -> int:
    (mode,) = {dispatch_mode_of(s.option) for s in steps if s.option is not None}
    return mode


# -- plan_dispatch_floor_hold --------------------------------------------------


def test_floor_hold_default_mode_is_two() -> None:
    steps = plan_dispatch_floor_hold(FLOOR, 20, LABELS)
    assert steps == plan_dispatch_floor_hold(
        FLOOR, 20, LABELS, mode=DISPATCH_MODE_SOC_CONTROL
    )
    assert _mode_of(steps) == DISPATCH_MODE_SOC_CONTROL


def test_floor_hold_mode_one_carries_power_zero_and_cutoff() -> None:
    steps = plan_dispatch_floor_hold(FLOOR, 20, LABELS, mode=1)
    assert _mode_of(steps) == DISPATCH_MODE_PV_ONLY_CHARGE
    assert {s.value for s in steps if s.entity_id == DISPATCH_POWER} == {0.0}


def test_mode_one_hold_passes_the_gated_intent_only_with_the_gate_open() -> None:
    steps = plan_dispatch_floor_hold(FLOOR, 20, LABELS, mode=1)
    intent = EXECUTION_INTENT_PV_ONLY_CHARGE
    assert intent in CONTROL_GATED_DISPATCH_SIGNS
    assert (
        dispatch_refusal(intent, steps, extended_open=True, mode_labels=LABELS) is None
    )
    assert (
        dispatch_refusal(intent, steps, extended_open=False, mode_labels=LABELS)
        == CONTROL_REFUSE_DISPATCH_MODE
    )


def test_a_non_zero_power_of_the_wrong_sign_is_refused() -> None:
    discharge = plan_dispatch_arm(
        mode=1,
        mode_labels=LABELS,
        power_kw=1.0,
        cutoff_soc_percent=FLOOR,
        duration_minutes=20,
    )
    assert (
        dispatch_refusal(
            EXECUTION_INTENT_PV_ONLY_CHARGE,
            discharge,
            extended_open=True,
            mode_labels=LABELS,
        )
        == CONTROL_REFUSE_DISPATCH_SIGN
    )


# -- arm, renewal: gate x emergency-reserve state ------------------------------


@pytest.mark.parametrize("reserve", STATES)
@pytest.mark.parametrize("gate", [True, False])
def test_mode_choice_is_always_mode_two(reserve, gate) -> None:
    # D-0387: no hold is written in mode 1, also not with the gate open.
    coord = _coord(reserve, gate=gate)
    floor = _floor_of(reserve)
    assert coord._floor_hold_mode(floor) == DISPATCH_MODE_SOC_CONTROL
    coord._soc = float(floor)  # at the floor refusal
    assert coord._floor_hold_mode(floor) == DISPATCH_MODE_SOC_CONTROL


@pytest.mark.parametrize("reserve", STATES)
@pytest.mark.parametrize(
    ("row", "reason", "soc"),
    [
        ("self_consume", None, SOC),  # not a hold row
        ("hold", const.REASON_BELOW_RESERVE, SOC),  # emergency-reserve hold
        ("hold", const.REASON_AT_RESERVE, SOC),
        ("hold", None, 95.0),  # full hold: SoC at the ceiling
        ("hold", None, None),  # unreadable SoC
    ],
)
def test_full_and_reserve_holds_stay_mode_two(reserve, row, reason, soc) -> None:
    coord = _coord(reserve, gate=True, row=row, reason=reason, soc=soc)
    assert coord._floor_hold_mode(_floor_of(reserve)) == DISPATCH_MODE_SOC_CONTROL


def test_an_outage_never_selects_mode_one() -> None:
    coord = _coord(STATES[0].values[0], gate=True)
    coord._outage_active = True
    assert coord._floor_hold_mode(FLOOR) == DISPATCH_MODE_SOC_CONTROL


def _snap(active=True):
    return SimpleNamespace(dispatch_active=active, dispatch_duration_minutes=20.0)


@pytest.mark.parametrize("reserve", STATES)
async def test_arm_with_the_gate_open_still_writes_mode_two(reserve) -> None:
    coord = _coord(reserve, gate=True)
    floor = _floor_of(reserve)
    mode = coord._floor_hold_mode(floor)
    steps = plan_dispatch_floor_hold(floor, 20, LABELS, mode=mode)
    assert await coord._async_write_floor_hold(
        steps, floor, now=NOW, verify=None, mode=mode
    )
    ((sent, intent),) = coord.sent
    assert _mode_of(sent) == 2
    assert intent is None
    assert coord._floor_hold_written_mode == 2
    assert {s.value for s in sent if s.entity_id == DISPATCH_POWER} == {0.0}


async def test_a_mode_two_arm_sends_no_intent_override() -> None:
    coord = _coord(STATES[0].values[0], gate=False)
    steps = plan_dispatch_floor_hold(FLOOR, 20, LABELS)
    await coord._async_write_floor_hold(steps, FLOOR, now=NOW, verify=None)
    ((sent, intent),) = coord.sent
    assert intent is None
    assert _mode_of(sent) == 2
    assert coord._floor_hold_written_mode == 2


def _renew_rig(reserve, *, gate: bool, held_mode: int, row="self_consume"):
    coord = _coord(reserve, gate=gate, held_mode=held_mode, row=row)
    floor = _floor_of(reserve)
    coord._floor_hold = (floor, NOW - timedelta(minutes=30))
    coord._set_floor_hold = lambda value: setattr(coord, "_floor_hold", value)
    coord._run_owns_battery = lambda now, snapshot: False
    coord._held_floor_percent = lambda: floor
    coord._floor_hold_needed_now = lambda wanted, holding: True
    coord._inverter_cutoff_pending = lambda: False
    coord._safe_dispatch_cutoff = lambda wanted: wanted
    return coord


@pytest.mark.parametrize("reserve", STATES)
async def test_renewal_with_the_gate_open_writes_mode_two(reserve) -> None:
    coord = _renew_rig(reserve, gate=True, held_mode=2)
    await coord._async_renew_floor_hold(NOW, _snap())
    ((steps, intent),) = coord.sent
    assert _mode_of(steps) == 2
    assert intent is None


@pytest.mark.parametrize("reserve", STATES)
async def test_a_leftover_mode_one_record_is_renewed_in_mode_two(reserve) -> None:
    coord = _renew_rig(reserve, gate=False, held_mode=1)
    # not yet due and the floor unchanged: the mode change alone forces the write
    coord._floor_hold = (_floor_of(reserve), NOW)
    await coord._async_renew_floor_hold(NOW + timedelta(minutes=1), _snap())
    ((steps, intent),) = coord.sent
    assert _mode_of(steps) == 2
    assert intent is None
    assert coord._floor_hold_written_mode == 2


async def test_an_unchanged_mode_two_hold_is_not_resent_before_due() -> None:
    reserve = STATES[0].values[0]
    coord = _renew_rig(reserve, gate=True, held_mode=2)
    coord._floor_hold = (_floor_of(reserve), NOW)
    # beta.77.1: the renewal is due every 60 s, so 30 s after the write is early.
    await coord._async_renew_floor_hold(NOW + timedelta(seconds=30), _snap())
    assert coord.sent == []


@pytest.mark.parametrize("reserve", STATES)
async def test_renewal_for_an_explicit_hold_row_releases_and_never_writes_a_hold(
    reserve,
) -> None:
    coord = _renew_rig(reserve, gate=True, held_mode=2, row="hold")
    coord._resting_cutoff = lambda snapshot: 10.0
    coord._release_receipt = None
    coord._execution_identity = lambda: "run-1"
    verifies: list = []
    inner = coord._async_send_locked

    async def send(steps, *, now, verify, intent=None):
        verifies.append(verify)
        return await inner(steps, now=now, verify=verify, intent=intent)

    coord._async_send_locked = send
    await coord._async_renew_floor_hold(NOW, _release_snap())
    assert coord._floor_hold is None
    # Only the stop (and the cleanup) went out, never a hold write.
    assert verifies
    assert set(verifies) <= {const.EXECUTION_VERIFY_DISPATCH_INACTIVE, None}


# -- charging under a mode-1 hold is not a failure -----------------------------


@pytest.mark.parametrize(
    ("watts", "mode", "held"),
    [
        (2000, 1, True),  # charging from PV
        (-300, 1, True),
        (-301, 1, False),  # discharging beyond the band
        (2000, 2, False),
        (-301, 2, False),
        (0, 2, True),
        (None, 1, None),
    ],
)
def test_hold_is_held_is_mode_aware(watts, mode, held) -> None:
    assert hold_is_held(watts, mode) is held


def test_log_records_the_mode_written_and_judges_charging_as_held() -> None:
    log = HoldQuarterLog()
    log.observe("q0", written_cutoff_pct=12, power_w=1500, soc_pct=50, mode=1)
    log.observe(None)
    log.observe("q1", written_cutoff_pct=12, power_w=1500, soc_pct=50)
    log.observe(None)
    first, second = log.as_list()
    assert (first["written_mode"], first["held"]) == (1, True)
    assert (second["written_mode"], second["held"]) == (2, False)


def test_coordinator_feed_reports_the_written_mode_while_charging() -> None:
    coord = _coord(STATES[0].values[0], gate=True, held_mode=1)
    coord.hold_quarter_log = HoldQuarterLog()
    coord._floor_hold = (FLOOR, NOW)
    coord.config = SimpleNamespace(
        battery_power_entity="sensor.x", battery_power_sign="negative_is_charge"
    )
    coord._read_power = lambda entity: -1500.0
    record = HoldExecutionRecord("q0", DECISION_WRITE_HOLD, "r")
    coord._observe_hold_execution(record)
    coord._observe_hold_execution(None)
    (entry,) = coord.hold_quarter_log.as_list()
    assert entry["written_mode"] == 1
    assert entry["held"] is True


# -- the enforce path on the fake inverter -------------------------------------


@pytest.mark.parametrize("reserve", STATES)
async def test_enforce_with_the_gate_open_writes_the_reserve_hold_in_mode_two(
    hass, reserve, monkeypatch
) -> None:
    from .test_floor_enforcement_own_mode import _fake
    from .test_floor_hold_explicit_row import _arm_own_hold, _row, _tick

    fake = _fake(hass)
    coord = _row(hass, reserve, soc=SOC)
    _arm_own_hold(coord)
    coord._mode1_open = True
    coord._outage_active = False
    monkeypatch.setattr(coord_mod, "read_discharge_cutoff_percent", lambda hass: 10.0)
    seen: list = []
    inner = coord._async_send_locked

    async def send(steps, *, now, verify, intent=None):
        seen.append(intent)
        return await inner(steps, now=now, verify=verify)

    coord._async_send_locked = send
    assert await _tick(coord, hass) == const.FLOOR_ENFORCE_WRITTEN
    assert coord._floor_hold_written_mode == 2
    assert seen[0] is None
    assert fake.registers[DISPATCH_POWER] == 0.0


# -- release receipt of a floor hold (#2900) -----------------------------------

DEADMAN = NOW + timedelta(minutes=4)


def _release_rig(*, stop_lands: bool = True):
    coord = _renew_rig(STATES[0].values[0], gate=False, held_mode=2)
    coord._release_receipt = None
    coord._execution_identity = lambda: "run-1"
    coord._resting_cutoff = lambda snapshot: 10.0
    coord.verifies = []

    async def send(steps, *, now, verify, intent=None):
        coord.sent.append((tuple(steps), intent))
        coord.verifies.append(verify)
        is_stop = verify == const.EXECUTION_VERIFY_DISPATCH_INACTIVE
        return stop_lands or not is_stop

    coord._async_send_locked = send
    return coord


def _release_snap(active=True):
    return SimpleNamespace(dispatch_active=active, dispatch_timer_finishes_at=DEADMAN)


def _evidence(coord, **overrides):
    from custom_components.alpha_ems_manager.execution import OwnershipEvidence

    fields = {
        "dispatch_active": True,
        "marker_on": False,
        "record": None,
        "run_id": "run-1",
        "now": NOW + timedelta(seconds=30),
        "readback_compatible": True,
        "release_receipt": coord._release_receipt,
        "dispatch_timer_finishes_at": DEADMAN,
    }
    fields.update(overrides)
    return OwnershipEvidence(**fields)


async def test_release_of_an_active_hold_notes_a_receipt() -> None:
    coord = _release_rig()
    assert await coord._async_release_floor_hold(NOW, _release_snap(), True)
    assert coord._floor_hold is None
    assert coord._release_receipt == {
        "run_id": "run-1",
        "released_at": NOW.isoformat(),
        "timer_finishes_at": DEADMAN.isoformat(),
    }


async def test_a_stale_readback_after_the_release_is_own_not_foreign() -> None:
    from custom_components.alpha_ems_manager.execution import ownership_of

    coord = _release_rig()
    await coord._async_release_floor_hold(NOW, _release_snap(), True)
    assert ownership_of(_evidence(coord)) == const.OWNERSHIP_RELEASING


async def test_a_stop_that_does_not_verify_keeps_the_hold_and_no_receipt() -> None:
    coord = _release_rig(stop_lands=False)
    held = coord._floor_hold
    assert not await coord._async_release_floor_hold(NOW, _release_snap(), True)
    assert coord._floor_hold == held
    assert coord._release_receipt is None
    assert len(coord.sent) == 1  # no cleanup either


async def test_releasing_an_inactive_hold_notes_no_receipt() -> None:
    coord = _release_rig()
    assert await coord._async_release_floor_hold(NOW, _release_snap(False), False)
    assert coord._release_receipt is None


async def test_a_real_foreign_dispatch_stays_foreign() -> None:
    from custom_components.alpha_ems_manager.execution import ownership_of

    coord = _release_rig()
    # no receipt at all
    assert ownership_of(_evidence(coord)) == const.OWNERSHIP_FOREIGN
    # a receipt, but the live dispatch carries a different deadline
    await coord._async_release_floor_hold(NOW, _release_snap(), True)
    other = _evidence(coord, dispatch_timer_finishes_at=DEADMAN + timedelta(minutes=10))
    assert ownership_of(other) == const.OWNERSHIP_FOREIGN


async def test_the_release_writes_nothing_below_the_readback_cutoff() -> None:
    coord = _release_rig()
    await coord._async_release_floor_hold(NOW, _release_snap(), True)
    cutoffs = [
        s.value
        for steps, _ in coord.sent
        for s in steps
        if s.entity_id == DISPATCH_CUTOFF_SOC
    ]
    assert cutoffs == [10.0]  # the read-back cutoff, never lower
