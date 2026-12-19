"""Safe behaviour on restart, expiry, missing plan, fallback and outage (#1838).

Fake-backed, synthetic values only. The mechanism is the volatile dispatch floor
hold (renewed by ``_async_renew_floor_hold``, started by
``_async_enforce_floor_hold``). **No persistent safety-net cutoff exists**: after
HA or communication loss the dispatch simply expires, and the renewed hold up to
its expiry is the only protection. Every scenario runs over the three
emergency-reserve states and writes volatile dispatch registers only.
"""

from __future__ import annotations

import pytest

from .fakes.alphaess import (
    DISPATCH_ACTIVE,
    OFF_GRID_SERVING_MODES_DEFAULT,
    SELF_CONSUMPTION,
)

MAX_DISCHARGE_KW = 5.0  # synthetic installation limit

# UNCONFIRMED until the physical grid-off test: the fake's backup behaviour per
# dispatch mode. Both assumptions are run; the safe expectation must hold under
# each. The cutoff values below are synthetic, never the owner's real setting.
_BACKUP_ASSUMPTIONS = [
    pytest.param(OFF_GRID_SERVING_MODES_DEFAULT, id="only-self-consumption-serves"),
    pytest.param(
        frozenset({SELF_CONSUMPTION, DISPATCH_ACTIVE}), id="every-mode-serves"
    ),
]


def test_the_backup_assumption_is_explicit_and_defaults_to_self_consumption() -> None:
    assert frozenset({SELF_CONSUMPTION}) == OFF_GRID_SERVING_MODES_DEFAULT
    assert DISPATCH_ACTIVE not in OFF_GRID_SERVING_MODES_DEFAULT
