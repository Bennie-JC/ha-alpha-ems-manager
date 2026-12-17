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
    DISPATCH_CUTOFF_SOC,
    DISPATCH_DURATION,
    DISPATCH_ENABLE,
    DISPATCH_POWER,
)

from .test_floor_enforcement_own_mode import (
    _DISPATCH_ENTITIES,
    NOW,
    _coordinator,
    _fake,
    _reserve,
)
from .test_floor_enforcement_own_mode import _snapshot as _own_snapshot
from .test_floor_hold_restart_plan_floor import _active, _cutoffs, _recording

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


@pytest.mark.parametrize("plan", _PLAN_WITHOUT_RESERVE)
async def test_renewal_after_restart_never_writes_below_the_reserve(
    hass: HomeAssistant, plan
) -> None:
    fake, coord = await _held_at_16_then_restarted(hass, plan)
    coord.emergency_reserve = _decision()
    await _vendor_failsafe_off(hass)
    snapshot = _own_snapshot(hass)
    assert not snapshot.dispatch_active
    written = _recording(coord)
    await coord._async_renew_floor_hold(NOW + timedelta(minutes=1), snapshot)
    cutoffs = _cutoffs(written)
    assert cutoffs, "the inactive hold must be written again"
    assert min(cutoffs) >= RESERVE_FLOOR
    assert fake.read_back()[DISPATCH_CUTOFF_SOC] == float(RESERVE_FLOOR)
    assert coord._floor_hold[0] == RESERVE_FLOOR


@pytest.mark.parametrize("plan", _PLAN_WITHOUT_RESERVE)
async def test_renewal_while_the_reserve_decision_is_missing_keeps_the_hold(
    hass: HomeAssistant, plan
) -> None:
    fake, coord = await _held_at_16_then_restarted(hass, plan)
    await _vendor_failsafe_off(hass)
    written = _recording(coord)
    await coord._async_renew_floor_hold(NOW + timedelta(minutes=1), _own_snapshot(hass))
    # Not the configured minimum (6) or the read-back (10): the recorded hold.
    assert min(_cutoffs(written)) >= RECORDED_HOLD
    assert coord._floor_hold[0] == RECORDED_HOLD
    assert fake.read_back()[DISPATCH_CUTOFF_SOC] == float(RECORDED_HOLD)


@pytest.mark.parametrize("plan", _PLAN_WITHOUT_RESERVE)
async def test_once_the_reserve_is_known_the_pending_hold_moves_to_it(
    hass: HomeAssistant, plan
) -> None:
    fake, coord = await _held_at_16_then_restarted(hass, plan)
    assert coord._held_floor_percent() == RECORDED_HOLD
    # The first decision raises the floor: re-sent at once, not at the renewal.
    coord.emergency_reserve = _decision()
    await coord._async_renew_floor_hold(NOW + timedelta(minutes=1), _own_snapshot(hass))
    assert coord._floor_hold[0] == RESERVE_FLOOR
    # A lower reserve (10.2 % -> 12) lowers the hold again: never stuck. While
    # the plan has no discharge floor the last hold is kept; the plan rebuilt
    # with the reserve as its floor lowers it.
    coord.emergency_reserve = _decision(0.102)
    await coord._async_renew_floor_hold(NOW + timedelta(minutes=2), _own_snapshot(hass))
    if plan.discharge_floor_percent is None:
        assert coord._floor_hold[0] == RESERVE_FLOOR
        coord.data = {"battery_plan": SimpleNamespace(reserve=_reserve(5, 10.2))}
        await coord._async_renew_floor_hold(
            NOW + timedelta(minutes=3), _own_snapshot(hass)
        )
    assert coord._floor_hold[0] == 12
    assert fake.read_back()[DISPATCH_CUTOFF_SOC] == 12.0


