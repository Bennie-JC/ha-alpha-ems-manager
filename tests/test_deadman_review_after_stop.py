"""Option ``deadman_review_after_stop_guard`` (#4805): the 17:29-18:15 replay.

Mode: off by default (option deadman_review_after_stop_guard). Synthetic values.

* replay: short write, stop writes the rest value, register shows 90 s.
* a short timer really ignored while the dispatch is active still falls back.
* option off: today's behaviour (the replay falls back).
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
