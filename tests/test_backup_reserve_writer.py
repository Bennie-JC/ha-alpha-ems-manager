"""Managed backup reserve writer: intent logic against a recording fake hub.

Synthetic data only. The target register used when a test arms the writer is a
made-up number, never one of the forbidden inverter registers.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from custom_components.alpha_ems_manager import alphaess_device as device
from custom_components.alpha_ems_manager import backup_reserve as br
from custom_components.alpha_ems_manager.backup_reserve import (
    FALLBACK_EMERGENCY_PCT,
    FINANCIAL_CHARGE_PROTECT_WRITES,
    FINANCIAL_HOLD_MIN_BENEFIT_EUR,
    FINANCIAL_MAX_RAISE_S,
    FINANCIAL_MAX_WRITES_PER_DAY,
    FINANCIAL_MIN_HOLD_S,
    FINANCIAL_RESTORE_RESERVED_WRITES,
    KIND_EMERGENCY,
    KIND_FINANCIAL,
    KIND_FINANCIAL_END,
    KIND_FINANCIAL_REASSERT,
    MAX_WRITES_PER_DAY,
    MIN_WRITE_INTERVAL_S,
    RAISE_MAX_WRITES_PER_DAY,
    REASSERT_MAX_GAP_S,
    WRITE_LOG_MAX,
    BackupReserveWriteDisabled,
    BackupReserveWriter,
    _financial_plan_slots,
    effective_reserve,
    target_level,
    write_backup_reserve_register_disabled,
)

FAKE_REGISTER = device.BACKUP_RESERVE_WRITE_REGISTER
FAKE_SCALE = device.BACKUP_RESERVE_SCALE
FLAG_REGISTER = device.BACKUP_RESERVE_FLAG_READ_REGISTER
CYCLE_S = 900.0
#: Plan updates (KIND_FINANCIAL) stop here; the rest of the combined cap is
#: for restores.
PLAN_CAP = 3  # pre-D-0607 budget (4 - 1), pinned by the autouse fixture below


class FakeHub:
    """Records every call; a write sets the register, unless told to misbehave."""

    def __init__(self) -> None:
        self.reads: list[tuple[int, int]] = []
        self.writes: list[tuple[int, int]] = []
        self.value = 30
        self.fail_read = False
        self.drop_write = False
        self.offset = 0
        self.flag = 0b10
        self.fail_read_after_write = False

    @property
    def calls(self) -> int:
        return len(self.reads) + len(self.writes)

    async def read(self, address: int, count: int) -> list[int]:
        self.reads.append((address, count))
        if self.fail_read or (self.fail_read_after_write and self.writes):
            raise RuntimeError("hub error")
        if address == FLAG_REGISTER:
            return [self.flag]
        return [self.value]

    async def write(self, address: int, level: int) -> None:
        self.writes.append((address, level))
        if not self.drop_write:
            self.value = level * FAKE_SCALE + self.offset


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
def armed_constants() -> None:
    """The confirmed register and scale (D-0380) arm the writer."""
    assert FAKE_REGISTER is not None
    assert FAKE_SCALE == 1


@pytest.fixture
def unconfirmed(monkeypatch: pytest.MonkeyPatch) -> None:
    """Pretend the register is unconfirmed: the writer computes intents only."""
    monkeypatch.setattr(device, "BACKUP_RESERVE_WRITE_REGISTER", None)


def _writer(hub: FakeHub) -> BackupReserveWriter:
    return BackupReserveWriter(read=hub.read, write=hub.write, settle_s=0)


# -- target ------------------------------------------------------------------


@pytest.mark.parametrize(
    ("reserve", "cutoff", "expected"),
    [
        (None, 10.0, None),
        (0.0, None, 10),
        (5.0, 10.0, 10),
        (30.0, 10.0, 30),
        (30.4, 10.0, 30),
        (44.6, 10.0, 45),
        (99.0, None, 99),
        (120.0, None, 100),
        (20.0, 45.0, 45),
        (20.0, 44.2, 45),
        (float("nan"), None, None),
    ],
)
def test_target_is_the_rounded_resolved_level_in_10_to_100(
    reserve, cutoff, expected
) -> None:
    assert target_level(reserve, cutoff) == expected


# -- unarmed: the register is unconfirmed (patched) ---------------------------


async def test_register_none_never_arms_and_the_hub_gets_zero_calls(
    hub, unconfirmed
) -> None:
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
    monkeypatch.setattr(device, "BACKUP_RESERVE_SCALE", None)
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
    assert device.backup_reserve_write_refusal(FAKE_REGISTER, 40) is None
    for register in device.NEVER_WRITE_REGISTERS:
        assert device.backup_reserve_write_refusal(register, 40) is not None
    monkeypatch.setattr(device, "BACKUP_RESERVE_WRITE_REGISTER", None)
    assert device.backup_reserve_write_refusal(FAKE_REGISTER, 40) is not None
    monkeypatch.undo()
    for level in (10, 35, 45, 100):
        assert device.backup_reserve_write_refusal(FAKE_REGISTER, level) is None
    for level in (0, 9, 101, 45.5, True, "40"):
        assert device.backup_reserve_write_refusal(FAKE_REGISTER, level) is not None


# -- intent logic, unarmed (computes the intended action only) ----------------


async def test_unchanged_level_gives_zero_intended_writes_over_96_cycles(
    hub, unconfirmed
) -> None:
    driver = Driver(_writer(hub))
    await driver.step(reserve=40.0)
    first = driver.intents
    for _ in range(96):
        await driver.step(reserve=40.0)
    assert first == 1
    assert driver.intents == 1
    assert hub.calls == 0


async def test_a_level_change_gives_exactly_one_intended_write(
    hub, unconfirmed
) -> None:
    driver = Driver(_writer(hub))
    await driver.step(reserve=40.0)
    before = driver.intents
    await driver.step(reserve=65.0)
    assert driver.writer.intended_write_pct == 65
    await driver.step(reserve=65.0)
    assert driver.intents == before + 1
    assert hub.calls == 0


async def test_target_follows_the_reserve_not_the_effective_min_soc(
    hub, unconfirmed
) -> None:
    """The step has no input for ``effective_min_soc_percent`` at all."""
    import inspect

    params = inspect.signature(BackupReserveWriter.async_step).parameters
    assert "reserve_pct" in params
    assert not any("effective" in name or "min_soc" in name for name in params)
    driver = Driver(_writer(hub))
    await driver.step(reserve=35.0)
    assert driver.writer.target_pct == 35


async def test_no_reserve_means_no_target_and_no_intent(hub, unconfirmed) -> None:
    driver = Driver(_writer(hub))
    await driver.step(reserve=None)
    assert driver.writer.target_pct is None
    assert driver.intents == 0


@pytest.mark.parametrize("outage", [True, None])
async def test_no_intent_during_an_outage_or_with_an_unknown_source(
    hub, unconfirmed, outage
) -> None:
    driver = Driver(_writer(hub))
    await driver.step(reserve=40.0, outage=outage)
    await driver.step(reserve=80.0, outage=outage)
    assert driver.intents == 0
    await driver.step(reserve=80.0, outage=False)
    assert driver.intents == 1


async def test_cutoff_lifts_the_target(hub, unconfirmed) -> None:
    driver = Driver(_writer(hub))
    await driver.step(reserve=20.0, cutoff=55.0)
    assert driver.writer.target_pct == 55


async def test_the_interval_and_the_daily_cap_apply_to_intents(
    hub, unconfirmed
) -> None:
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


async def test_armed_only_writes_integers_in_10_to_100(hub, armed_constants) -> None:
    driver = Driver(_writer(hub))
    for i, reserve in enumerate((12.0, 33.0, 47.0, 61.0, 81.0, 99.0)):
        driver.t += MIN_WRITE_INTERVAL_S * (i + 1)
        await driver.step(reserve=reserve)
    assert hub.writes
    assert all(isinstance(raw, int) and 10 <= raw <= 100 for _, raw in hub.writes)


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
        hub.fail_read_after_write = True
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
    hub.fail_read_after_write = hub.drop_write = False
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
        "post_write_peak",
        "target_pct",
        "intended_write_pct",
        "readback_pct",
        "readback_age_s",
        "readback_target_differs",
        "readback_target_differs_since_s",
        "last_write_at",
        "writes_today",
        "writes_today_emergency",
        "writes_today_financial",
        "writes_today_financial_end",
        "writes_today_financial_reassert",
        "writes_total",
        "would_be_worthy",
        "financial_hold_available",
        "financial_writes_remaining",
        "financial_slots_reserved",
        "financial_charge_slots_reserved",
        "financial_charge_ahead",
        "financial_protects_charge",
        "slot_protection",
        "day_hold_planned",
        "last_slot_released_no_night_charge",
        "financial_plan_slots",
        "write_log_today",
        "write_history",
        "financial_write_summary",
        "unprotected_valuable_hold",
        "financial_target",
        "financial_target_capped",
        "financial_until",
        "raised_reserve_active",
        "raised_reserve_until",
        "raised_reserve_stays_if_ha_down",
        "emergency_level",
        "effective_level",
        "last_decision_reason",
        "last_return_to_emergency_at",
        "release_failed",
        "release_failed_at",
        "last_unload_path",
        "last_start_path",
        "restored_hold_state",
        "release_withheld",
        "mismatch",
        "armed",
        "reason",
        "time_period_flag",
        "resolved_level",
        "target_source",
        "last_written_pct",
        "pending_pct",
        "reserve_guard",
        "reserve_guard_reason",
        "last_hold_benefit",
    }


# -- D-0380: the real write, restart behaviour and the flag ---------------------


class _Services:
    """A recording fake of the Home Assistant service bus."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, str, dict]] = []

    async def async_call(self, domain, service, data=None, **kwargs) -> None:
        self.calls.append((domain, service, dict(data or {})))


async def test_a_level_change_is_one_modbus_service_call_then_a_read_back(
    hub, armed_constants
) -> None:
    from custom_components.alpha_ems_manager.backup_reserve import (
        async_write_backup_reserve,
    )

    services = _Services()
    hass = type("Hass", (), {"services": services})()

    async def write(register: int, level: int) -> None:
        await async_write_backup_reserve(hass, "hub_a", 3, register, level)
        hub.value = level  # the inverter applies it

    driver = Driver(BackupReserveWriter(read=hub.read, write=write, settle_s=0))
    await driver.step(reserve=45.0)
    assert services.calls == [
        (
            "modbus",
            "write_register",
            {
                "hub": "hub_a",
                "slave": 3,
                "address": FAKE_REGISTER,
                "value": [45 * FAKE_SCALE],
            },
        )
    ]
    assert driver.writer.readback_pct == 45
    assert driver.writer.mismatch is False
    for _ in range(10):
        await driver.step(reserve=45.0)
    assert len(services.calls) == 1


async def test_an_ignored_write_is_a_mismatch_with_no_second_call(
    hub, armed_constants
) -> None:
    hub.drop_write = True
    hub.flag = 0
    driver = Driver(_writer(hub))
    await driver.step(reserve=40.0)
    snap = driver.writer.snapshot()
    assert snap["intended_write_pct"] == 40
    assert snap["readback_pct"] == 30
    assert snap["mismatch"] is True
    assert snap["reason"] == "readback_mismatch_flag_off"
    assert snap["time_period_flag"] == 0
    for _ in range(20):
        await driver.step(reserve=40.0)
    assert len(hub.writes) == 1
    assert driver.writer.reason == "readback_mismatch_flag_off"


async def test_a_mismatch_with_the_flag_on_has_the_plain_reason(
    hub, armed_constants
) -> None:
    hub.drop_write = True
    driver = Driver(_writer(hub))
    await driver.step(reserve=40.0)
    assert driver.writer.reason == "readback_mismatch"
    assert driver.writer.snapshot()["time_period_flag"] == 0b10


async def test_the_flag_register_is_only_ever_read(hub, armed_constants) -> None:
    driver = Driver(_writer(hub))
    for reserve in (40.0, 70.0, 20.0, 90.0):
        driver.t += 1000
        await driver.step(reserve=reserve)
    assert FLAG_REGISTER in {a for a, _ in hub.reads}
    assert {a for a, _ in hub.writes} == {FAKE_REGISTER}


