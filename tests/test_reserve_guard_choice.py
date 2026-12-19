"""One guard of the reserve: the inverter's register or the EMS hold, never both.

Synthetic values only. The EMS reserve hold is released only while the managed
backup reserve writer shows an armed writer, a fresh read-back equal to the
resolved target, no mismatch and no pending write, with the kill switch on.
Every other state keeps the hold exactly as before.
"""

from __future__ import annotations

import asyncio
import itertools
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.core import HomeAssistant

from custom_components.alpha_ems_manager import const
from custom_components.alpha_ems_manager import coordinator as coord_mod
from custom_components.alpha_ems_manager.backup_reserve import (
    GUARD_EMS_FALLBACK,
    GUARD_INVERTER,
    READBACK_MAX_AGE_S,
    BackupReserveWriter,
)
from custom_components.alpha_ems_manager.diagnostics import backup_reserve_block

from .test_floor_enforcement_own_mode import NOW, _coordinator, _fake, _reserve
from .test_floor_enforcement_own_mode import _snapshot as _own_snapshot

READBACK = 10.0
CLOCK = 5000.0
TARGET = 40


def _writer(
    *,
    release: bool = True,
    armed: bool = True,
    target: int | None = TARGET,
    readback: float | None = float(TARGET),
    age: float = 10.0,
    mismatch: bool = False,
    pending: int | None = None,
) -> BackupReserveWriter:
    w = BackupReserveWriter()
    w.release_enabled = release
    w.armed = armed
    w.target_pct = target
    w.readback_pct = readback
    w._readback_at = None if readback is None else CLOCK - age
    w._now = CLOCK
    w.mismatch = mismatch
    w.pending_pct = pending
    return w


def _with_writer(hass: HomeAssistant, writer, *, floor: int = 11):
    fake = _fake(hass)
    coord = _coordinator(hass, _reserve(10, float(floor - 1)))
    coord.backup_reserve = writer
    return fake, coord


@pytest.fixture(autouse=True)
def _clock_and_cutoff():
    with (
        patch.object(coord_mod.time, "monotonic", lambda: CLOCK),
        patch(
            "custom_components.alpha_ems_manager.backup_reserve.time.monotonic",
            lambda: CLOCK,
        ),
        patch.object(coord_mod, "read_discharge_cutoff_percent", lambda h: READBACK),
    ):
        yield


# -- the guard choice itself --


def test_a_fresh_matching_readback_makes_the_inverter_the_guard() -> None:
    assert _writer().guard(CLOCK) == (GUARD_INVERTER, "readback_matches_target")


@pytest.mark.parametrize(
    ("kwargs", "reason"),
    [
        ({"release": False}, "release_option_off"),
        ({"armed": False}, "writer_not_armed"),
        ({"target": None}, "no_target"),
        ({"readback": None}, "no_fresh_readback"),
        ({"age": READBACK_MAX_AGE_S + 1}, "no_fresh_readback"),
        ({"readback": 35.0}, "readback_differs_from_target"),
        ({"mismatch": True}, "readback_mismatch"),
        ({"pending": 60}, "write_pending"),
    ],
)
def test_every_other_state_keeps_the_ems_guard(kwargs, reason) -> None:
    assert _writer(**kwargs).guard(CLOCK) == (GUARD_EMS_FALLBACK, reason)


def test_a_readback_exactly_two_probe_intervals_old_is_still_fresh() -> None:
    assert _writer(age=READBACK_MAX_AGE_S).guard(CLOCK)[0] == GUARD_INVERTER


def test_a_writer_after_restart_without_a_readback_keeps_the_ems_guard() -> None:
    fresh = BackupReserveWriter()
    assert fresh.guard(CLOCK)[0] == GUARD_EMS_FALLBACK


def test_state_table_exactly_one_guard_never_both_never_neither() -> None:
    """Over every input combination the hold is needed iff the guard is EMS."""
    coord = object.__new__(coord_mod.AlphaEmsCoordinator)
    coord._read_soc_percent = lambda: None  # unknown SoC: the hold is protected
    coord.config = SimpleNamespace()
    coord.ems_live = None
    rows = 0
    for (
        release,
        armed,
        has_target,
        mismatch,
        pending,
        readback,
        age,
    ) in itertools.product(
        (True, False),
        (True, False),
        (True, False),
        (True, False),
        (None, 60),
        (None, 40.0, 35.0),
        (10.0, READBACK_MAX_AGE_S + 1),
    ):
        writer = _writer(
            release=release,
            armed=armed,
            target=TARGET if has_target else None,
            readback=readback,
            age=age,
            mismatch=mismatch,
            pending=pending,
        )
        coord.backup_reserve = writer
        inverter = (
            release
            and armed
            and has_target
            and not mismatch
            and pending is None
            and readback == 40.0
            and age <= READBACK_MAX_AGE_S
        )
        assert (writer.guard(CLOCK)[0] == GUARD_INVERTER) is inverter
        assert coord._inverter_guards_reserve() is inverter
        # Exactly one: the EMS hold is needed exactly when the inverter is not.
        assert coord._floor_hold_needed_now(20, False) is (not inverter)
        rows += 1
    assert rows == 2 * 2 * 2 * 2 * 2 * 3 * 2


