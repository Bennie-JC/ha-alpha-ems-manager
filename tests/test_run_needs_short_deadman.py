"""D-0387: no run without a confirmed short dead-man, and no run in mode 1.

A run (charge/discharge dispatch) is only armed, renewed or kept while the EMS can
establish that the inverter applies the short (at most 180 s) dead-man. While the
helper-native 5/10 minute fallback is active nothing is armed (not even for one
renewal), nothing is renewed and a running run is stopped at once with
``deadman_not_short``. Hold writes keep the fallback values. All data is synthetic.

Per-site tests (each goes red when only its own site is reverted):

* run arm (quarter refresh start branch): ``test_the_run_arm_is_refused_...``
* tick renewal (``_own_run_rearm``): ``test_the_tick_renewal_is_empty_...``
* tick stop: ``test_the_tick_stops_an_owned_run_...``
* quarter refresh hold and sustain: ``test_the_refresh_stops_a_running_run_...``
  with ``[holding]`` and ``[sustaining]``
* mode 1: ``test_dispatch_mode_...`` and ``test_pv_only_charge_is_never_executable``
"""

from __future__ import annotations

from collections import deque
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from custom_components.alpha_ems_manager import coordinator as coord_mod
from custom_components.alpha_ems_manager.alphaess_adapter import read_snapshot
from custom_components.alpha_ems_manager.alphaess_device import (
    DEADMAN_FALLBACK_MINUTES,
    DISPATCH_DEADMAN_MINUTES,
    DISPATCH_DURATION,
    DISPATCH_ENABLE,
    DISPATCH_MODE_SOC_CONTROL,
    dispatch_mode_for_intent,
)
from custom_components.alpha_ems_manager.const import (
    CONTROL_LIVE_DISPATCH_INTENTS,
    CONTROL_MIN_DURATION_MINUTES,
    DEADMAN_SHORT_RETRY,
    EXECUTION_INTENT_GRID_CHARGE,
    EXECUTION_INTENT_NET_EXPORT,
    EXECUTION_INTENT_PV_ONLY_CHARGE,
    EXECUTION_STOP_DEADMAN_NOT_SHORT,
    EXECUTION_STOP_REASON_CLASSES,
    EXECUTION_STOP_REASONS,
    HOLD_REASON_QUARTER_SATISFIED,
    STOP_SCOPE_ABORT,
)
from custom_components.alpha_ems_manager.dispatch import deadman_minutes
from tests.tariff_fixtures import confirmed_tariffs  # noqa: F401

from .beta36_trace import charging_site, publishing, step_clock
from .forecast_helpers import NORMAL as NORMAL_DAY
from .forecast_helpers import history_before, local, seed
from .frank_capture import synthetic_day
from .test_beta24_live_charge import (
    LiveSurface,
    charge_now_price,
    live_coordinator,
    step_once,
)
from .test_beta36_lifecycle import start_the_charge_campaign
from .test_economic_published import allow_trading
from .test_safe_dispatch_cutoff_paths import _force, _record

NOW = datetime(2026, 8, 25, 10, 0, tzinfo=UTC)
COORD = coord_mod.AlphaEmsCoordinator


@pytest.fixture
def live_surface(hass, control_surface) -> LiveSurface:
    return LiveSurface(hass)


def _bare() -> COORD:
    """A coordinator with only the attributes the dead-man helpers read."""
    coordinator = object.__new__(COORD)
    coordinator._deadman_fallback_since = None
    coordinator._deadman_pending = None
    coordinator._deadman_warned = False
    coordinator._deadman_write_times = deque(maxlen=240)
    # _deadman_minutes -> _authority_run_id reads these; __init__ sets both to None.
    coordinator._carried = None
    coordinator._plan = None
    return coordinator


def _mismatch(written_at: datetime) -> SimpleNamespace:
    """A read-back of 300 s where 180 s was written (the helper-native 5 min)."""
    return SimpleNamespace(
        dispatch_time_s=300.0,
        dispatch_timer_finishes_at=written_at + timedelta(seconds=300),
    )