async def test_a_restart_alone_never_writes(hub, armed_constants) -> None:
    hub.value = 45
    fresh = _writer(hub)
    fresh.restore(
        {"day": "d0", "today": 0, "total": 3, "last_level": 30},
        day="d0",
        now=0.0,
        age_s=None,
    )
    driver = Driver(fresh)
    await driver.step(reserve=45.0)  # the read-back already equals the target
    assert hub.writes == []
    assert hub.reads  # it read first


async def test_no_fresh_read_back_means_no_write(hub, armed_constants) -> None:
    hub.fail_read = True
    driver = Driver(_writer(hub))
    for _ in range(5):
        await driver.step(reserve=45.0)
    assert hub.writes == []


async def test_no_hub_means_zero_calls(hub, armed_constants) -> None:
    writer = _writer(hub)
    await writer.async_step(
        now=1.0,
        day="d0",
        now_iso="t",
        option_on=True,
        hub_set=False,
        reserve_pct=45.0,
        cutoff_pct=10.0,
        outage_suspected=False,
    )
    assert writer.reason == "no_hub"
    assert hub.calls == 0


# -- priority of increases, pending state, documented budget rule ----------------


async def _burn(driver, levels) -> None:
    for level in levels:
        driver.t += MIN_WRITE_INTERVAL_S
        await driver.step(reserve=float(level))


async def test_a_decrease_never_takes_the_last_daily_slot(hub, armed_constants) -> None:
    driver = Driver(_writer(hub))
    await driver.step(reserve=40.0)
    await _burn(driver, (60, 50, 70, 55))  # five writes today
    assert len(hub.writes) == 5
    driver.t += MIN_WRITE_INTERVAL_S
    await driver.step(reserve=30.0)  # a decrease: the last slot is kept
    assert len(hub.writes) == 5
    assert driver.writer.pending_pct == 30
    assert driver.writer.reason == "pending_budget_for_increase"
    driver.t += MIN_WRITE_INTERVAL_S
    await driver.step(reserve=80.0)  # an increase may use it
    assert len(hub.writes) == 6
    assert hub.writes[-1] == (FAKE_REGISTER, 80)
    assert driver.writer.pending_pct is None


async def test_at_the_cap_an_increase_stays_pending_with_a_reason(
    hub, armed_constants
) -> None:
    driver = Driver(_writer(hub))
    await driver.step(reserve=40.0)
    await _burn(driver, (60, 50, 70, 55, 80))
    assert len(hub.writes) == MAX_WRITES_PER_DAY
    driver.t += MIN_WRITE_INTERVAL_S
    await driver.step(reserve=100.0)
    snap = driver.writer.snapshot()
    assert len(hub.writes) == MAX_WRITES_PER_DAY
    assert snap["pending_pct"] == 100
    assert snap["reason"] == "pending_daily_cap"
    assert snap["last_written_pct"] == 80


async def test_a_held_back_increase_is_written_at_the_first_allowed_moment(
    hub, armed_constants
) -> None:
    driver = Driver(_writer(hub))
    await driver.step(reserve=40.0)
    driver.t -= CYCLE_S - 60  # one minute after the last write
    await driver.step(reserve=100.0)
    assert len(hub.writes) == 1
    assert driver.writer.pending_pct == 100
    assert driver.writer.reason == "pending_interval"
    driver.t += MIN_WRITE_INTERVAL_S
    await driver.step(reserve=100.0)
    assert hub.writes[-1] == (FAKE_REGISTER, 100)
    assert driver.writer.pending_pct is None


async def test_an_increase_during_an_outage_stays_pending(hub, armed_constants) -> None:
    driver = Driver(_writer(hub))
    await driver.step(reserve=40.0)
    await driver.step(reserve=100.0, outage=True)
    assert len(hub.writes) == 1
    assert driver.writer.pending_pct == 100
    assert driver.writer.reason == "pending_outage"
    await driver.step(reserve=100.0, outage=False)
    assert hub.writes[-1] == (FAKE_REGISTER, 100)


# -- financial target: effective = max(emergency, min(target, soc)) --------------

# The three emergency-reserve states [7f243f0f]: off (no reserve), on and not
# raised (the normal floor), on and raised (a higher level).
EMERGENCY_STATES = [
    pytest.param(None, None, id="off"),
    pytest.param(20.0, 20, id="on-not-raised"),
    pytest.param(60.0, 60, id="on-raised"),
]


async def _fin(
    driver,
    reserve,
    target,
    soc=90.0,
    until="auto",
    outage=False,
    **flags,
):
    if until == "auto":  # a raise needs an end time (P-1540)
        until = driver.t + 3600.0
    await driver.writer.async_step(
        now=driver.t,
        day=f"d{int(driver.t // 86400)}",
        now_iso=f"t{int(driver.t)}",
        option_on=True,
        hub_set=True,
        reserve_pct=reserve,
        cutoff_pct=10.0,
        outage_suspected=outage,
        financial_target=target,
        financial_until=until,
        soc_pct=soc,
        **flags,
    )
    driver.t += CYCLE_S


def test_effective_reserve_is_the_max_capped_at_soc() -> None:
    assert effective_reserve(20, None, 50.0) == 20
    assert effective_reserve(20, 70.0, 90.0) == 70
    assert effective_reserve(60, 40.0, 90.0) == 60
    assert effective_reserve(20, 70.0, 45.0) == 45
    assert effective_reserve(20, 70.0, 5.0) == 20
    assert effective_reserve(20, 70.0, None) == 20
    assert effective_reserve(None, 150.0, 120.0) == 100
    assert effective_reserve(None, None, 50.0) is None
    assert effective_reserve(None, 5.0, 50.0) == 10


@pytest.mark.parametrize(("reserve", "emergency"), EMERGENCY_STATES)
async def test_the_higher_of_emergency_and_target_wins(
    hub, armed_constants, reserve, emergency
) -> None:
    driver = Driver(_writer(hub))
    await _fin(driver, reserve, 50.0)
    expected = max(emergency or 0, 50)
    assert driver.writer.target_pct == expected
    assert hub.writes[-1] == (FAKE_REGISTER, expected)
    assert driver.writer.snapshot()["writes_today_financial"] == (
        1 if expected == 50 else 0
    )
    assert driver.writer.snapshot()["writes_today_emergency"] == (
        0 if expected == 50 else 1
    )


@pytest.mark.parametrize(("reserve", "emergency"), EMERGENCY_STATES)
async def test_the_target_never_exceeds_the_soc(
    hub, armed_constants, reserve, emergency
) -> None:
    driver = Driver(_writer(hub))
    await _fin(driver, reserve, 80.0, soc=35.0)
    assert driver.writer.target_pct == max(emergency or 0, 35)
    assert all(level <= max(emergency or 0, 35) for _, level in hub.writes)
    # No SoC: the target is ignored.
    other = Driver(_writer(FakeHub()))
    await _fin(other, reserve, 80.0, soc=None)
    assert other.writer.target_pct == emergency


async def test_a_change_inside_the_band_or_the_hold_writes_nothing(
    hub, armed_constants
) -> None:
    driver = Driver(_writer(hub))
    await _fin(driver, 20.0, 50.0)
    assert len(hub.writes) == 1
    await _fin(driver, 20.0, 51.0)  # inside the band
    await _fin(driver, 20.0, 49.0)
    assert len(hub.writes) == 1
    driver.t -= 2 * CYCLE_S  # back to 15 min after the first move
    await _fin(driver, 20.0, 70.0)  # past the band, inside the hold
    assert len(hub.writes) == 1
    driver.t += FINANCIAL_MIN_HOLD_S
    await _fin(driver, 20.0, 70.0)  # past both
    assert hub.writes[-1] == (FAKE_REGISTER, 70)


@pytest.mark.parametrize(("reserve", "emergency"), EMERGENCY_STATES)
async def test_financial_writes_never_use_the_emergency_budget(
    hub, armed_constants, reserve, emergency
) -> None:
    driver = Driver(_writer(hub))
    base = max(emergency or 0, 0)
    for i in range(FINANCIAL_MAX_WRITES_PER_DAY + 2):
        driver.t += FINANCIAL_MIN_HOLD_S
        await _fin(driver, reserve, float(40 + 10 * (i % 2) * 3 + i))
    snap = driver.writer.snapshot()
    assert snap["writes_today_emergency"] <= 1
    assert snap["writes_today_financial"] <= FINANCIAL_MAX_WRITES_PER_DAY
    assert snap["writes_today"] == (
        snap["writes_today_emergency"]
        + snap["writes_today_financial"]
        + snap["writes_today_financial_end"]
        + snap["writes_today_financial_reassert"]
    )
    assert base == (emergency or 0)


@pytest.mark.parametrize(("reserve", "emergency"), EMERGENCY_STATES)
async def test_the_return_to_emergency_is_written_with_both_caps_spent(
    hub, armed_constants, reserve, emergency
) -> None:
    driver = Driver(_writer(hub))
    # Spend the financial cap (alternating raises well past band and hold).
    for target in (70.0, 80.0, 70.0, 80.0):
        driver.t += FINANCIAL_MIN_HOLD_S
        await _fin(driver, reserve, target)
    writes_before = len(hub.writes)
    assert driver.writer.snapshot()["writes_today_financial"] == PLAN_CAP
    assert driver.writer.pending_pct is not None  # the fourth was held back
    # Spend the emergency budget too, then end the target inside the interval.
    driver.writer._real.today = MAX_WRITES_PER_DAY
    driver.t -= CYCLE_S - 1  # well inside the minimum interval
    await _fin(driver, reserve, None)
    # With no resolved emergency level the raise still ends, at the season
    # fallback and never at the 10 % protection floor.
    low = emergency if emergency is not None else int(FALLBACK_EMERGENCY_PCT)
    assert len(hub.writes) == writes_before + 1
    assert hub.writes[-1] == (FAKE_REGISTER, low)
    snap = driver.writer.snapshot()
    assert snap["writes_today_financial"] == PLAN_CAP
    assert snap["writes_today_financial_end"] == 1
    assert snap["writes_today_emergency"] == MAX_WRITES_PER_DAY


async def test_an_expired_target_ends_the_raise(hub, armed_constants) -> None:
    driver = Driver(_writer(hub))
    await _fin(driver, 20.0, 60.0, until=driver.t + 10)
    assert hub.writes[-1] == (FAKE_REGISTER, 60)
    await _fin(driver, 20.0, 60.0, until=driver.t - CYCLE_S)
    assert hub.writes[-1] == (FAKE_REGISTER, 20)


async def test_a_return_still_waits_for_an_outage_to_clear(
    hub, armed_constants
) -> None:
    driver = Driver(_writer(hub))
    await _fin(driver, 20.0, 60.0)
    n = len(hub.writes)
    await _fin(driver, 20.0, None, outage=True)
    assert len(hub.writes) == n
    await _fin(driver, 20.0, None)
    assert hub.writes[-1] == (FAKE_REGISTER, 20)


async def test_the_financial_levels_never_touch_a_forbidden_register(
    hub, armed_constants
) -> None:
    driver = Driver(_writer(hub))
    for target in (30.0, 5.0, 100.0, 60.0):
        driver.t += FINANCIAL_MIN_HOLD_S
        await _fin(driver, 20.0, target)
    assert {a for a, _ in hub.writes} <= {FAKE_REGISTER}
    assert all(10 <= level <= 100 for _, level in hub.writes)
    assert not set(device.NEVER_WRITE_REGISTERS) & {a for a, _ in hub.writes}


async def test_the_unarmed_writer_counts_financial_intents(hub, unconfirmed) -> None:
    driver = Driver(_writer(hub))
    await _fin(driver, 20.0, 60.0)
    assert driver.writer.intended_write_pct == 60
    assert hub.writes == []


async def test_a_release_counts_on_its_own_counter(hub, armed_constants) -> None:
    driver = Driver(_writer(hub))
    await _fin(driver, 20.0, 60.0)
    real = driver.writer._real
    assert (real.financial_today, real.financial_end_today, real.total) == (1, 0, 1)
    driver.t += FINANCIAL_MIN_HOLD_S
    await _fin(driver, 20.0, None)
    assert hub.writes[-1] == (FAKE_REGISTER, 20)
    assert (real.financial_today, real.financial_end_today, real.total) == (1, 1, 2)
    snap = driver.writer.snapshot()
    assert snap["writes_today"] == 2
    assert snap["writes_today_financial_end"] == 1


