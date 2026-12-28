"""Guard: the managed backup reserve writer over one simulated day (D-0380).

Drives ``BackupReserveWriter`` through the recording fake hub of
``test_backup_reserve_writer`` for 96 quarter-hour cycles with varying SoC,
emergency level and financial target, and bounds the writes the hub receives.
Line-116 source (backup_reserve.py): daily gates at ``_Ledger.allows`` (:393)
and ``_held_back`` (:1366, :1369); the financial level is
``floor(min(target, SoC))`` (:350, :1716); the resolver level is
``target_level`` (:293). Every written value must be in the allowed set of its write source. Synthetic
data only; nothing else than the managed reserve register is written.
"""

from __future__ import annotations

import math
import random

import pytest

from custom_components.alpha_ems_manager import alphaess_device as device
from custom_components.alpha_ems_manager.backup_reserve import (
    FALLBACK_EMERGENCY_PCT,
    FINANCIAL_MAX_WRITES_PER_DAY,
    MAX_WRITES_PER_DAY,
    RAISE_MAX_WRITES_PER_DAY,
    BackupReserveWriter,
    target_level,
)

from .test_backup_reserve_writer import CYCLE_S, FakeHub

CYCLES = 96
DAY_START_S = 86400.0 * 3  # aligned to a day boundary: all cycles share one day
#: Levels the resolver hands over (emergency, restore, resting level).
RESOLVER_LEVELS = (30.0, 40.0, 60.0, 80.0, 100.0)
CUTOFFS = (10.0, 10.0, 10.0, 35.5, 45.0)
FORBIDDEN = {0x0712, 0x084F}
EMERGENCY_SOURCES = {"emergency", "financial_end", "restore"}
FINANCIAL_SOURCES = {"financial_plan", "financial_reassert"}


def _resolver_set(cutoffs) -> set[int]:
    """Resolver levels, lifted to ceil(cutoff) when that is higher, plus fallback."""
    allowed = {target_level(level, c) for level in RESOLVER_LEVELS for c in cutoffs}
    allowed.add(target_level(FALLBACK_EMERGENCY_PCT, None))
    assert None not in allowed
    return allowed  # type: ignore[return-value]


def _floor_set(pairs) -> set[int]:
    """``floor(min(target, SoC))`` clamped to 10..100."""
    return {
        min(
            device.BACKUP_RESERVE_MAX,
            max(device.BACKUP_RESERVE_MIN, math.floor(min(t, s))),
        )
        for t, s in pairs
    }


async def _simulate_day(
    seed: int, hub: FakeHub, *, emergency_rate=0.12, financial=True
):
    """Returns (writer, [(source, level)] per hub write, inputs seen)."""
    rng = random.Random(seed)
    writer = BackupReserveWriter(read=hub.read, write=hub.write, settle_s=0)
    t = DAY_START_S
    day = f"d{int(t // 86400)}"
    emergency = rng.choice(RESOLVER_LEVELS)
    cutoff = rng.choice(CUTOFFS)
    target = None
    until = None
    pairs: list[tuple[float, float]] = []
    cutoffs = {cutoff}
    emergencies = {emergency}
    sourced: list[tuple[str, int]] = []
    seen = 0
    for i in range(CYCLES):
        if rng.random() < emergency_rate:
            emergency = rng.choice(RESOLVER_LEVELS)
            emergencies.add(emergency)
        if rng.random() < 0.05:
            cutoff = rng.choice(CUTOFFS)
            cutoffs.add(cutoff)
        soc = rng.uniform(15.0, 100.0)
        if target is None or t >= until:
            target = (
                rng.uniform(40.0, 100.0) if financial and rng.random() < 0.6 else None
            )
            until = t + rng.choice((3600.0, 7200.0, 14400.0))
        elif rng.random() < 0.3:
            target = rng.uniform(40.0, 100.0)
        if target is not None:
            pairs.append((target, soc))
        await writer.async_step(
            now=t,
            day=day,
            now_iso=f"t{int(t)}",
            option_on=True,
            hub_set=True,
            reserve_pct=emergency,
            cutoff_pct=cutoff,
            outage_suspected=18 <= i < 22,  # a simulated outage: no writes
            financial_target=target,
            financial_until=until if target is not None else None,
            soc_pct=soc,
        )
        new = hub.writes[seen:]
        log = writer.to_dict()["write_log"]
        assert len(new) <= 1
        if new:
            sourced.append((log[-1]["source"], new[0][1]))
        seen = len(hub.writes)
        t += CYCLE_S
    return writer, sourced, pairs, cutoffs, emergencies


#: name -> simulation switches. The D-0380 figure of 6 is asserted on the hub
#: for the emergency path alone. A financial raise and its release are two
#: writes with separate budgets, so on days with financial holds the hub may
#: legitimately see more than 6 (reported in the PR, not loosened here).
SCENARIOS = {
    "emergency": {"financial": False},
    "financial": {"emergency_rate": 0.0},
    "combined": {},
}


@pytest.mark.parametrize("scenario", SCENARIOS)
@pytest.mark.parametrize("seed", range(12))
async def test_a_simulated_day_stays_inside_the_write_bounds(
    seed: int, scenario: str
) -> None:
    hub = FakeHub()
    writer, sourced, pairs, cutoffs, _ = await _simulate_day(
        seed, hub, **SCENARIOS[scenario]
    )
    snap = writer.to_dict()
    addresses = {addr for addr, _ in hub.writes}
    # AC-3: only the managed reserve register, never 0x0712 or 0x084F.
    assert addresses <= {device.BACKUP_RESERVE_WRITE_REGISTER}
    assert not addresses & FORBIDDEN
    # AC-1: the D-0380 daily bound on what the hub receives ...
    if scenario == "emergency":
        assert len(hub.writes) <= MAX_WRITES_PER_DAY
    # ... and the per-path ledger limits, on every day.
    assert snap["today"] <= MAX_WRITES_PER_DAY
    assert (
        snap["financial_today"] + snap["financial_reassert_today"]
        <= RAISE_MAX_WRITES_PER_DAY
    )
    assert snap["financial_today"] <= FINANCIAL_MAX_WRITES_PER_DAY
    # Every hub write is accounted for by exactly one ledger counter.
    assert len(hub.writes) == snap["total"]
    assert snap["total"] == (
        snap["today"]
        + snap["financial_today"]
        + snap["financial_end_today"]
        + snap["financial_reassert_today"]
    )
    # AC-2: every value is in the allowed set of its write source, never below 10.
    emergency_ok = _resolver_set(cutoffs)
    financial_ok = _floor_set(pairs) | emergency_ok  # max(emergency, floor(...))
    assert len(sourced) == len(hub.writes)
    for source, level in sourced:
        assert level >= device.BACKUP_RESERVE_MIN, (source, level)
        if source in EMERGENCY_SOURCES:
            assert level in emergency_ok, (source, level)
        else:
            assert source in FINANCIAL_SOURCES, source
            assert level in financial_ok, (source, level)


async def test_the_scenarios_cover_every_write_source_family() -> None:
    """The guard is only worth something if the day really writes."""
    fam: set[str] = set()
    non_round = False
    for seed in range(12):
        _, sourced, *_ = await _simulate_day(seed, FakeHub())
        fam |= {s for s, _ in sourced}
        non_round |= any(
            lv not in RESOLVER_LEVELS and lv > 0 and s in FINANCIAL_SOURCES
            for s, lv in sourced
        )
    assert "emergency" in fam
    assert fam & FINANCIAL_SOURCES
    assert non_round  # floor(min(target, SoC)) values such as 72 or 99 occur
