"""Regression: outage and read-back state with both reserve guards (#3012).

Synthetic values only. The one reserve guard is chosen by the real
``BackupReserveWriter.guard()`` (``inverter`` or ``ems_fallback``), reported in
the ``backup_reserve`` diagnostics block as ``reserve_guard``. The tests assert
only write calls (0x0850 writes of the writer, dispatch writes of the EMS hold)
and that block field, never a private hold attribute.
"""

from __future__ import annotations

from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.core import HomeAssistant

from custom_components.alpha_ems_manager import alphaess_device as device
from custom_components.alpha_ems_manager import backup_reserve as br
from custom_components.alpha_ems_manager import const
from custom_components.alpha_ems_manager import coordinator as coord_mod
from custom_components.alpha_ems_manager.diagnostics import backup_reserve_block

from .test_floor_enforcement_own_mode import (
    _DISPATCH_ENTITIES,
    NOW,
    _coordinator,
    _fake,
    _reserve,
    _snapshot,
)
from .test_floor_hold_outage_blind import _status

INTERVAL = 900.0
TARGET = 40
SCALE = device.BACKUP_RESERVE_SCALE
INVERTER = br.GUARD_INVERTER
EMS = br.GUARD_EMS_FALLBACK


class _Hub:
    """Recording fake hub; ``ignore_writes`` models a register that does not take."""

    def __init__(self, level: int, *, ignore_writes: bool = False) -> None:
        self.value = level * SCALE
        self.ignore_writes = ignore_writes
        self.read_fails = False
        self.writes: list[tuple[int, int]] = []

    async def read(self, address: int, count: int) -> list[int]:
        if self.read_fails:
            raise OSError("no read-back")
        return [self.value]

    async def write(self, register: int, level: int) -> None:
        self.writes.append((register, level))
        if not self.ignore_writes:
            self.value = level * SCALE


class _Clock:
    """The writer's monotonic clock, advanced by the test."""

    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def clock(monkeypatch) -> _Clock:
    fake_clock = _Clock()
    monkeypatch.setattr(br.time, "monotonic", fake_clock)
    return fake_clock


async def _step(coord, writer: br.BackupReserveWriter, clock: _Clock) -> None:
    """One writer cycle the way the coordinator runs it (outage gate shared)."""
    await writer.async_step(
        now=clock.now,
        day="2027-01-05",
        now_iso="2027-01-05T00:00:00+00:00",
        option_on=True,
        hub_set=True,
        reserve_pct=float(TARGET),
        cutoff_pct=10.0,
        outage_suspected=coord._outage_gate_open(),
        target_source="ems",
        release_enabled=True,
    )


def _guard(writer: br.BackupReserveWriter) -> str:
    return backup_reserve_block(writer)["reserve_guard"]


def _hold_writes(fake, start: int) -> list:
    return [e for e in fake.write_log[start:] if e[0] in _DISPATCH_ENTITIES]


async def _writer_in_state(coord, clock: _Clock, state: str):
    """Build a writer whose read-back is in ``state``; return it with its hub."""
    hub = _Hub(TARGET, ignore_writes=state == "mismatch")
    if state == "mismatch":
        hub.value = 30 * SCALE  # target 40, the register does not take the write
    elif state == "unknown":
        hub.read_fails = True  # a restart: nothing has been read yet
    writer = br.BackupReserveWriter(read=hub.read, write=hub.write, settle_s=0)
    writer.probe_interval_s = INTERVAL
    coord.backup_reserve = writer
    await _step(coord, writer, clock)
    if state == "stale":
        # The read-back was good, then no cycle ran for three probe intervals.
        clock.now += 3 * INTERVAL
    hub.writes.clear()
    return writer, hub


# -- the matrix: outage x read-back state, observed on a later tick -------------

# (read-back state, guard reported, hold dispatch write expected without outage)
_READBACK = [
    pytest.param("match", INVERTER, False, id="readback-matches"),
    pytest.param("mismatch", EMS, True, id="readback-mismatch"),
    pytest.param("stale", EMS, True, id="readback-stale"),
    pytest.param("unknown", EMS, True, id="restart-unknown-readback"),
]


