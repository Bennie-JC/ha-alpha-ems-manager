"""No dispatch write carries a cutoff below the read-back inverter cutoff.

Synthetic values only. The inverter's own discharge cutoff is published by the
fake; the floor hold, its verify, the renewal and the stop cleanup must use
``max(plan floor, read-back)`` and, with no read-back, write no cutoff at all.
"""

from __future__ import annotations

import pytest

from custom_components.alpha_ems_manager.alphaess_device import (
    DISPATCH_CUTOFF_SOC,
    DISPATCH_ENABLE,
    plan_dispatch_cleanup,
    plan_dispatch_stop,
)


def _cutoff_values(steps) -> list[float]:
    return [s.value for s in steps if s.entity_id == DISPATCH_CUTOFF_SOC]


def _recording(coord, *, apply: bool = True):
    sent: list = []
    inner = coord._async_send_locked

    async def send(steps, *, now, verify):
        sent.append(tuple(steps))
        if not apply:
            return True
        return await inner(steps, now=now, verify=verify)

    coord._async_send_locked = send
    return sent


@pytest.mark.parametrize("readback", [None, 8.0, 12.5])
def test_cleanup_never_emits_a_cutoff_below_the_readback(readback) -> None:
    steps = plan_dispatch_cleanup(readback)
    values = _cutoff_values(steps)
    if readback is None:
        assert values == []
    else:
        assert values == [readback]
    assert all(v >= (readback or 0) for v in values)
    # The other steps are unchanged.
    assert len(steps) == (4 if readback is None else 5)


def test_the_stop_plan_writes_only_the_enable_switch() -> None:
    assert [s.entity_id for s in plan_dispatch_stop()] == [DISPATCH_ENABLE]


@pytest.fixture(autouse=True)
def _soc_unknown(monkeypatch):
    """These tests pin the hold's floor and writes, not the release margins.

    An unreadable SoC keeps the protection (the hold is never dropped blind);
    the release and re-arm margins are pinned in test_floor_hold_release_above_floor.
    """
    from custom_components.alpha_ems_manager.coordinator import AlphaEmsCoordinator

    monkeypatch.setattr(AlphaEmsCoordinator, "_read_soc_percent", lambda self: None)