def test_no_writer_or_no_register_support_keeps_the_old_guard() -> None:
    coord = object.__new__(coord_mod.AlphaEmsCoordinator)
    coord._read_soc_percent = lambda: None
    coord.config = SimpleNamespace()
    coord.ems_live = None
    assert coord._inverter_guards_reserve() is False  # no writer attribute
    coord.backup_reserve = _writer(armed=False)  # no register or no hub: unarmed
    assert coord._floor_hold_needed_now(20, False) is True


async def test_the_kill_switch_reaches_the_writer_through_the_step() -> None:
    reads = AsyncMock(return_value=[TARGET])
    writer = BackupReserveWriter(read=reads, write=AsyncMock(), settle_s=0)
    for release, expected in ((True, GUARD_INVERTER), (False, GUARD_EMS_FALLBACK)):
        await writer.async_step(
            now=CLOCK,
            day="d",
            now_iso="t",
            option_on=True,
            hub_set=True,
            reserve_pct=float(TARGET),
            cutoff_pct=10.0,
            outage_suspected=False,
            release_enabled=release,
        )
        assert writer.guard(CLOCK)[0] == expected


def test_the_config_field_defaults_on() -> None:
    assert const.DEFAULT_INVERTER_GUARDS_RESERVE is True
    assert const.CONF_INVERTER_GUARDS_RESERVE == "inverter_guards_reserve"
    field = coord_mod.SourceConfig.__dataclass_fields__["inverter_guards_reserve"]
    assert field.default is True


# -- diagnostics --


def test_diagnostics_name_the_active_guard_and_why() -> None:
    block = backup_reserve_block(_writer())
    assert block["reserve_guard"] == "inverter"
    assert block["reserve_guard_reason"] == "readback_matches_target"
    block = backup_reserve_block(_writer(mismatch=True))
    assert block["reserve_guard"] == "ems_fallback"
    assert block["reserve_guard_reason"] == "readback_mismatch"
    block = backup_reserve_block(None)
    assert block["reserve_guard"] == "ems_fallback"
    assert "reserve_guard_reason" in block


# -- place 1: the physical tick (enforce + renew) --


async def test_the_hold_is_not_written_while_the_inverter_guards(
    hass: HomeAssistant,
) -> None:
    _, coord = _with_writer(hass, _writer())
    await coord._async_enforce_floor_hold(NOW, _own_snapshot(hass))
    assert coord._floor_hold is None
    assert coord.sends == 0


_FALLBACKS = [
    pytest.param({"mismatch": True}, id="mismatch"),
    pytest.param({"age": READBACK_MAX_AGE_S + 1}, id="stale-readback"),
    pytest.param({"pending": 60}, id="pending-increase"),
    pytest.param({"release": False}, id="kill-switch-off"),
    pytest.param({"armed": False}, id="option-off-or-no-register-or-hub"),
    pytest.param({"readback": None}, id="restart-no-readback-yet"),
    pytest.param({"readback": 35.0}, id="readback-differs"),
]


@pytest.mark.parametrize("kwargs", _FALLBACKS)
async def test_the_hold_is_written_as_today_in_every_fallback_state(
    hass: HomeAssistant, kwargs
) -> None:
    _, coord = _with_writer(hass, _writer(**kwargs))
    result = await coord._async_enforce_floor_hold(NOW, _own_snapshot(hass))
    assert result == const.FLOOR_ENFORCE_WRITTEN
    assert coord._floor_hold is not None


async def test_the_hold_without_a_writer_is_written_as_today(
    hass: HomeAssistant,
) -> None:
    _fake(hass)
    coord = _coordinator(hass, _reserve(10, 10.0))
    result = await coord._async_enforce_floor_hold(NOW, _own_snapshot(hass))
    assert result == const.FLOOR_ENFORCE_WRITTEN


async def test_a_running_hold_is_released_when_the_inverter_takes_over(
    hass: HomeAssistant,
) -> None:
    writer = _writer(readback=None)
    fake, coord = _with_writer(hass, writer)
    await coord._async_enforce_floor_hold(NOW, _own_snapshot(hass))
    assert coord._floor_hold is not None
    # The first fresh matching read-back arrives.
    writer.readback_pct = float(TARGET)
    writer._readback_at = CLOCK
    await coord._async_renew_floor_hold(NOW + timedelta(minutes=1), _own_snapshot(hass))
    assert coord._floor_hold is None
    assert fake.inverter_mode() == "self_consumption"


# -- place 4: a mismatch falls back to the EMS guard at once --


async def test_a_mismatch_brings_the_hold_back_in_the_same_decision(
    hass: HomeAssistant,
) -> None:
    writer = _writer()
    _, coord = _with_writer(hass, writer)
    await coord._async_enforce_floor_hold(NOW, _own_snapshot(hass))
    assert coord._floor_hold is None
    writer.mismatch = True
    result = await coord._async_enforce_floor_hold(
        NOW + timedelta(minutes=1), _own_snapshot(hass)
    )
    assert result == const.FLOOR_ENFORCE_WRITTEN
    assert coord._floor_hold is not None


