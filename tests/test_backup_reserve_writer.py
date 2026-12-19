"""Managed backup reserve writer: intent logic against a recording fake hub.

Synthetic data only. The target register used when a test arms the writer is a
made-up number, never one of the forbidden inverter registers.
"""

from __future__ import annotations

import pytest

from custom_components.alpha_ems_manager import alphaess_device as device
from custom_components.alpha_ems_manager.backup_reserve import (
    MAX_WRITES_PER_DAY,
    MIN_WRITE_INTERVAL_S,
    BackupReserveWriteDisabled,
    BackupReserveWriter,
    target_level,
    write_backup_reserve_register_disabled,
)

FAKE_REGISTER = 4321
FAKE_SCALE = 1
CYCLE_S = 900.0


class FakeHub:
    """Records every call; a write sets the register, unless told to misbehave."""

    def __init__(self) -> None:
        self.reads: list[tuple[int, int]] = []
        self.writes: list[tuple[int, int]] = []
        self.value = 30
        self.fail_read = False
        self.drop_write = False
        self.offset = 0

    @property
    def calls(self) -> int:
        return len(self.reads) + len(self.writes)

    async def read(self, address: int, count: int) -> list[int]:
        self.reads.append((address, count))
        if self.fail_read:
            raise RuntimeError("hub error")
        return [self.value]

    async def write(self, address: int, raw: int) -> None:
        self.writes.append((address, raw))
        if not self.drop_write:
            self.value = raw // FAKE_SCALE + self.offset


class Driver:
    """Steps one writer on a simulated clock."""

    def __init__(self, writer: BackupReserveWriter) -> None:
        self.writer = writer
        self.t = 1000.0
        self.intents = 0

    async def step(self, reserve=40.0, outage=False, option_on=True, cutoff=10.0):
        await self.writer.async_step(
            now=self.t,
            day=f"d{int(self.t // 86400)}",
            now_iso=f"t{int(self.t)}",
            option_on=option_on,
            hub_set=True,
            reserve_pct=reserve,
            cutoff_pct=cutoff,
            outage_suspected=outage,
        )
        if self.writer.intended_write_pct is not None:
            self.intents += 1
        self.t += CYCLE_S


@pytest.fixture
def hub() -> FakeHub:
    return FakeHub()