# ---------------------------------------------------------------------------
# The enforce path (no recorded hold) and its read-back verification.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("plan", _PLAN_WITHOUT_RESERVE)
async def test_enforce_after_restart_writes_the_reserve_floor(
    hass: HomeAssistant, plan
) -> None:
    fake = _fake_at_readback(hass)
    coord = _coordinator(hass, plan)
    coord.emergency_reserve = _decision()
    written = _recording(coord)
    result = await coord._async_enforce_floor_hold(NOW, _own_snapshot(hass))
    # Written and verified: the read-back check compares with the same floor.
    assert result == const.FLOOR_ENFORCE_WRITTEN
    assert min(_cutoffs(written)) >= RESERVE_FLOOR
    assert fake.read_back()[DISPATCH_CUTOFF_SOC] == float(RESERVE_FLOOR)
    assert coord._floor_hold[0] == RESERVE_FLOOR


async def test_enforce_with_a_reserve_but_no_readback_reports_no_readback(
    hass: HomeAssistant,
) -> None:
    fake = _fake(hass)
    fake.inverter_cutoff = None
    fake.publish_inverter_cutoff()
    coord = _coordinator(hass, _reserve(2, None))
    coord.emergency_reserve = _decision()
    writes = fake.total_writes
    result = await coord._async_enforce_floor_hold(NOW, _own_snapshot(hass))
    assert result == const.FLOOR_ENFORCE_NO_READBACK
    assert fake.total_writes == writes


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


@pytest.mark.parametrize("plan", _PLAN_WITHOUT_RESERVE)
async def test_a_stop_after_restart_holds_the_reserve(plan) -> None:
    coord = _stop_coordinator(plan)
    coord.emergency_reserve = _decision()
    written = _recording(coord)
    await coord._async_stop_dispatch(
        NOW, _active(12.0), "row", scope=const.STOP_SCOPE_ROW
    )
    assert min(_cutoffs(written)) >= RESERVE_FLOOR
    assert coord._floor_hold[0] == RESERVE_FLOOR


@pytest.mark.parametrize("plan", _PLAN_WITHOUT_RESERVE)
async def test_a_stop_while_the_reserve_is_missing_holds_the_active_cutoff(
    plan,
) -> None:
    coord = _stop_coordinator(plan)
    written = _recording(coord)
    await coord._async_stop_dispatch(
        NOW, _active(35.0), "row", scope=const.STOP_SCOPE_ROW
    )
    # No known reserve and no recorded hold: the highest safe value.
    assert min(_cutoffs(written)) >= 35.0
    assert coord._floor_hold[0] == 35


@pytest.mark.parametrize("plan", _PLAN_WITHOUT_RESERVE)
async def test_a_stop_while_the_reserve_is_missing_keeps_the_recorded_hold(
    plan,
) -> None:
    coord = _stop_coordinator(plan)
    coord._floor_hold = (RECORDED_HOLD, NOW)
    written = _recording(coord)
    await coord._async_stop_dispatch(
        NOW, _active(4.0), "row", scope=const.STOP_SCOPE_ROW
    )
    assert min(_cutoffs(written)) >= RECORDED_HOLD
    assert coord._floor_hold[0] == RECORDED_HOLD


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


def test_a_confirmed_outage_releases_the_reserve(hass: HomeAssistant) -> None:
    _fake_at_readback(hass)
    coord = _coordinator(hass, _reserve(5, 5.0))
    coord.emergency_reserve = _decision()
    coord._outage_confirmed = True
    coord.entry = _reserve_on_entry()
    coord._floor_hold = (RECORDED_HOLD, NOW)
    # The plan's protection floor only, never below the read-back.
    assert coord._floor_hold_percent() == 10
    assert coord._held_floor_percent() == 10


def test_a_higher_plan_floor_is_kept_over_the_reserve(hass: HomeAssistant) -> None:
    _fake_at_readback(hass)
    coord = _coordinator(hass, _reserve(5, 40.0))
    coord.emergency_reserve = _decision()
    assert coord._floor_hold_percent() == 41