@pytest.mark.parametrize(("state", "guard", "hold_written"), _READBACK)
async def test_no_outage_one_guard_writes_never_both(
    hass: HomeAssistant, clock, state, guard, hold_written
) -> None:
    fake = _fake(hass)
    coord = _coordinator(hass, _reserve(10, None))
    coord._outage_active = False
    coord.outage_status = _status("phase_voltage", "good")
    writer, hub = await _writer_in_state(coord, clock, state)
    assert _guard(writer) == guard

    start = len(fake.write_log)
    if state != "stale":  # a stale read-back means the cycle did not run
        await _step(coord, writer, clock)
    result = await coord._async_enforce_floor_hold(NOW, _snapshot(hass))

    holds = _hold_writes(fake, start)
    assert _guard(writer) == guard
    assert hub.writes == []  # no 0x0850 write on this tick (and no retry)
    assert bool(holds) is hold_written
    assert (result == const.FLOOR_ENFORCE_WRITTEN) is hold_written
    assert (fake.inverter_mode() == "dispatch") is hold_written
    assert not (hub.writes and holds)


async def test_the_tick_that_changes_the_level_writes_only_the_register(
    hass: HomeAssistant, clock
) -> None:
    """The writer takes over: it writes 0x0850 once, the hold writes nothing."""
    fake = _fake(hass)
    coord = _coordinator(hass, _reserve(10, None))
    coord._outage_active = False
    coord.outage_status = _status("phase_voltage", "good")
    hub = _Hub(30)  # the inverter is at 30, the target is 40
    writer = br.BackupReserveWriter(read=hub.read, write=hub.write, settle_s=0)
    writer.probe_interval_s = INTERVAL
    coord.backup_reserve = writer
    start = len(fake.write_log)
    await _step(coord, writer, clock)
    result = await coord._async_enforce_floor_hold(NOW, _snapshot(hass))
    assert hub.writes == [(device.BACKUP_RESERVE_WRITE_REGISTER, TARGET)]
    assert _guard(writer) == INVERTER
    assert _hold_writes(fake, start) == []
    assert result != const.FLOOR_ENFORCE_WRITTEN


async def test_the_mismatch_tick_keeps_the_hold_it_already_had(
    hass: HomeAssistant, clock
) -> None:
    """The one tick where the register write and the hold writes meet (AC-5).

    The writer cycle of the refresh writes 0x0850 and the read-back differs. The
    hold that was already running (the guard was ``ems_fallback`` before the
    write) must stay: it is neither released nor rewritten by the enforcement of
    that tick, and its own renewal keeps the dead-man alive afterwards ("on a
    mismatch the hold stays", rule 96e321a8). A hold that is not running yet is
    written in that tick as well, next to the 0x0850 write: the register write
    did not take effect, so the EMS hold is the only guard (see
    ``test_a_mismatch_with_no_hold_yet_writes_the_hold_next_to_the_register``).
    A write that takes effect never meets a hold write
    (``test_the_tick_that_changes_the_level_writes_only_the_register``).
    """
    fake = _fake(hass)
    coord = _coordinator(hass, _reserve(10, None))
    coord._outage_active = False
    coord.outage_status = _status("phase_voltage", "good")
    hub = _Hub(30, ignore_writes=True)
    writer = br.BackupReserveWriter(read=hub.read, write=hub.write, settle_s=0)
    writer.probe_interval_s = INTERVAL
    coord.backup_reserve = writer
    # Arming: before the cycle the EMS hold is already the guard and is written.
    hub.read_fails = True
    await _step(coord, writer, clock)
    assert _guard(writer) == EMS
    assert (
        await coord._async_enforce_floor_hold(NOW, _snapshot(hass))
        == const.FLOOR_ENFORCE_WRITTEN
    )
    hub.read_fails = False
    clock.now += INTERVAL

    start = len(fake.write_log)
    await _step(coord, writer, clock)
    later = NOW + timedelta(minutes=1)
    result = await coord._async_enforce_floor_hold(later, _snapshot(hass))
    assert hub.writes == [(device.BACKUP_RESERVE_WRITE_REGISTER, TARGET)]
    assert backup_reserve_block(writer)["reserve_guard"] == EMS
    assert backup_reserve_block(writer)["reserve_guard_reason"] == (
        br.GUARD_REASON_MISMATCH
    )
    # The hold running is kept, not released and not rewritten by the
    # enforcement; its own renewal (the dead-man) is what writes next.
    assert result == const.FLOOR_ENFORCE_HELD
    assert _hold_writes(fake, start) == []
    assert fake.inverter_mode() == "dispatch"
    await coord._async_renew_floor_hold(later, _snapshot(hass))
    assert _hold_writes(fake, start)
    assert fake.inverter_mode() == "dispatch"