@pytest.fixture
def armed_constants(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(device, "BACKUP_RESERVE_WRITE_REGISTER", FAKE_REGISTER)
    monkeypatch.setattr(device, "BACKUP_RESERVE_SCALE", FAKE_SCALE)


def _writer(hub: FakeHub) -> BackupReserveWriter:
    return BackupReserveWriter(read=hub.read, write=hub.write)


# -- target ------------------------------------------------------------------


@pytest.mark.parametrize(
    ("reserve", "cutoff", "expected"),
    [
        (None, 10.0, None),
        (0.0, None, 30),
        (30.0, 10.0, 30),
        (30.1, 10.0, 40),
        (41.0, None, 60),
        (99.0, None, 100),
        (120.0, None, 100),
        (20.0, 45.0, 60),
        (float("nan"), None, None),
    ],
)
def test_target_rounds_up_to_an_allowed_level(reserve, cutoff, expected) -> None:
    assert target_level(reserve, cutoff) == expected


# -- unarmed: the register is unconfirmed -------------------------------------


async def test_register_none_never_arms_and_the_hub_gets_zero_calls(hub) -> None:
    assert device.BACKUP_RESERVE_WRITE_REGISTER is None
    driver = Driver(_writer(hub))
    for reserve in (40.0, 70.0, 20.0):
        await driver.step(reserve=reserve, option_on=True)
        assert driver.writer.armed is False
        assert driver.writer.reason == "register_unconfirmed"
    assert hub.calls == 0
    assert driver.writer.snapshot()["writes_total"] == 0


async def test_option_off_reaches_nothing(hub, armed_constants) -> None:
    driver = Driver(_writer(hub))
    for _ in range(5):
        await driver.step(option_on=False)
    snap = driver.writer.snapshot()
    assert hub.calls == 0
    assert snap["armed"] is False
    assert snap["reason"] == "option_off"
    assert snap["intended_write_pct"] is None
    assert driver.intents == 0


async def test_scale_unset_does_not_arm(hub, monkeypatch) -> None:
    monkeypatch.setattr(device, "BACKUP_RESERVE_WRITE_REGISTER", FAKE_REGISTER)
    driver = Driver(_writer(hub))
    await driver.step()
    assert driver.writer.reason == "scale_unconfirmed"
    assert hub.calls == 0


@pytest.mark.parametrize("register", sorted(device.NEVER_WRITE_REGISTERS))
async def test_a_forbidden_register_never_arms(hub, monkeypatch, register) -> None:
    monkeypatch.setattr(device, "BACKUP_RESERVE_WRITE_REGISTER", register)
    monkeypatch.setattr(device, "BACKUP_RESERVE_SCALE", FAKE_SCALE)
    driver = Driver(_writer(hub))
    await driver.step()
    assert driver.writer.armed is False
    assert driver.writer.reason == "register_forbidden"
    assert hub.calls == 0
    assert (
        device.backup_reserve_write_refusal(register, 40)
        == device.BACKUP_RESERVE_REFUSE_FORBIDDEN
    )


async def test_the_default_write_is_a_stub_that_raises() -> None:
    with pytest.raises(BackupReserveWriteDisabled):
        await write_backup_reserve_register_disabled(FAKE_REGISTER, 40)
    assert BackupReserveWriter()._write is write_backup_reserve_register_disabled


def test_the_write_refusal_is_fail_closed(monkeypatch) -> None:
    assert device.backup_reserve_write_refusal(None, 40) is not None
    assert device.backup_reserve_write_refusal(FAKE_REGISTER, 40) is not None
    monkeypatch.setattr(device, "BACKUP_RESERVE_WRITE_REGISTER", FAKE_REGISTER)
    assert device.backup_reserve_write_refusal(FAKE_REGISTER, 40) is None
    assert device.backup_reserve_write_refusal(FAKE_REGISTER, 35) is not None
    assert device.backup_reserve_write_refusal(FAKE_REGISTER, True) is not None


# -- intent logic, unarmed (computes the intended action only) ----------------


async def test_unchanged_level_gives_zero_intended_writes_over_96_cycles(hub) -> None:
    driver = Driver(_writer(hub))
    await driver.step(reserve=40.0)
    first = driver.intents
    for _ in range(96):
        await driver.step(reserve=40.0)
    assert first == 1
    assert driver.intents == 1
    assert hub.calls == 0


async def test_a_level_change_gives_exactly_one_intended_write(hub) -> None:
    driver = Driver(_writer(hub))
    await driver.step(reserve=40.0)
    before = driver.intents
    await driver.step(reserve=65.0)
    assert driver.writer.intended_write_pct == 80
    await driver.step(reserve=65.0)
    assert driver.intents == before + 1
    assert hub.calls == 0


async def test_target_follows_the_reserve_not_the_effective_min_soc(hub) -> None:
    """The step has no input for ``effective_min_soc_percent`` at all."""
    import inspect

    params = inspect.signature(BackupReserveWriter.async_step).parameters
    assert "reserve_pct" in params
    assert not any("effective" in name or "min_soc" in name for name in params)
    driver = Driver(_writer(hub))
    await driver.step(reserve=35.0)
    assert driver.writer.target_pct == 40


async def test_no_reserve_means_no_target_and_no_intent(hub) -> None:
    driver = Driver(_writer(hub))
    await driver.step(reserve=None)
    assert driver.writer.target_pct is None
    assert driver.intents == 0


@pytest.mark.parametrize("outage", [True, None])
async def test_no_intent_during_an_outage_or_with_an_unknown_source(
    hub, outage
) -> None:
    driver = Driver(_writer(hub))
    await driver.step(reserve=40.0, outage=outage)
    await driver.step(reserve=80.0, outage=outage)
    assert driver.intents == 0
    await driver.step(reserve=80.0, outage=False)
    assert driver.intents == 1


async def test_cutoff_lifts_the_target(hub) -> None:
    driver = Driver(_writer(hub))
    await driver.step(reserve=20.0, cutoff=55.0)
    assert driver.writer.target_pct == 60


async def test_the_interval_and_the_daily_cap_apply_to_intents(hub) -> None:
    driver = Driver(_writer(hub))
    await driver.step(reserve=30.0)
    writer = driver.writer
    # Next change one cycle (15 min) later is allowed; a closer one is not.
    t = driver.t
    driver.t = t - CYCLE_S + MIN_WRITE_INTERVAL_S - 1
    await driver.step(reserve=60.0)
    assert writer.intended_write_pct is None
    driver.t = t - CYCLE_S + MIN_WRITE_INTERVAL_S
    await driver.step(reserve=60.0)
    assert writer.intended_write_pct == 60
    levels = (30, 40, 60, 80, 100)
    count = 2
    for i in range(20):
        driver.t += MIN_WRITE_INTERVAL_S
        await driver.step(reserve=float(levels[i % 5]))
        count += 1 if writer.intended_write_pct is not None else 0
    assert count == MAX_WRITES_PER_DAY


# -- armed: recording fake hub -------------------------------------------------


async def test_armed_level_change_writes_once_and_reads_back(
    hub, armed_constants
) -> None:
    driver = Driver(_writer(hub))
    await driver.step(reserve=40.0)
    assert driver.writer.armed is True
    assert hub.writes == [(FAKE_REGISTER, 40)]
    snap = driver.writer.snapshot()
    assert snap["readback_pct"] == 40
    assert snap["mismatch"] is False
    assert snap["writes_total"] == 1
    for _ in range(96):
        await driver.step(reserve=40.0)
    assert len(hub.writes) == 1


async def test_armed_never_writes_a_level_outside_the_allowed_set(
    hub, armed_constants
) -> None:
    driver = Driver(_writer(hub))
    for i, reserve in enumerate((12.0, 33.0, 47.0, 61.0, 81.0, 99.0)):
        driver.t += MIN_WRITE_INTERVAL_S * (i + 1)
        await driver.step(reserve=reserve)
    assert hub.writes
    assert {raw for _, raw in hub.writes} <= set(device.BACKUP_RESERVE_ALLOWED)


async def test_armed_no_write_during_outage_or_unknown_source(
    hub, armed_constants
) -> None:
    driver = Driver(_writer(hub))
    await driver.step(reserve=40.0, outage=True)
    await driver.step(reserve=40.0, outage=None)
    assert hub.writes == []


async def test_armed_daily_cap_and_interval(hub, armed_constants) -> None:
    driver = Driver(_writer(hub))
    await driver.step(reserve=40.0)
    await driver.step(reserve=60.0)  # one cycle later: allowed
    assert len(hub.writes) == 2
    driver.t -= CYCLE_S - 60  # only a minute after the last write
    await driver.step(reserve=80.0)
    assert len(hub.writes) == 2
    levels = (30, 40, 60, 80, 100)
    for i in range(20):
        driver.t += MIN_WRITE_INTERVAL_S
        await driver.step(reserve=float(levels[i % 5]))
    assert len(hub.writes) == MAX_WRITES_PER_DAY
    assert driver.writer.snapshot()["writes_today"] == MAX_WRITES_PER_DAY


@pytest.mark.parametrize("mode", ["fail_read", "drop_write", "offset"])
async def test_mismatch_stops_the_writes_until_the_next_level_change(
    hub, armed_constants, mode
) -> None:
    if mode == "fail_read":
        hub.fail_read = True
    elif mode == "drop_write":
        hub.drop_write = True
    else:
        hub.offset = 10
    driver = Driver(_writer(hub))
    await driver.step(reserve=40.0)
    assert driver.writer.mismatch is True
    assert len(hub.writes) == 1
    for _ in range(30):
        await driver.step(reserve=40.0)
    assert len(hub.writes) == 1  # no retry loop
    hub.fail_read = hub.drop_write = False
    hub.offset = 0
    driver.t += MIN_WRITE_INTERVAL_S
    await driver.step(reserve=80.0)  # next level change clears the block
    assert len(hub.writes) == 2
    assert driver.writer.mismatch is False


async def test_a_failing_write_is_a_mismatch_not_a_crash(armed_constants) -> None:
    async def boom(address: int, raw: int) -> None:
        raise RuntimeError("service error")

    hub = FakeHub()
    driver = Driver(BackupReserveWriter(read=hub.read, write=boom))
    await driver.step(reserve=40.0)
    assert driver.writer.mismatch is True


async def test_the_default_stub_write_ends_in_mismatch_not_a_write(
    hub, armed_constants
) -> None:
    driver = Driver(BackupReserveWriter(read=hub.read))
    await driver.step(reserve=40.0)
    assert hub.writes == []
    assert driver.writer.mismatch is True


async def test_counters_survive_a_restart(hub, armed_constants) -> None:
    driver = Driver(_writer(hub))
    await driver.step(reserve=40.0)
    await driver.step(reserve=60.0)
    stored = driver.writer.to_dict()
    fresh = _writer(hub)
    fresh.restore(stored, day="d0", now=5000.0, age_s=60.0)
    assert fresh.snapshot()["writes_total"] == 2
    assert fresh.snapshot()["writes_today"] == 2
    again = Driver(fresh)
    again.t = 5000.0 + 120
    await again.step(reserve=80.0)  # only two minutes after the last write
    assert len(hub.writes) == 2
    fresh.restore(stored, day="d1", now=5000.0, age_s=None)
    assert fresh.snapshot()["writes_today"] == 0
    assert fresh.snapshot()["writes_total"] == 2


def test_a_malformed_stored_state_is_ignored() -> None:
    writer = BackupReserveWriter()
    writer.restore("junk", day="d0", now=0.0, age_s=None)
    writer.restore({"today": "x"}, day="d0", now=0.0, age_s=None)
    writer.restore({"today": -3, "total": 1}, day="d0", now=0.0, age_s=None)
    assert writer.snapshot()["writes_total"] == 0


def test_the_snapshot_has_the_documented_keys() -> None:
    assert set(BackupReserveWriter().snapshot()) == {
        "target_pct",
        "intended_write_pct",
        "readback_pct",
        "readback_age_s",
        "last_write_at",
        "writes_today",
        "writes_total",
        "mismatch",
        "armed",
        "reason",
    }
