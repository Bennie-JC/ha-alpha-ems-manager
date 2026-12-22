"""Restart gate: only a refused charge in the near term keeps the gate shut.

Synthetic values only. The plan has an evening discharge and, as its only
charge rows, a charge at the end of the horizon that has no later price to be
judged against (so the purchase rule refuses it).
"""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta

import pytest

from custom_components.alpha_ems_manager import ems_runner
from custom_components.alpha_ems_manager.const import (
    RESTART_GATE_PURCHASE_WINDOW_QUARTERS,
)
from tests.test_ems_live_steering import (
    CONFIRMED,
    NOW,
    STEERING_EMS_LP,
    UNCONFIRMED,
    _outcome,
    _priced_problem,
    _step,
    confirmed_tariffs,  # noqa: F401
)

pytestmark = pytest.mark.usefixtures("confirmed_tariffs")

HORIZON = 130
WINDOW = RESTART_GATE_PURCHASE_WINDOW_QUARTERS
FLOOR = 2.0


def _steps(charge_at, discharge_at=(40,)):
    steps = []
    for i in range(HORIZON):
        charge = 0.5 if i in charge_at else 0.0
        discharge = 0.5 if i in discharge_at else 0.0
        steps.append(replace(_step(i, charge, discharge), soc_kwh=5.0))
    return steps


def _gate_round(charge_at, prices=None, *, streak=3, now=NOW, **select_kw):
    """A restart round through ``LiveSelector.select``.

    ``streak`` is the number of ok solves including this round: a cold start
    (no marker) needs ``RECOVERY_CYCLES`` of them.
    """
    selector = ems_runner.LiveSelector()
    selector.arm_restart(streak >= ems_runner.RECOVERY_CYCLES)
    selector.problem = _priced_problem(prices or [0.30] * HORIZON)
    kw = {
        "tariffs": CONFIRMED,
        "reserve_floor_kwh": FLOOR,
        "reserve_ready": True,
    } | select_kw
    outcome = _outcome(_steps(charge_at))
    out = ()
    for _ in range(max(1, min(streak, ems_runner.RECOVERY_CYCLES - 1))):
        out = selector.select(STEERING_EMS_LP, outcome, now, **kw)
    return selector, out


def test_ac1_far_horizon_end_refusal_does_not_hold_the_gate():
    selector, out = _gate_round({HORIZON - 2, HORIZON - 1})
    assert selector.gate is not None and selector.gate.purchase_class_ok
    assert selector.gate.purchase_class_block is None
    assert selector.gate_pending is False
    assert selector.reason != ems_runner.LP_GATE_PENDING
    # Never published as a charge target; still counted.
    assert out == () or all(
        t["purchase_class"] != "precautionary_buy_blocked" for t in out
    )
    assert selector.purchase_class_counts["precautionary_buy_blocked"] >= 1


def test_ac2_near_term_refusal_still_holds_the_gate():
    selector, out = _gate_round({2, 3})
    assert out == () and selector.gate_pending
    assert selector.reason == ems_runner.LP_GATE_PENDING
    assert selector.gate.purchase_class_ok is False
    block = selector.gate.purchase_class_block
    assert datetime.fromisoformat(block["start"]) == NOW.replace(minute=30)
    assert block["class"] == "precautionary_buy_blocked"
    assert block["kwh"] == pytest.approx(0.5)


def test_ac3_window_edge():
    # Last quarter starting inside the window blocks; the next one does not.
    base = NOW.replace(minute=0)
    inside = int((NOW + timedelta(minutes=15 * WINDOW) - base) / timedelta(minutes=15))
    sel_in, _ = _gate_round({inside - 1})
    sel_out, _ = _gate_round({inside + 1})
    assert sel_in.gate.purchase_class_ok is False
    assert sel_out.gate.purchase_class_ok is True


def test_ac4_diagnostics_key_is_null_when_the_gate_passes():
    selector, _ = _gate_round({HORIZON - 1})
    block = selector.gate.as_dict()
    assert block["purchase_class_block"] is None


def test_ac5_diagnostics_carry_the_blocking_row():
    from tests.test_ems_live_steering import _gate_diagnostics

    selector, _ = _gate_round({2, 3})
    block = _gate_diagnostics(selector)
    assert block["purchase_class_ok"] is False
    assert block["purchase_class_block"]["class"] == "precautionary_buy_blocked"
    far, _ = _gate_round({HORIZON - 1})
    assert _gate_diagnostics(far) is None or (
        _gate_diagnostics(far)["purchase_class_block"] is None
    )


STALE = ems_runner.InputGuard(prices_updated_at=NOW - timedelta(days=30))


@pytest.mark.parametrize(
    ("kw", "streak", "failed_guard"),
    [
        ({}, 2, None),
        ({"reserve_ready": False}, 3, "reserve_floor"),
        ({"tariffs": UNCONFIRMED}, 3, "tariff_confirmed"),
        ({"guard": STALE}, 3, "inputs_fresh"),
    ],
    ids=["streak_2", "reserve_floor", "tariff_unconfirmed", "inputs_stale"],
)
def test_ac3_other_guards_hold_the_gate_with_a_far_refused_row(
    kw, streak, failed_guard
):
    selector, out = _gate_round({HORIZON - 1}, streak=streak, **kw)
    assert out == ()
    assert selector.gate_pending
    if failed_guard is not None:
        assert getattr(selector.gate, failed_guard) is False
        assert selector.gate.passed is False
        if failed_guard == "reserve_floor":
            assert selector.reason == ems_runner.LP_GATE_PENDING


def test_window_edge_row_exactly_at_now_plus_window_does_not_block():
    # A quarter-aligned now: the row at index WINDOW starts exactly at
    # now + WINDOW quarters (rows start at the 10:00 anchor).
    now = NOW.replace(minute=0)
    selector, _ = _gate_round({WINDOW}, now=now)
    assert selector.gate.purchase_class_ok is True
    assert selector.gate.purchase_class_block is None
    assert selector.gate_pending is False
    # One quarter earlier is inside the window and blocks.
    inside, _ = _gate_round({WINDOW - 1}, now=now)
    assert inside.gate.purchase_class_ok is False
