"""An options-update reload of the entry is a warm restart (synthetic data only).

The unload leaves an in-memory token; the next ``_arm_restart`` honours the
marker despite the changed options hash when the token is younger than one
plan cycle. A boot (no token) stays cold, and the plan snapshot stays strict.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from custom_components.alpha_ems_manager import ems_runner
from custom_components.alpha_ems_manager.const import (
    RELOAD_TOKEN_DATA_KEY,
    STEERING_EMS_LP,
)
from custom_components.alpha_ems_manager.ems.planner.restart_marker import (
    build_marker,
    build_plan_snapshot,
    options_hash,
    plan_snapshot_valid,
)
from custom_components.alpha_ems_manager.ems_runtime import shadow

T0 = datetime(2027, 1, 5, 10, 0, 0, tzinfo=UTC)
CYCLE = timedelta(minutes=15)
OLD = options_hash({"a": 1})
NEW = options_hash({"a": 2})
ENTRY = "entry-1"


def _coord(hass_data=None):
    store = SimpleNamespace(
        async_load=AsyncMock(),
        async_load_recovery=AsyncMock(return_value=None),
    )
    coord = SimpleNamespace(
        hass=SimpleNamespace(data={} if hass_data is None else hass_data),
        entry=SimpleNamespace(entry_id=ENTRY, options={"a": 2}),
        ems_live=ems_runner.LiveSelector(),
        _restart_armed=False,
        _restart_release_version="1.0.0",
    )
    return coord, store


async def _arm(coord, store, marker, now, profile=3):
    store.async_load.return_value = marker
    with (
        patch.object(shadow, "_marker_keys", return_value=("1.0.0", NEW, profile)),
        patch(
            "homeassistant.loader.async_get_integration",
            AsyncMock(return_value=SimpleNamespace(version="1.0.0")),
        ),
        patch.object(shadow, "RestartMarkerStore", return_value=store),
    ):
        await shadow._arm_restart(coord, now)
    return coord.ems_live


def _marker(age=timedelta(minutes=1), profile=3, opts=OLD):
    return build_marker(T0 - age, "1.0.0", opts, profile)


def _token(age=timedelta(seconds=30)):
    return {RELOAD_TOKEN_DATA_KEY: {ENTRY: T0 - age}}


async def test_boot_with_changed_options_is_cold():
    """The bug: without a token a changed options hash is cold."""
    coord, store = _coord()
    live = await _arm(coord, store, _marker(), T0)
    assert live.restart_source == "cold"
    assert live.marker_honoured is False


async def test_reload_with_fresh_token_is_warm():
    coord, store = _coord(_token())
    live = await _arm(coord, store, _marker(), T0)
    assert live.restart_source == "marker"
    assert live.marker_honoured is True
    assert live.gate_pending is True  # the first-action gate is still armed


async def test_token_is_consumed_once():
    data = _token()
    coord, store = _coord(data)
    await _arm(coord, store, _marker(), T0)
    assert ENTRY not in data[RELOAD_TOKEN_DATA_KEY]
    coord2, store2 = _coord(data)
    live = await _arm(coord2, store2, _marker(), T0)
    assert live.restart_source == "cold"


@pytest.mark.parametrize(
    ("token_age", "marker", "profile"),
    [
        pytest.param(CYCLE + timedelta(seconds=1), _marker(), 3, id="stale-token"),
        pytest.param(timedelta(seconds=5), _marker(CYCLE * 2), 3, id="stale-marker"),
        pytest.param(timedelta(seconds=5), _marker(profile=2), 3, id="profile"),
        pytest.param(timedelta(seconds=5), None, 3, id="missing-marker"),
        pytest.param(-timedelta(seconds=5), _marker(), 3, id="future-token"),
    ],
)
async def test_other_cases_stay_cold(token_age, marker, profile):
    coord, store = _coord(_token(token_age))
    live = await _arm(coord, store, marker, T0, profile)
    assert live.restart_source == "cold"


@pytest.mark.parametrize(
    ("marker", "profile", "cause"),
    [
        pytest.param(_marker(CYCLE * 2), 3, "marker_expired", id="expired"),
        pytest.param(
            _marker(profile=2), 3, "marker_expired", id="release-key-mismatch"
        ),
        pytest.param(None, 3, "cold_start_no_marker", id="no-marker"),
    ],
)
async def test_steering_gap_cause_comes_through_arm_restart(marker, profile, cause):
    """The real ``_arm_restart`` tells an invalid stored marker from none."""
    coord, store = _coord()
    live = await _arm(coord, store, marker, T0, profile)
    assert live.marker_present is (marker is not None)
    assert live.steering_gap(T0 + timedelta(minutes=5))["cause"] == cause


async def test_plan_snapshot_is_not_restored_after_reload():
    snap = build_plan_snapshot(
        T0 - timedelta(minutes=1), "1.0.0", OLD, 3, T0, T0, [0.1] * 4, [0.0] * 4
    )
    coord, store = _coord(_token())
    live = await _arm(coord, store, snap, T0)
    assert live.restart_source == "marker"
    assert not hasattr(coord, "_restart_plan_snapshot")
    assert not plan_snapshot_valid(snap, T0, "1.0.0", NEW, 3, timedelta(hours=1))


async def test_reload_warm_steers_at_first_cycle_and_gate_still_blocks():
    from .test_ems_live_steering import CHARGING, CONFIRMED, NOW, UNCONFIRMED

    coord, store = _coord(_token())
    live = await _arm(coord, store, _marker(), T0)
    out = live.select(STEERING_EMS_LP, CHARGING, NOW, tariffs=CONFIRMED)
    assert live.source == "lp" and len(out) == 1
    # A failing live guard still blocks the first target after a warm reload.
    coord, store = _coord(_token())
    live = await _arm(coord, store, _marker(), T0)
    live.select(STEERING_EMS_LP, CHARGING, NOW, tariffs=UNCONFIRMED)
    assert live.source != "lp"


async def test_unload_leaves_a_token_and_a_failed_unload_does_not():
    from unittest.mock import MagicMock

    from custom_components import alpha_ems_manager as integ

    for ok in (True, False):
        coordinator = MagicMock()
        coordinator.async_shutdown = AsyncMock()
        coordinator.async_release_financial_reserve = AsyncMock()
        coordinator.async_keep_financial_reserve = AsyncMock()
        coordinator.async_shutdown_store = AsyncMock()
        coordinator.net_return_store = None
        coordinator.price_store = None
        entry = SimpleNamespace(
            entry_id=ENTRY, runtime_data=coordinator, disabled_by=None
        )
        hass = MagicMock()
        hass.data = {}
        hass.config_entries.async_unload_platforms = AsyncMock(return_value=ok)
        hass.config_entries.async_loaded_entries.return_value = [entry]
        with (
            patch.object(integ, "async_unregister_services"),
            patch.object(integ, "clear_owner_issues"),
            patch.object(integ, "clear_health_issues"),
            patch.object(integ, "clear_dashboard_issue"),
            patch.object(integ, "clear_deprecation_issues"),
            patch(
                "custom_components.alpha_ems_manager.ems_runtime.registry_notice."
                "clear_price_supplier_issue"
            ),
            patch(
                "custom_components.alpha_ems_manager.ems_runtime.device_functions."
                "clear_device_function_issues"
            ),
        ):
            assert await integ.async_unload_entry(hass, entry) is ok
        assert (ENTRY in hass.data.get(RELOAD_TOKEN_DATA_KEY, {})) is ok
