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