async def test_a_mismatch_with_no_hold_yet_writes_the_hold_next_to_the_register(
    hass: HomeAssistant, clock
) -> None:
    """The decided exception to "never both" (AC-5): a failed write.

    No hold runs and the read-back differs after the write. The register is not
    guarding, so the EMS hold is written in the same tick; leaving the reserve
    unguarded would break rule 96e321a8. Pinned so a cleanup cannot change it
    silently.
    """
    fake = _fake(hass)
    coord = _coordinator(hass, _reserve(10, None))
    coord._outage_active = False
    coord.outage_status = _status("phase_voltage", "good")
    hub = _Hub(30, ignore_writes=True)
    writer = br.BackupReserveWriter(read=hub.read, write=hub.write, settle_s=0)
    writer.probe_interval_s = INTERVAL
    coord.backup_reserve = writer
    start = len(fake.write_log)
    await _step(coord, writer, clock)
    result = await coord._async_enforce_floor_hold(NOW, _snapshot(hass))
    assert hub.writes == [(device.BACKUP_RESERVE_WRITE_REGISTER, TARGET)]
    assert _guard(writer) == EMS
    assert result == const.FLOOR_ENFORCE_WRITTEN
    assert _hold_writes(fake, start)
    assert fake.inverter_mode() == "dispatch"


async def test_a_mismatch_keeps_the_ems_hold_and_is_not_retried(
    hass: HomeAssistant, clock
) -> None:
    fake = _fake(hass)
    coord = _coordinator(hass, _reserve(10, None))
    coord._outage_active = False
    coord.outage_status = _status("phase_voltage", "good")
    hub = _Hub(30, ignore_writes=True)
    writer = br.BackupReserveWriter(read=hub.read, write=hub.write, settle_s=0)
    writer.probe_interval_s = INTERVAL
    coord.backup_reserve = writer
    await _step(coord, writer, clock)  # one write, read-back differs
    assert hub.writes == [(device.BACKUP_RESERVE_WRITE_REGISTER, TARGET)]
    assert _guard(writer) == EMS
    assert backup_reserve_block(writer)["reserve_guard_reason"] == (
        br.GUARD_REASON_MISMATCH
    )
    start = len(fake.write_log)
    for minute in (1, 2, 20):
        clock.now += minute * 60
        await _step(coord, writer, clock)
        assert await coord._async_enforce_floor_hold(
            NOW + timedelta(minutes=minute), _snapshot(hass)
        ) in (const.FLOOR_ENFORCE_WRITTEN, const.FLOOR_ENFORCE_HELD)
    assert len(hub.writes) == 1  # no retry
    assert _hold_writes(fake, start)
    assert fake.inverter_mode() == "dispatch"


# -- AC-1: an outage releases a running financial dispatch under both guards ----


