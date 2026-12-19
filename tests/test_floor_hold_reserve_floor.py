"""After a restart the floor hold is never written below the emergency reserve.

Synthetic values only. After an HA restart the battery plan is built before the
EMS runner has made its first emergency-reserve decision, so the plan is known
but its discharge floor is only the protection floor (or missing). The floor
hold then took ``max(plan floor, read-back)``: the read-back inverter cutoff
(10), below the 15.4 % reserve the sensor showed (rounded up: 17) (#2113).

The floor hold is now at least the rounded emergency reserve when the reserve is
known, and at least the recorded hold while the reserve decision is missing.
Never below the read-back inverter cutoff.
"""

from __future__ import annotations

from datetime import timedelta
from types import SimpleNamespace

import pytest
from homeassistant.core import HomeAssistant

from custom_components.alpha_ems_manager import const
from custom_components.alpha_ems_manager.alphaess_device import (
    DISPATCH_DURATION,
    DISPATCH_ENABLE,
)

from .test_floor_enforcement_own_mode import (
    NOW,
    _coordinator,
    _fake,
    _reserve,
)
from .test_floor_enforcement_own_mode import _snapshot as _own_snapshot

READBACK = 10.0
RESERVE_FRAC = 0.154
RESERVE_FLOOR = 17  # ceil(15.4) + 1, the one rounding rule
RECORDED_HOLD = 16

# The plan known after the restart, but built before the reserve decision: the
# discharge floor missing, or only the protection floor (ceil(5) + 1 = 6).
_PLAN_WITHOUT_RESERVE = [
    pytest.param(_reserve(5, None), id="plan-floor-missing"),
    pytest.param(_reserve(5, 5.0), id="plan-floor-below-reserve"),
]


def _decision(frac: float = RESERVE_FRAC, *, enabled: bool = True):
    return SimpleNamespace(enabled=enabled, current_reserve_frac=frac)


def _reserve_on_entry():
    return SimpleNamespace(
        data={}, options={const.CONF_EMERGENCY_RESERVE_ENABLED: True}
    )


def _fake_at_readback(hass: HomeAssistant):
    fake = _fake(hass)
    fake.inverter_cutoff = READBACK
    fake.publish_inverter_cutoff()
    return fake


async def _held_at_16_then_restarted(hass: HomeAssistant, plan):
    """Write a hold at 16 (plan floor 15), then restart with ``plan``."""
    fake = _fake_at_readback(hass)
    coord = _coordinator(hass, _reserve(5, 15.0))
    assert (
        await coord._async_enforce_floor_hold(NOW, _own_snapshot(hass))
        == const.FLOOR_ENFORCE_WRITTEN
    )
    assert coord._floor_hold[0] == RECORDED_HOLD
    # Restart: the hold is restored from storage, the plan is rebuilt before the
    # first reserve decision.
    coord.data = {"battery_plan": SimpleNamespace(reserve=plan)}
    coord.entry = _reserve_on_entry()
    coord.emergency_reserve = None
    return fake, coord


async def _vendor_failsafe_off(hass: HomeAssistant) -> None:
    """The vendor's failsafe automation turns dispatch off."""
    await hass.services.async_call(
        "input_boolean", "turn_off", {"entity_id": DISPATCH_ENABLE}, blocking=True
    )


# ---------------------------------------------------------------------------
# The live path: restart, dispatch turned off, the renewal rewrites the hold.
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# The enforce path (no recorded hold) and its read-back verification.
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# The stop path: a row end after the restart holds the floor, not the read-back.
# ---------------------------------------------------------------------------


def _stop_coordinator(plan):
    from .test_alphaess_extended_dispatch import _coordinator as _stop_base

    coord = _stop_base([], const.EXECUTION_INTENT_GRID_CHARGE)
    coord._discharge_cutoff_readback = lambda: int(READBACK)
    coord._floor_hold = None
    coord.data = {"battery_plan": SimpleNamespace(reserve=plan)}
    coord.entry = _reserve_on_entry()
    coord.emergency_reserve = None
    return coord


