"""H3b year-boundary proof: charge and discharge dispatch stay continuous at midnight.

H3 only reaches hold and self_consume. H3b drives the same eight rounds (23:00 on
31-12 to 00:45 on 1-1, one uninterrupted run, no ``restart_ha``) with a price shape
that makes the planner charge, or discharge, on 23:30, 23:45, 00:00 and 00:15: two
quarters in 2026 and two in 2027. One campaign of each action cannot share a window
that crosses midnight, so there is one scenario per action.

Per scenario: the action quarters are one contiguous run with the same dispatch sign
on both sides of midnight; every round passes H3's ``_check_round`` (dispatch mode and
signed power agree with the plan, plan available, no double write).
"""

from __future__ import annotations

import datetime as dt

import pytest

from custom_components.alpha_ems_manager.const import (
    ACTION_CHARGE,
    CONF_ALLOW_BATTERY_EXPORT,
    ECONOMIC_ACTION_EXPORT,
)

from . import harness as h
from .test_h3_plan_continuity_across_midnight import FIRST, ROUNDS, _check_round

TIMES = ["23:00", "23:15", "23:30", "23:45", "00:00", "00:15", "00:30", "00:45"]
# The dispatch duration is a dead-man timer the execution tick renews with the time
# left in the quarter (3.0 then 2.5 minutes in one round): a renewal, not a clash.
# Mode, power and cutoff stay under the no-double-write rule.
RENEWED = frozenset({"input_number.alphaess_helper_dispatch_duration"})
HORIZON = 96  # a day of quarters: no cheaper quarter later in the plan to pull on
CAMPAIGN = ("23:30", "23:45", "00:00", "00:15")


def _shape(campaign: float, around: float) -> dict[dt.datetime, float]:
    """Published price per quarter start (UTC): ``campaign`` on the four action
    quarters, ``around`` on every other quarter of the window."""
    out: dict[dt.datetime, float] = {}
    for i in range(HORIZON):
        local = FIRST + dt.timedelta(minutes=15 * i)
        in_campaign = i < ROUNDS and local.strftime("%H:%M") in CAMPAIGN
        out[local.astimezone(h.UTC)] = campaign if in_campaign else around
    return out


def _check_campaign(records, action: str, dispatch_sign: int) -> None:
    assert [r.local.strftime("%H:%M") for r in records] == TIMES
    for record in records:
        _check_round(record, RENEWED)
    hits = [i for i, r in enumerate(records) if r.plan_action == action]
    assert [TIMES[i] for i in hits] == list(CAMPAIGN), [
        (r.local.strftime("%H:%M"), r.plan_action) for r in records
    ]
    # One contiguous run: no round between the first and last action quarter differs.
    assert hits == list(range(hits[0], hits[-1] + 1))
    before = [r for r in records[hits[0] : hits[-1] + 1] if r.local.year == 2026]
    after = [r for r in records[hits[0] : hits[-1] + 1] if r.local.year == 2027]
    assert len(before) == 2 and len(after) == 2
    for record in before + after:
        assert record.dispatch_mode == "dispatch"
        assert record.dispatch_power_kw * dispatch_sign > 0
    for i in set(range(ROUNDS)) - set(hits):
        assert records[i].plan_action not in (ACTION_CHARGE, ECONOMIC_ACTION_EXPORT)
    assert records[0].local.year == 2026 and records[-1].local.year == 2027


async def test_h3b_charge_dispatch_stays_continuous_across_midnight(
    build_harness,
) -> None:
    rig = await build_harness(env={}, price_override=_shape(-0.20, 0.50))
    await rig.advance_to(FIRST)
    records = await rig.run_rounds(ROUNDS)
    _check_campaign(records, ACTION_CHARGE, -1)


async def test_h3b_discharge_dispatch_stays_continuous_across_midnight(
    build_harness,
) -> None:
    rig = await build_harness(env={}, price_override=_shape(1.50, 0.60))
    # Selling to the grid is opt-in; the options are read at setup, so reload once
    # before the run (a set-up step, not a restart inside the run).
    rig.hass.config_entries.async_update_entry(
        rig.entry, options={**rig.entry.options, CONF_ALLOW_BATTERY_EXPORT: True}
    )
    await rig.restart_ha()
    rig.restarts.clear()
    rig.inverter.soc = 80.0  # energy to sell: the harness default (15 %) has none
    await rig.advance_to(FIRST)
    records = await rig.run_rounds(ROUNDS)
    _check_campaign(records, ECONOMIC_ACTION_EXPORT, 1)


async def test_h3b_guard_raises_when_there_is_no_campaign(build_harness) -> None:
    """Negative test: a flat price gives no campaign, so the guard must fail.

    Same window, but one flat published price from 23:00 for a whole day and a
    half-full battery: the planner has no reason to charge or sell on 23:30 to
    00:15, so ``_check_campaign`` has to raise instead of passing vacuously.
    """
    flat = {
        (FIRST + dt.timedelta(minutes=15 * i)).astimezone(h.UTC): 0.50
        for i in range(HORIZON)
    }
    rig = await build_harness(env={}, price_override=flat)
    rig.inverter.soc = 50.0
    await rig.advance_to(FIRST)
    records = await rig.run_rounds(ROUNDS)
    with pytest.raises(AssertionError):
        _check_campaign(records, ACTION_CHARGE, -1)
    with pytest.raises(AssertionError):
        _check_campaign(records, ECONOMIC_ACTION_EXPORT, 1)


def test_h3b_price_override_none_leaves_the_published_prices_unchanged() -> None:
    """``price_override`` is opt-in: ``None`` or empty changes no published price."""
    day = dt.date(2026, 12, 31)
    plain = h._price_blocks(day, 4.0)
    assert h._price_blocks(day, 4.0, None, None) == plain
    assert h._price_blocks(day, 4.0, None, {}) == plain
    quarter = FIRST.astimezone(h.UTC)
    changed = h._price_blocks(day, 4.0, None, {quarter: 9.99})
    differing = [
        i for i, (a, b) in enumerate(zip(plain, changed, strict=True)) if a != b
    ]
    assert len(differing) == 1  # only the named quarter moves
