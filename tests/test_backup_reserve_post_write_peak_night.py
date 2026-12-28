"""Night fixture: the post_write_peak fields never change a reserve write."""

from __future__ import annotations

import pytest

from custom_components.alpha_ems_manager.backup_reserve import BackupReserveWriter

from .test_backup_reserve_writer import (  # noqa: F401
    FakeHub,
    armed_constants,
)

# (time s, reserve_pct): lowering, raising, unchanged (no write).
# 2000 s apart (>= 15 min).
NIGHT = [
    (1000.0, 100.0),
    (3000.0, 40.0),
    (5000.0, 99.0),
    (7000.0, 99.0),
    (9000.0, 30.0),
]
# Golden register writes and writer levels of the unchanged decision logic,
# recorded on the code before the post_write_peak fields existed.
GOLDEN_WRITES = [(2128, 100), (2128, 40), (2128, 99), (2128, 30)]
GOLDEN_LEVELS = [
    (100, 1, 100),
    (40, 2, 40),
    (99, 3, 99),
    (99, 3, 99),
    (30, 4, 30),
]


async def _run(with_samples: bool):
    hub = FakeHub()
    w = BackupReserveWriter(read=hub.read, write=hub.write, settle_s=0)
    levels = []
    for t, reserve in NIGHT:
        await w.async_step(
            now=t,
            day="d1",
            now_iso=f"t{int(t)}",
            option_on=True,
            hub_set=True,
            reserve_pct=reserve,
            cutoff_pct=10.0,
            outage_suspected=False,
            battery_power_kw=11.0 if with_samples else 0.0,
            ceiling_kw=10.0,
        )
        levels.append(
            (w._real.last_level, w._real.total, w.snapshot()["last_written_pct"])
        )
    return hub.writes, levels


@pytest.mark.parametrize("with_samples", [False, True])
async def test_night_writes_equal_the_pre_change_output(
    armed_constants,  # noqa: F811
    with_samples,
) -> None:
    writes, levels = await _run(with_samples)
    assert writes == GOLDEN_WRITES
    assert levels == GOLDEN_LEVELS