# ---------------------------------------------------------------------------
# The bound itself, over the reserve states.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("decision", "expected"),
    [
        pytest.param(None, 10, id="reserve-off"),
        pytest.param(_decision(enabled=False), 10, id="decision-disabled"),
        pytest.param(_decision(0.02), 10, id="on-below-resting-cutoff"),
        pytest.param(_decision(0.081), 10, id="on-below-readback"),
        pytest.param(_decision(), RESERVE_FLOOR, id="on-not-raised"),
        pytest.param(_decision(0.30), 31, id="on-raised"),
    ],
)
def test_the_floor_hold_is_the_highest_of_plan_reserve_and_readback(
    hass: HomeAssistant, decision, expected
) -> None:
    _fake_at_readback(hass)
    coord = _coordinator(hass, _reserve(5, 5.0))
    coord.emergency_reserve = decision
    assert coord._floor_hold_percent() == expected
    assert coord._held_floor_percent() == expected


def test_a_higher_plan_floor_is_kept_over_the_reserve(hass: HomeAssistant) -> None:
    _fake_at_readback(hass)
    coord = _coordinator(hass, _reserve(5, 40.0))
    coord.emergency_reserve = _decision()
    assert coord._floor_hold_percent() == 41


@pytest.fixture(autouse=True)
def _soc_unknown(monkeypatch):
    """These tests pin the hold's floor and writes, not the release margins.

    An unreadable SoC keeps the protection (the hold is never dropped blind);
    the release and re-arm margins are pinned in test_floor_hold_release_above_floor.
    """
    from custom_components.alpha_ems_manager.coordinator import AlphaEmsCoordinator

    monkeypatch.setattr(AlphaEmsCoordinator, "_read_soc_percent", lambda self: None)


# --- rearm margin scaled by max discharge power and tick length (#2439) -----
# Synthetic: capacity 10 kWh, release margin 5, tick 0.25 h.

from custom_components.alpha_ems_manager.ems.execution.lp_floor_hold import (  # noqa: E402
    FLOOR_HOLD_RELEASE_MARGIN_PERCENT,
    floor_hold_needed,
    floor_hold_rearm_margin,
)

# (configured floor, emergency reserve floor, wanted = the higher floor wins)
_RESERVE_STATES = [
    pytest.param(20, None, 20, id="reserve-off"),
    pytest.param(20, 15, 20, id="reserve-on-not-raised"),
    pytest.param(20, 30, 30, id="reserve-on-raised"),
]


def _margin(kw):
    return floor_hold_rearm_margin(
        capacity_kwh=10.0, max_discharge_kw=kw, tick_hours=0.25
    )


def test_margin_is_capped_below_release_margin() -> None:
    assert _margin(5.0) == FLOOR_HOLD_RELEASE_MARGIN_PERCENT - 1.0 == 4.0


def test_margin_keeps_base_for_low_power() -> None:
    assert _margin(0.5) == 2.0


@pytest.mark.parametrize("kw", [None, 0.0, -1.0])
def test_margin_unknown_discharge_keeps_base(kw) -> None:
    assert _margin(kw) == 2.0
    assert (
        floor_hold_rearm_margin(
            capacity_kwh=None, max_discharge_kw=5.0, tick_hours=0.25
        )
        == 2.0
    )


def _needed(coord_floor, soc, holding, kw):
    margin = _margin(kw)
    return floor_hold_needed(
        soc_percent=soc,
        floor_percent=coord_floor,
        holding=holding,
        rearm_margin_percent=margin,
    )


@pytest.mark.parametrize(("configured", "reserve", "wanted"), _RESERVE_STATES)
def test_high_power_rearms_at_floor_plus_four(configured, reserve, wanted) -> None:
    assert _needed(wanted, wanted + 3.0, False, 5.0) is True
    assert _needed(wanted, wanted + 4.0, False, 5.0) is True
    assert _needed(wanted, wanted + 4.5, False, 5.0) is False


@pytest.mark.parametrize(("configured", "reserve", "wanted"), _RESERVE_STATES)
def test_low_power_keeps_base_margin(configured, reserve, wanted) -> None:
    assert _needed(wanted, wanted + 2.0, False, 0.5) is True
    assert _needed(wanted, wanted + 2.5, False, 0.5) is False


