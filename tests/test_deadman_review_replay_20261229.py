"""Replay of the 29-12 night charge: a correct stop read as a failed dead-man.

Mode: on by default (option deadman_review_after_stop_guard), P0 fix. Synthetic
values. The sequence: an active charge campaign, the duration write is not read
back, the campaign stops (``deadman_not_refreshed``), the register then reads
1.5 min while the dispatch is no longer active, and the next quarter's charge
start follows. At the default there is no verdict, no 5/10 minute fallback and
no ``deadman_not_short`` refusal; with the option explicitly False the old
behaviour stays.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from custom_components.alpha_ems_manager import coordinator as coord_mod
from custom_components.alpha_ems_manager.const import (
    DEFAULT_DEADMAN_REVIEW_AFTER_STOP_GUARD,
    EXECUTION_STOP_DEADMAN_NOT_SHORT,
)

from .test_beta24_live_charge import LiveSurface
from .test_deadman_review_after_stop import (
    _refusals,
    _start_after_a_stop,
)


@pytest.fixture
def live_surface(hass, control_surface) -> LiveSurface:
    return LiveSurface(hass)


def test_absent_key_and_missing_attribute_resolve_to_on() -> None:
    assert DEFAULT_DEADMAN_REVIEW_AFTER_STOP_GUARD is True
    c = object.__new__(coord_mod.AlphaEmsCoordinator)
    c.config = SimpleNamespace()
    assert c._deadman_review_guard_on() is True
    c.config = None
    assert c._deadman_review_guard_on() is True
    c.config = SimpleNamespace(deadman_review_after_stop_guard=False)
    assert c._deadman_review_guard_on() is False


async def test_replay_29_12_at_the_default_has_no_verdict_and_starts(
    hass, config_data, source_entities, frank, live_surface, monkeypatch
) -> None:
    coordinator, _written = await _start_after_a_stop(
        hass,
        config_data,
        frank,
        live_surface,
        monkeypatch,
        guard=None,
        rest_landed=False,
    )
    assert coordinator.config.deadman_review_after_stop_guard is True
    assert coordinator._deadman_verdict is None
    assert coordinator._deadman_fallback_since is None
    assert EXECUTION_STOP_DEADMAN_NOT_SHORT not in _refusals(coordinator)


async def test_replay_29_12_with_the_option_false_keeps_the_old_behaviour(
    hass, config_data, source_entities, frank, live_surface, monkeypatch
) -> None:
    coordinator, _written = await _start_after_a_stop(
        hass,
        config_data,
        frank,
        live_surface,
        monkeypatch,
        guard=False,
        rest_landed=False,
    )
    assert coordinator._deadman_fallback_since is not None
    assert EXECUTION_STOP_DEADMAN_NOT_SHORT in _refusals(coordinator)
