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
)

from .test_floor_enforcement_own_mode import NOW, _coordinator, _fake, _reserve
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