async def test_a_release_still_delays_the_next_reraise(hub, armed_constants) -> None:
    driver = Driver(_writer(hub))
    await _fin(driver, 20.0, 60.0)
    driver.t += FINANCIAL_MIN_HOLD_S
    await _fin(driver, 20.0, None)
    n = len(hub.writes)
    released_at = driver.writer._real.last_at
    assert released_at is not None
    driver.t = released_at + CYCLE_S - 1  # inside the 15 min interval
    await _fin(driver, 20.0, 80.0)
    assert len(hub.writes) == n  # held back by the interval
    assert driver.writer._real.financial_today == 1


def test_financial_end_today_round_trips_and_resets() -> None:
    writer = BackupReserveWriter()
    writer.restore(
        {"day": "d0", "today": 2, "total": 5, "last_level": 30},
        day="d0",
        now=0.0,
        age_s=None,
    )
    assert writer.snapshot()["writes_today_financial_end"] == 0  # missing key
    writer._real.financial_end_today = 2
    stored = writer.to_dict()
    assert stored["financial_end_today"] == 2
    same = BackupReserveWriter()
    same.restore(stored, day="d0", now=0.0, age_s=None)
    assert same.snapshot()["writes_today_financial_end"] == 2
    assert same.snapshot()["writes_today"] == 4
    nextday = BackupReserveWriter()
    nextday.restore(stored, day="d1", now=0.0, age_s=None)
    assert nextday.snapshot()["writes_today_financial_end"] == 0


@pytest.mark.parametrize("path", ["kept_on_unload", "released_on_disable"])
def test_last_unload_path_round_trips(path: str) -> None:
    writer = BackupReserveWriter()
    assert "last_unload_path" not in writer.to_dict()  # only written when set
    writer.last_unload_path = path
    same = BackupReserveWriter()
    same.restore(writer.to_dict(), day="d0", now=0.0, age_s=None)
    assert same.last_unload_path == path
    assert same.snapshot()["last_unload_path"] == path


@pytest.mark.parametrize("bad", ["garbage", 5, None, "", ["kept_on_unload"]], ids=repr)
def test_a_corrupt_last_unload_path_restores_as_none(bad: object) -> None:
    writer = BackupReserveWriter()
    writer.restore(
        {"day": "d0", "today": 0, "total": 0, "last_unload_path": bad},
        day="d0",
        now=0.0,
        age_s=None,
    )
    assert writer.last_unload_path is None
    assert writer.snapshot()["last_unload_path"] is None


def test_a_ledger_without_financial_today_loads_and_round_trips() -> None:
    writer = BackupReserveWriter()
    writer.restore(
        {"day": "d0", "today": 2, "total": 5, "last_level": 30},
        day="d0",
        now=0.0,
        age_s=None,
    )
    snap = writer.snapshot()
    assert snap["writes_today_emergency"] == 2
    assert snap["writes_today_financial"] == 0
    writer._real.financial_today = 3
    stored = writer.to_dict()
    assert stored["financial_today"] == 3
    other = BackupReserveWriter()
    other.restore(stored, day="d0", now=0.0, age_s=None)
    assert other.snapshot()["writes_today_financial"] == 3
    assert other.snapshot()["writes_today_emergency"] == 2
    other2 = BackupReserveWriter()
    other2.restore(stored, day="d1", now=0.0, age_s=None)
    assert other2.snapshot()["writes_today_financial"] == 0


async def test_snapshot_shows_the_financial_layer_and_the_return(
    hub, armed_constants
) -> None:
    writer = _writer(hub)
    start = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)

    async def step(t: float, target, until) -> None:
        iso = (start + timedelta(seconds=t)).isoformat()
        await writer.async_step(
            now=t,
            day="d0",
            now_iso=iso,
            option_on=True,
            hub_set=True,
            reserve_pct=20.0,
            cutoff_pct=10.0,
            outage_suspected=False,
            financial_target=target,
            financial_until=until,
            soc_pct=90.0,
        )

    await step(0.0, 50.0, 3600.0)
    snap = writer.snapshot()
    assert snap["financial_target"] == 50.0
    assert snap["financial_until"] == (start + timedelta(hours=1)).isoformat()
    assert snap["emergency_level"] == 20
    assert snap["effective_level"] == 50
    assert snap["last_decision_reason"] == "written"
    assert snap["last_return_to_emergency_at"] is None
    await step(7200.0, None, None)  # the raise has ended
    snap = writer.snapshot()
    assert snap["financial_target"] is None
    assert snap["effective_level"] == 20
    assert (
        snap["last_return_to_emergency_at"]
        == (start + timedelta(seconds=7200)).isoformat()
    )


async def test_snapshot_names_a_soc_cap_and_a_held_back_change(
    hub, armed_constants
) -> None:
    driver = Driver(_writer(hub))
    await _fin(driver, 20.0, 80.0, soc=35.0)
    assert driver.writer.snapshot()["last_decision_reason"] == "capped_by_soc"
    await _fin(driver, 20.0, 80.0, soc=35.0)
    assert driver.writer.snapshot()["last_decision_reason"] == "capped_by_soc"
    held = Driver(_writer(hub))
    await _fin(held, 20.0, 50.0, outage=None)
    assert held.writer.snapshot()["last_decision_reason"] == (
        "held_back:pending_outage"
    )


_RAISED = (
    "raised_reserve_active",
    "raised_reserve_until",
    "raised_reserve_stays_if_ha_down",
)


def _raised(writer) -> tuple:
    snap = writer.snapshot()
    return tuple(snap[k] for k in _RAISED)


async def test_raised_reserve_keys_follow_the_written_raise(
    hub, armed_constants
) -> None:
    writer = _writer(hub)
    start = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)

    async def step(t: float, target, until) -> None:
        await writer.async_step(
            now=t,
            day="d0",
            now_iso=(start + timedelta(seconds=t)).isoformat(),
            option_on=True,
            hub_set=True,
            reserve_pct=20.0,
            cutoff_pct=10.0,
            outage_suspected=False,
            financial_target=target,
            financial_until=until,
            soc_pct=90.0,
        )

    await step(0.0, None, None)
    assert _raised(writer) == (False, None, False)  # no raise
    await step(3600.0, 50.0, 7200.0)
    snap = writer.snapshot()
    assert snap["last_written_pct"] == 50
    until = (start + timedelta(seconds=7200)).isoformat()
    assert snap["financial_until"] == until
    assert _raised(writer) == (True, until, True)
    await step(10800.0, None, None)  # the raise ends
    assert _raised(writer) == (False, None, False)


async def test_raised_reserve_keys_idle_after_drop_financial(
    hub, armed_constants
) -> None:
    driver = Driver(_writer(hub))
    await _fin(driver, 20.0, 50.0)
    assert _raised(driver.writer)[0] is True
    driver.writer.drop_financial()
    await _fin(driver, 20.0, None, until=None)
    assert _raised(driver.writer) == (False, None, False)


def test_a_restored_raise_before_the_first_step_is_not_active() -> None:
    writer = BackupReserveWriter()
    until = datetime(2026, 1, 1, 13, 0, tzinfo=UTC)
    writer.restore(
        {
            "financial_target": 50.0,
            "financial_until": until.isoformat(),
            "last_level": 50,
        },
        day="d0",
        now=0.0,
        age_s=None,
        now_utc=until.timestamp() - 600,
    )
    assert writer._fin_raised is True
    assert writer.snapshot()["financial_until"] is not None
    assert _raised(writer) == (False, None, False)


async def test_a_held_back_raise_is_not_active(hub, armed_constants) -> None:
    driver = Driver(_writer(hub))
    await _fin(driver, 20.0, 50.0, outage=None)  # held back: pending outage
    snap = driver.writer.snapshot()
    assert snap["last_decision_reason"] == "held_back:pending_outage"
    assert _raised(driver.writer) == (False, None, False)


# -- re-assert of a just released raise (restart / install cycles) -----------

T0 = datetime(2026, 12, 19, 12, 0, tzinfo=UTC).timestamp()
DAY = "2026-12-19"


class _Clock:
    """A fixed, steppable clock whose ISO string matches the epoch seconds."""

    def __init__(self) -> None:
        self.t = T0


async def _iso_step(
    writer, clk: _Clock, target, *, hours=2.0, outage=False, soc=90.0, benefit=None
) -> None:
    await writer.async_step(
        now=clk.t,
        day=DAY,
        now_iso=datetime.fromtimestamp(clk.t, UTC).isoformat(),
        option_on=True,
        hub_set=True,
        reserve_pct=20.0,
        cutoff_pct=10.0,
        outage_suspected=outage,
        financial_target=target,
        financial_until=None if target is None else clk.t + hours * 3600.0,
        soc_pct=soc,
        financial_benefit_eur=benefit,
    )


async def _raise_and_unload(hub, hours=2.0):
    """Raise to 60, then release as the unload does; return writer and clock."""
    writer, clk = _writer(hub), _Clock()
    await _iso_step(writer, clk, 60.0, hours=hours)
    assert hub.writes[-1] == (FAKE_REGISTER, 60)
    clk.t += MIN_WRITE_INTERVAL_S
    writer.drop_financial()
    await _iso_step(writer, clk, None)
    assert hub.writes[-1] == (FAKE_REGISTER, 20)
    return writer, clk


async def test_a_same_level_raise_inside_the_released_end_is_a_reassert(
    hub, armed_constants
) -> None:
    writer, clk = await _raise_and_unload(hub)
    assert writer._released_level == 60  # captured on the unload path
    assert writer._released_until_utc == T0 + 2 * 3600.0
    clk.t += MIN_WRITE_INTERVAL_S
    await _iso_step(writer, clk, 60.0)
    assert hub.writes[-1] == (FAKE_REGISTER, 60)
    real = writer._real
    assert (real.financial_today, real.financial_reassert_today) == (1, 1)
    snap = writer.snapshot()
    assert snap["writes_today_financial_reassert"] == 1
    assert snap["writes_today"] == 3


async def test_the_plan_ending_while_running_captures_the_memory(
    hub, armed_constants
) -> None:
    writer, clk = _writer(hub), _Clock()
    await _iso_step(writer, clk, 60.0)
    clk.t += MIN_WRITE_INTERVAL_S
    await _iso_step(writer, clk, None)  # the plan ends: not-active branch
    assert hub.writes[-1] == (FAKE_REGISTER, 20)
    assert writer._released_level == 60
    assert writer._released_until_utc == T0 + 2 * 3600.0
    clk.t += MIN_WRITE_INTERVAL_S
    await _iso_step(writer, clk, 60.0)
    assert writer._real.financial_reassert_today == 1
    assert writer._real.financial_today == 1


async def test_a_different_level_raise_inside_the_released_end_is_a_reassert(
    hub, armed_constants
) -> None:
    writer, clk = await _raise_and_unload(hub)
    clk.t += MIN_WRITE_INTERVAL_S
    await _iso_step(writer, clk, 59.0)  # the SoC drifted down during the restart
    assert hub.writes[-1] == (FAKE_REGISTER, 59)
    assert (writer._real.financial_today, writer._real.financial_reassert_today) == (
        1,
        1,
    )
    assert writer._released_level is None  # single use


async def test_a_second_different_level_raise_is_a_normal_financial_write(
    hub, armed_constants
) -> None:
    writer, clk = await _raise_and_unload(hub)
    clk.t += MIN_WRITE_INTERVAL_S
    await _iso_step(writer, clk, 59.0)  # re-assert, memory cleared
    clk.t += MIN_WRITE_INTERVAL_S
    writer.drop_financial()
    await _iso_step(writer, clk, None)
    writer._clear_released()  # a restart that lost the memory
    clk.t += MIN_WRITE_INTERVAL_S
    await _iso_step(writer, clk, 80.0)
    assert hub.writes[-1] == (FAKE_REGISTER, 80)
    assert (writer._real.financial_today, writer._real.financial_reassert_today) == (
        2,
        1,
    )


async def test_two_restart_cycles_leave_the_financial_budget_untouched(
    hub, armed_constants
) -> None:
    writer, clk = await _raise_and_unload(hub)  # one real hold write
    for soc_target in (59.0, 58.0):  # setup, SoC one point lower, unload again
        clk.t += MIN_WRITE_INTERVAL_S
        await _iso_step(writer, clk, soc_target)
        assert hub.writes[-1] == (FAKE_REGISTER, int(soc_target))
        clk.t += MIN_WRITE_INTERVAL_S
        writer.drop_financial()
        await _iso_step(writer, clk, None)
    real = writer._real
    assert real.financial_today == 1
    assert real.financial_reassert_today == 2  # no per-kind cap since #3228


