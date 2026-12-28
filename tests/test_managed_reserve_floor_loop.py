"""The managed reserve write must not feed back into the reserve sizing.

Synthetic data only. The physical (protection) floor is the owner's fixed 10 %:
never the discharge cutoff read-back, which with the managed backup reserve is
the EMS's own write. In managed mode the reserve is the written target, with no
load margin on top.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from homeassistant.util import dt as dt_util

from custom_components.alpha_ems_manager import alphaess_device as device
from custom_components.alpha_ems_manager import coordinator as coord_mod
from custom_components.alpha_ems_manager.alphaess_device import (
    NUMBER_DISCHARGE_CUTOFF_SOC,
)
from custom_components.alpha_ems_manager.backup_reserve import BackupReserveWriter
from custom_components.alpha_ems_manager.const import (
    CONF_EMERGENCY_TARGET_NORMAL,
    CONF_EMERGENCY_TARGET_WINTER,
    OWNER_PROTECTION_FLOOR_PERCENT,
)
from custom_components.alpha_ems_manager.coordinator import AlphaEmsCoordinator
from custom_components.alpha_ems_manager.diagnostics import backup_reserve_block
from custom_components.alpha_ems_manager.ems.emergency_reserve import runtime as rt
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
from tests.ems.test_emergency_reserve_runtime import NOW, _fc, _inputs
from tests.test_battery_plan_reserve_floor import DAY, _forecast

T0 = datetime(2027, 1, 5, 0, 0, tzinfo=UTC)
STARTS = [T0 + timedelta(hours=i) for i in range(12)]
MANAGED = {
    "emergency_reserve_enabled": True,
    "managed_backup_reserve": True,
    CONF_EMERGENCY_TARGET_NORMAL: 0.4,
}
UNMANAGED = {"emergency_reserve_enabled": True, CONF_EMERGENCY_TARGET_NORMAL: 0.4}
OFF = {}
FLOOR = float(OWNER_PROTECTION_FLOOR_PERCENT)


def _size(floor_percent: float, load: float = 0.315):
    """Winter target 0.40; the default load adds 12.6 points on the floor."""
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
        load_kwh_per_step=[load] * len(STARTS),
        capacity_kwh=10.0,
        physical_floor_frac=floor_percent / 100.0,
        max_soc_frac=0.95,
        backup_max_kw=None,
        critical_load_kw=None,
        discharge_efficiency=1.0,
        season_level=RiskLevel.WINTER,
    )


# -- 1. the protection floor is fixed ----------------------------------------


@pytest.mark.parametrize("options", [OFF, UNMANAGED, MANAGED])
@pytest.mark.parametrize("cutoff", [10.0, 40.0, 53.0])
def test_the_cutoff_read_back_is_never_the_floor(options, cutoff) -> None:
    assert physical_floor(2.0, options, cutoff).percent == FLOOR
    assert physical_floor_percent(2.0, options, cutoff) == FLOOR


def test_managed_off_cutoff_40_gives_floor_10_and_margin_reserve() -> None:
    assert physical_floor_percent(2.0, OFF, 40.0) == FLOOR
    floors, basis = _size(physical_floor_percent(2.0, UNMANAGED, 40.0))
    assert (basis, floors[0]) == ("target", pytest.approx(0.40))  # 10 + 12.6 < 40
    floors, basis = _size(physical_floor_percent(2.0, UNMANAGED, 40.0), load=1.0)
    assert (basis, floors[0]) == ("load", pytest.approx(0.50))  # 10 + 40, not 80


def test_the_reserve_with_cutoff_10_is_the_same_as_before() -> None:
    assert _size(physical_floor_percent(2.0, UNMANAGED, 10.0)) == _size(
        physical_floor_percent(2.0, UNMANAGED, 40.0)
    )


def test_an_unreadable_cutoff_still_gets_the_fixed_floor_unconfirmed() -> None:
    floor = physical_floor(2.0, MANAGED, None)
    assert (floor.percent, floor.confirmed) == (FLOOR, False)


# -- 2. managed: the reserve is the target, no margin -------------------------


async def test_managed_reserve_is_the_target_without_load_margin(monkeypatch) -> None:
    monkeypatch.setattr(rt, "build_sources", lambda hass, options, session: ())
    heavy = _fc(2.0)
    results = {}
    for name, options in (("managed", MANAGED), ("unmanaged", UNMANAGED)):
        coord = SimpleNamespace(
            hass=SimpleNamespace(),
            entry=SimpleNamespace(data={}, options=options),
            emergency_reserve=None,
        )
        inputs = _inputs(min_soc=10.0, soc_kwh=5.0, load_forecast=heavy)
        out = await rt.EmergencyReserveRuntime().async_prepare(
            coord, options, NOW, inputs
        )
        results[name] = (coord.emergency_reserve, out)
    decision, out = results["managed"]
    # The sensor figure is the target; the LP emergency floor and the recovery
    # floor are its rounded write floor (#3627).
    assert decision.current_reserve_frac == pytest.approx(0.40)
    assert out.problem.emergency_floor_frac == pytest.approx(
        (0.41,) * len(out.problem.emergency_floor_frac)
    )
    assert out.problem.recovery_floor_frac == pytest.approx(
        (0.41,) * len(out.problem.recovery_floor_frac)
    )
    # SoC 50 % is above it: no grid recovery is bought.
    assert out.problem.recovery_grid_charge_kwh == 0
    # The same load does add its margin when the managed reserve is off.
    assert results["unmanaged"][0].current_reserve_frac > 0.40


async def test_battery_plan_uses_the_sensor_figure(monkeypatch) -> None:
    monkeypatch.setattr(rt, "build_sources", lambda hass, options, session: ())
    coord = object.__new__(AlphaEmsCoordinator)
    coord.hass = SimpleNamespace()
    coord.entry = SimpleNamespace(data={}, options=MANAGED)
    coord.emergency_reserve = None
    inputs = _inputs(min_soc=10.0, soc_kwh=5.0, load_forecast=_fc(2.0))
    await rt.EmergencyReserveRuntime().async_prepare(coord, MANAGED, NOW, inputs)
    sensor = coord.emergency_reserve.current_reserve_frac * 100.0
    assert sensor == pytest.approx(40.0)
    coord.config = SimpleNamespace(
        battery_capacity_kwh=10.0,
        battery_max_charge_kw=5.0,
        battery_max_discharge_kw=5.0,
        battery_min_soc_percent=2.0,
    )
    coord._outage_confirmed = False
    coord._read_soc_percent = lambda: 50.0
    coord._canonical_battery_power_w = lambda: 0.0
    monkeypatch.setattr(
        coord_mod,
        "resolve_coordinator_efficiency",
        lambda c: SimpleNamespace(value_pct=90),
    )
    monkeypatch.setattr(
        coord_mod, "load_forecast_from", lambda f, *, tz_key, **k: _forecast(DAY)
    )
    plan = coord._build_battery_plan(
        today=DAY, elapsed=40, baseline_today=None, tomorrow=None, tz_key="x"
    )
    assert plan.reserve.write_floor_percent == pytest.approx(sensor)


# -- 3 and 4. the writer loop through the coordinator step --------------------


class _Hub:
    """A recording fake hub: the cutoff entity follows the written register."""

    def __init__(self, value: int = 10) -> None:
        self.value = value
        self.writes: list[tuple[int, int]] = []

    async def read(self, address: int, count: int) -> list[int]:
        return [self.value]

    async def write(self, register: int, level: int) -> None:
        self.writes.append((register, level))
        self.value = level * device.BACKUP_RESERVE_SCALE

    @property
    def states(self) -> SimpleNamespace:
        hub = self

        def get(entity_id: str):
            if entity_id != NUMBER_DISCHARGE_CUTOFF_SOC:
                return None
            return SimpleNamespace(
                state=str(hub.value), attributes={"unit_of_measurement": "%"}
            )

        return SimpleNamespace(get=get)


def _config(options: dict) -> SimpleNamespace:
    return SimpleNamespace(
        probe_hub="hub",
        probe_unit=1,
        probe_interval=900.0,
        managed_backup_reserve=options.get("managed_backup_reserve", False),
        inverter_guards_reserve=True,
        emergency_reserve_override_percent=None,
        # Read by the writer step since #4056 (observe-only post-write peak).
        battery_power_entity=None,
        battery_power_sign="negative_is_charge",
        battery_max_discharge_kw=5.0,
        # Read by the writer step through resolved_entity("grid") (post-write peak).
        grid_power_entity=None,
        grid_power_sign="negative_is_export",
        pv_power_entity=None,
    )


def _coordinator(hub: _Hub, options: dict, store: dict) -> AlphaEmsCoordinator:
    coord = object.__new__(AlphaEmsCoordinator)
    coord.hass = SimpleNamespace(
        states=hub.states, async_add_executor_job=None, services=None
    )
    coord.entry = SimpleNamespace(data={}, options=options)
    coord.config = _config(options)
    coord.emergency_reserve = None
    coord.source_resolution = {}
    coord._outage_active = False
    coord.runtime_store = SimpleNamespace(
        set_section=lambda name, value: store.__setitem__(name, value),
        get=lambda name: store.get(name),
    )
    writer = BackupReserveWriter(read=hub.read, write=hub.write, settle_s=0)
    coord.backup_reserve = writer
    return coord


async def _round(coord, options: dict, *, soc_kwh: float = 5.0) -> None:
    """One refresh: size the reserve, then run the managed writer step."""
    inputs = _inputs(min_soc=10.0, soc_kwh=soc_kwh, load_forecast=_fc(2.0))
    await rt.EmergencyReserveRuntime().async_prepare(coord, options, NOW, inputs)
    await coord._async_backup_reserve_step(dt_util.now())


@pytest.fixture
def _no_sources(monkeypatch):
    monkeypatch.setattr(rt, "build_sources", lambda hass, options, session: ())


@pytest.mark.usefixtures("_no_sources")
async def test_write_40_read_back_40_then_no_second_write() -> None:
    hub, store = _Hub(), {}
    coord = _coordinator(hub, MANAGED, store)
    for _ in range(8):
        await _round(coord, MANAGED)
    writer = coord.backup_reserve
    assert hub.writes == [(device.BACKUP_RESERVE_WRITE_REGISTER, 40)]
    assert writer.target_pct == 40
    assert writer.to_dict()["today"] == 1
    assert coord._reserve_percent_now() == pytest.approx(40.0)


@pytest.mark.usefixtures("_no_sources")
async def test_a_failing_financial_handover_never_blocks_the_emergency_write(
    monkeypatch,
) -> None:
    """The emergency 40 % is written once and persisted without a financial target."""
    hub, store = _Hub(), {}
    coord = _coordinator(hub, MANAGED, store)

    def _boom(now):
        raise RuntimeError("financial handover broke")

    monkeypatch.setattr(coord, "_financial_reserve_handover", _boom)
    for _ in range(4):
        await _round(coord, MANAGED)
    assert hub.writes == [(device.BACKUP_RESERVE_WRITE_REGISTER, 40)]
    assert store["backup_reserve"]["today"] == 1


@pytest.mark.usefixtures("_no_sources")
async def test_no_second_write_after_a_restart() -> None:
    hub, store = _Hub(), {}
    coord = _coordinator(hub, MANAGED, store)
    for _ in range(3):
        await _round(coord, MANAGED)
    assert len(hub.writes) == 1
    # Restart: a new coordinator and writer, restored from the persisted ledger.
    restarted = _coordinator(hub, MANAGED, store)
    coord_mod._restore_backup_reserve(restarted)
    for _ in range(4):
        await _round(restarted, MANAGED)
    assert len(hub.writes) == 1
    assert restarted.backup_reserve.to_dict()["today"] == 1


@pytest.mark.usefixtures("_no_sources")
async def test_no_second_write_after_an_options_reload() -> None:
    hub, store = _Hub(), {}
    coord = _coordinator(hub, MANAGED, store)
    for _ in range(3):
        await _round(coord, MANAGED)
    reloaded = dict(MANAGED)  # a new options object, as after an entry reload
    coord.entry = SimpleNamespace(data={}, options=reloaded)
    coord.config = _config(reloaded)
    coord.backup_reserve = BackupReserveWriter(
        read=hub.read, write=hub.write, settle_s=0
    )
    coord_mod._restore_backup_reserve(coord)
    for _ in range(4):
        await _round(coord, reloaded)
    assert len(hub.writes) == 1


@pytest.mark.usefixtures("_no_sources")
async def test_a_read_back_of_53_does_not_escalate() -> None:
    hub, store = _Hub(53), {}
    coord = _coordinator(hub, MANAGED, store)
    for _ in range(6):
        await _round(coord, MANAGED)
    # The reserve stays 40 whatever the register reads; nothing is raised.
    assert coord._reserve_percent_now() == pytest.approx(40.0)
    assert all(level <= 53 for _, level in hub.writes)
    assert hub.value == 53 or hub.writes[-1][1] == 40


@pytest.mark.usefixtures("_no_sources")
async def test_diagnostics_refresh_every_cycle_without_a_write() -> None:
    hub, store = _Hub(), {}
    coord = _coordinator(hub, MANAGED, store)
    for _ in range(3):
        await _round(coord, MANAGED)
    stored = dict(store["backup_reserve"])
    block = backup_reserve_block(coord.backup_reserve)
    assert (block["target_pct"], block["readback_pct"]) == (40, 40)
    assert block["reserve_guard"] == "inverter"
    assert block["armed"] is True
    # A higher target inside the minimum write interval: no write, yet the block
    # shows the new target, the pending level and the guard that holds.
    higher = {
        **MANAGED,
        CONF_EMERGENCY_TARGET_NORMAL: 0.5,
        CONF_EMERGENCY_TARGET_WINTER: 0.6,
    }
    coord.entry = SimpleNamespace(data={}, options=higher)
    writes = len(hub.writes)
    await _round(coord, higher)
    block = backup_reserve_block(coord.backup_reserve)
    assert len(hub.writes) == writes
    assert block["target_pct"] == 50
    assert block["pending_pct"] == 50
    assert block["reserve_guard"] == "ems_fallback"
    assert block["reason"] == "pending_interval"
    assert block["armed"] is True
    # The ledger only moves on a write; the last resolved level follows the target.
    now_stored = dict(store["backup_reserve"])
    assert now_stored.pop("last_emergency") == 50
    stored.pop("last_emergency")
    assert now_stored == stored
