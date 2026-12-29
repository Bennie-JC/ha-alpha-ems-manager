"""Option ``deadman_review_after_stop_guard`` (#4805): the 17:29-18:15 replay.

Mode: on by default (option deadman_review_after_stop_guard), P0 fix. Synthetic values.

* replay: short write, stop writes the rest value, register shows 90 s.
* a short timer really ignored while the dispatch is active still falls back.
* option off: today's behaviour (the replay falls back).
* start path: the real start gate refuses with ``deadman_not_short`` with the
  option off and arms the export-style start with it on (replay tests at the end).
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from custom_components.alpha_ems_manager import coordinator as coord_mod
from custom_components.alpha_ems_manager.alphaess_device import DISPATCH_DURATION
from custom_components.alpha_ems_manager.const import CONTROL_MIN_DURATION_MINUTES

T0 = datetime(2030, 1, 5, 12, 29, 29, tzinfo=UTC)


def _coord(guard: bool):
    c = object.__new__(coord_mod.AlphaEmsCoordinator)
    c.config = SimpleNamespace(deadman_review_after_stop_guard=guard)
    c._deadman_pending = (3.0, T0)
    c._deadman_unlanded = False
    c._deadman_written_at = T0
    c._deadman_write_times = []
    c._deadman_fallback_since = None
    c._deadman_warned = False
    c._deadman_verdict = None
    return c


def _snap(*, active: bool, register_s: float):
    return SimpleNamespace(
        dispatch_active=active,
        dispatch_time_s=register_s,
        dispatch_timer_finishes_at=None,
    )


def _cmd(minutes: float):
    return [SimpleNamespace(entity_id=DISPATCH_DURATION, value=minutes)]


def test_replay_rest_write_after_short_write_is_not_a_failure() -> None:
    c = _coord(True)
    c._deadman_write_landed(
        _cmd(CONTROL_MIN_DURATION_MINUTES), T0 + timedelta(seconds=45)
    )
    assert c._deadman_pending is None
    entered = c._deadman_review(
        _snap(active=True, register_s=90.0), T0 + timedelta(seconds=62)
    )
    assert entered is False
    assert c._deadman_confirmed_short(
        _snap(active=True, register_s=90.0), T0 + timedelta(seconds=63)
    )


def test_review_before_the_rest_write_lands_with_inactive_dispatch_is_discarded() -> (
    None
):
    c = _coord(True)
    entered = c._deadman_review(
        _snap(active=False, register_s=90.0), T0 + timedelta(seconds=62)
    )
    assert entered is False
    assert c._deadman_pending is None
    assert c._deadman_fallback_since is None


def test_short_timer_really_ignored_while_active_still_falls_back() -> None:
    c = _coord(True)
    c._deadman_write_landed(_cmd(3.0), T0)
    entered = c._deadman_review(
        _snap(active=True, register_s=300.0), T0 + timedelta(seconds=62)
    )
    assert entered is True
    assert c._deadman_fallback_since is not None


@pytest.mark.parametrize("active", [True, False])
def test_option_off_keeps_todays_behaviour(active) -> None:
    c = _coord(False)
    c._deadman_write_landed(
        _cmd(CONTROL_MIN_DURATION_MINUTES), T0 + timedelta(seconds=45)
    )
    assert c._deadman_pending == (3.0, T0)
    entered = c._deadman_review(
        _snap(active=active, register_s=90.0), T0 + timedelta(seconds=62)
    )
    assert entered is True


# -- replay through the real start path (the code that emits deadman_not_short) --

import dataclasses  # noqa: E402

from custom_components.alpha_ems_manager.alphaess_device import (  # noqa: E402
    DISPATCH_ENABLE,
    SENSOR_DISPATCH_TIME,
)
from custom_components.alpha_ems_manager.const import (  # noqa: E402
    EXECUTION_STOP_DEADMAN_NOT_SHORT,
)

from .beta36_trace import charging_site, publishing, step_clock  # noqa: E402
from .forecast_helpers import NORMAL as NORMAL_DAY  # noqa: E402
from .forecast_helpers import history_before, local, seed  # noqa: E402
from .frank_capture import synthetic_day  # noqa: E402
from .test_beta24_live_charge import (  # noqa: E402
    LiveSurface,
    charge_now_price,
    live_coordinator,
    step_once,
)
from .test_economic_published import allow_trading  # noqa: E402
from .test_safe_dispatch_cutoff_paths import _record  # noqa: E402


@pytest.fixture
def live_surface(hass, control_surface) -> LiveSurface:
    return LiveSurface(hass)


async def _start_after_a_stop(
    hass,
    config_data,
    frank,
    live_surface,
    monkeypatch,
    *,
    guard: bool | None,
    rest_landed,
):
    """The 28-12 line: short write 3.0 min, stop wrote the rest value, register 90 s.

    The start attempt comes two minutes after the short write (past the 45 s
    review age), with the dispatch inactive after the stop. Synthetic times.
    """
    coordinator = await live_coordinator(hass, config_data)
    if guard is not None:  # None keeps the shipped default
        coordinator.config = dataclasses.replace(
            coordinator.config, deadman_review_after_stop_guard=guard
        )
    seed(coordinator, history_before(NORMAL_DAY))
    frank.publish(
        today=synthetic_day(NORMAL_DAY, price_at=charge_now_price), tomorrow=None
    )
    allow_trading(coordinator, allow_grid_charging=True, allow_battery_export=True)
    publishing(coordinator, monkeypatch)
    charging_site(hass)
    clock = step_clock(0)
    now = local(NORMAL_DAY, clock["hour"], clock["minute"])
    short_written_at = now - timedelta(minutes=2)
    coordinator._deadman_pending = (3.0, short_written_at)
    coordinator._deadman_written_at = short_written_at
    coordinator._deadman_unlanded = False
    if rest_landed:
        coordinator._deadman_write_landed(
            _cmd(CONTROL_MIN_DURATION_MINUTES), short_written_at + timedelta(seconds=45)
        )
    hass.states.async_set(SENSOR_DISPATCH_TIME, "90", {"unit_of_measurement": "s"})
    seen = _record(hass)
    seen.clear()
    real_review = type(coordinator)._deadman_review

    def review_on_the_frozen_clock(self, snap, n):
        # The harness also reaches the review from a wall-clock call outside the
        # frozen refresh; that call would age the synthetic pending write out.
        return real_review(self, snap, n) if n == now else False

    monkeypatch.setattr(
        type(coordinator), "_deadman_review", review_on_the_frozen_clock
    )
    await step_once(hass, coordinator, live_surface, **clock)
    return coordinator, [c.get("entity_id") for c in seen]


def _refusals(coordinator) -> list[str]:
    return [
        e["refusal"]
        for e in coordinator._control_events
        if e.get("branch") == "start" and e.get("refusal")
    ]


@pytest.mark.parametrize("rest_landed", [True, False])
async def test_replay_option_off_refuses_the_start_deadman_not_short(
    hass, config_data, source_entities, frank, live_surface, monkeypatch, rest_landed
) -> None:
    coordinator, written = await _start_after_a_stop(
        hass,
        config_data,
        frank,
        live_surface,
        monkeypatch,
        guard=False,
        rest_landed=rest_landed,
    )
    assert coordinator._deadman_fallback_since is not None
    assert EXECUTION_STOP_DEADMAN_NOT_SHORT in _refusals(coordinator)
    assert DISPATCH_ENABLE not in written
    assert coordinator.store.execution_record is None


@pytest.mark.parametrize("rest_landed", [True, False])
async def test_replay_option_on_arms_the_start_without_a_false_fallback(
    hass, config_data, source_entities, frank, live_surface, monkeypatch, rest_landed
) -> None:
    coordinator, written = await _start_after_a_stop(
        hass,
        config_data,
        frank,
        live_surface,
        monkeypatch,
        guard=True,
        rest_landed=rest_landed,
    )
    assert coordinator._deadman_fallback_since is None
    assert EXECUTION_STOP_DEADMAN_NOT_SHORT not in _refusals(coordinator)
    assert DISPATCH_ENABLE in written
    assert coordinator.store.execution_record is not None