def _applied(written_at: datetime) -> SimpleNamespace:
    return SimpleNamespace(
        dispatch_time_s=180.0,
        dispatch_timer_finishes_at=written_at + timedelta(seconds=180),
    )


# -- the helper and its recovery ----------------------------------------------


def test_confirmed_short_is_true_without_a_fallback_and_false_with_one() -> None:
    coordinator = _bare()
    assert coordinator._deadman_confirmed_short(None, NOW) is True
    coordinator._deadman_fallback_since = NOW
    assert coordinator._deadman_confirmed_short(None, NOW) is False


def test_a_read_back_mismatch_makes_it_unconfirmed() -> None:
    coordinator = _bare()
    written = NOW - timedelta(seconds=60)
    coordinator._deadman_pending = (3.0, written)
    assert coordinator._deadman_confirmed_short(_mismatch(written), NOW) is False
    assert coordinator._deadman_fallback_since == NOW


def test_a_matching_read_back_stays_confirmed() -> None:
    coordinator = _bare()
    written = NOW - timedelta(seconds=60)
    coordinator._deadman_pending = (3.0, written)
    assert coordinator._deadman_confirmed_short(_applied(written), NOW) is True


def test_the_hourly_retry_clears_it_and_the_next_arm_is_the_verification() -> None:
    coordinator = _bare()
    coordinator._deadman_fallback_since = NOW
    later = NOW + DEADMAN_SHORT_RETRY
    assert coordinator._deadman_confirmed_short(None, later) is True
    # The arm writes 180 s and records it as pending ...
    minutes = coordinator._deadman_minutes(None, later, arm=True)
    assert minutes == DISPATCH_DEADMAN_MINUTES[0] == 3.0
    assert coordinator._deadman_pending == (3.0, later)
    coordinator._deadman_write_landed(
        (SimpleNamespace(entity_id=DISPATCH_DURATION, value=3.0),), later
    )
    # ... and its read-back decides: a mismatch falls back again.
    check = later + timedelta(seconds=60)
    assert coordinator._deadman_confirmed_short(_mismatch(later), check) is False
    # A match keeps the run going.
    other = _bare()
    other._deadman_pending = (3.0, later)
    assert other._deadman_confirmed_short(_applied(later), check) is True


def test_hold_writes_keep_the_fallback_values() -> None:
    coordinator = _bare()
    coordinator._deadman_fallback_since = NOW
    assert coordinator._deadman_minutes(None, NOW) in DEADMAN_FALLBACK_MINUTES


def test_every_run_duration_is_at_most_180_seconds_and_never_zero() -> None:
    previous = None
    for _ in range(6):
        minutes = deadman_minutes(previous, fallback=False)
        assert 0 < minutes * 60 <= 180
        previous = minutes


def test_the_reason_is_a_published_abort_reason() -> None:
    assert EXECUTION_STOP_DEADMAN_NOT_SHORT == "deadman_not_short"
    assert EXECUTION_STOP_DEADMAN_NOT_SHORT in EXECUTION_STOP_REASONS
    assert EXECUTION_STOP_DEADMAN_NOT_SHORT in EXECUTION_STOP_REASON_CLASSES["abort"]


# -- mode 1 is never run ------------------------------------------------------


@pytest.mark.parametrize(
    "intent",
    [
        EXECUTION_INTENT_PV_ONLY_CHARGE,
        EXECUTION_INTENT_GRID_CHARGE,
        EXECUTION_INTENT_NET_EXPORT,
        None,
    ],
)
def test_dispatch_mode_is_two_for_every_intent(intent) -> None:
    assert dispatch_mode_for_intent(intent) == DISPATCH_MODE_SOC_CONTROL == 2


@pytest.mark.parametrize("open_", [True, False])
def test_pv_only_charge_is_never_executable(open_) -> None:
    coordinator = _bare()
    coordinator._mode1_open = open_
    intents = coordinator._executable_dispatch_intents()
    assert EXECUTION_INTENT_PV_ONLY_CHARGE not in intents
    assert intents == CONTROL_LIVE_DISPATCH_INTENTS


# -- tick: renewal and stop ---------------------------------------------------