def test_the_reserve_bound_works_while_the_plan_loads(hass: HomeAssistant) -> None:
    _fake_at_readback(hass)
    coord = _coordinator(hass, _reserve(5, 5.0))
    coord.data = {}
    coord.emergency_reserve = _decision()
    assert coord._floor_hold_percent() == RESERVE_FLOOR
    # The recorded hold of the last known reserve is kept while the plan loads.
    coord._floor_hold = (20, NOW)
    assert coord._held_floor_percent() == 20
    coord._floor_hold = (RECORDED_HOLD, NOW)
    assert coord._held_floor_percent() == RESERVE_FLOOR


def test_reserve_off_with_a_known_plan_keeps_the_old_meaning(
    hass: HomeAssistant,
) -> None:
    _fake_at_readback(hass)
    coord = _coordinator(hass, _reserve(2, None))
    coord.entry = SimpleNamespace(data={}, options={})
    coord.emergency_reserve = None
    coord._floor_hold = (RECORDED_HOLD, NOW)
    # The reserve is off and the plan says no floor applies: the hold may end.
    assert coord._held_floor_percent() is None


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


@pytest.mark.parametrize(("configured", "reserve", "wanted"), _RESERVE_STATES)
def test_call_site_passes_capacity_and_discharge_limit(
    configured, reserve, wanted
) -> None:
    """``_floor_hold_needed_now`` feeds the config values into the margin."""
    from custom_components.alpha_ems_manager import coordinator as coord_mod

    coord = object.__new__(coord_mod.AlphaEmsCoordinator)
    coord.config = SimpleNamespace(
        battery_capacity_kwh=10.0, battery_max_discharge_kw=5.0
    )
    coord._read_soc_percent = lambda: wanted + 3.0
    assert coord._floor_hold_needed_now(wanted, False) is True
    coord._read_soc_percent = lambda: wanted + 4.5
    assert coord._floor_hold_needed_now(wanted, False) is False
    coord.config = SimpleNamespace(
        battery_capacity_kwh=10.0, battery_max_discharge_kw=0.5
    )
    coord._read_soc_percent = lambda: wanted + 3.0
    assert coord._floor_hold_needed_now(wanted, False) is False


# --- floor_hold diagnostics block and the within-margin counter (#2540) -----