@pytest.mark.parametrize("kw", [0.5, 5.0, 50.0])
def test_scaled_margin_cannot_flap(kw) -> None:
    floor = 20
    held = False
    seen = []
    # SoC falls to the rearm point, then rises past the release margin and back.
    path = [28, 26, 24.5, 23, 22, 23, 24.5, 25.5, 24.5, 23, 22]
    for soc in path:
        held = _needed(floor, soc, held, kw)
        seen.append(held)
    # Released only above floor + release; never released below it, and a
    # SoC inside the band keeps the previous state.
    assert all(
        h for soc, h in zip(path, seen, strict=True) if soc <= floor + _margin(kw)
    )
    assert all(not h for soc, h in zip(path, seen, strict=True) if soc > floor + 5.0)
    for i in range(1, len(path)):
        if floor + _margin(kw) < path[i] <= floor + 5.0:
            assert seen[i] == seen[i - 1]


# --- floor_hold diagnostics block and the within-margin counter (#2540) -----

_HOLD_KEYS = {
    "armed",
    "last_write_at",
    "last_reason",
}

# Policy floor 15 (effective_min_soc_percent) versus the real write floor.
_REPORT_STATES = [
    pytest.param(None, 16, id="reserve-off"),
    pytest.param(_decision(0.102), 16, id="reserve-on-not-raised"),
    pytest.param(_decision(0.30), 31, id="reserve-on-raised"),
]


def _report_coordinator(hass, decision, soc):
    _fake_at_readback(hass)
    coord = _coordinator(hass, _reserve(15, None))
    coord.emergency_reserve = decision
    coord._read_soc_percent = lambda: soc
    return coord


def _lp_unknown(hass, decision, soc, *, kw=None):
    from custom_components.alpha_ems_manager.ems_runner import SOURCE_LP

    fake = _fake_at_readback(hass)
    coord = _coordinator(hass, _reserve(15, None))
    coord.emergency_reserve = decision
    coord._read_soc_percent = lambda: soc
    coord.ems_live = SimpleNamespace(
        own_mode_active=False,
        source=SOURCE_LP,
        commanded_battery_kw=kw,
        executed_step_kw=0.0,
    )
    return fake, coord


# --- floor hold armed on an SoC change, before the 60 s tick (#2677) --------
# Synthetic: capacity 10 kWh, max discharge 5 kW -> margin 4.0.

SOC_ENTITY = "sensor.test_battery_soc"
_SOC_UNIT = {"unit_of_measurement": "%"}


from custom_components.alpha_ems_manager.coordinator import (  # noqa: E402
    AlphaEmsCoordinator as _Coordinator,
)

_REAL_READ_SOC = _Coordinator._read_soc_percent


def _soc_coordinator(hass, monkeypatch, configured, reserve, *, kw=None, running=0.0):
    """An active LP-steered coordinator that listens on a real SoC entity."""
    import dataclasses

    from homeassistant.helpers.event import async_track_state_change_event

    from custom_components.alpha_ems_manager import coordinator as coord_mod
    from custom_components.alpha_ems_manager.ems_runner import SOURCE_LP

    fake = _fake_at_readback(hass)
    coord = _coordinator(hass, _reserve(configured, None))
    coord.emergency_reserve = None if reserve is None else _decision(reserve / 100)
    # The autouse fixture blanks the class reader; use the real one.
    coord._read_soc_percent = lambda: _REAL_READ_SOC(coord)
    coord.config = SimpleNamespace(
        control_execution_enabled=True,
        dry_run=False,
        battery_soc_entity=SOC_ENTITY,
        battery_capacity_kwh=10.0,
        battery_max_discharge_kw=5.0,
    )
    coord.ems_live = SimpleNamespace(
        own_mode_active=False,
        source=SOURCE_LP,
        commanded_battery_kw=kw,
        executed_step_kw=0.0,
    )
    real_read = coord_mod.read_snapshot

    def read(hass_, options=None):
        real = real_read(hass_, options=options)
        return dataclasses.replace(
            real,
            dispatch_active=fake.inverter_mode() == "dispatch",
            dispatch_duration_minutes=float(fake.registers[DISPATCH_DURATION]),
        )

    monkeypatch.setattr(coord_mod, "read_snapshot", read)
    coord._refresh_known_inverter_cutoff = lambda: None
    coord._soc_evaluation_pending = False
    import asyncio

    coord._execution_lock = asyncio.Lock()
    unsub = async_track_state_change_event(hass, [SOC_ENTITY], coord._handle_soc_change)
    return fake, coord, unsub