def _owning(coordinator: COORD) -> COORD:
    """Make ``_own_run_rearm``'s preconditions hold for a run of ours."""
    coordinator._coherence = SimpleNamespace(may_rearm_deadman=True)
    coordinator._outage_active = False
    coordinator._owned_run_id = lambda: "run-1"
    coordinator._authority_run_id = lambda: "run-1"
    coordinator._ownership_now = lambda snapshot, now: coord_mod.OWNERSHIP_OWNED
    return coordinator


def _active() -> SimpleNamespace:
    return SimpleNamespace(
        dispatch_active=True, dispatch_duration_minutes=None, dispatch_time_s=180.0
    )


def test_the_tick_renews_with_the_short_pair_when_confirmed() -> None:
    coordinator = _owning(_bare())
    steps = coordinator._own_run_rearm(NOW, _active())
    durations = [s.value for s in steps if s.entity_id == DISPATCH_DURATION]
    assert durations and all(0 < d <= 3.0 for d in durations)


def test_the_tick_renewal_is_empty_while_the_fallback_is_active() -> None:
    coordinator = _owning(_bare())
    coordinator._deadman_fallback_since = NOW
    assert coordinator._own_run_rearm(NOW, _active()) == ()


@pytest.mark.asyncio
async def test_the_tick_stops_an_owned_run_at_once_with_the_reason() -> None:
    coordinator = _bare()
    coordinator._run_owns_battery = lambda now, snapshot: True
    coordinator._async_stop_dispatch = AsyncMock(return_value=True)
    coordinator._deadman_fallback_since = NOW
    snapshot = _active()
    assert await coordinator._async_stop_unconfirmed_deadman(NOW, snapshot) is True
    coordinator._async_stop_dispatch.assert_awaited_once_with(
        NOW, snapshot, EXECUTION_STOP_DEADMAN_NOT_SHORT, scope=STOP_SCOPE_ABORT
    )


@pytest.mark.asyncio
async def test_a_mid_run_read_back_mismatch_stops_the_run() -> None:
    coordinator = _bare()
    coordinator._run_owns_battery = lambda now, snapshot: True
    coordinator._async_stop_dispatch = AsyncMock(return_value=True)
    written = NOW - timedelta(seconds=60)
    coordinator._deadman_pending = (3.0, written)
    assert (
        await coordinator._async_stop_unconfirmed_deadman(NOW, _mismatch(written))
        is True
    )
    assert coordinator._deadman_fallback_since == NOW
    coordinator._async_stop_dispatch.assert_awaited_once()
    assert coordinator._async_stop_dispatch.await_args.args[2] == (
        EXECUTION_STOP_DEADMAN_NOT_SHORT
    )


@pytest.mark.asyncio
async def test_nothing_is_stopped_when_confirmed_or_when_no_run_is_owned() -> None:
    coordinator = _bare()
    coordinator._run_owns_battery = lambda now, snapshot: True
    coordinator._async_stop_dispatch = AsyncMock()
    assert await coordinator._async_stop_unconfirmed_deadman(NOW, _active()) is False
    coordinator._deadman_fallback_since = NOW
    coordinator._run_owns_battery = lambda now, snapshot: False
    assert await coordinator._async_stop_unconfirmed_deadman(NOW, _active()) is False
    coordinator._async_stop_dispatch.assert_not_awaited()


# -- quarter refresh: arm, hold and sustain through the real refresh ------------


def _unconfirmed(monkeypatch) -> None:
    monkeypatch.setattr(COORD, "_deadman_confirmed_short", lambda self, s, n: False)


def _start_refusals(coordinator) -> list[str]:
    return [
        e["refusal"]
        for e in coordinator._control_events
        if e.get("branch") == "start" and e.get("refusal")
    ]


