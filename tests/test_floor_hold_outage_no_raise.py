"""The floor hold value during a confirmed outage carries no learned raise.

Synthetic values only: the plan (policy) floor, the reserve write floor and the
read-back cutoff are three different numbers in every case.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from custom_components.alpha_ems_manager.coordinator import (
    AlphaEmsCoordinator,
)

_CLS = AlphaEmsCoordinator


def _fake(*, confirmed, plan, raise_pct, reserve, readback):
    fake = SimpleNamespace(_outage_confirmed=confirmed)
    fake._plan_floor_percent = lambda: plan
    fake._learned_reserve_raise = lambda: raise_pct
    # The real reserve floor is None on a confirmed outage.
    fake._reserve_floor_percent = lambda: None if confirmed else reserve
    fake._discharge_cutoff_readback = lambda: readback
    return fake


def _value(fake):
    return _CLS._floor_hold_percent(fake)


# reserve state -> (reserve write floor, learned raise)
STATES = {
    "off": (None, 0),
    "on-not-raised": (None, 0),
    "on-raised": (37, 4),
}


@pytest.mark.parametrize("state", list(STATES))
@pytest.mark.parametrize(("plan", "readback"), [(23, 11), (14, 19), (29, 7)])
def test_confirmed_outage_is_protection_floor_max_readback(state, plan, readback):
    reserve, raise_pct = STATES[state]
    # Learned raise present in every state: it must never lift a confirmed outage.
    raise_pct = raise_pct or 3
    fake = _fake(
        confirmed=True,
        plan=plan,
        raise_pct=raise_pct,
        reserve=reserve,
        readback=readback,
    )
    assert _value(fake) == max(plan, readback)


@pytest.mark.parametrize("state", list(STATES))
@pytest.mark.parametrize(("plan", "readback"), [(23, 11), (14, 19), (29, 7)])
def test_without_confirmed_outage_the_raise_still_applies(state, plan, readback):
    reserve, raise_pct = STATES[state]
    raise_pct = raise_pct or 3
    fake = _fake(
        confirmed=False,
        plan=plan,
        raise_pct=raise_pct,
        reserve=reserve,
        readback=readback,
    )
    expected = max(plan + raise_pct, reserve or 0, readback)
    assert _value(fake) == expected
    assert expected > max(plan, readback) or readback >= plan + raise_pct


@pytest.mark.parametrize("confirmed", [True, False])
def test_unreadable_cutoff_is_none(confirmed):
    fake = _fake(confirmed=confirmed, plan=23, raise_pct=3, reserve=37, readback=None)
    assert _value(fake) is None