async def test_real_holds_alone_still_reach_the_financial_cap(
    hub, armed_constants
) -> None:
    writer, clk = _writer(hub), _Clock()
    for level in (60.0, 62.0, 64.0):
        await _iso_step(writer, clk, level)
        clk.t += MIN_WRITE_INTERVAL_S
        writer._clear_released()  # no restart: nothing to re-assert
        writer.drop_financial()
        await _iso_step(writer, clk, None)
        clk.t += MIN_WRITE_INTERVAL_S
        writer._clear_released()
    assert writer._real.financial_today == PLAN_CAP
    n = len(hub.writes)
    await _iso_step(writer, clk, 68.0)
    assert len(hub.writes) == n
    assert writer.last_decision_reason == "held_back:pending_daily_cap"


async def test_a_raise_after_the_released_end_is_a_normal_financial_write(
    hub, armed_constants
) -> None:
    writer, clk = await _raise_and_unload(hub, hours=0.5)
    clk.t = T0 + 0.5 * 3600.0 + 1  # past the released end
    await _iso_step(writer, clk, 60.0)
    assert hub.writes[-1] == (FAKE_REGISTER, 60)
    assert (writer._real.financial_today, writer._real.financial_reassert_today) == (
        2,
        0,
    )


async def test_a_normal_financial_write_still_stops_at_the_cap(
    hub, armed_constants
) -> None:
    writer, clk = await _raise_and_unload(hub, hours=0.5)
    writer._real.financial_today = FINANCIAL_MAX_WRITES_PER_DAY
    clk.t = T0 + 0.5 * 3600.0 + 1
    n = len(hub.writes)
    await _iso_step(writer, clk, 60.0)
    assert len(hub.writes) == n
    assert writer.last_decision_reason == "held_back:pending_daily_cap"


async def test_a_reassert_is_single_use(hub, armed_constants) -> None:
    writer, clk = await _raise_and_unload(hub)
    clk.t += MIN_WRITE_INTERVAL_S
    await _iso_step(writer, clk, 60.0)
    assert writer._real.financial_reassert_today == 1
    assert writer._released_level is None
    clk.t += MIN_WRITE_INTERVAL_S
    writer.drop_financial()  # released again: a fresh memory ...
    await _iso_step(writer, clk, None)
    writer._clear_released()  # ... which a restart that lost it would not have
    clk.t += MIN_WRITE_INTERVAL_S
    await _iso_step(writer, clk, 60.0)
    assert writer._real.financial_reassert_today == 1  # a normal write now
    assert writer._real.financial_today == 2


async def test_a_third_and_fourth_reassert_are_written_below_the_ceiling(
    hub, armed_constants
) -> None:
    writer, clk = await _raise_and_unload(hub)
    real = writer._real
    real.financial_reassert_today = 2
    today_before = real.today
    clk.t += MIN_WRITE_INTERVAL_S
    await _iso_step(writer, clk, 60.0)
    assert hub.writes[-1] == (FAKE_REGISTER, 60)
    assert (real.financial_today, real.financial_reassert_today) == (1, 3)
    # a fourth: a fresh released memory, as after another unload
    writer.drop_financial()
    clk.t += MIN_WRITE_INTERVAL_S
    await _iso_step(writer, clk, None)
    writer._released_level = 60
    writer._released_until_utc = clk.t + 3600.0
    clk.t += MIN_WRITE_INTERVAL_S
    await _iso_step(writer, clk, 60.0)
    assert hub.writes[-1] == (FAKE_REGISTER, 60)
    assert (real.financial_today, real.financial_reassert_today) == (1, 4)
    assert real.today == today_before  # re-asserts never touch the emergency counter


async def test_a_reassert_at_five_is_written_and_the_next_is_held(
    hub, armed_constants
) -> None:
    writer, clk = await _raise_and_unload(hub)
    real = writer._real
    real.financial_today, real.financial_reassert_today = 3, 2  # sum 5
    clk.t += MIN_WRITE_INTERVAL_S
    await _iso_step(writer, clk, 60.0)
    assert hub.writes[-1] == (FAKE_REGISTER, 60)
    assert (real.financial_today, real.financial_reassert_today) == (3, 3)
    writer.drop_financial()
    clk.t += MIN_WRITE_INTERVAL_S
    await _iso_step(writer, clk, None)
    writer._released_level = 60
    writer._released_until_utc = clk.t + 3600.0
    clk.t += MIN_WRITE_INTERVAL_S
    n = len(hub.writes)
    await _iso_step(writer, clk, 60.0)
    assert len(hub.writes) == n
    assert writer.last_decision_reason == "held_back:pending_daily_cap"
    assert real.financial_reassert_today == 3


async def test_the_reassert_never_reaches_the_plain_financial_cap(
    hub, armed_constants
) -> None:
    writer, clk = await _raise_and_unload(hub)
    real = writer._real
    real.financial_today = 1
    real.financial_reassert_today = 4  # the plain cap (4) does not apply here
    clk.t += MIN_WRITE_INTERVAL_S
    await _iso_step(writer, clk, 60.0)
    assert hub.writes[-1] == (FAKE_REGISTER, 60)
    assert real.financial_reassert_today == 5


async def test_the_reassert_obeys_the_combined_raise_ceiling(
    hub, armed_constants
) -> None:
    writer, clk = await _raise_and_unload(hub)
    writer._real.financial_today = 6  # financial + re-assert already at 6
    clk.t += MIN_WRITE_INTERVAL_S
    n = len(hub.writes)
    await _iso_step(writer, clk, 60.0)
    assert len(hub.writes) == n
    assert writer.last_decision_reason == "held_back:pending_daily_cap"
    assert writer._real.financial_reassert_today == 0


async def test_raise_writes_never_exceed_six_a_day(hub, armed_constants) -> None:
    writer, clk = _writer(hub), _Clock()
    for _ in range(5):  # raise, release, re-raise cycles
        await _iso_step(writer, clk, 60.0)
        clk.t += MIN_WRITE_INTERVAL_S
        writer.drop_financial()
        await _iso_step(writer, clk, None)
        clk.t += MIN_WRITE_INTERVAL_S
    real = writer._real
    assert real.financial_today + real.financial_reassert_today <= 6


async def test_the_reassert_waits_for_the_interval(hub, armed_constants) -> None:
    writer, clk = await _raise_and_unload(hub)
    clk.t += MIN_WRITE_INTERVAL_S - 60.0
    n = len(hub.writes)
    await _iso_step(writer, clk, 60.0)
    assert len(hub.writes) == n
    assert writer.last_decision_reason == "held_back:pending_interval"
    clk.t += 120.0
    await _iso_step(writer, clk, 60.0)
    assert writer._real.financial_reassert_today == 1


async def test_a_held_back_raise_is_listed_as_an_unprotected_hold(
    hub, armed_constants
) -> None:
    writer, clk = await _raise_and_unload(hub)
    clk.t += MIN_WRITE_INTERVAL_S - 60.0
    for _ in range(3):  # every cycle while held back: counted once
        await _iso_step(writer, clk, 60.0, benefit=0.42)
    summary = writer.snapshot()["financial_write_summary"]
    assert summary["hold_skips"] == {"pending_interval": 1}
    assert [
        (e["reason"], e["estimated_loss_eur"]) for e in summary["unprotected_holds"]
    ] == [("pending_interval", 0.42)]
    assert (
        summary["unprotected_holds"][0]["window_until"] == writer._financial_until_iso()
    )


def test_unprotected_holds_are_capped_deduped_and_reset_with_the_day() -> None:
    writer = BackupReserveWriter()
    for i in range(12):
        writer.note_hold_skip("hold_budget_spent", f"w{i}", "d0", 0.5)
    writer.note_hold_skip("hold_budget_spent", "w11", "d0", 0.5)  # duplicate
    writer.note_hold_skip("hold_too_short", "w11", "d0")  # unknown loss
    entries = writer.snapshot()["financial_write_summary"]["unprotected_holds"]
    assert len(entries) == 10
    assert entries[0]["window_until"] == "w3"
    assert entries[-1] == {
        "reason": "hold_too_short",
        "window_until": "w11",
        "estimated_loss_eur": None,
        "estimated_loss_reason": "benefit_unknown",
    }
    assert writer._real.hold_skips_today["hold_budget_spent"] == 12
    writer._real.roll("d1")
    summary = writer.snapshot()["financial_write_summary"]
    assert summary["unprotected_holds"] == []
    writer.note_hold_skip("hold_budget_spent", "w0", "d1", 0.1)
    assert len(writer.snapshot()["financial_write_summary"]["unprotected_holds"]) == 1


async def test_an_open_outage_gate_refuses_the_reassert(hub, armed_constants) -> None:
    writer, clk = await _raise_and_unload(hub)
    clk.t += MIN_WRITE_INTERVAL_S
    n = len(hub.writes)
    await _iso_step(writer, clk, 60.0, outage=True)
    assert len(hub.writes) == n
    assert writer.last_decision_reason == "held_back:pending_outage"
    await _iso_step(writer, clk, 60.0, outage=None)
    assert len(hub.writes) == n


async def test_released_memory_round_trips(hub, armed_constants) -> None:
    writer, clk = await _raise_and_unload(hub)
    stored = writer.to_dict()
    assert stored["released_level"] == 60
    fresh = BackupReserveWriter()
    fresh.restore(stored, day=DAY, now=0.0, age_s=None, now_utc=clk.t)
    assert fresh._released_level == 60
    assert fresh._released_until_utc == T0 + 2 * 3600.0


def _released(level, until):
    return {"released_level": level, "released_until": until}


@pytest.mark.parametrize(
    "stored",
    [
        _released(60, datetime(2026, 12, 19, 12, 0, tzinfo=UTC).isoformat()),  # expired
        _released(60, "2026-12-19T15:00:00"),  # tz-naive
        _released(60, "not-a-date"),
        _released(60, None),
        _released(60.0, "2026-12-19T15:00:00+00:00"),  # non-int level
        _released("60", "2026-12-19T15:00:00+00:00"),
        _released(True, "2026-12-19T15:00:00+00:00"),
        _released(None, "2026-12-19T15:00:00+00:00"),
        _released(60, "2026-12-20T15:00:00+00:00"),  # beyond the 12 h cap
    ],
)
def test_an_invalid_released_memory_restores_as_none(stored) -> None:
    writer = BackupReserveWriter()
    writer.restore({"day": DAY, **stored}, day=DAY, now=0.0, age_s=None, now_utc=T0 + 1)
    assert writer._released_level is None
    assert writer._released_until_utc is None
    assert writer.to_dict()["released_level"] is None


def test_the_released_memory_needs_a_clock() -> None:
    writer = BackupReserveWriter()
    writer.restore(
        {"day": DAY, **_released(60, "2026-12-19T15:00:00+00:00")},
        day=DAY,
        now=0.0,
        age_s=None,
    )
    assert writer._released_level is None


def test_a_valid_released_memory_restores() -> None:
    writer = BackupReserveWriter()
    writer.restore(
        {"day": DAY, **_released(60, "2026-12-19T15:00:00+00:00")},
        day=DAY,
        now=0.0,
        age_s=None,
        now_utc=T0,
    )
    assert writer._released_level == 60
    assert FINANCIAL_MAX_RAISE_S == 12 * 3600


def test_the_reassert_counter_round_trips_and_resets() -> None:
    writer = BackupReserveWriter()
    writer.restore({"day": DAY, "today": 0, "total": 1}, day=DAY, now=0.0, age_s=None)
    assert writer.snapshot()["writes_today_financial_reassert"] == 0  # missing key
    for count in (2, 3):
        writer._real.financial_reassert_today = count
        stored = writer.to_dict()
        assert stored["financial_reassert_today"] == count
        same = BackupReserveWriter()
        same.restore(stored, day=DAY, now=0.0, age_s=None)
        assert same.snapshot()["writes_today_financial_reassert"] == count
        assert same.snapshot()["writes_today"] == count
    writer._real.financial_reassert_today = 2
    stored = writer.to_dict()
    nextday = BackupReserveWriter()
    nextday.restore(stored, day="2026-12-20", now=0.0, age_s=None)
    assert nextday.snapshot()["writes_today_financial_reassert"] == 0


# -- financial write budget and per-write log (diagnostics) ---------------------


