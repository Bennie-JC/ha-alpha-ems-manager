"""A start is deferred, not refused, on a stale read-back after an own reserve write.

Synthetic values only. Driven through the real refresh (same rig as
``test_start_refusal_reasons``); the writer ledger and the read-back are faked.
Time: ``time.monotonic`` as seen by the coordinator is a fixed fake clock.
"""

from __future__ import annotations

import time
from types import SimpleNamespace

import pytest

from custom_components.alpha_ems_manager import const
from custom_components.alpha_ems_manager import coordinator as coord_mod
from custom_components.alpha_ems_manager.alphaess_device import DISPATCH_ENABLE
from tests.tariff_fixtures import confirmed_tariffs  # noqa: F401

from .test_beta24_live_charge import LiveSurface
from .test_safe_dispatch_cutoff_paths import _cutoffs
from .test_start_refusal_reasons import _reasons, _step_at_start

pytestmark = pytest.mark.usefixtures("control_surface", "confirmed_tariffs")

T0 = 10_000.0


class _Clock:
    """Stand-in for the coordinator's ``time`` module with a fixed ``monotonic``."""

    def __init__(self, now: float) -> None:
        self.now = now

    def monotonic(self) -> float:
        return self.now

    def __getattr__(self, name):
        return getattr(time, name)


def _freeze(monkeypatch, now: float) -> _Clock:
    clock = _Clock(now)
    monkeypatch.setattr(coord_mod, "time", clock)
    return clock


#: The rig dispatches with a cutoff of 100 %, so a stale read-back is above it.
STALE = 101


@pytest.fixture
def live_surface(hass, control_surface) -> LiveSurface:
    return LiveSurface(hass)


def _scene(*, last_at, last_level=40, readback=STALE, now=T0 + 6.0):
    state = {"readback": readback}

    def patch(coord, monkeypatch):
        own = None if last_at is None or last_level is None else (last_at, last_level)
        monkeypatch.setattr(coord, "_own_reserve_write", lambda: own)
        monkeypatch.setattr(
            coord, "_discharge_cutoff_readback", lambda: state["readback"]
        )
        _freeze(monkeypatch, now)

    return patch, state


def _gaps(coord):
    return [r for r in coord.dispatch_gap_report if r.get("kind") == "start_refused"]


async def test_stale_readback_defers_the_start(
    hass, config_data, source_entities, frank, live_surface, monkeypatch
) -> None:
    """AC-1, AC-2, AC-7."""
    patch, _ = _scene(last_at=T0)
    coord, seen = await _step_at_start(
        hass, config_data, frank, live_surface, monkeypatch, patch
    )
    states = [e["state"] for e in coord._control_events if e.get("branch") == "start"]
    assert const.START_PENDING_RESERVE_READBACK in states
    assert _reasons(coord) == [None]
    assert "cutoff_below_inverter" not in states
    assert _gaps(coord) == []
    assert DISPATCH_ENABLE not in [c.get("entity_id") for c in seen]
    assert _cutoffs(seen) == []
    assert coord._start_readback_retry is True
    report = coord.reserve_readback_report
    assert report["pending"] is True
    assert report["written_level"] == 40
    assert report["readback"] == STALE
    assert report["since"] is not None
    assert report["delay_seconds"] is None


async def test_settled_readback_arms_with_delay_recorded(
    hass, config_data, source_entities, frank, live_surface, monkeypatch
) -> None:
    """AC-3 (the evaluation after the retry arms) and AC-7 (delay_seconds).

    The deferred episode of the first evaluation is seeded, then the read-back has
    caught up (40) and the start proceeds with the dispatch cutoff.
    """
    scene, _ = _scene(last_at=T0, readback=40, now=T0 + 66.0)

    def patch(coord, monkeypatch):
        scene(coord, monkeypatch)
        coord._reserve_readback_episode = {
            "since": "2026-08-19T08:00:00+00:00",
            "since_monotonic": T0,
            "written_level": 40,
            "readback": STALE,
            "delay_seconds": None,
        }

    coord, seen = await _step_at_start(
        hass, config_data, frank, live_surface, monkeypatch, patch
    )
    assert DISPATCH_ENABLE in [c.get("entity_id") for c in seen]
    assert _gaps(coord) == []
    assert coord._start_readback_retry is False
    report = coord.reserve_readback_report
    assert report["delay_seconds"] == 66.0
    assert report["pending"] is False


