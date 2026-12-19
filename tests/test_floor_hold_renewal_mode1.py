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
    DISPATCH_MODE_SOC_CONTROL,
    dispatch_refusal,
    plan_dispatch_arm,
    planning_mode_labels,
)
from custom_components.alpha_ems_manager.battery import BatteryReserve
from custom_components.alpha_ems_manager.const import (
    CONTROL_REFUSE_DISPATCH_SIGN,
    EXECUTION_INTENT_PV_ONLY_CHARGE,
)
from custom_components.alpha_ems_manager.ems.execution.hold_execution import (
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


def _snap(active=True):
    return SimpleNamespace(dispatch_active=active, dispatch_duration_minutes=20.0)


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


# -- the enforce path on the fake inverter -------------------------------------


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