def test_the_budget_keys_start_full_and_the_log_empty() -> None:
    snap = BackupReserveWriter().snapshot()
    assert snap["financial_hold_available"] is True
    assert snap["financial_writes_remaining"] == PLAN_CAP
    assert snap["financial_slots_reserved"] == FINANCIAL_RESTORE_RESERVED_WRITES
    assert snap["write_log_today"] == []


def test_four_financial_writes_exhaust_the_budget_and_are_logged() -> None:
    writer = BackupReserveWriter()
    ledger = writer._real
    ledger.roll("d0")
    for i in range(FINANCIAL_MAX_WRITES_PER_DAY):
        ledger.record(float(i), f"t{i}", 50 + i, "financial", "written")
    snap = writer.snapshot()
    assert snap["financial_hold_available"] is False
    assert snap["financial_writes_remaining"] == 0
    assert snap["write_log_today"] == [
        {
            "at": f"t{i}",
            "level": 50 + i,
            "kind": "financial",
            "reason": "written",
            "source": "financial_plan",
            "benefit_eur": None,
        }
        for i in range(4)
    ]
    ledger.record(9.0, "tend", 10, "financial_end", "written")
    snap = writer.snapshot()
    assert snap["financial_writes_remaining"] == 0
    assert snap["financial_hold_available"] is False
    assert snap["write_log_today"][-1]["kind"] == "financial_end"


def test_financial_end_writes_do_not_spend_the_financial_budget() -> None:
    writer = BackupReserveWriter()
    writer._real.record(0.0, "t0", 10, "financial_end", "written")
    snap = writer.snapshot()
    assert snap["financial_writes_remaining"] == PLAN_CAP
    assert snap["financial_hold_available"] is True


def test_reassert_writes_count_toward_the_total_raise_cap() -> None:
    # Same arithmetic as _held_back: financial + reassert must stay below 6.
    writer = BackupReserveWriter()
    ledger = writer._real
    ledger.financial_today = 2
    ledger.financial_reassert_today = 3
    assert writer.snapshot()["financial_writes_remaining"] == 1
    assert writer.financial_hold_available is True
    ledger.financial_reassert_today = 4  # 2 + 4 reaches the total cap of 6
    assert writer.snapshot()["financial_writes_remaining"] == 0
    assert writer.financial_hold_available is False
    assert (
        BackupReserveWriter._held_back(ledger, 1e9, False, 60, 40, "financial")
        == "pending_daily_cap"
    )


def test_the_write_log_is_bounded_and_resets_at_the_day_roll() -> None:
    writer = BackupReserveWriter()
    ledger = writer._real
    ledger.roll("d0")
    for i in range(WRITE_LOG_MAX + 5):
        ledger.record(float(i), f"t{i}", 40, "emergency", "written")
    log = writer.snapshot()["write_log_today"]
    assert len(log) == WRITE_LOG_MAX <= 12
    assert log[-1]["at"] == f"t{WRITE_LOG_MAX + 4}"
    ledger.roll("d0")
    assert len(writer.snapshot()["write_log_today"]) == WRITE_LOG_MAX
    ledger.roll("d1")
    assert writer.snapshot()["write_log_today"] == []


async def test_a_real_write_is_logged_with_its_decision_reason(
    hub, armed_constants
) -> None:
    writer, clk = _writer(hub), _Clock()
    await _iso_step(writer, clk, 60.0)
    (entry,) = writer.snapshot()["write_log_today"]
    assert entry["kind"] == "financial"
    assert entry["level"] == hub.writes[-1][1]
    assert entry["reason"] == writer.last_decision_reason
    assert set(entry) == {"at", "level", "kind", "reason", "source", "benefit_eur"}
    assert entry["benefit_eur"] is None
    assert entry["source"] == "financial_plan"
    assert writer.snapshot()["financial_writes_remaining"] == PLAN_CAP - 1


# -- persisted write log -------------------------------------------------------


def _log_entries(n: int) -> list[dict]:
    return [
        {
            "at": f"t{i}",
            "level": 31 + i,
            "kind": "financial",
            "reason": f"r{i}",
            "source": "financial_plan",
            "benefit_eur": None,
        }
        for i in range(n)
    ]


def _restored(raw: dict, day: str = "d0") -> BackupReserveWriter:
    writer = BackupReserveWriter()
    writer.restore(raw, day=day, now=100.0, age_s=None)
    return writer


def test_write_log_round_trips_through_to_dict_and_restore() -> None:
    writer = BackupReserveWriter()
    writer._real.roll("d0")
    for i, e in enumerate(_log_entries(4)):
        writer._real.record(float(i), e["at"], e["level"], e["kind"], e["reason"])
    stored = writer.to_dict()
    assert stored["write_log"] == _log_entries(4)
    again = _restored(stored)
    assert again.snapshot()["write_log_today"] == writer.snapshot()["write_log_today"]
    assert len(again.snapshot()["write_log_today"]) == 4


def test_write_log_of_another_day_restores_empty_with_zero_counters() -> None:
    writer = BackupReserveWriter()
    writer._real.roll("d0")
    writer._real.record(1.0, "t0", 40, "emergency", "x")
    again = _restored(writer.to_dict(), day="d1")
    assert again.snapshot()["write_log_today"] == []
    assert again._real.today == 0


def test_stored_write_log_is_cut_to_the_last_twelve() -> None:
    raw = {"day": "d0", "write_log": _log_entries(WRITE_LOG_MAX + 5)}
    log = _restored(raw).snapshot()["write_log_today"]
    assert log == _log_entries(WRITE_LOG_MAX + 5)[-WRITE_LOG_MAX:]


@pytest.mark.parametrize(
    "bad",
    [
        "x",
        5,
        {"at": "t"},
        None,
        [1, "x", None],
        [{"at": "t", "level": 40, "kind": "k"}],
        [{"at": 1, "level": 40, "kind": "k", "reason": None}],
        [{"at": "t", "level": True, "kind": "k", "reason": None}],
        [{"at": "t", "level": "40", "kind": "k", "reason": None}],
        [{"at": "t", "level": 40, "kind": 3, "reason": None}],
        [{"at": "t", "level": 40, "kind": "k", "reason": 3}],
    ],
)
def test_junk_write_log_restores_empty_without_raising(bad) -> None:
    assert (
        _restored({"day": "d0", "write_log": bad}).snapshot()["write_log_today"] == []
    )


def test_an_invalid_item_is_dropped_and_valid_ones_kept() -> None:
    good = {"at": "t", "level": 40, "kind": "k", "reason": None}
    raw = {"day": "d0", "write_log": [{"at": "t", "level": True, "kind": "k"}, good]}
    assert _restored(raw).snapshot()["write_log_today"] == [
        {**good, "source": "k", "benefit_eur": None}
    ]


def test_an_old_record_without_write_log_restores_empty() -> None:
    assert _restored({"day": "d0", "today": 2}).snapshot()["write_log_today"] == []


def test_the_day_roll_after_a_restore_clears_log_and_counters() -> None:
    writer = _restored(
        {"day": "d0", "today": 2, "write_log": _log_entries(3)}, day="d0"
    )
    assert len(writer.snapshot()["write_log_today"]) == 3
    writer._real.roll("d1")
    assert writer.snapshot()["write_log_today"] == []
    assert writer._real.today == 0


# -- the SoC cap on the financial level (floor(SoC), #3157 / #3232) ------------


@pytest.mark.parametrize(("soc", "cap"), [(60.8, 60), (60.0, 60), (60.99, 60)])
async def test_written_level_and_capped_target_are_at_most_floor_soc(
    hub, armed_constants, soc, cap
) -> None:
    writer, clk = _writer(hub), _Clock()
    await _iso_step(writer, clk, 61.0, soc=soc)
    assert hub.writes
    assert hub.writes[-1] == (FAKE_REGISTER, cap)
    snap = writer.snapshot()
    assert snap["financial_target"] == 61.0  # the raw handover target
    assert snap["financial_target_capped"] == cap


async def test_a_soc_drop_between_plan_and_write_caps_the_level(
    hub, armed_constants
) -> None:
    writer, clk = _writer(hub), _Clock()
    await _iso_step(writer, clk, 61.0, soc=61.2)
    assert hub.writes[-1] == (FAKE_REGISTER, 61)
    clk.t += MIN_WRITE_INTERVAL_S
    await _iso_step(writer, clk, 61.0, soc=55.8)
    assert hub.writes[-1][1] <= 55
    assert writer.snapshot()["financial_target_capped"] == 55


async def test_the_hysteresis_band_never_holds_above_floor_soc(
    hub, armed_constants
) -> None:
    writer, clk = _writer(hub), _Clock()
    await _iso_step(writer, clk, 62.0, soc=90.0)
    assert hub.writes[-1] == (FAKE_REGISTER, 62)
    before = len(hub.writes)
    # Inside the min-hold the band keeps 62 as the wanted level; the cap wins.
    clk.t += MIN_WRITE_INTERVAL_S
    await _iso_step(writer, clk, 62.0, soc=55.8)
    snap = writer.snapshot()
    assert snap["effective_level"] <= 55
    assert snap["financial_target_capped"] == 55
    assert all(level <= 55 for _, level in hub.writes[before:])


async def test_a_restored_target_above_soc_is_capped(hub, armed_constants) -> None:
    writer = _writer(hub)
    until = datetime(2026, 1, 1, 13, 0, tzinfo=UTC)
    writer.restore(
        {
            "financial_target": 61.0,
            "financial_until": until.isoformat(),
            "last_level": 61,
        },
        day="d0",
        now=0.0,
        age_s=None,
        now_utc=until.timestamp() - 3600,
    )
    assert writer.snapshot()["financial_target_capped"] is None  # no SoC yet
    assert "_last_soc" not in writer.to_dict()
    clk = _Clock()
    clk.t = until.timestamp() - 3600
    await _iso_step(writer, clk, None, soc=61.2)  # restored target, no handover
    assert writer.snapshot()["effective_level"] == 61
    clk.t += MIN_WRITE_INTERVAL_S
    await _iso_step(writer, clk, None, soc=55.8)
    snap = writer.snapshot()
    assert snap["effective_level"] <= 55
    assert snap["financial_target_capped"] == 55
    assert all(level <= 55 for _, level in hub.writes[1:])


async def test_the_capped_target_is_none_without_target_or_soc(
    hub, armed_constants
) -> None:
    writer, clk = _writer(hub), _Clock()
    await _iso_step(writer, clk, 61.0, soc=None)
    assert writer.snapshot()["financial_target_capped"] is None
    await _iso_step(writer, clk, 61.0, soc=60.8)
    assert writer.snapshot()["financial_target_capped"] == 60
    await _iso_step(writer, clk, 61.0, soc=None)  # a stale SoC never lingers
    assert writer.snapshot()["financial_target_capped"] is None
    fresh = _writer(hub)
    assert fresh.snapshot()["financial_target_capped"] is None


# -- restore room: plan updates stop at 3 of the combined 6 (#3254) --------------


@pytest.fixture(
    params=[
        pytest.param((4, 1, 6, 5), id="legacy-budget"),
        pytest.param((6, 2, 9, 3), id="non-default-budget"),
    ]
)
def budget(request, monkeypatch):
    """(plan cap, combined cap, small drop) with the module budget patched."""
    fin_max, reserved, raise_max, small = request.param
    for name, value in (
        ("FINANCIAL_MAX_WRITES_PER_DAY", fin_max),
        ("FINANCIAL_RESTORE_RESERVED_WRITES", reserved),
        ("RAISE_MAX_WRITES_PER_DAY", raise_max),
        ("FINANCIAL_SMALL_DROP_PCT", small),
    ):
        monkeypatch.setattr(br, name, value)
    return fin_max - reserved, raise_max, small


def test_the_default_plan_cap_is_15_of_the_combined_16(default_budget) -> None:
    assert FINANCIAL_MAX_WRITES_PER_DAY - FINANCIAL_RESTORE_RESERVED_WRITES == 15
    assert br._financial_plan_slots(False, False) == 15
    assert FINANCIAL_MAX_WRITES_PER_DAY == 16
    assert RAISE_MAX_WRITES_PER_DAY == 16


