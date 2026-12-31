"""A released financial raise ends at the emergency level, never at the 10 % floor.

Hotfix 81.2. N2: on unload, at startup and on the failure paths the level a
financial raise is released to is the resolved emergency reserve, else the
persisted last resolved level, else the season default. N3: the financial level
is never above the SoC rounded down. The real unload hook and the real
coordinator step are used. Synthetic data only.
"""

from __future__ import annotations

import dataclasses
import time
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from homeassistant.config_entries import ConfigEntryDisabler

from custom_components.alpha_ems_manager import alphaess_device as device
from custom_components.alpha_ems_manager import coordinator as coord_mod
from custom_components.alpha_ems_manager.backup_reserve import BackupReserveWriter
from custom_components.alpha_ems_manager.coordinator import _restore_backup_reserve
from tests.test_managed_reserve_floor_loop import _Hub

REG = device.BACKUP_RESERVE_WRITE_REGISTER
WINTER = datetime(2027, 1, 5, 10, 0, tzinfo=UTC)
SUMMER = datetime(2027, 7, 5, 10, 0, tzinfo=UTC)
LIVE_SOC: dict[str, float] = {}


def _raise(level: float, soc: float | None = None, seconds: float = 3600.0):
    return lambda now: {
        "financial_target": level,
        "financial_until": time.monotonic() + seconds,
        "soc_pct": level if soc is None else soc,
    }


def _wire(entry, hub: _Hub, monkeypatch, *, resolved: float | None, when=WINTER):
    """Put a hub-backed writer into the real coordinator; resolved in percent."""
    coord = entry.runtime_data
    coord.config = dataclasses.replace(
        coord.config, probe_hub="hub", managed_backup_reserve=True
    )
    coord.backup_reserve = BackupReserveWriter(
        read=hub.read, write=hub.write, settle_s=0
    )
    coord.emergency_reserve = (
        None
        if resolved is None
        else SimpleNamespace(
            enabled=True,
            current_reserve_frac=resolved / 100.0,
            risk=SimpleNamespace(level=1, reason_code="season"),
        )
    )
    coord._outage_gate_open = lambda: False
    # #5361 caps a raise at the live SoC at dispatch (the fixture battery sits at
    # 55 %). The scenarios here state their SoC in the handover, so the live read
    # follows ``LIVE_SOC`` (default: full, so the cap does not bite).
    LIVE_SOC.clear()
    LIVE_SOC["pct"] = 100.0
    coord._read_soc_percent = lambda: LIVE_SOC["pct"]
    monkeypatch.setattr(coord_mod.dt_util, "now", lambda *a, **k: when)
    return coord


async def _disable(hass, entry) -> None:
    """Only a disabled entry releases the raise on unload: use the real core call."""
    await hass.config_entries.async_set_disabled_by(
        entry.entry_id, ConfigEntryDisabler.USER
    )


async def _step(coord, when=WINTER):
    await coord._async_backup_reserve_step(when)


async def test_unload_with_a_raise_writes_the_resolved_emergency_level(
    hass, setup_integration, monkeypatch
) -> None:
    hub = _Hub(81)
    coord = _wire(setup_integration, hub, monkeypatch, resolved=40.0)
    coord._financial_reserve_handover = _raise(81.0)
    await _step(coord)
    assert coord.backup_reserve.financial_active
    await _disable(hass, setup_integration)
    assert hub.writes == [(REG, 40)]


async def test_unload_without_a_resolved_level_uses_the_persisted_one(
    hass, setup_integration, monkeypatch
) -> None:
    hub = _Hub(81)
    coord = _wire(setup_integration, hub, monkeypatch, resolved=55.0)
    coord._financial_reserve_handover = _raise(81.0)
    await _step(coord)
    # A restart: the writer is rebuilt from the stored section; nothing resolved.
    stored = coord.backup_reserve.to_dict()
    coord.backup_reserve = BackupReserveWriter(
        read=hub.read, write=hub.write, settle_s=0
    )
    coord.runtime_store.set_section("backup_reserve", stored)
    _restore_backup_reserve(coord)
    coord.emergency_reserve = None
    await _disable(hass, setup_integration)
    assert hub.writes[-1] == (REG, 55)


@pytest.mark.parametrize(("when", "level"), [(WINTER, 40), (SUMMER, 30)])
async def test_unload_without_any_known_level_uses_the_season_default(
    hass, setup_integration, monkeypatch, when, level
) -> None:
    hub = _Hub(81)
    coord = _wire(setup_integration, hub, monkeypatch, resolved=None, when=when)
    coord.backup_reserve._fin_raised = True  # a raise restored from storage
    await _disable(hass, setup_integration)
    assert hub.writes == [(REG, level)]


async def test_startup_with_an_expired_stored_raise_writes_the_resolved_level(
    setup_integration, monkeypatch
) -> None:
    hub = _Hub(81)
    coord = _wire(setup_integration, hub, monkeypatch, resolved=None)
    coord.runtime_store.set_section(
        "backup_reserve",
        {
            "day": "2027-01-05",
            "financial_target": 81.0,
            "financial_until": "2027-01-04T10:00:00+00:00",  # long past
            "last_emergency": 40,
        },
    )
    _restore_backup_reserve(coord)
    await _step(coord)  # first round: the emergency reserve is not resolved yet
    assert hub.writes == [(REG, 40)]


async def test_a_failing_handover_with_nothing_resolved_never_writes_10(
    setup_integration, monkeypatch
) -> None:
    hub = _Hub(81)
    coord = _wire(setup_integration, hub, monkeypatch, resolved=40.0)
    coord._financial_reserve_handover = _raise(81.0)
    await _step(coord)
    coord.emergency_reserve = None  # the resolver fails in the same round

    def boom(now):
        raise RuntimeError("planning failed")

    coord._financial_reserve_handover = boom
    await _step(coord)
    assert hub.writes == [(REG, 40)]


async def test_the_financial_level_is_the_soc_rounded_down(
    setup_integration, monkeypatch
) -> None:
    hub = _Hub(40)
    coord = _wire(setup_integration, hub, monkeypatch, resolved=40.0)
    coord._financial_reserve_handover = _raise(98.0, soc=97.6)
    LIVE_SOC["pct"] = 97.6
    await _step(coord)
    assert hub.writes == [(REG, 97)]


async def test_a_held_level_follows_the_soc_down_never_above_it(
    setup_integration, monkeypatch
) -> None:
    hub = _Hub(40)
    coord = _wire(setup_integration, hub, monkeypatch, resolved=40.0)
    coord._financial_reserve_handover = _raise(98.0, soc=98.4)
    LIVE_SOC["pct"] = 98.4
    await _step(coord)
    coord._financial_reserve_handover = _raise(98.0, soc=97.6)
    LIVE_SOC["pct"] = 97.6
    await _step(coord)
    assert hub.writes[0][1] == 98
    assert all(level <= 98 for _, level in hub.writes)
    assert coord.backup_reserve.target_pct == 97


async def test_a_soc_below_the_emergency_level_gives_no_raise(
    setup_integration, monkeypatch
) -> None:
    hub = _Hub(40)
    coord = _wire(setup_integration, hub, monkeypatch, resolved=40.0)
    coord._financial_reserve_handover = _raise(98.0, soc=39.6)
    await _step(coord)
    assert hub.writes == []
    assert coord.backup_reserve.target_pct == 40