@pytest.mark.parametrize("state", ["match", "mismatch"])
async def test_an_outage_releases_a_running_dispatch_immediately(
    hass: HomeAssistant, clock, state
) -> None:
    coord = coord_mod.AlphaEmsCoordinator.__new__(coord_mod.AlphaEmsCoordinator)
    coord._outage_active = False
    coord.outage_status = _status("phase_voltage", "good")
    coord._floor_hold = None
    coord._run_owns_battery = lambda now, snapshot: True
    stop = AsyncMock(return_value=True)
    coord._async_stop_dispatch = stop
    writer, _hub = await _writer_in_state(coord, clock, state)
    assert _guard(writer) == (INVERTER if state == "match" else EMS)
    snapshot = SimpleNamespace(dispatch_active=True)

    assert await coord._async_outage_stop(NOW, snapshot) is False  # no outage yet
    stop.assert_not_awaited()
    coord._outage_active = True
    assert await coord._async_outage_stop(NOW, snapshot) is True
    stop.assert_awaited_once()
    assert stop.await_args.args[2] == const.EXECUTION_STOP_SAFETY


# -- AC-2 and AC-5: outage and a blind source ---------------------------------


@pytest.mark.parametrize("outage", ["active", "blind"])
async def test_an_outage_gate_stops_the_register_write_and_lapses_the_hold(
    hass: HomeAssistant, clock, outage
) -> None:
    fake = _fake(hass)
    coord = _coordinator(hass, _reserve(10, None))
    coord._outage_active = False
    coord.outage_status = _status("phase_voltage", "good")
    # The inverter is at 30 and the target moved to 40: a write is due.
    hub = _Hub(30)
    hub.read_fails = True
    writer = br.BackupReserveWriter(read=hub.read, write=hub.write, settle_s=0)
    writer.probe_interval_s = INTERVAL
    coord.backup_reserve = writer
    await _step(coord, writer, clock)
    assert _guard(writer) == EMS  # no read-back yet: the EMS hold is the guard
    assert (
        await coord._async_enforce_floor_hold(NOW, _snapshot(hass))
        == const.FLOOR_ENFORCE_WRITTEN
    )
    assert fake.inverter_mode() == "dispatch"

    hub.read_fails = False
    if outage == "active":
        coord._outage_active = True
    else:
        coord.outage_status = _status("phase_voltage", "unknown")
    assert coord._outage_gate_open()
    clock.now += INTERVAL
    start = len(fake.write_log)
    await _step(coord, writer, clock)
    assert hub.writes == []  # nothing on 0x0850 while the gate is open
    assert _guard(writer) == EMS
    assert backup_reserve_block(writer)["reserve_guard_reason"] == (
        br.GUARD_REASON_PENDING
    )

    later = NOW + timedelta(minutes=1)
    with patch.object(coord_mod, "read_discharge_cutoff_percent", lambda h: 7):
        if outage == "active":
            await coord._async_outage_stop(later, _snapshot(hass))
        await coord._async_renew_floor_hold(later, _snapshot(hass))
        result = await coord._async_enforce_floor_hold(
            later + timedelta(minutes=1), _snapshot(hass)
        )
    assert result == const.FLOOR_ENFORCE_OUTAGE
    assert fake.inverter_mode() == "self_consumption"
    # The release wrote the read-back cutoff only, never a hold floor; and the
    # register stays untouched, so the two never wrote in the same tick.
    cutoffs = [v for e, v in fake.write_log[start:] if e == device.DISPATCH_CUTOFF_SOC]
    assert cutoffs == [7.0]
    assert hub.writes == []


async def test_a_blind_source_with_no_pending_change_still_writes_nothing(
    hass: HomeAssistant, clock
) -> None:
    fake = _fake(hass)
    coord = _coordinator(hass, _reserve(10, None))
    coord._outage_active = False
    coord.outage_status = _status("work_mode", "unknown")
    writer, hub = await _writer_in_state(coord, clock, "match")
    start = len(fake.write_log)
    await _step(coord, writer, clock)
    result = await coord._async_enforce_floor_hold(NOW, _snapshot(hass))
    assert result == const.FLOOR_ENFORCE_OUTAGE
    assert hub.writes == []
    assert fake.write_log[start:] == []