async def test_a_readback_that_goes_stale_brings_the_hold_back(
    hass: HomeAssistant,
) -> None:
    writer = _writer()
    _, coord = _with_writer(hass, writer)
    await coord._async_enforce_floor_hold(NOW, _own_snapshot(hass))
    assert coord._floor_hold is None
    writer._readback_at = CLOCK - READBACK_MAX_AGE_S - 1
    result = await coord._async_enforce_floor_hold(
        NOW + timedelta(minutes=1), _own_snapshot(hass)
    )
    assert result == const.FLOOR_ENFORCE_WRITTEN


# -- place 2: restart, restore and the early tick --


async def test_after_a_restart_the_restored_hold_stays_until_a_fresh_readback(
    hass: HomeAssistant,
) -> None:
    _, coord = _with_writer(hass, _writer())
    await coord._async_enforce_floor_hold(NOW, _own_snapshot(hass))
    assert coord._floor_hold is None
    # Restart: a fallback hold is in storage and the new writer has no read-back.
    fallback = _writer(readback=None)
    coord.backup_reserve = fallback
    await coord._async_enforce_floor_hold(NOW, _own_snapshot(hass))
    assert coord._floor_hold is not None
    coord.store.floor_hold = {
        "floor_percent": coord._floor_hold[0],
        "written_at": NOW.isoformat(),
    }
    coord._floor_hold = None
    coord._restore_floor_hold(NOW + timedelta(seconds=5))  # early tick, no read-back
    assert coord._floor_hold is not None
    await coord._async_renew_floor_hold(
        NOW + timedelta(seconds=10), _own_snapshot(hass)
    )
    assert coord._floor_hold is not None  # still the EMS guard
    fallback.readback_pct = float(TARGET)
    fallback._readback_at = CLOCK
    await coord._async_renew_floor_hold(
        NOW + timedelta(seconds=70), _own_snapshot(hass)
    )
    assert coord._floor_hold is None  # first fresh matching read-back


# -- place 3: the SoC listener --


def _soc_listener_coord(hass: HomeAssistant, writer):
    _, coord = _with_writer(hass, writer)
    coord._execution_lock = asyncio.Lock()
    coord._read_soc_percent = lambda: 12.0
    coord._async_soc_evaluation = AsyncMock()
    coord.hass = MagicMock()
    created = []
    coord.hass.async_create_task = lambda coro: (created.append(1), coro.close())
    return coord, created


def _soc_event():
    return SimpleNamespace(data={"new_state": SimpleNamespace(state="12")})


def test_the_soc_listener_schedules_nothing_while_the_inverter_guards() -> None:
    coord, created = _soc_listener_coord(MagicMock(), _writer())
    coord._handle_soc_change(_soc_event())
    assert created == []


def test_the_soc_listener_still_schedules_in_a_fallback_state() -> None:
    coord, created = _soc_listener_coord(MagicMock(), _writer(mismatch=True))
    coord._handle_soc_change(_soc_event())
    assert created == [1]


# -- place 5: outage and a blind source --


async def test_an_outage_releases_at_once_whatever_the_guard_says(
    hass: HomeAssistant,
) -> None:
    _, coord = _with_writer(hass, _writer(mismatch=True))
    await coord._async_enforce_floor_hold(NOW, _own_snapshot(hass))
    assert coord._floor_hold is not None
    coord._outage_active = True
    assert coord._outage_gate_open() is True
    await coord._async_outage_stop(NOW + timedelta(minutes=1), _own_snapshot(hass))
    assert coord._floor_hold is None
    result = await coord._async_enforce_floor_hold(
        NOW + timedelta(minutes=2), _own_snapshot(hass)
    )
    assert result == const.FLOOR_ENFORCE_OUTAGE
    assert coord._floor_hold is None


def test_the_writer_and_the_hold_share_one_outage_evaluation() -> None:
    coord = object.__new__(coord_mod.AlphaEmsCoordinator)
    coord._outage_active = False
    coord.outage_status = {
        "grid": {"source": "phase_voltage", "status": "unknown", "unknown": True}
    }
    assert coord._outage_source_blind() is True
    assert coord._outage_gate_open() is True
    coord.outage_status = {
        "grid": {"source": "phase_voltage", "status": "good", "unknown": False}
    }
    assert coord._outage_gate_open() is False
    coord._outage_active = True
    assert coord._outage_gate_open() is True


def test_readback_age_limit_follows_the_configured_probe_interval() -> None:
    writer = _writer(age=2 * 60 + 1)
    writer.probe_interval_s = 60.0
    assert writer.guard(CLOCK)[0] == GUARD_EMS_FALLBACK
    writer = _writer(age=2 * 60)
    writer.probe_interval_s = 60.0
    assert writer.guard(CLOCK)[0] == GUARD_INVERTER
    # The default interval keeps the module constant.
    assert BackupReserveWriter().probe_interval_s * 2 == READBACK_MAX_AGE_S
