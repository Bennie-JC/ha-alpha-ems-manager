"""The managed reserve write must not feed back into the reserve sizing.

Synthetic data only. With the managed backup reserve on, the discharge cutoff
read-back is the EMS's own write, so it is never the physical floor.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from custom_components.alpha_ems_manager import alphaess_device as device
from custom_components.alpha_ems_manager.backup_reserve import BackupReserveWriter
from custom_components.alpha_ems_manager.const import OWNER_PROTECTION_FLOOR_PERCENT
from custom_components.alpha_ems_manager.ems.emergency_reserve.runtime import (
    physical_floor,
    physical_floor_percent,
)
from custom_components.alpha_ems_manager.ems.emergency_reserve.sizing import (
    size_reserve_with_basis,
)
from custom_components.alpha_ems_manager.ems.emergency_reserve.types import (
    ReserveTargets,
    RiskAssessment,
    RiskLevel,
)

T0 = datetime(2027, 1, 5, 0, 0, tzinfo=UTC)
STARTS = [T0 + timedelta(hours=i) for i in range(12)]
MANAGED = {"emergency_reserve_enabled": True, "managed_backup_reserve": True}
UNMANAGED = {"emergency_reserve_enabled": True}
FLOOR_MIN = float(OWNER_PROTECTION_FLOOR_PERCENT)


def _size(floor_percent: float):
    """Winter target 0.40; load adds 12.6 points on top of the floor."""
    return size_reserve_with_basis(
        RiskAssessment(
            RiskLevel.ELEVATED,
            "c",
            "r",
            T0 + timedelta(hours=10),
            T0 + timedelta(hours=11),
            None,
            T0,
        ),
        ReserveTargets(),
        step_starts=STARTS,
        load_kwh_per_step=[0.315] * len(STARTS),
        capacity_kwh=10.0,
        physical_floor_frac=floor_percent / 100.0,
        max_soc_frac=0.95,
        backup_max_kw=None,
        critical_load_kw=None,
        discharge_efficiency=1.0,
        season_level=RiskLevel.WINTER,
    )


def test_managed_readback_is_not_the_physical_floor() -> None:
    floor = physical_floor(20.0, MANAGED, 40.0)
    assert floor.percent == FLOOR_MIN
    assert physical_floor_percent(20.0, MANAGED, 53.0) == FLOOR_MIN


def test_managed_unreadable_cutoff_stays_unconfirmed() -> None:
    floor = physical_floor(20.0, MANAGED, None)
    assert floor.percent == 4.0  # unchanged: unreadable cutoff
    assert floor.confirmed is False


def test_sizing_with_managed_readback_40_is_the_target_not_52_6() -> None:
    floors, basis = _size(physical_floor_percent(20.0, MANAGED, 40.0))
    assert basis == "target"
    assert floors[0] == pytest.approx(0.40)
    # The old behaviour (read-back as floor) inflated it.
    bad, bad_basis = _size(40.0)
    assert bad_basis == "load"
    assert bad[0] == pytest.approx(0.526)


def test_managed_off_keeps_a_user_cutoff_as_floor() -> None:
    assert physical_floor_percent(10.0, UNMANAGED, 10.0) == FLOOR_MIN
    assert physical_floor_percent(10.0, UNMANAGED, 40.0) == 40.0
    floors, basis = _size(physical_floor_percent(10.0, UNMANAGED, 40.0))
    assert basis == "load"
    assert floors[0] == pytest.approx(0.526)
    # Managed off and a cutoff of 10 gives the same reserve as always.
    floors10, basis10 = _size(physical_floor_percent(10.0, UNMANAGED, 10.0))
    assert basis10 == "target"
    assert floors10[0] == pytest.approx(0.40)


class _Hub:
    def __init__(self) -> None:
        self.value = 10
        self.writes: list[tuple[int, int]] = []

    async def read(self, address: int, count: int) -> list[int]:
        return [self.value]

    async def write(self, address: int, level: int) -> None:
        self.writes.append((address, level))
        self.value = level * device.BACKUP_RESERVE_SCALE


async def _rounds(hub: _Hub, writer: BackupReserveWriter, rounds: int) -> list:
    targets = []
    t = 1000.0
    for _ in range(rounds):
        cutoff = float(hub.value)
        floors, _basis = _size(physical_floor_percent(20.0, MANAGED, cutoff))
        await writer.async_step(
            now=t,
            day="d0",
            now_iso=f"t{int(t)}",
            option_on=True,
            hub_set=True,
            reserve_pct=floors[0] * 100.0,
            cutoff_pct=cutoff,
            outage_suspected=False,
        )
        targets.append(writer.target_pct)
        t += 900.0
    return targets


async def test_loop_write_40_read_back_40_does_not_escalate() -> None:
    hub = _Hub()
    writer = BackupReserveWriter(read=hub.read, write=hub.write, settle_s=0)
    targets = await _rounds(hub, writer, 8)
    assert set(targets) == {40}
    assert hub.writes == [(device.BACKUP_RESERVE_WRITE_REGISTER, 40)]
    assert writer.to_dict()["today"] == 1


async def test_a_readback_of_53_does_not_escalate_the_reserve() -> None:
    hub = _Hub()
    hub.value = 53
    writer = BackupReserveWriter(read=hub.read, write=hub.write, settle_s=0)
    targets = await _rounds(hub, writer, 6)
    # The reserve stays 40; the writer never raises past the read value.
    assert max(targets) <= 53
    assert all(w[1] <= 53 for w in hub.writes)
    assert physical_floor_percent(20.0, MANAGED, 53.0) == FLOOR_MIN