@pytest.mark.parametrize(("reserve", "emergency"), EMERGENCY_STATES)
def test_a_plan_update_past_the_plan_cap_is_refused_with_pending_daily_cap(
    budget, reserve, emergency
) -> None:
    plan_cap, _, _ = budget
    ledger = BackupReserveWriter()._real
    ledger.financial_today = plan_cap
    assert (
        BackupReserveWriter._held_back(ledger, 1e9, False, 60, 40, KIND_FINANCIAL)
        == "pending_daily_cap"
    )
    ledger.financial_today = plan_cap - 1
    assert (
        BackupReserveWriter._held_back(ledger, 1e9, False, 60, 40, KIND_FINANCIAL)
        is None
    )


@pytest.mark.parametrize(("reserve", "emergency"), EMERGENCY_STATES)
def test_restores_run_to_the_combined_cap_not_the_financial_cap(
    budget, reserve, emergency
) -> None:
    plan_cap, raise_max, _ = budget
    ledger = BackupReserveWriter()._real
    ledger.financial_today = plan_cap
    for done in range(raise_max - plan_cap):  # default: sums 3, 4, 5
        ledger.financial_reassert_today = done
        assert (
            BackupReserveWriter._held_back(
                ledger, 1e9, False, 60, 40, KIND_FINANCIAL_REASSERT
            )
            is None
        )
    ledger.financial_reassert_today = raise_max - plan_cap  # default: sum 6
    assert (
        BackupReserveWriter._held_back(
            ledger, 1e9, False, 60, 40, KIND_FINANCIAL_REASSERT
        )
        == "pending_daily_cap"
    )


@pytest.mark.parametrize(("reserve", "emergency"), EMERGENCY_STATES)
def test_the_emergency_level_is_never_blocked_by_the_plan_cap(
    budget, reserve, emergency
) -> None:
    plan_cap, raise_max, _ = budget
    ledger = BackupReserveWriter()._real
    ledger.financial_today = plan_cap
    ledger.financial_reassert_today = raise_max - plan_cap
    for kind in (KIND_EMERGENCY, KIND_FINANCIAL_END):
        assert BackupReserveWriter._held_back(ledger, 1e9, False, 60, 40, kind) is None


@pytest.mark.parametrize(("reserve", "emergency"), EMERGENCY_STATES)
def test_the_reserved_slots_and_remaining_follow_the_budget(
    budget, reserve, emergency
) -> None:
    plan_cap, _, _ = budget
    writer = BackupReserveWriter()
    snap = writer.snapshot()
    assert snap["financial_slots_reserved"] == br.FINANCIAL_RESTORE_RESERVED_WRITES
    assert snap["financial_writes_remaining"] == plan_cap
    writer._real.financial_today = plan_cap
    assert writer.financial_hold_available is False
    assert writer.snapshot()["financial_writes_remaining"] == 0


@pytest.mark.parametrize(("reserve", "emergency"), EMERGENCY_STATES)
async def test_a_small_target_drop_spends_no_write_while_the_raise_holds(
    hub, armed_constants, budget, reserve, emergency
) -> None:
    _, _, small = budget
    driver = Driver(_writer(hub))
    await _fin(driver, reserve, 98.0, soc=99.0)
    writes, today = len(hub.writes), driver.writer._real.financial_today
    driver.t += FINANCIAL_MIN_HOLD_S
    await _fin(driver, reserve, 96.0, soc=99.0)  # 2 points: below every threshold
    assert len(hub.writes) == writes
    assert driver.writer._real.financial_today == today
    assert driver.writer.financial_target_needs_write(96.0, 99.0) is False
    # Just below the threshold is ignored, at the threshold writes as before.
    driver.t += FINANCIAL_MIN_HOLD_S
    await _fin(driver, reserve, 98.0 - (small - 1), soc=99.0)
    assert len(hub.writes) == writes
    driver.t += FINANCIAL_MIN_HOLD_S
    await _fin(driver, reserve, 98.0 - small, soc=99.0)
    assert len(hub.writes) == writes + 1
    assert hub.writes[-1][1] == 98 - small
    # A raise is never ignored.
    driver.t += FINANCIAL_MIN_HOLD_S
    await _fin(driver, reserve, 99.0, soc=99.0)
    assert hub.writes[-1][1] == 99


def test_financial_restore_available_follows_memory_and_combined_cap() -> None:
    """#3255: a valid released memory and a combined count below 6."""
    writer = BackupReserveWriter()
    assert writer.financial_restore_available(100.0) is False  # no memory
    writer._released_level = 96
    writer._released_until_utc = 200.0
    writer._real.financial_today = 3
    for reassert, expected in ((0, True), (1, True), (2, True), (3, False)):
        writer._real.financial_reassert_today = reassert
        assert writer.financial_restore_available(100.0) is expected
    writer._real.financial_reassert_today = 0
    assert writer.financial_restore_available(200.0) is False  # expired at its end
    assert writer.financial_restore_available(199.9) is True


# -- read-back refresh (read only) ------------------------------------------------


async def _armed_driver(hub) -> Driver:
    driver = Driver(_writer(hub))
    await driver.step(reserve=40.0)
    assert driver.writer.armed is True
    return driver


def _age(driver: Driver, now: float) -> float:
    return now - driver.writer._readback_at


async def test_a_write_leaves_a_zero_age_readback_equal_to_the_level(
    hub, armed_constants
) -> None:
    driver = await _armed_driver(hub)
    assert hub.writes == [(FAKE_REGISTER, 40)]
    assert driver.writer.readback_pct == 40
    assert driver.writer._readback_at == pytest.approx(1000.0)
    assert driver.writer.snapshot()["readback_age_s"] == pytest.approx(0.0, abs=1.0)


async def test_armed_stale_readback_is_reread_after_the_refresh_interval(
    hub, armed_constants
) -> None:
    driver = await _armed_driver(hub)
    base = len(hub.reads)
    start = driver.writer._readback_at
    await driver.writer.async_refresh_readback_only(start + br.READBACK_REFRESH_S - 1)
    assert len(hub.reads) == base  # still fresh
    await driver.writer.async_refresh_readback_only(start + br.READBACK_REFRESH_S)
    assert [a for a, _ in hub.reads[base:]] == [
        FAKE_REGISTER,
        FLAG_REGISTER,
    ]
    assert hub.writes == [(FAKE_REGISTER, 40)]
    assert driver.writer._readback_at == start + br.READBACK_REFRESH_S


async def test_the_step_refreshes_at_the_shorter_interval_too(
    hub, armed_constants
) -> None:
    driver = await _armed_driver(hub)
    base = len(hub.reads)
    driver.t = driver.writer._readback_at + br.READBACK_REFRESH_S + 1
    await driver.step(reserve=40.0)
    assert len(hub.reads) == base + 2
    assert len(hub.writes) == 1


async def test_unarmed_writer_never_reads_on_refresh(hub, unconfirmed) -> None:
    driver = Driver(_writer(hub))
    await driver.step(reserve=40.0)
    assert driver.writer.armed is False
    await driver.writer.async_refresh_readback_only(10_000.0)
    assert hub.calls == 0


async def test_refresh_is_skipped_while_a_step_is_in_flight(
    hub, armed_constants
) -> None:
    driver = await _armed_driver(hub)
    base = hub.calls
    driver.writer._busy = True
    await driver.writer.async_refresh_readback_only(10_000.0)
    assert hub.calls == base


async def test_refresh_never_writes_or_changes_mismatch_and_ledger(
    hub, armed_constants
) -> None:
    driver = await _armed_driver(hub)
    before = driver.writer.to_dict()
    hub.value = 55  # someone else changed the register
    await driver.writer.async_refresh_readback_only(10_000.0)
    assert driver.writer.readback_pct == 55
    assert hub.writes == [(FAKE_REGISTER, 40)]
    assert driver.writer.mismatch is False
    assert driver.writer.to_dict() == before
    assert driver.writer._busy is False


async def test_differing_readback_is_flagged_with_a_growing_age(
    hub, armed_constants
) -> None:
    driver = await _armed_driver(hub)
    snap = driver.writer.snapshot()
    assert snap["readback_target_differs"] is False
    assert snap["readback_target_differs_since_s"] is None
    t0 = driver.writer._readback_at + br.READBACK_REFRESH_S
    t1 = t0 + br.READBACK_REFRESH_S
    hub.value = 55
    await driver.writer.async_refresh_readback_only(t0)
    snap = driver.writer.snapshot(t0)
    assert snap["readback_target_differs"] is True
    assert snap["readback_target_differs_since_s"] == 0.0
    snap = driver.writer.snapshot(t0 + 30.0)
    assert snap["readback_target_differs"] is True
    assert snap["readback_target_differs_since_s"] == 30.0
    hub.value = 40
    await driver.writer.async_refresh_readback_only(t1)
    snap = driver.writer.snapshot(t1)
    assert snap["readback_target_differs"] is False
    assert snap["readback_target_differs_since_s"] is None
    assert hub.writes == [(FAKE_REGISTER, 40)]


async def test_stale_or_missing_readback_or_target_is_not_flagged(
    hub, armed_constants
) -> None:
    driver = await _armed_driver(hub)
    t0 = driver.writer._readback_at + br.READBACK_REFRESH_S
    hub.value = 55
    await driver.writer.async_refresh_readback_only(t0)
    assert driver.writer.snapshot(t0)["readback_target_differs"] is True
    stale = t0 + 2 * driver.writer.probe_interval_s + 1
    snap = driver.writer.snapshot(stale)
    assert snap["readback_target_differs"] is False
    assert snap["readback_target_differs_since_s"] is None
    driver.writer.target_pct = None
    snap = driver.writer.snapshot(t0)
    assert snap["readback_target_differs"] is False
    assert snap["readback_target_differs_since_s"] is None
    fresh = BackupReserveWriter().snapshot()
    assert fresh["readback_target_differs"] is False
    assert fresh["readback_target_differs_since_s"] is None


async def test_a_step_that_changes_the_target_updates_the_tracker(
    hub, armed_constants
) -> None:
    driver = await _armed_driver(hub)
    driver.t = 1100.0
    await driver.step(reserve=60.0)  # target 60, readback 40, write held
    snap = driver.writer.snapshot(1100.0)
    assert snap["target_pct"] == 60
    assert snap["readback_target_differs"] is True
    assert isinstance(snap["readback_target_differs_since_s"], float)


async def test_readback_age_stays_bounded_in_a_simulated_run(
    hub, armed_constants
) -> None:
    driver = await _armed_driver(hub)
    timer = br.READBACK_REFRESH_S
    now = driver.writer._readback_at
    worst = 0.0
    for _ in range(200):
        now += 60.0
        if int(now - 1000.0) % int(timer) == 0:  # the timer fires
            await driver.writer.async_refresh_readback_only(now)
        worst = max(worst, _age(driver, now))
    assert worst <= br.READBACK_REFRESH_S + timer
    assert {a for a, _ in hub.writes} == {FAKE_REGISTER}
    forbidden = {0x0712, 0x084F}
    assert not forbidden & {a for a, _ in hub.writes}


async def test_the_coordinator_timer_handler_only_refreshes_the_readback(
    hub, armed_constants
) -> None:
    from unittest.mock import MagicMock

    from custom_components.alpha_ems_manager.coordinator import AlphaEmsCoordinator

    driver = await _armed_driver(hub)
    coord = MagicMock()
    coord._bind_backup_reserve_writer.return_value = driver.writer
    base_reads = len(hub.reads)
    # Far in the future on the monotonic clock: the read-back is stale.
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr("time.monotonic", lambda: 50_000.0)
        await AlphaEmsCoordinator._handle_backup_reserve_readback(coord, None)
    assert len(hub.reads) == base_reads + 2
    assert hub.writes == [(FAKE_REGISTER, 40)]
    assert br.READBACK_REFRESH_S == 300.0
    coord._bind_backup_reserve_writer.return_value = None
    await AlphaEmsCoordinator._handle_backup_reserve_readback(coord, None)


def test_the_safety_sample_keeps_its_callback_decorator() -> None:
    """A timer handler inserted above it must not steal its ``@callback``."""
    from custom_components.alpha_ems_manager.coordinator import AlphaEmsCoordinator

    assert hasattr(AlphaEmsCoordinator._handle_safety_sample, "_hass_callback")
    assert not hasattr(
        AlphaEmsCoordinator._handle_backup_reserve_readback, "_hass_callback"
    )