def _set_soc(hass, value) -> None:
    hass.states.async_set(SOC_ENTITY, str(value), _SOC_UNIT)


# (configured, reserve percent or None, wanted)
_SOC_RESERVE = [
    pytest.param(20, None, 20, id="reserve-off"),
    pytest.param(20, 15, 20, id="reserve-on-not-raised"),
    pytest.param(20, 30, 30, id="reserve-on-raised"),
]


async def _noop() -> None:
    return None


# ---------------------------------------------------------------------------
# The level target is a floor: winter with low expected load (#2723).
# ---------------------------------------------------------------------------

WINTER_TARGET = 0.40


def _sized_reserve_percent(physical_floor_percent: float) -> float:
    """Size the winter reserve with a low expected load, as the runtime does."""
    from datetime import UTC, datetime

    from custom_components.alpha_ems_manager.ems.emergency_reserve.sizing import (
        size_reserve,
    )
    from custom_components.alpha_ems_manager.ems.emergency_reserve.types import (
        ReserveTargets,
        RiskAssessment,
        RiskLevel,
    )

    t0 = datetime(2027, 1, 5, tzinfo=UTC)
    starts = [t0 + timedelta(hours=i) for i in range(12)]
    floors = size_reserve(
        RiskAssessment(RiskLevel.WINTER, "c", "r", None, None, None, t0),
        ReserveTargets(winter=WINTER_TARGET),
        step_starts=starts,
        load_kwh_per_step=[0.0] * len(starts),
        capacity_kwh=10.0,
        physical_floor_frac=physical_floor_percent / 100.0,
        max_soc_frac=1.0,
        backup_max_kw=None,
        critical_load_kw=None,
        discharge_efficiency=1.0,
    )
    return floors[0] * 100.0


# Different policy floor (configured minimum) and inverter floor (read-back).
_RESERVE_STATES = [
    pytest.param(False, 12.0, id="off"),
    pytest.param(True, 12.0, id="on-raised"),
    pytest.param(True, 55.0, id="on-not-raised"),
]


@pytest.mark.parametrize(("enabled", "physical"), _RESERVE_STATES)
async def test_winter_low_load_reserve_plan_and_hold_agree(
    hass: HomeAssistant, enabled: bool, physical: float
) -> None:
    from custom_components.alpha_ems_manager.battery import BatteryReserve
    from custom_components.alpha_ems_manager.ems.emergency_reserve.runtime import (
        effective_discharge_floor_percent,
    )

    _fake_at_readback(hass)
    percent = _sized_reserve_percent(physical)
    decision = _decision(percent / 100.0, enabled=enabled)
    resolved = effective_discharge_floor_percent(physical, percent if enabled else None)
    reserve = BatteryReserve(
        configured_min_soc_percent=resolved,
        effective_min_soc_percent=resolved,
        source=const.RESERVE_EMERGENCY if enabled else const.RESERVE_CONFIGURED,
        discharge_floor_percent=resolved,
    )
    coord = _coordinator(hass, reserve)
    coord.emergency_reserve = decision
    hold = coord._floor_hold_percent()
    if not enabled:
        # Off: the manual minimum (policy floor), never the level target.
        assert resolved == physical
        assert hold == reserve.rounded_write_floor_percent
        return
    assert percent >= WINTER_TARGET * 100.0
    assert percent == pytest.approx(max(WINTER_TARGET * 100.0, physical))
    assert reserve.configured_min_soc_percent == pytest.approx(percent)
    assert hold == reserve.rounded_write_floor_percent
    assert hold >= WINTER_TARGET * 100.0