@pytest.mark.parametrize(
    "case",
    [
        {"last_at": T0 - 100.0},  # older than 60 s (AC-4)
        {"last_at": None},  # restart without a stored age (AC-5)
        {"last_at": T0 + 500.0},  # negative age
        {"last_at": T0, "last_level": None},
        {"last_at": T0, "now": T0 + 60.0},  # exactly at the cap
    ],
    ids=["expired", "no_write", "negative_age", "no_level", "at_cap"],
)
async def test_strict_refusal_outside_the_pending_window(
    hass, config_data, source_entities, frank, live_surface, monkeypatch, case
) -> None:
    """AC-4, AC-5, AC-6."""
    patch, _ = _scene(**case)
    coord, seen = await _step_at_start(
        hass, config_data, frank, live_surface, monkeypatch, patch
    )
    assert _reasons(coord) == ["cutoff_below_inverter"]
    assert len(_gaps(coord)) == 1
    assert coord._start_readback_retry is False
    assert DISPATCH_ENABLE not in [c.get("entity_id") for c in seen]
    assert all(c.get("value", 100) >= 10 for c in _cutoffs(seen))


def test_pending_helper_edges(hass, monkeypatch) -> None:
    coord = coord_mod.AlphaEmsCoordinator.__new__(coord_mod.AlphaEmsCoordinator)
    ledger = SimpleNamespace(last_at=T0, last_level=40)
    monkeypatch.setattr(
        coord, "_bind_backup_reserve_writer", lambda: SimpleNamespace(_real=ledger)
    )
    _freeze(monkeypatch, T0 + 5.0)
    for readback, expected in ((STALE, True), (40, False), (None, False)):
        monkeypatch.setattr(coord, "_discharge_cutoff_readback", lambda r=readback: r)
        assert coord._reserve_readback_pending() is expected


def test_tick_schedules_one_refresh_and_clears_the_flag() -> None:
    """AC-3: the 60 s tick runs ``async_refresh`` once; flag False schedules none."""
    coord = coord_mod.AlphaEmsCoordinator.__new__(coord_mod.AlphaEmsCoordinator)
    tasks: list[object] = []
    coord.hass = SimpleNamespace(async_create_task=tasks.append)
    coord.async_refresh = lambda: "refresh"
    coord._start_readback_retry = False
    coord._retry_pending_start()
    assert tasks == []
    coord._start_readback_retry = True
    coord._retry_pending_start()
    coord._retry_pending_start()
    assert tasks == ["refresh"]
    assert coord._start_readback_retry is False


async def test_safety_sample_calls_the_retry(hass, monkeypatch) -> None:
    """The real 60 s tick reaches ``_retry_pending_start``."""
    coord = coord_mod.AlphaEmsCoordinator.__new__(coord_mod.AlphaEmsCoordinator)
    for name in (
        "_sample",
        "_note_boiler_comfort",
        "_arm_mid_sampler",
        "_step_battery_owner",
        "_snapshot_open_integration",
        "_sample_balance",
        "_async_physical_tick",
    ):
        monkeypatch.setattr(coord, name, lambda *a, **k: None)
    monkeypatch.setattr(coord_mod, "record_source_samples", lambda *a, **k: None)
    monkeypatch.setattr(coord_mod, "refresh_restart_marker", lambda *a, **k: None)
    tasks: list[object] = []
    coord.hass = SimpleNamespace(async_create_task=tasks.append)
    coord.async_refresh = lambda: "refresh"
    coord._start_readback_retry = True
    coord._handle_safety_sample(coord_mod.dt_util.utcnow())
    assert "refresh" in tasks
    assert coord._start_readback_retry is False