async def test_the_run_arm_is_refused_while_the_fallback_is_active(
    hass, config_data, source_entities, frank, live_surface, monkeypatch
) -> None:
    coordinator = await live_coordinator(hass, config_data)
    seed(coordinator, history_before(NORMAL_DAY))
    frank.publish(
        today=synthetic_day(NORMAL_DAY, price_at=charge_now_price), tomorrow=None
    )
    allow_trading(coordinator, allow_grid_charging=True, allow_battery_export=True)
    publishing(coordinator, monkeypatch)
    charging_site(hass)
    _unconfirmed(monkeypatch)
    seen = _record(hass)
    seen.clear()
    await step_once(hass, coordinator, live_surface, **step_clock(0))
    written = [c.get("entity_id") for c in seen]
    assert DISPATCH_ENABLE not in written
    assert DISPATCH_DURATION not in written
    assert coordinator.store.execution_record is None
    assert EXECUTION_STOP_DEADMAN_NOT_SHORT in _start_refusals(coordinator)


@pytest.mark.parametrize("branch", ["sustaining", "holding"])
async def test_the_refresh_stops_a_running_run_without_a_fallback_write(
    hass, config_data, source_entities, frank, live_surface, monkeypatch, branch
) -> None:
    coordinator = await start_the_charge_campaign(
        hass, config_data, frank, live_surface, monkeypatch
    )
    assert hass.states.get(DISPATCH_ENABLE).state == "on"
    _force(monkeypatch, floor=4, holds=branch == "holding")
    _unconfirmed(monkeypatch)
    seen = _record(hass)
    seen.clear()
    report = await step_once(hass, coordinator, live_surface, **step_clock(0))
    # Stopped at once: the dispatch is off and the only duration written is the
    # cleanup's resting minimum, never a run renewal or a 5/10 minute fallback.
    assert hass.states.get(DISPATCH_ENABLE).state == "off"
    durations = [
        float(c["value"]) for c in seen if c.get("entity_id") == DISPATCH_DURATION
    ]
    assert durations == [float(CONTROL_MIN_DURATION_MINUTES)]
    result = ((report.get("execution") or {}).get("result")) or {}
    assert result.get("stop_reason") == EXECUTION_STOP_DEADMAN_NOT_SHORT


async def test_the_physical_tick_stops_a_running_run_when_unconfirmed(
    hass, config_data, source_entities, frank, live_surface, monkeypatch
) -> None:
    coordinator = await start_the_charge_campaign(
        hass, config_data, frank, live_surface, monkeypatch
    )
    assert hass.states.get(DISPATCH_ENABLE).state == "on"
    _unconfirmed(monkeypatch)
    moment = local(NORMAL_DAY, 10, 46)
    live_surface.at(moment)
    await coordinator._async_physical_tick(moment)
    await hass.async_block_till_done()
    assert hass.states.get(DISPATCH_ENABLE).state == "off"
    assert coordinator.store.execution_record is None


async def test_the_zero_hold_inside_a_run_stops_it_when_unconfirmed(
    hass, config_data, source_entities, frank, live_surface, monkeypatch
) -> None:
    coordinator = await start_the_charge_campaign(
        hass, config_data, frank, live_surface, monkeypatch
    )
    assert hass.states.get(DISPATCH_ENABLE).state == "on"
    _unconfirmed(monkeypatch)
    moment = local(NORMAL_DAY, 10, 46)
    live_surface.at(moment)
    await coordinator._async_hold_at_zero(
        moment, read_snapshot(hass), HOLD_REASON_QUARTER_SATISFIED
    )
    await hass.async_block_till_done()
    assert hass.states.get(DISPATCH_ENABLE).state == "off"


# -- a chosen duration is judged only once its write has landed ----------------


def test_a_read_back_from_before_the_write_is_not_judged() -> None:
    """The restart-cycle flake: the duration was chosen, the write never landed.

    The read-back still shows the helper's resting 0 s, which is not a refusal of
    the 180 s that was never written.
    """
    coordinator = _bare()
    coordinator._deadman_unlanded = False
    assert coordinator._deadman_minutes(None, NOW, arm=True) == 3.0
    assert coordinator._deadman_unlanded is True
    stale = SimpleNamespace(dispatch_time_s=0.0, dispatch_timer_finishes_at=None)
    later = NOW + timedelta(seconds=120)
    assert coordinator._deadman_confirmed_short(stale, later) is True
    assert coordinator._deadman_fallback_since is None