@pytest.mark.parametrize(("reserve", "emergency"), EMERGENCY_STATES)
async def test_the_soc_cap_wins_over_the_small_drop_rule(
    hub, armed_constants, budget, reserve, emergency
) -> None:
    """A held level follows the SoC down; a small plan lowering within it waits."""
    _, _, small = budget
    driver = Driver(_writer(hub))
    # The SoC cap is the real floor here; the plan target is the policy value.
    top = 98.0
    await _fin(driver, reserve, top, soc=98.4)
    assert driver.writer.target_pct == 98
    writes = len(hub.writes)
    # The SoC falls below the held level: the level follows (floor of the SoC).
    await _fin(driver, reserve, top, soc=97.6)
    assert driver.writer.target_pct == 97
    # A plan target that is only slightly lower, SoC still above it: no write.
    low = 97.0 - (small - 1)
    await _fin(driver, reserve, low, soc=97.6)
    assert driver.writer.target_pct == 97
    assert len(hub.writes) == writes + 1


# -- benefit and wasted-write summary -----------------------------------------


def test_record_stores_a_float_or_none_benefit_and_junk_gives_none() -> None:
    ledger = BackupReserveWriter()._real
    ledger.roll("d0")
    ledger.record(0.0, "t0", 50, "financial", "r", None, 0.5)
    ledger.record(1.0, "t1", 50, "financial", "r", None, None)
    ledger.record(2.0, "t2", 50, "financial", "r", None, "x")  # type: ignore[arg-type]
    assert [e["benefit_eur"] for e in ledger.write_log] == [0.5, None, None]


def test_low_benefit_counts_known_below_minimum_financial_writes_only() -> None:
    low = FINANCIAL_HOLD_MIN_BENEFIT_EUR / 2
    ledger = BackupReserveWriter()._real
    ledger.roll("d0")
    ledger.record(0.0, "t0", 50, "financial", "r", None, low)
    ledger.record(1.0, "t1", 50, "financial_reassert", "r", None, 0.0)
    assert ledger.low_benefit_writes_today == 2
    ledger.record(2.0, "t2", 50, "financial", "r", None, None)  # unknown
    ledger.record(3.0, "t3", 50, "financial", "r", None, 5.0)  # worth it
    ledger.record(4.0, "t4", 50, "financial", "r", None, FINANCIAL_HOLD_MIN_BENEFIT_EUR)
    ledger.record(5.0, "t5", 40, "emergency", "r", None, low)
    ledger.record(6.0, "t6", 40, "financial_end", "r", None, low)
    assert ledger.low_benefit_writes_today == 2


def test_hold_skips_count_each_window_once_per_reason() -> None:
    writer = BackupReserveWriter()
    for _ in range(3):
        writer.note_hold_skip("hold_too_short", "w1", "d0")
    writer.note_hold_skip("hold_too_short", "w2", "d0")
    writer.note_hold_skip("hold_below_min_benefit", "w1", "d0")
    summary = writer.snapshot()["financial_write_summary"]
    assert summary["hold_skips"] == {"hold_too_short": 2, "hold_below_min_benefit": 1}
    assert writer.skips_unsaved is True


def test_summary_round_trips_and_resets_with_the_day() -> None:
    writer = BackupReserveWriter()
    writer.note_hold_skip("hold_too_short", "w1", "d0")
    writer._real.record(0.0, "t0", 50, "financial", "r", None, 0.001)
    stored = writer.to_dict()
    again = _restored(stored)
    assert again.snapshot()["financial_write_summary"] == {
        "low_benefit_writes": 1,
        "hold_skips": {"hold_too_short": 1},
        "unprotected_holds": [],
    }
    assert again.snapshot()["write_log_today"] == writer.snapshot()["write_log_today"]
    assert again._real.write_log[0]["benefit_eur"] == 0.001
    other = _restored(stored, day="d1")
    assert other.snapshot()["financial_write_summary"] == {
        "low_benefit_writes": 0,
        "hold_skips": {},
        "unprotected_holds": [],
    }
    writer._real.roll("d1")
    assert writer.snapshot()["financial_write_summary"] == {
        "low_benefit_writes": 0,
        "hold_skips": {},
        "unprotected_holds": [],
    }


def test_an_old_entry_without_benefit_restores_with_none_and_junk_is_dropped() -> None:
    old = {k: v for k, v in _log_entries(1)[0].items() if k != "benefit_eur"}
    raw = {
        "day": "d0",
        "write_log": [old],
        "low_benefit_writes_today": "x",
        "hold_skips_today": {"a": 2, "b": -1, "c": "x", 5: 1},
    }
    writer = _restored(raw)
    assert writer._real.write_log[0]["benefit_eur"] is None
    assert writer._real.low_benefit_writes_today == 0
    assert writer._real.hold_skips_today == {"a": 2}


async def _write_sequence(hub, benefit) -> list:
    hub.writes.clear()
    writer, clk = _writer(hub), _Clock()
    await _iso_step(writer, clk, 60.0, benefit=benefit)
    clk.t += MIN_WRITE_INTERVAL_S
    await _iso_step(writer, clk, 75.0, benefit=benefit)
    clk.t += MIN_WRITE_INTERVAL_S
    await _iso_step(writer, clk, None, benefit=benefit)
    return list(hub.writes)


@pytest.mark.parametrize("benefit", [0.0, 5.0])
async def test_write_decisions_do_not_depend_on_the_benefit(
    hub, armed_constants, benefit
) -> None:
    baseline = await _write_sequence(hub, None)
    assert len(baseline) >= 2
    assert await _write_sequence(hub, benefit) == baseline


_OLD_SLOTS = 3


@pytest.mark.parametrize("protects", [False, True])
@pytest.mark.parametrize("ahead", [False, True])
@pytest.mark.parametrize("used", range(4 + 1))
def test_charge_slot_limit_agrees_across_the_three_readers(
    used: int, ahead: bool, protects: bool
) -> None:
    """AC-1..AC-4: limit, availability, remaining and ``_held_back`` agree."""
    writer = BackupReserveWriter()
    writer.charge_ahead = ahead
    writer.protects_charge = protects
    writer._real.financial_today = used
    reserved = FINANCIAL_CHARGE_PROTECT_WRITES if ahead and not protects else 0
    slots = _OLD_SLOTS - reserved
    assert _financial_plan_slots(ahead, protects) == slots
    held = BackupReserveWriter._held_back(
        writer._real,
        1e9,
        False,
        60,
        None,
        KIND_FINANCIAL,
        plan_slots=_financial_plan_slots(ahead, protects),
    )
    refused = held == "pending_daily_cap"
    assert refused == (used >= slots)
    assert writer.financial_hold_available is (used < slots)
    assert writer.financial_writes_remaining == max(0, slots - used)
    # The restore never sees the charge reserve.
    restore = BackupReserveWriter._held_back(
        writer._real,
        1e9,
        False,
        60,
        None,
        KIND_FINANCIAL_REASSERT,
        plan_slots=_financial_plan_slots(ahead, protects),
    )
    assert restore is None


async def test_a_charge_ahead_hold_raise_is_refused_at_the_reserved_slot(
    hub, armed_constants
) -> None:
    writer = _writer(hub)
    driver = Driver(writer)
    await _fin(driver, 20.0, None)  # opens today's ledger (a new day resets it)
    writer._real.financial_today = _OLD_SLOTS - FINANCIAL_CHARGE_PROTECT_WRITES
    n = len(hub.writes)
    await _fin(driver, 20.0, 55.0, soc=55.5, charge_ahead=True, protects_charge=False)
    assert len(hub.writes) == n
    assert writer.last_decision_reason == "held_back:pending_daily_cap"
    assert snap_reserved(writer) == FINANCIAL_CHARGE_PROTECT_WRITES
    await _fin(driver, 20.0, 55.0, soc=55.5, charge_ahead=True, protects_charge=True)
    assert hub.writes[-1][1] == 55


def snap_reserved(writer: BackupReserveWriter) -> int:
    return writer.snapshot()["financial_charge_slots_reserved"]


# -- a raise long after a release is a new financial raise (#3427) -------------


async def _raise_release(hub, *, hours=6.0):
    """Raise to 60, then release it at the clock with its time recorded."""
    writer, clk = _writer(hub), _Clock()
    await _iso_step(writer, clk, 60.0, hours=hours)
    clk.t += MIN_WRITE_INTERVAL_S
    writer.drop_financial(clk.t)
    await _iso_step(writer, clk, None)  # financial_end back to the emergency level
    assert writer._real.financial_end_today == 1
    return writer, clk


async def test_a_raise_long_after_the_release_is_financial_with_its_benefit(
    hub, armed_constants
) -> None:
    writer, clk = await _raise_release(hub)
    real = writer._real
    clk.t += REASSERT_MAX_GAP_S + 60.0  # the planned end is still ahead
    assert clk.t < writer._released_until_utc
    await _iso_step(writer, clk, 62.0, benefit=0.42)
    assert hub.writes[-1] == (FAKE_REGISTER, 62)
    entry = real.write_log[-1]
    assert (entry["kind"], entry["benefit_eur"]) == ("financial", 0.42)
    assert (real.financial_today, real.financial_reassert_today) == (2, 0)
    assert real.financial_end_today == 1
    assert writer._released_level is None  # the new raise ends the memory


async def test_a_raise_within_the_gap_is_still_a_reassert(hub, armed_constants) -> None:
    writer, clk = await _raise_release(hub)
    real = writer._real
    clk.t += REASSERT_MAX_GAP_S - 60.0
    await _iso_step(writer, clk, 60.0, benefit=0.42)
    entry = real.write_log[-1]
    assert (entry["kind"], entry["benefit_eur"]) == ("financial_reassert", 0.42)
    assert (real.financial_today, real.financial_reassert_today) == (1, 1)
    assert real.financial_end_today == 1


async def test_the_gap_survives_a_restart_and_old_state_still_loads(
    hub, armed_constants
) -> None:
    writer, clk = await _raise_release(hub)
    stored = writer.to_dict()
    assert stored["released_at"] is not None
    late = clk.t + REASSERT_MAX_GAP_S + 60.0
    fresh = BackupReserveWriter()
    fresh.restore(stored, day=DAY, now=0.0, age_s=None, now_utc=late)
    assert fresh._released_valid(late) is False
    assert fresh.financial_restore_available(late) is False
    assert fresh._released_valid(clk.t + 60.0) is True
    legacy = {k: v for k, v in stored.items() if k != "released_at"}
    old = BackupReserveWriter()
    old.restore(legacy, day=DAY, now=0.0, age_s=None, now_utc=late)
    assert old._released_level == 60  # no stored release time: no gap check
    assert old._released_valid(late) is True


# -- the last financial plan slot is kept for a worthy hold (#3470) -----------


def _slot_writer(done: int, *, ahead: bool = False, protects: bool = False):
    writer = BackupReserveWriter()
    writer._real.financial_today = done
    writer.charge_ahead = ahead
    writer.protects_charge = protects
    return writer


def _held(writer, reserve_last_slot: bool):
    return br.BackupReserveWriter._held_back(
        writer._real,
        0.0,
        False,
        60,
        20,
        br.KIND_FINANCIAL,
        plan_slots=_financial_plan_slots(writer.charge_ahead, writer.protects_charge),
        reserve_last_slot=reserve_last_slot,
    )


def test_last_slot_constants_are_the_proposed_boundaries() -> None:
    assert br.FINANCIAL_LAST_SLOT_MIN_BENEFIT_EUR == 0.10
    assert br.FINANCIAL_LAST_SLOT_MIN_QUARTERS * 900 == 3600


def test_weak_hold_is_refused_on_the_third_slot_worthy_is_written() -> None:
    writer = _slot_writer(2)
    assert _held(writer, True) == "pending_daily_cap"
    assert _held(writer, False) is None
    assert writer.financial_raise_allowed(False, 0.0) is False
    assert writer.financial_raise_allowed(True, 0.0) is True
    # the generic property keeps its meaning
    assert writer.financial_hold_available is True


def test_weak_hold_may_use_the_first_and_second_slot() -> None:
    for done in (0, 1):
        writer = _slot_writer(done)
        assert _held(writer, True) is None
        assert writer.financial_raise_allowed(False, 0.0) is True


def test_with_two_plan_slots_the_second_is_reserved() -> None:
    writer = _slot_writer(1, ahead=True)
    assert _financial_plan_slots(True, False) == 2
    assert _held(writer, True) == "pending_daily_cap"
    assert writer.financial_raise_allowed(False, 0.0) is False
    assert writer.financial_raise_allowed(True, 0.0) is True
    assert _held(writer, False) is None
    first = _slot_writer(0, ahead=True)
    assert first.financial_raise_allowed(False, 0.0) is True


