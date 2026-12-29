"""Guard: real-clock tests never get the three real-clock coordinator timers.

Setup registers ``_handle_quarter_boundary`` (time change), ``_quarter_watchdog_fire``
(call later) and ``_handle_safety_sample`` (time interval) on the real clock. The
autouse fixture ``_no_real_clock_timers`` in ``conftest.py`` drops them, except for
a test that requests ``freezer`` or carries ``real_clock_timers``.

The real-clock tests in this file must not pin the clock, so the guard stays honest.
"""

from __future__ import annotations

import pytest

from custom_components.alpha_ems_manager import coordinator

from .conftest import _drop_real_clock_timers

# Captured at import, before any monkeypatch of any test.
ORIGINALS = (
    coordinator.async_track_time_change,
    coordinator.async_call_later,
    coordinator.async_track_time_interval,
)
HELPERS = ("async_track_time_change", "async_call_later", "async_track_time_interval")
DROPPED_HANDLERS = (
    "_handle_quarter_boundary",
    "_quarter_watchdog_fire",
    "_handle_safety_sample",
)


def _named(name: str):
    async def handler(*args, **kwargs):
        return None

    handler.__name__ = name
    return handler


def test_helper_drops_exactly_the_three_handlers(monkeypatch):
    calls: list[str] = []

    def fake_change(hass, action, **kwargs):
        calls.append(action.__name__)
        return "real"

    def fake_later(hass, delay, action):
        calls.append(action.__name__)
        return "real"

    def fake_interval(hass, action, interval):
        calls.append(action.__name__)
        return "real"

    monkeypatch.setattr(coordinator, "async_track_time_change", fake_change)
    monkeypatch.setattr(coordinator, "async_call_later", fake_later)
    monkeypatch.setattr(coordinator, "async_track_time_interval", fake_interval)
    _drop_real_clock_timers(monkeypatch)

    quarter = coordinator.async_track_time_change(
        None, _named("_handle_quarter_boundary"), minute=0
    )
    watchdog = coordinator.async_call_later(None, 30, _named("_quarter_watchdog_fire"))
    sample = coordinator.async_track_time_interval(
        None, _named("_handle_safety_sample"), 60
    )
    for unsub in (quarter, watchdog, sample):
        assert unsub.dropped_quarter_tick is True
    assert calls == []

    other = (
        coordinator.async_track_time_change(None, _named("_run_tariff_status_check")),
        coordinator.async_call_later(None, 5, _named("_run_tariff_status_check")),
        coordinator.async_track_time_interval(
            None, _named("_run_tariff_status_check"), 9
        ),
    )
    assert other == ("real", "real", "real")
    assert calls == ["_run_tariff_status_check"] * 3


@pytest.fixture
def registrations(monkeypatch):
    """Record every registration with whether the autouse drop answered it."""
    seen: list[tuple[str, str, bool]] = []

    def spy(helper: str, position: int):
        current = getattr(coordinator, helper)

        def wrapper(hass, *args, **kwargs):
            result = current(hass, *args, **kwargs)
            name = getattr(args[position], "__name__", "")
            seen.append((helper, name, getattr(result, "dropped_quarter_tick", False)))
            return result

        monkeypatch.setattr(coordinator, helper, wrapper)

    spy("async_track_time_change", 0)
    spy("async_call_later", 1)
    spy("async_track_time_interval", 0)
    return seen


async def test_setup_drops_the_three_handlers_by_default(
    registrations, setup_integration
):
    # No ``no_real_clock_quarter_tick`` here: the autouse fixture alone is active.
    dropped = {name for _, name, was_dropped in registrations if was_dropped}
    for handler in DROPPED_HANDLERS:
        assert handler in dropped, handler
    kept = {name for _, name, was_dropped in registrations if not was_dropped}
    assert "_run_tariff_status_check" in kept
    assert "_handle_backup_reserve_readback" in kept
    assert not kept & set(DROPPED_HANDLERS)


@pytest.mark.real_clock_timers
def test_marker_keeps_the_real_helpers():
    current = tuple(getattr(coordinator, name) for name in HELPERS)
    assert all(a is b for a, b in zip(current, ORIGINALS, strict=True))


def test_freezer_keeps_the_real_helpers(freezer):
    current = tuple(getattr(coordinator, name) for name in HELPERS)
    assert all(a is b for a, b in zip(current, ORIGINALS, strict=True))