def test_a_contradiction_after_the_write_landed_still_falls_back() -> None:
    coordinator = _bare()
    coordinator._deadman_unlanded = False
    coordinator._deadman_minutes(None, NOW, arm=True)
    coordinator._deadman_write_landed(
        (SimpleNamespace(entity_id=DISPATCH_DURATION, value=3.0),), NOW
    )
    later = NOW + timedelta(seconds=120)
    assert coordinator._deadman_confirmed_short(_mismatch(NOW), later) is False
    assert coordinator._deadman_fallback_since == later


async def test_a_landed_run_arm_makes_the_write_reviewable(
    hass, config_data, source_entities, frank, live_surface, monkeypatch
) -> None:
    coordinator = await start_the_charge_campaign(
        hass, config_data, frank, live_surface, monkeypatch
    )
    assert coordinator._deadman_pending is not None
    assert coordinator._deadman_unlanded is False


def test_a_resting_duration_write_does_not_make_the_short_write_reviewable() -> None:
    """Guard explicitly off (pre-4862): the rest write only leaves it unlanded."""
    coordinator = _bare()
    coordinator.config = SimpleNamespace(deadman_review_after_stop_guard=False)
    coordinator._deadman_unlanded = False
    coordinator._deadman_minutes(None, NOW, arm=True)
    coordinator._deadman_write_landed(
        (SimpleNamespace(entity_id=DISPATCH_DURATION, value=5.0),), NOW
    )
    assert coordinator._deadman_unlanded is True
    stale = SimpleNamespace(dispatch_time_s=300.0, dispatch_timer_finishes_at=None)
    later = NOW + timedelta(seconds=120)
    assert coordinator._deadman_confirmed_short(stale, later) is True
    assert coordinator._deadman_fallback_since is None


def test_a_resting_duration_write_discards_the_short_write_at_the_default() -> None:
    """Default (guard on, #4862): the rest write discards the pending short write."""
    coordinator = _bare()
    coordinator._deadman_unlanded = False
    coordinator._deadman_minutes(None, NOW, arm=True)
    assert coordinator._deadman_pending is not None
    coordinator._deadman_write_landed(
        (SimpleNamespace(entity_id=DISPATCH_DURATION, value=5.0),), NOW
    )
    assert coordinator._deadman_pending is None
    stale = SimpleNamespace(dispatch_time_s=300.0, dispatch_timer_finishes_at=None)
    later = NOW + timedelta(seconds=120)
    assert coordinator._deadman_confirmed_short(stale, later) is True
    assert coordinator._deadman_fallback_since is None


def test_guard_on_a_fresh_short_arm_after_the_rest_write_is_still_reviewed() -> None:
    """No missed real review: a new short write after the stop is judged again."""
    coordinator = _bare()
    coordinator._deadman_unlanded = False
    coordinator._deadman_minutes(None, NOW, arm=True)
    coordinator._deadman_write_landed(
        (SimpleNamespace(entity_id=DISPATCH_DURATION, value=5.0),), NOW
    )
    assert coordinator._deadman_pending is None
    again = NOW + timedelta(seconds=300)
    coordinator._deadman_minutes(None, again, arm=True)
    assert coordinator._deadman_pending is not None
    coordinator._deadman_write_landed(
        (SimpleNamespace(entity_id=DISPATCH_DURATION, value=3.0),), again
    )
    later = again + timedelta(seconds=120)
    assert coordinator._deadman_confirmed_short(_mismatch(again), later) is False
    assert coordinator._deadman_fallback_since == later


def test_object_without_carried_run_reads_as_no_run() -> None:
    """A coordinator that skipped ``__init__`` must not raise on the dead-man path."""
    coordinator = object.__new__(COORD)
    coordinator._deadman_fallback_since = None
    coordinator._deadman_pending = None
    coordinator._deadman_warned = False
    coordinator._deadman_write_times = deque(maxlen=240)
    assert not hasattr(coordinator, "_carried")
    assert coordinator._authority_run_id() is None
    assert coordinator._deadman_minutes(None, NOW, arm=True) == 3.0
    assert coordinator._deadman_run_steps is None