def test_a_protecting_raise_keeps_the_last_slot_open() -> None:
    writer = _slot_writer(2, ahead=True, protects=True)
    assert writer.last_slot_worthy is True  # default: not reserved
    assert _held(writer, not writer.last_slot_worthy) is None
    assert writer.financial_raise_allowed(True, 0.0) is True


# -- #5364: the last plan slot is kept for a day-long hold --------------------


def test_slot_protection_refuses_small_raise_then_allows_the_day_hold() -> None:
    """AC-1: 2 of 3 slots used, a day-long hold planned, a small raise asks."""
    writer = _slot_writer(2, ahead=True, protects=True)
    writer.slot_protection = True
    writer.day_hold_planned = True
    assert writer.financial_raise_allowed(True, 0.0, meets_day_hold_rule=False) is False
    assert writer.financial_raise_allowed(True, 0.0, meets_day_hold_rule=True) is True
    assert writer.financial_raise_allowed(True, 0.0) is True  # default keeps callers


def test_slot_protection_off_keeps_the_old_result_and_snapshot() -> None:
    """AC-2: option off (attributes False), the small raise takes the last slot."""
    writer = _slot_writer(2, ahead=True, protects=True)
    before = writer.snapshot()
    assert writer.financial_raise_allowed(True, 0.0, meets_day_hold_rule=False) is True
    assert writer.snapshot() == before
    assert before["slot_protection"] is False
    assert before["day_hold_planned"] is False
    writer.slot_protection = True  # option on, but no day-long hold planned
    assert writer.financial_raise_allowed(True, 0.0, meets_day_hold_rule=False) is True


def test_slot_protection_does_not_touch_the_earlier_slots() -> None:
    writer = _slot_writer(1, ahead=True, protects=True)
    writer.slot_protection = True
    writer.day_hold_planned = True
    assert writer.financial_raise_allowed(False, 0.0, meets_day_hold_rule=False) is True


def test_a_spent_generic_cap_refuses_even_a_worthy_hold() -> None:
    writer = _slot_writer(3)
    assert writer.financial_raise_allowed(True, 0.0) is False
    assert _held(writer, False) == "pending_daily_cap"


def test_hold_benefit_setter_round_trip_and_dirty_flag() -> None:
    writer = BackupReserveWriter()
    assert writer.snapshot()["last_hold_benefit"] is None
    writer.note_hold_benefit(55, 1.234, "t")
    assert writer.last_hold_benefit == {"target": 55, "benefit_eur": 1.23, "at": "t"}
    assert writer.hold_benefit_unsaved is True
    writer.hold_benefit_unsaved = False
    writer.note_hold_benefit(55, 1.2301, "t2")  # same rounded value: no change
    assert writer.hold_benefit_unsaved is False
    writer.note_hold_benefit(56, 1.23, "t3")  # target changed
    assert writer.hold_benefit_unsaved is True
    assert writer.snapshot()["last_hold_benefit"]["target"] == 56
    assert "last_hold_benefit" not in writer.snapshot()["financial_write_summary"]
    other = BackupReserveWriter()
    day = "2026-12-24"
    other.restore(writer.to_dict(), day=day, now=0.0, age_s=None, now_utc=0.0)
    assert other.last_hold_benefit == writer.last_hold_benefit
    assert other.hold_benefit_unsaved is False


@pytest.mark.parametrize(
    "bad",
    [
        None,
        "x",
        5,
        {},
        {"target": 55},
        {"target": 55, "benefit_eur": float("nan")},
        {"target": 55, "benefit_eur": float("inf")},
        {"target": True, "benefit_eur": 1.0},
        {"target": 55, "benefit_eur": "1"},
        {"target": 55, "benefit_eur": True},
    ],
)
def test_corrupt_stored_hold_benefit_is_ignored(bad) -> None:
    writer = BackupReserveWriter()
    writer.restore(
        {"day": "2026-12-24", "last_hold_benefit": bad},
        day="2026-12-24",
        now=0.0,
        age_s=None,
        now_utc=0.0,
    )
    assert writer.last_hold_benefit is None
    for target, value in [(55, float("nan")), (55, None), (55, True), (None, 1.0)]:
        writer.note_hold_benefit(target, value)
    assert writer.last_hold_benefit is None
    assert writer.hold_benefit_unsaved is False


async def test_snapshot_age_is_never_negative_after_a_later_readback_only_refresh(
    hub, armed_constants
) -> None:
    """The read-only refresh stamps _readback_at after the last step's _now."""
    driver = await _armed_driver(hub)
    step_now = driver.writer._now
    assert step_now is not None
    await driver.writer.async_refresh_readback_only(step_now + 800)
    assert driver.writer._readback_at == step_now + 800
    assert driver.writer._now == step_now
    snap = driver.writer.snapshot()
    assert snap["readback_age_s"] == 0.0


async def test_snapshot_differs_since_is_never_negative(hub, armed_constants) -> None:
    driver = await _armed_driver(hub)
    writer = driver.writer
    step_now = writer._now
    assert step_now is not None
    writer._differs_since = step_now + 800
    writer._readback_differs = lambda ref: True  # type: ignore[method-assign]
    assert writer.snapshot()["readback_target_differs_since_s"] == 0.0


@pytest.mark.parametrize(
    ("soc", "expected"),
    [(99.6, 99), (99.0, 99), (99.99, 99), (100.0, 100)],
)
def test_financial_hold_level_floors_to_whole_soc_percent(
    soc: float, expected: int
) -> None:
    """#4771: the 99 % seen at SoC 99.6 % is floor(min(target, SoC)), by design.

    Rounding up would put the reserve above the SoC and the inverter would
    grid-charge, so the level stays at ``floor(SoC)``.
    """
    assert effective_reserve(None, 100.0, soc) == expected
    assert effective_reserve(30, 100.0, soc) == expected


def test_hold_skip_loss_is_never_a_false_zero() -> None:
    writer = BackupReserveWriter()
    writer.note_hold_skip("hold_too_short", "a", "d0", 0.0107)
    writer.note_hold_skip("hold_too_short", "b", "d0", 0.0)
    writer.note_hold_skip("hold_too_short", "c", "d0", -0.2)
    writer.note_hold_skip("hold_too_short", "d", "d0", float("nan"))
    entries = writer.snapshot()["financial_write_summary"]["unprotected_holds"]
    assert [(e["estimated_loss_eur"], e["estimated_loss_reason"]) for e in entries] == [
        (0.0107, None),
        (None, "benefit_not_positive"),
        (None, "benefit_not_positive"),
        (None, "benefit_unknown"),
    ]


@pytest.mark.parametrize("charge_ahead", [False, True])
@pytest.mark.parametrize("protects_charge", [False, True])
async def test_snapshot_exposes_the_effective_financial_slot_state(
    hub, armed_constants, charge_ahead, protects_charge
) -> None:
    driver = Driver(_writer(hub))
    await _fin(
        driver, 20.0, None, charge_ahead=charge_ahead, protects_charge=protects_charge
    )
    snap = driver.writer.snapshot()
    assert snap["financial_charge_ahead"] is charge_ahead
    assert snap["financial_protects_charge"] is protects_charge
    assert snap["financial_plan_slots"] == br._financial_plan_slots(
        charge_ahead, protects_charge
    )
    held = charge_ahead and not protects_charge
    assert snap["financial_plan_slots"] == _OLD_SLOTS - (
        FINANCIAL_CHARGE_PROTECT_WRITES if held else 0
    )
    assert snap["financial_charge_slots_reserved"] == FINANCIAL_CHARGE_PROTECT_WRITES
    assert snap["financial_slots_reserved"] == FINANCIAL_RESTORE_RESERVED_WRITES


def test_write_history_lists_four_financial_writes_with_slot_index() -> None:
    writer = BackupReserveWriter()
    writer._real.roll("2030-01-01")
    for i in range(4):
        writer._real.record(
            float(i),
            f"2030-01-01T0{i}:00:00+00:00",
            50 + i,
            "financial",
            "written",
            "financial_plan",
            1.5,
        )
    hist = writer.snapshot()["write_history"]
    assert [h["slot_index"] for h in hist] == [1, 2, 3, 4]
    assert hist[0] == {
        "day": "2030-01-01",
        "at": "2030-01-01T00:00:00+00:00",
        "kind": "financial",
        "level": 50,
        "benefit_eur": 1.5,
        "source": "financial_plan",
        "reason": "written",
        "slot_index": 1,
    }


def test_write_history_survives_the_roll_and_prunes_old_days() -> None:
    writer = BackupReserveWriter()
    writer._real.roll("2030-01-01")
    writer._real.record(1.0, "2030-01-01T09:00:00+00:00", 40, "emergency", "x")
    writer._real.roll("2030-01-02")
    snap = writer.snapshot()
    assert snap["write_log_today"] == []
    assert [h["day"] for h in snap["write_history"]] == ["2030-01-01"]
    writer._real.roll("2030-01-09")
    writer._real.record(2.0, "2030-01-09T09:00:00+00:00", 40, "emergency", "x")
    assert [h["day"] for h in writer.snapshot()["write_history"]] == ["2030-01-09"]


def test_write_history_round_trips_on_a_later_day_and_drops_junk() -> None:
    writer = BackupReserveWriter()
    writer._real.roll("2030-01-01")
    writer._real.record(1.0, "2030-01-01T09:00:00+00:00", 40, "emergency", "x")
    stored = writer.to_dict()
    stored["write_history"] = [*stored["write_history"], "junk", {"day": 3}, {}]
    again = _restored(stored, day="2030-01-02")
    assert again.snapshot()["write_history"] == writer.snapshot()["write_history"]
    assert again.snapshot()["write_log_today"] == []
    assert (
        _restored({**stored, "write_history": "junk"}).snapshot()["write_history"] == []
    )


def test_a_record_without_write_history_restores_empty() -> None:
    writer = BackupReserveWriter()
    writer._real.roll("d0")
    writer._real.record(1.0, "t0", 40, "emergency", "x")
    stored = writer.to_dict()
    del stored["write_history"]
    assert _restored(stored).snapshot()["write_history"] == []


# -- D-0607: the shipped budget of 16 financial writes a day ----------------------


def test_the_15th_and_16th_financial_writes_are_allowed_the_17th_is_not(
    default_budget,
) -> None:
    assert FINANCIAL_MAX_WRITES_PER_DAY == 16
    assert RAISE_MAX_WRITES_PER_DAY == 16
    assert FINANCIAL_RESTORE_RESERVED_WRITES == 1
    assert _financial_plan_slots(False, False) == 15
    # 15th write: 14 plan writes are done, the last plan slot is still open.
    assert _held(_slot_writer(14), False) is None
    assert _slot_writer(14).financial_raise_allowed(True, 0.0) is True
    # The 16th is the restore (re-assert), which bypasses the plan-slot cap.
    at_15 = _slot_writer(15)
    assert _held(at_15, False) == "pending_daily_cap"  # a plan update is refused
    assert at_15.financial_raise_allowed(True, 0.0) is False
    assert at_15.financial_writes_remaining == 0
    # The combined ceiling is the 16th write: the 17th of any kind is refused.
    spent = _slot_writer(15)
    spent._real.financial_reassert_today = 1
    assert spent.financial_hold_available is False
    assert spent.financial_writes_remaining == 0


def test_the_restore_slot_stays_free_for_a_reassert(default_budget) -> None:
    writer = _slot_writer(15)  # every plan slot spent
    assert writer.financial_hold_available is False  # no new plan update
    assert (
        writer._real.financial_today + writer._real.financial_reassert_today
        < RAISE_MAX_WRITES_PER_DAY
    )  # the restore still fits under the combined cap
    writer._real.financial_reassert_today = 1
    assert (
        writer._real.financial_today + writer._real.financial_reassert_today
        == RAISE_MAX_WRITES_PER_DAY
    )


@pytest.fixture
def default_budget() -> None:
    """Marker fixture: a test that requests it runs on the shipped budget."""


@pytest.fixture(autouse=True)
def _small_budget(request, monkeypatch) -> None:
    """Scenarios here spend the pre-D-0607 budget (4 financial, 6 raise)."""
    if "default_budget" in request.fixturenames:
        return
    from tests.legacy_write_budget import pin_legacy_budget

    pin_legacy_budget(monkeypatch, request.module.__name__)
