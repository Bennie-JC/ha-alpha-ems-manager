"""The 60 s safety tick keeps the restart marker fresh (issue #2225)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from custom_components.alpha_ems_manager.ems.planner.restart_marker import (
    marker_valid,
    options_hash,
)
from custom_components.alpha_ems_manager.ems_runtime import shadow
from custom_components.alpha_ems_manager.ems_runtime.shadow import _refresh_marker

OPTS = options_hash({"a": 1})
KEYS = ("1.0.0", OPTS, 3)
T0 = datetime(2027, 1, 5, 10, 0, 0, tzinfo=UTC)
CYCLE = timedelta(minutes=15)


def _coord(source="lp", gate_pending=False, store=True, snapshot=None, saved_at=None):
    s = None
    if store:
        s = SimpleNamespace(async_save_plan=AsyncMock(), async_save_marker=AsyncMock())
    return SimpleNamespace(
        ems_live=SimpleNamespace(source=source, gate_pending=gate_pending),
        _restart_marker_store=s,
        _restart_plan_snapshot=snapshot,
        _restart_marker_saved_at=saved_at,
    )


@pytest.fixture(autouse=True)
def _keys():
    with (
        patch.object(shadow, "_marker_keys", return_value=KEYS),
        patch.object(shadow, "SOURCE_LP", "lp"),
    ):
        yield


async def test_old_marker_is_restamped_at_the_tick():
    coord = _coord(saved_at=T0 - timedelta(seconds=907))
    await _refresh_marker(coord, T0)
    coord._restart_marker_store.async_save_marker.assert_awaited_once()
    doc = coord._restart_marker_store.async_save_marker.await_args.args[0]
    assert doc["last_ok_at"] == T0.isoformat()
    assert coord._restart_marker_saved_at == T0


async def test_throttled_to_one_write_per_minute():
    coord = _coord()
    await _refresh_marker(coord, T0)
    await _refresh_marker(coord, T0 + timedelta(seconds=59))
    store = coord._restart_marker_store
    assert store.async_save_marker.await_count == 1
    await _refresh_marker(coord, T0 + timedelta(seconds=60))
    assert store.async_save_marker.await_count == 2


@pytest.mark.parametrize(
    "kwargs", [{"source": "fallback"}, {"gate_pending": True}, {"store": False}]
)
async def test_no_write_when_not_steering(kwargs):
    coord = _coord(**kwargs)
    await _refresh_marker(coord, T0)
    store = coord._restart_marker_store
    if store is not None:
        store.async_save_marker.assert_not_awaited()
        store.async_save_plan.assert_not_awaited()
    assert coord._restart_marker_saved_at is None


async def test_lp_lost_mid_quarter_does_not_refresh():
    coord = _coord()
    await _refresh_marker(coord, T0)
    coord.ems_live.source = "fallback"
    await _refresh_marker(coord, T0 + timedelta(minutes=5))
    assert coord._restart_marker_store.async_save_marker.await_count == 1


async def test_keeps_snapshot_and_builds_none():
    snap = {"plan_quarter": "x", "battery": [1]}
    coord = _coord(snapshot=snap)
    with patch.object(shadow, "_plan_snapshot") as ps:
        await _refresh_marker(coord, T0)
    ps.assert_not_called()
    store = coord._restart_marker_store
    store.async_save_marker.assert_not_awaited()
    doc = store.async_save_plan.await_args.args[0]
    assert doc["plan_quarter"] == "x"
    assert doc["last_ok_at"] == T0.isoformat()


async def test_save_error_is_swallowed():
    coord = _coord()
    coord._restart_marker_store.async_save_marker.side_effect = OSError("disk")
    await _refresh_marker(coord, T0)
    assert coord._restart_marker_saved_at is None


async def test_restart_across_quarter_boundary_is_honoured():
    coord = _coord(saved_at=T0 - timedelta(seconds=907))
    tick = datetime(2027, 1, 5, 10, 59, 0, tzinfo=UTC)
    await _refresh_marker(coord, tick)
    doc = coord._restart_marker_store.async_save_marker.await_args.args[0]
    start = datetime(2027, 1, 5, 11, 0, 38, tzinfo=UTC)  # stop 10:59:10
    assert marker_valid(doc, start, *KEYS, CYCLE)
    # A changed options hash or profile version is still a cold start.
    assert not marker_valid(doc, start, "1.0.0", options_hash({"a": 2}), 3, CYCLE)
    assert not marker_valid(doc, start, "1.0.0", OPTS, 4, CYCLE)
    # Only an in-process reload (ignore_options_hash) tolerates a changed hash.
    other = options_hash({"a": 2})
    assert marker_valid(doc, start, "1.0.0", other, 3, CYCLE, ignore_options_hash=True)
    assert not marker_valid(
        doc, start, "1.0.0", other, 4, CYCLE, ignore_options_hash=True
    )
