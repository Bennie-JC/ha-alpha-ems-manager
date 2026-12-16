"""No dispatch write carries a cutoff below the read-back inverter cutoff.

Synthetic values only. The inverter's own discharge cutoff is published by the
fake; the floor hold, its verify, the renewal and the stop cleanup must use
``max(plan floor, read-back)`` and, with no read-back, write no cutoff at all.
"""

from __future__ import annotations

from datetime import timedelta

import pytest
from homeassistant.core import HomeAssistant

from custom_components.alpha_ems_manager import const
from custom_components.alpha_ems_manager.alphaess_device import (
    DISPATCH_CUTOFF_SOC,
    DISPATCH_ENABLE,
    NUMBER_DISCHARGE_CUTOFF_SOC,
    plan_dispatch_cleanup,
    plan_dispatch_stop,
)
from custom_components.alpha_ems_manager.ems.emergency_reserve.enforcement_status import (  # noqa: E501
    BLOCK_READBACK_MISMATCH,
)

from .test_floor_enforcement_own_mode import (
    _STATES,
    NOW,
    _coordinator,
    _fake,
    _reserve,
    _snapshot,
)


def _cutoff_values(steps) -> list[float]:
    return [s.value for s in steps if s.entity_id == DISPATCH_CUTOFF_SOC]


def _recording(coord, *, apply: bool = True):
    sent: list = []
    inner = coord._async_send_locked

    async def send(steps, *, now, verify):
        sent.append(tuple(steps))
        if not apply:
            return True
        return await inner(steps, now=now, verify=verify)

    coord._async_send_locked = send
    return sent


@pytest.mark.parametrize(("reserve", "floor"), _STATES)
@pytest.mark.parametrize("readback", [5.0, 20.0, 40.0])
async def test_hold_writes_max_of_floor_and_readback(
    hass: HomeAssistant, reserve, floor, readback
) -> None:
    fake = _fake(hass)
    fake.inverter_cutoff = readback
    fake.publish_inverter_cutoff()
    coord = _coordinator(hass, reserve)
    sent = _recording(coord)
    result = await coord._async_enforce_floor_hold(NOW, _snapshot(hass))
    assert result == const.FLOOR_ENFORCE_WRITTEN
    expected = max(float(floor), readback)
    assert _cutoff_values(sent[0]) == [expected]
    assert fake.read_back()[DISPATCH_CUTOFF_SOC] == expected
    assert coord._floor_hold == (int(expected), NOW)


@pytest.mark.parametrize(("reserve", "floor"), _STATES)
@pytest.mark.parametrize(
    ("state", "unit"),
    [
        (None, "%"),
        ("unavailable", "%"),
        ("unknown", "%"),
        ("abc", "%"),
        ("20", "kWh"),
    ],
    ids=["missing", "unavailable", "unknown", "non-numeric", "wrong-unit"],
)
async def test_no_readback_writes_no_hold(
    hass: HomeAssistant, reserve, floor, state, unit
) -> None:
    fake = _fake(hass)
    if state is None:
        hass.states.async_remove(NUMBER_DISCHARGE_CUTOFF_SOC)
    else:
        hass.states.async_set(
            NUMBER_DISCHARGE_CUTOFF_SOC, state, {"unit_of_measurement": unit}
        )
    coord = _coordinator(hass, reserve)
    sent = _recording(coord)
    result = await coord._async_enforce_floor_hold(NOW, _snapshot(hass))
    assert result == const.FLOOR_ENFORCE_NO_READBACK
    assert sent == []
    assert coord._floor_hold is None
    assert fake.write_counts[DISPATCH_CUTOFF_SOC] == 0


async def test_no_plan_floor_still_reports_no_floor(hass: HomeAssistant) -> None:
    fake = _fake(hass)
    fake.inverter_cutoff = None
    fake.publish_inverter_cutoff()
    coord = _coordinator(hass, _reserve(2, None))
    result = await coord._async_enforce_floor_hold(NOW, _snapshot(hass))
    assert result == const.FLOOR_ENFORCE_NO_FLOOR