_HOLD_KEYS = {
    "armed",
    "threshold_percent",
    "floor_percent",
    "last_write_at",
    "last_reason",
    "soc_within_margin_without_hold",
    "soc_within_margin_without_hold_active",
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


def test_the_report_of_a_fresh_coordinator_is_empty_and_serialisable() -> None:
    import json

    from custom_components.alpha_ems_manager.coordinator import AlphaEmsCoordinator

    coord = object.__new__(AlphaEmsCoordinator)
    coord._floor_hold = None
    coord._floor_enforcement = None
    coord._floor_hold_percent = lambda: None
    coord.config = SimpleNamespace()
    report = coord.floor_hold_report()
    assert set(report) == _HOLD_KEYS
    assert report == {
        "armed": False,
        "threshold_percent": None,
        "floor_percent": None,
        "last_write_at": None,
        "last_reason": None,
        "soc_within_margin_without_hold": 0,
        "soc_within_margin_without_hold_active": False,
    }
    assert json.loads(json.dumps(report)) == report


@pytest.mark.parametrize(("decision", "floor"), _REPORT_STATES)
async def test_report_shows_the_write_floor_not_the_policy_floor(
    hass: HomeAssistant, decision, floor
) -> None:
    import json

    coord = _report_coordinator(hass, decision, 99.0)
    report = coord.floor_hold_report()
    assert set(report) == _HOLD_KEYS
    assert report["floor_percent"] == coord._floor_hold_percent() == floor
    assert report["floor_percent"] != 15  # never effective_min_soc_percent
    margin = coord._floor_hold_margin_percent()
    assert report["threshold_percent"] == floor + margin
    assert json.loads(json.dumps(report)) == report


@pytest.mark.parametrize(("decision", "floor"), _REPORT_STATES)
async def test_counter_counts_within_margin_ticks_without_a_hold(
    hass: HomeAssistant, decision, floor
) -> None:
    coord = _report_coordinator(hass, decision, float(floor + 2))
    coord.control_mode = const.CONTROL_MODE_TRIAL  # nothing is written
    for tick in (1, 2):
        await coord._async_enforce_floor_hold(NOW, _own_snapshot(hass))
        report = coord.floor_hold_report()
        assert report["soc_within_margin_without_hold"] == tick
        assert report["soc_within_margin_without_hold_active"] is True
        assert report["armed"] is False
        assert report["last_reason"] == const.FLOOR_ENFORCE_NOT_LIVE
    # Above the threshold: no count, the flag clears.
    coord._read_soc_percent = lambda: floor + coord._floor_hold_margin_percent() + 1
    await coord._async_enforce_floor_hold(NOW, _own_snapshot(hass))
    report = coord.floor_hold_report()
    assert report["soc_within_margin_without_hold"] == 2
    assert report["soc_within_margin_without_hold_active"] is False


@pytest.mark.parametrize(("decision", "floor"), _REPORT_STATES)
async def test_counter_ignores_an_armed_hold_and_unknown_soc(
    hass: HomeAssistant, decision, floor
) -> None:
    coord = _report_coordinator(hass, decision, float(floor))
    # The live tick writes the hold: armed, so it does not count.
    result = await coord._async_enforce_floor_hold(NOW, _own_snapshot(hass))
    assert result == const.FLOOR_ENFORCE_WRITTEN
    report = coord.floor_hold_report()
    assert report["armed"] is True
    assert report["last_write_at"] == NOW.isoformat()
    assert report["last_reason"] == const.FLOOR_ENFORCE_WRITTEN
    assert report["soc_within_margin_without_hold"] == 0
    assert report["soc_within_margin_without_hold_active"] is False
    # Unknown SoC never counts.
    coord._floor_hold = None
    coord._read_soc_percent = lambda: None
    await coord._async_enforce_floor_hold(NOW, _own_snapshot(hass))
    assert coord.floor_hold_report()["soc_within_margin_without_hold"] == 0


async def test_counter_ignores_an_unknown_floor(hass: HomeAssistant) -> None:
    coord = _report_coordinator(hass, None, 12.0)
    coord._floor_hold_percent = lambda: None
    coord.control_mode = const.CONTROL_MODE_TRIAL
    await coord._async_enforce_floor_hold(NOW, _own_snapshot(hass))
    report = coord.floor_hold_report()
    assert report["floor_percent"] is None
    assert report["threshold_percent"] is None
    assert report["soc_within_margin_without_hold"] == 0


# --- unknown LP command within the re-arm margin (#2542) --------------------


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


@pytest.mark.parametrize(("decision", "floor"), _REPORT_STATES)
async def test_unknown_command_within_margin_writes_a_zero_hold(
    hass: HomeAssistant, decision, floor
) -> None:
    fake, coord = _lp_unknown(hass, decision, 0.0)
    coord._read_soc_percent = lambda: floor + coord._floor_hold_margin_percent() - 0.5
    result = await coord._async_enforce_floor_hold(NOW, _own_snapshot(hass))
    assert result == const.FLOOR_ENFORCE_WRITTEN
    registers = fake.read_back()
    # A 0 kW dispatch: the battery neither discharges nor charges.
    assert registers[DISPATCH_POWER] == 0.0
    assert fake.inverter_mode() == "dispatch"
    assert registers[DISPATCH_CUTOFF_SOC] == float(floor)
    assert registers[DISPATCH_CUTOFF_SOC] >= coord._discharge_cutoff_readback()
    # Only the volatile dispatch entities are written: the owner's persistent
    # inverter cutoff is neither written nor changed (lesson 76723d24).
    written = {entity for entity, _ in fake.write_log}
    assert written
    assert written <= _DISPATCH_ENTITIES
    assert fake.inverter_cutoff == READBACK
    assert coord._floor_hold[0] == floor


@pytest.mark.parametrize(("decision", "floor"), _REPORT_STATES)
async def test_unknown_command_above_the_margin_writes_nothing(
    hass: HomeAssistant, decision, floor
) -> None:
    fake, coord = _lp_unknown(hass, decision, 0.0)
    coord._read_soc_percent = lambda: floor + coord._floor_hold_margin_percent() + 0.5
    writes = fake.total_writes
    result = await coord._async_enforce_floor_hold(NOW, _own_snapshot(hass))
    assert result == "above_floor"
    assert fake.total_writes == writes
    assert coord._floor_hold is None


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


@pytest.mark.parametrize("kw", [0.0, None], ids=["known-0kw", "unknown"])
@pytest.mark.parametrize(("configured", "reserve", "wanted"), _SOC_RESERVE)
async def test_soc_crosses_threshold_mid_quarter_with_idle_control_arms_hold_before_floor_plus_half(  # noqa: E501
    hass: HomeAssistant, monkeypatch, configured, reserve, wanted, kw
) -> None:
    fake, coord, unsub = _soc_coordinator(hass, monkeypatch, configured, reserve, kw=kw)
    floor = coord._floor_hold_percent()
    margin = coord._floor_hold_margin_percent()
    assert margin == 4.0
    _set_soc(hass, floor + margin + 0.4)
    await hass.async_block_till_done()
    assert coord._floor_hold is None
    assert fake.total_writes == 0
    # The crossing lands between two ticks: only the event arms the hold.
    _set_soc(hass, floor + margin - 0.4)
    await hass.async_block_till_done()
    unsub()
    registers = fake.read_back()
    assert coord._floor_hold is not None
    assert coord._floor_enforcement[0] == const.FLOOR_ENFORCE_WRITTEN
    assert registers[DISPATCH_POWER] == 0.0
    assert registers[DISPATCH_CUTOFF_SOC] == float(floor)


@pytest.mark.parametrize("kw", [3.0, -3.0])
@pytest.mark.parametrize(("configured", "reserve", "wanted"), _SOC_RESERVE)
async def test_soc_event_with_a_planned_charge_inside_the_margin_writes_nothing(
    hass: HomeAssistant, monkeypatch, configured, reserve, wanted, kw
) -> None:
    fake, coord, unsub = _soc_coordinator(hass, monkeypatch, configured, reserve, kw=kw)
    floor = coord._floor_hold_percent()
    _set_soc(hass, floor + 2.0)
    await hass.async_block_till_done()
    assert coord._floor_enforcement[0] == "above_floor"
    assert coord._floor_hold is None
    assert fake.total_writes == 0
    # At the bare floor the hold is still written (#2113).
    _set_soc(hass, floor)
    await hass.async_block_till_done()
    unsub()
    assert coord._floor_hold is not None


@pytest.mark.parametrize("case", ["own", "foreign", "run"])
async def test_soc_event_blocked_by_own_dispatch_foreign_or_run(
    hass: HomeAssistant, monkeypatch, case
) -> None:
    import dataclasses

    from custom_components.alpha_ems_manager import coordinator as coord_mod

    fake, coord, unsub = _soc_coordinator(hass, monkeypatch, 20, None, kw=0.0)
    base = coord_mod.read_snapshot(hass)
    if case == "own":
        snap = dataclasses.replace(base, dispatch_active=True, dispatch_setpoint_kw=3.0)
    elif case == "foreign":
        snap = dataclasses.replace(base, dispatch_active=True)
        coord._ownership_now = lambda snapshot, now: const.OWNERSHIP_FOREIGN
    else:
        snap = base
        coord._run_owns_battery = lambda now, snapshot: True
    monkeypatch.setattr(coord_mod, "read_snapshot", lambda h, options=None: snap)
    writes = fake.total_writes
    _set_soc(hass, 21.0)
    await hass.async_block_till_done()
    unsub()
    assert coord._floor_hold is None
    assert fake.total_writes == writes


async def test_soc_sweep_through_the_band_writes_once_per_direction(
    hass: HomeAssistant, monkeypatch
) -> None:
    fake, coord, unsub = _soc_coordinator(hass, monkeypatch, 20, None, kw=0.0)
    down = [30.0, 26.0, 24.0, 23.0, 22.0, 21.0]
    for soc in down:
        _set_soc(hass, soc)
        await hass.async_block_till_done()
    down_writes = fake.total_writes
    assert coord._floor_hold is not None
    assert down_writes > 0
    # Back up: events with a hold in memory start nothing, so no second write.
    for soc in reversed(down):
        _set_soc(hass, soc + 0.5)
        await hass.async_block_till_done()
    unsub()
    assert fake.total_writes == down_writes
    # The release margins are unchanged.
    assert floor_hold_needed(
        soc_percent=24.5, floor_percent=20, holding=True, rearm_margin_percent=4.0
    )
    assert not floor_hold_needed(
        soc_percent=25.5, floor_percent=20, holding=True, rearm_margin_percent=4.0
    )


@pytest.mark.parametrize(("configured", "reserve", "wanted"), _SOC_RESERVE)
async def test_soc_triggered_hold_never_writes_below_readback_or_the_cutoff_number(
    hass: HomeAssistant, monkeypatch, configured, reserve, wanted
) -> None:
    fake, coord, unsub = _soc_coordinator(hass, monkeypatch, configured, reserve)
    _set_soc(hass, wanted + 1.0)
    await hass.async_block_till_done()
    unsub()
    registers = fake.read_back()
    assert registers[DISPATCH_CUTOFF_SOC] >= coord._discharge_cutoff_readback()
    written = {entity for entity, _ in fake.write_log}
    assert written
    assert written <= _DISPATCH_ENTITIES
    assert fake.inverter_cutoff == READBACK


@pytest.mark.parametrize("state", ["unknown", "unavailable"])
async def test_soc_event_above_the_threshold_or_with_lock_held_does_nothing(
    hass: HomeAssistant, monkeypatch, state
) -> None:
    fake, coord, unsub = _soc_coordinator(hass, monkeypatch, 20, None, kw=0.0)
    calls = []
    monkeypatch.setattr(
        coord, "_async_soc_evaluation", lambda now: calls.append(now) or _noop()
    )
    _set_soc(hass, 24.5)  # above floor 20 + margin 4
    hass.states.async_set(SOC_ENTITY, state, _SOC_UNIT)
    await hass.async_block_till_done()
    assert calls == []
    await coord._execution_lock.acquire()
    try:
        _set_soc(hass, 21.0)  # inside the band, lock held: skipped, not queued
        await hass.async_block_till_done()
    finally:
        coord._execution_lock.release()
    assert calls == []
    assert coord._soc_evaluation_pending is False
    _set_soc(hass, 22.0)
    await hass.async_block_till_done()
    unsub()
    assert len(calls) == 1
    assert fake.total_writes == 0


async def _noop() -> None:
    return None


async def test_pending_soc_evaluation_is_not_doubled(
    hass: HomeAssistant, monkeypatch
) -> None:
    _fake, coord, unsub = _soc_coordinator(hass, monkeypatch, 20, None, kw=0.0)
    calls = []

    async def evaluation(now):
        calls.append(now)

    monkeypatch.setattr(coord, "_async_soc_evaluation", evaluation)
    _set_soc(hass, 22.0)
    _set_soc(hass, 21.5)  # a second event before the first task ran
    await hass.async_block_till_done()
    unsub()
    assert len(calls) == 1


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
