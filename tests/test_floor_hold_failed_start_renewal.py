"""The own floor hold keeps renewing after a start that failed or is unverified.

Synthetic values only. A start (charge or recovery charge) whose stage-two write
raises, or whose fields are unverified, leaves a run record while the dispatch is
not active. That record commands nothing, so the renewal must keep the hold
alive; a run with an active dispatch is never overwritten (#2191).
"""

from __future__ import annotations

import asyncio
from datetime import timedelta

import pytest

from custom_components.alpha_ems_manager import const
from custom_components.alpha_ems_manager.alphaess_device import (
    DISPATCH_CUTOFF_SOC,
    plan_dispatch_floor_hold,
)

from .test_alphaess_extended_dispatch import (
    NOW,
    _hold_snapshot,
    _holding_coordinator,
)
from .test_floor_enforcement_own_mode import _STATES, _reserve  # noqa: F401

# What a failed start and an unverified start leave behind: a record, a dead
# dispatch. Only the record text differs; the renewal reads the dispatch.
_RECORDS = [
    pytest.param(
        {"intent": const.EXECUTION_INTENT_GRID_CHARGE, "stage": "failed"},
        id="stage-two-write-raised",
    ),
    pytest.param(
        {"intent": const.EXECUTION_INTENT_GRID_CHARGE, "stage": "fields_unverified"},
        id="fields-unverified",
    ),
]


def _coordinator(sent, reserve, record):
    coord = _holding_coordinator(sent, reserve)
    coord._floor_hold = (reserve.write_floor_percent and _floor(reserve), NOW)
    coord.store.execution_record = record
    return coord


def _floor(reserve) -> int:
    from custom_components.alpha_ems_manager.alphaess_device import (
        device_cutoff_percent,
    )

    return device_cutoff_percent(reserve.write_floor_percent)


@pytest.mark.parametrize("record", _RECORDS)
@pytest.mark.parametrize(("reserve", "floor"), _STATES)
def test_a_failed_or_unverified_start_keeps_the_hold_renewing(
    reserve, floor, record
) -> None:
    sent: list = []
    coord = _coordinator(sent, reserve, record)
    asyncio.run(
        coord._async_renew_floor_hold(
            NOW + timedelta(minutes=1), _hold_snapshot(active=False, duration=0.0)
        )
    )
    assert coord._floor_hold is not None
    assert coord._floor_hold[0] == floor
    assert sent == [
        tuple((s.entity_id, s.service) for s in plan_dispatch_floor_hold(floor, 20))
    ]


@pytest.mark.parametrize("record", _RECORDS)
@pytest.mark.parametrize(("reserve", "floor"), _STATES)
def test_a_due_renewal_next_to_a_dead_record_rewrites_the_volatile_hold(
    reserve, floor, record
) -> None:
    sent: list = []
    coord = _coordinator(sent, reserve, record)
    asyncio.run(
        coord._async_renew_floor_hold(
            NOW + timedelta(minutes=30), _hold_snapshot(active=False, duration=0.0)
        )
    )
    assert any(e == DISPATCH_CUTOFF_SOC for steps in sent for e, _ in steps)
    assert coord._floor_hold[0] == floor


@pytest.mark.parametrize(("reserve", "floor"), _STATES)
def test_a_running_own_charge_is_never_overwritten(reserve, floor) -> None:
    sent: list = []
    record = {"intent": const.EXECUTION_INTENT_GRID_CHARGE}
    coord = _coordinator(sent, reserve, record)
    asyncio.run(
        coord._async_renew_floor_hold(
            NOW + timedelta(minutes=30), _hold_snapshot(active=True, duration=20.0)
        )
    )
    assert sent == []
    assert coord._floor_hold is None


@pytest.mark.parametrize(("reserve", "floor"), _STATES)
def test_without_an_own_hold_record_nothing_is_renewed(reserve, floor) -> None:
    sent: list = []
    coord = _coordinator(sent, reserve, {"intent": "x", "stage": "failed"})
    coord._floor_hold = None
    asyncio.run(
        coord._async_renew_floor_hold(
            NOW + timedelta(minutes=30), _hold_snapshot(active=False, duration=0.0)
        )
    )
    assert sent == []


@pytest.fixture(autouse=True)
def _soc_unknown(monkeypatch):
    """These tests pin the hold's floor and writes, not the release margins.

    An unreadable SoC keeps the protection (the hold is never dropped blind);
    the release and re-arm margins are pinned in test_floor_hold_release_above_floor.
    """
    from custom_components.alpha_ems_manager.coordinator import AlphaEmsCoordinator

    monkeypatch.setattr(AlphaEmsCoordinator, "_read_soc_percent", lambda self: None)