@pytest.mark.parametrize("readback", [None, 8.0, 12.5])
def test_cleanup_never_emits_a_cutoff_below_the_readback(readback) -> None:
    steps = plan_dispatch_cleanup(readback)
    values = _cutoff_values(steps)
    if readback is None:
        assert values == []
    else:
        assert values == [readback]
    assert all(v >= (readback or 0) for v in values)
    # The other steps are unchanged.
    assert len(steps) == (4 if readback is None else 5)


@pytest.mark.parametrize("readback", [None, 14.0])
async def test_stop_and_renewal_cleanup_carry_no_low_cutoff(
    hass: HomeAssistant, readback
) -> None:
    fake = _fake(hass)
    fake.inverter_cutoff = readback
    fake.publish_inverter_cutoff()
    # No plan: no floor applies, so the renewal runs the stop and the cleanup.
    coord = _coordinator(hass, _reserve(2, None))
    coord._floor_hold = (11, NOW - timedelta(hours=1))
    coord._send_failure = None
    sent = _recording(coord, apply=False)
    snapshot = _snapshot(hass)
    await coord._async_renew_floor_hold(NOW, snapshot)
    cutoffs = [v for steps in sent for v in _cutoff_values(steps)]
    if readback is None:
        # Pending read-back: the renewal is skipped, the hold record unchanged.
        assert cutoffs == []
        assert coord._floor_hold == (11, NOW - timedelta(hours=1))
        assert coord._control_events[0]["state"] == "no_readback"
        assert coord._control_events[0]["branch"] == "restored_hold"
    else:
        assert cutoffs == [readback]
        assert coord._floor_hold is None


async def test_verify_matches_the_written_cutoff(hass: HomeAssistant) -> None:
    fake = _fake(hass)
    fake.inverter_cutoff = 20.0
    fake.publish_inverter_cutoff()
    coord = _coordinator(hass, _reserve(10, None))
    result = await coord._async_enforce_floor_hold(NOW, _snapshot(hass))
    assert result == const.FLOOR_ENFORCE_WRITTEN
    assert coord._staged_write_landed(const.EXECUTION_VERIFY_FLOOR_HOLD, ()) is True


async def test_verify_fails_on_a_mismatch(hass: HomeAssistant) -> None:
    fake = _fake(hass)
    fake.inverter_cutoff = 20.0
    fake.publish_inverter_cutoff()
    coord = _coordinator(hass, _reserve(10, None))
    await coord._async_enforce_floor_hold(NOW, _snapshot(hass))
    fake.write(DISPATCH_CUTOFF_SOC, 15.0)
    assert coord._staged_write_landed(const.EXECUTION_VERIFY_FLOOR_HOLD, ()) is False
    assert coord._send_failure == BLOCK_READBACK_MISMATCH


async def test_verify_fails_when_the_readback_is_lost(hass: HomeAssistant) -> None:
    fake = _fake(hass)
    fake.inverter_cutoff = 20.0
    fake.publish_inverter_cutoff()
    coord = _coordinator(hass, _reserve(10, None))
    await coord._async_enforce_floor_hold(NOW, _snapshot(hass))
    fake.inverter_cutoff = None
    fake.publish_inverter_cutoff()
    assert coord._staged_write_landed(const.EXECUTION_VERIFY_FLOOR_HOLD, ()) is False


def test_the_stop_plan_writes_only_the_enable_switch() -> None:
    assert [s.entity_id for s in plan_dispatch_stop()] == [DISPATCH_ENABLE]


@pytest.fixture(autouse=True)
def _soc_unknown(monkeypatch):
    """These tests pin the hold's floor and writes, not the release margins.

    An unreadable SoC keeps the protection (the hold is never dropped blind);
    the release and re-arm margins are pinned in test_floor_hold_release_above_floor.
    """
    from custom_components.alpha_ems_manager.coordinator import AlphaEmsCoordinator

    monkeypatch.setattr(AlphaEmsCoordinator, "_read_soc_percent", lambda self: None)
