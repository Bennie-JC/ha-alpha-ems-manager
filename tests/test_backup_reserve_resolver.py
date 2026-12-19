"""The backup reserve writer follows the real emergency-reserve resolver.

Every case resolves the level through the same pure functions the runtime uses
(``assess_risk``, ``targets_from_options``, ``resolve_normal_reserve`` and
``size_reserve_with_basis``) and hands the resulting percent to the writer: the
writer has no level logic of its own. Synthetic data only.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from custom_components.alpha_ems_manager.backup_reserve import (
    BackupReserveWriter,
    reserve_target_source,
)
from custom_components.alpha_ems_manager.const import (
    CONF_EMERGENCY_RESERVE_OVERRIDE_PERCENT,
    CONF_EMERGENCY_TARGET_WINTER,
)
from custom_components.alpha_ems_manager.ems.emergency_reserve.risk import (
    RiskConfig,
    assess_risk,
)
from custom_components.alpha_ems_manager.ems.emergency_reserve.runtime import (
    resolve_normal_reserve,
    targets_from_options,
    targets_with_normal,
)
from custom_components.alpha_ems_manager.ems.emergency_reserve.sizing import (
    size_reserve_with_basis,
)
from custom_components.alpha_ems_manager.ems.emergency_reserve.types import (
    Interruption,
    SourceReport,
    SourceStatus,
    WarningLevel,
    WeatherWarning,
)

NOW = datetime(2027, 10, 5, 12, 0, tzinfo=UTC)
H = timedelta(hours=1)
MILD = [10.0] * 24
COLD = [1.0] * 24
STARTS = [NOW + i * H for i in range(4)]


def _report(warnings=(), interruptions=()):
    return SourceReport(
        source_id="src",
        status=SourceStatus.OK,
        fetched_at=NOW - timedelta(minutes=5),
        max_age=H,
        warnings=tuple(warnings),
        interruptions=tuple(interruptions),
    )


def _warn(level, phenomenon="wind"):
    return WeatherWarning(phenomenon, level, NOW - H, NOW + 6 * H, None)


class Resolver:
    """Resolves the reserve percent exactly as the runtime does, tick by tick."""

    def __init__(self, options=None) -> None:
        self.options = dict(options or {})
        self.previous = None

    def resolve(self, reports=(), temps=MILD, at=NOW):
        assessment = assess_risk(at, list(reports), temps, self.previous, RiskConfig())
        self.previous = assessment
        configured = targets_from_options(self.options)
        override = self.options.get(CONF_EMERGENCY_RESERVE_OVERRIDE_PERCENT)
        normal = resolve_normal_reserve(
            configured.normal,
            override,
            None,
            physical_floor_frac=0.10,
            user_cap_frac=1.0,
        )
        floors, _ = size_reserve_with_basis(
            assessment,
            targets_with_normal(configured, normal),
            step_starts=[at + i * H for i in range(4)],
            load_kwh_per_step=[0.0] * 4,
            capacity_kwh=10.0,
            physical_floor_frac=0.10,
            max_soc_frac=1.0,
            backup_max_kw=None,
            critical_load_kw=None,
            discharge_efficiency=1.0,
            season_level=assessment.season_level,
        )
        decision = SimpleNamespace(enabled=True, risk=assessment)
        return floors[0] * 100.0, decision


class Hub:
    def __init__(self) -> None:
        self.value = 30
        self.writes: list[int] = []

    async def read(self, address: int, count: int) -> list[int]:
        return [self.value if address != 0x084F else 0b10]

    async def write(self, address: int, level: int) -> None:
        self.writes.append(level)
        self.value = level


class Sim:
    def __init__(self, options=None) -> None:
        self.hub = Hub()
        self.writer = BackupReserveWriter(
            read=self.hub.read, write=self.hub.write, settle_s=0
        )
        self.resolver = Resolver(options)
        self.options = self.resolver.options
        self.t = 5000.0

    async def tick(self, reports=(), temps=MILD, hours=0, outage=False, enabled=True):
        pct, decision = self.resolver.resolve(reports, temps, NOW + hours * H)
        self.t = 5000.0 + hours * 3600.0
        override = self.options.get(CONF_EMERGENCY_RESERVE_OVERRIDE_PERCENT)
        await self.writer.async_step(
            now=self.t,
            day="d0",
            now_iso="t",
            option_on=True,
            hub_set=True,
            reserve_pct=pct if enabled else None,
            cutoff_pct=10.0,
            outage_suspected=outage,
            target_source=reserve_target_source(
                decision if enabled else None, override
            ),
        )
        return self.writer.snapshot()


async def test_the_default_level_is_the_normal_target() -> None:
    sim = Sim({})
    sim.hub.value = 60
    snap = await sim.tick()
    assert snap["target_pct"] == 30
    assert sim.hub.writes == [30]
    assert snap["target_source"] == "normal"


async def test_winter_season_writes_40() -> None:
    sim = Sim()
    snap = await sim.tick(temps=COLD)
    assert (snap["target_pct"], snap["target_source"]) == (40, "season")
    assert sim.hub.writes == [40]


async def test_a_yellow_warning_writes_60() -> None:
    sim = Sim()
    snap = await sim.tick([_report([_warn(WarningLevel.YELLOW)])])
    assert (snap["target_pct"], snap["target_source"]) == (60, "weather")
    assert sim.hub.writes == [60]


@pytest.mark.parametrize("colour", [WarningLevel.ORANGE, WarningLevel.RED])
async def test_an_orange_or_red_warning_writes_80(colour) -> None:
    sim = Sim()
    snap = await sim.tick([_report([_warn(colour, "thunderstorm")])])
    assert (snap["target_pct"], snap["target_source"]) == (80, "weather")
    assert sim.hub.writes == [80]


async def test_an_announced_outage_writes_100() -> None:
    sim = Sim()
    planned = Interruption(NOW, NOW + 2 * H, None, True, "src", None)
    snap = await sim.tick([_report(interruptions=[planned])])
    assert snap["target_pct"] == 100
    assert snap["target_source"] == "outage"
    assert sim.hub.writes == [100]


async def test_back_to_30_only_after_the_dwell_time() -> None:
    sim = Sim()
    await sim.tick(temps=COLD)
    assert sim.hub.writes == [40]
    snap = await sim.tick(hours=1)  # still inside the dwell: level stays 40
    assert snap["target_pct"] == 40
    assert sim.hub.writes == [40]
    snap = await sim.tick(hours=3)  # dwell over: back to the normal target
    assert snap["target_pct"] == 30
    assert sim.hub.writes == [40, 30]


async def test_the_override_is_the_normal_level() -> None:
    sim = Sim({CONF_EMERGENCY_RESERVE_OVERRIDE_PERCENT: 35.0})
    snap = await sim.tick()
    assert (snap["target_pct"], snap["target_source"]) == (35, "override")
    assert sim.hub.writes == [35]


async def test_a_user_target_that_differs_is_written_as_is() -> None:
    sim = Sim({CONF_EMERGENCY_TARGET_WINTER: 0.45})
    snap = await sim.tick(temps=COLD)
    assert snap["target_pct"] == 45
    assert sim.hub.writes == [45]


async def test_the_feature_off_writes_nothing() -> None:
    sim = Sim()
    snap = await sim.tick(temps=COLD, enabled=False)
    assert snap["target_pct"] is None
    assert sim.hub.writes == []


async def test_an_unchanged_resolved_level_writes_once() -> None:
    sim = Sim()
    for _ in range(10):
        await sim.tick(temps=COLD, hours=0)
    assert sim.hub.writes == [40]


def test_the_target_source_is_diagnostics_only() -> None:
    assert reserve_target_source(None, None) is None
    off = SimpleNamespace(enabled=False, risk=None)
    assert reserve_target_source(off, None) is None
