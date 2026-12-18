"""A blind configured outage source lapses the floor hold (beta.77.1).

Synthetic values. The recording inverter is the one the own-mode tests use; the
release, the renewal and the write path are the coordinator's own code.
"""

from __future__ import annotations

from datetime import timedelta
from unittest.mock import patch

from homeassistant.core import HomeAssistant

from custom_components.alpha_ems_manager import const
from custom_components.alpha_ems_manager import coordinator as coord_mod
from custom_components.alpha_ems_manager.alphaess_device import DISPATCH_CUTOFF_SOC

from .test_floor_enforcement_own_mode import (
    NOW,
    _coordinator,
    _fake,
    _reserve,
    _snapshot,
)

READBACK = 7


def _status(source: str, status: str) -> dict:
    return {
        "state": "normal",
        "grid": {"source": source, "status": status, "unknown": status == "unknown"},
    }


async def _held(hass: HomeAssistant, source: str, status: str):
    fake = _fake(hass)
    coord = _coordinator(hass, _reserve(10, None))
    coord._outage_active = False
    coord.outage_status = _status("phase_voltage", "good")
    assert (
        await coord._async_enforce_floor_hold(NOW, _snapshot(hass))
        == const.FLOOR_ENFORCE_WRITTEN
    )
    assert coord._floor_hold is not None
    coord.outage_status = _status(source, status)
    return fake, coord


async def test_blind_source_releases_the_hold_and_never_renews(
    hass: HomeAssistant,
) -> None:
    fake, coord = await _held(hass, "phase_voltage", "unknown")
    log_before = len(fake.write_log)
    later = NOW + timedelta(minutes=1)
    with patch.object(coord_mod, "read_discharge_cutoff_percent", lambda h: READBACK):
        await coord._async_renew_floor_hold(later, _snapshot(hass))
        assert coord._floor_hold is None
        assert fake.inverter_mode() == "self_consumption"
        after = len(fake.write_log)
        # Stays blind: no renewal, no new hold, no write at all.
        for minute in (2, 3, 10):
            at = NOW + timedelta(minutes=minute)
            await coord._async_renew_floor_hold(at, _snapshot(hass))
            result = await coord._async_enforce_floor_hold(at, _snapshot(hass))
            assert result == const.FLOOR_ENFORCE_OUTAGE
        assert len(fake.write_log) == after
    cutoffs = [v for e, v in fake.write_log[log_before:] if e == DISPATCH_CUTOFF_SOC]
    assert cutoffs == [float(READBACK)]  # the read-back only, never lowered


async def test_blind_source_releases_the_hold_at_enforcement_too(
    hass: HomeAssistant,
) -> None:
    fake, coord = await _held(hass, "work_mode", "unknown")
    with patch.object(coord_mod, "read_discharge_cutoff_percent", lambda h: READBACK):
        result = await coord._async_enforce_floor_hold(
            NOW + timedelta(minutes=1), _snapshot(hass)
        )
    assert result == const.FLOOR_ENFORCE_OUTAGE
    assert coord._floor_hold is None
    assert fake.inverter_mode() == "self_consumption"


async def test_no_source_configured_keeps_the_hold(hass: HomeAssistant) -> None:
    fake, coord = await _held(hass, "none", "unknown")
    sends = coord.sends
    later = NOW + timedelta(minutes=1)
    assert (
        await coord._async_enforce_floor_hold(later, _snapshot(hass))
        == const.FLOOR_ENFORCE_HELD
    )
    await coord._async_renew_floor_hold(later, _snapshot(hass))
    assert coord._floor_hold is not None
    assert fake.inverter_mode() == "dispatch"
    assert coord.sends == sends + 1  # the normal renewal


async def test_source_back_to_good_allows_a_new_hold(hass: HomeAssistant) -> None:
    fake, coord = await _held(hass, "phase_voltage", "unknown")
    with patch.object(coord_mod, "read_discharge_cutoff_percent", lambda h: READBACK):
        await coord._async_renew_floor_hold(NOW + timedelta(minutes=1), _snapshot(hass))
    assert coord._floor_hold is None
    coord.outage_status = _status("phase_voltage", "good")
    result = await coord._async_enforce_floor_hold(
        NOW + timedelta(minutes=2), _snapshot(hass)
    )
    assert result == const.FLOOR_ENFORCE_WRITTEN
    assert coord._floor_hold is not None
    assert fake.inverter_mode() == "dispatch"
