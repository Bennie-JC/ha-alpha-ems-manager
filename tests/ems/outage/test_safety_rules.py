"""Tests for the outage physical safety rules."""

from __future__ import annotations

import pytest

from custom_components.alpha_ems_manager.ems.outage.plan import Plan, PlannedAction
from custom_components.alpha_ems_manager.ems.outage.safety_rules import (
    DeviceSafetyState as S,
)
from custom_components.alpha_ems_manager.ems.outage.safety_rules import (
    SafetyContext,
    SafetyLimits,
    apply_safety_rules,
)

H = 3600.0


def _plan(**acts):
    return Plan(
        "vital", tuple(PlannedAction(t, a, "mode") for t, a in sorted(acts.items()))
    )


def _acts(plan):
    return {a.target_id: a.action for a in plan.actions}


def _ctx(temp=None, **devs):
    return SafetyContext(devs, temp)


@pytest.mark.parametrize("mode", ["normal", "comfort", "saving", "survival", "vital"])
def test_rules_win_over_any_mode(mode):
    plan = Plan(mode, (PlannedAction("fr", "off", "mode"),))
    ctx = _ctx(-5.0, fr=S("frost_protection", "p2", True))
    assert apply_safety_rules(plan, ctx, SafetyLimits()).actions == ()


def test_compressor_on_within_min_on_is_not_switched_off():
    ctx = _ctx(c=S("compressor", "p4", True, seconds_in_state=60))
    assert _acts(apply_safety_rules(_plan(c="off"), ctx)) == {}


def test_compressor_off_within_min_off_is_not_switched_on():
    ctx = _ctx(c=S("fridge", "p4", False, seconds_in_state=60))
    assert _acts(apply_safety_rules(_plan(c="on"), ctx)) == {}


def test_compressor_after_dwell_may_toggle():
    ctx = _ctx(c=S("compressor", "p4", True, seconds_in_state=10_000))
    assert _acts(apply_safety_rules(_plan(c="off"), ctx)) == {"c": "off"}


def test_compressor_unknown_dwell_is_not_toggled():
    ctx = _ctx(c=S("compressor", "p4", True))
    assert _acts(apply_safety_rules(_plan(c="off"), ctx)) == {}


def test_frost_overrides_off_and_switches_on():
    on = _ctx(2.0, f=S("frost_protection", "p3", True))
    assert _acts(apply_safety_rules(_plan(f="off"), on)) == {}
    off = _ctx(2.0, f=S("frost_protection", "p3", False))
    assert _acts(apply_safety_rules(_plan(f="off"), off)) == {"f": "on"}


def test_no_frost_risk_keeps_plan_and_unknown_temp_too():
    for temp in (10.0, None):
        ctx = _ctx(temp, f=S("frost_protection", "p3", True))
        assert _acts(apply_safety_rules(_plan(f="off"), ctx)) == {"f": "off"}


def test_phase_shedding_lowest_priority_first():
    ctx = _ctx(
        a=S("other", "p1", True, 2.0, "L1"),
        b=S("other", "p4", True, 1.0, "L1"),
        c=S("other", "p3", True, 1.0, "L1"),
        d=S("other", "p4", True, 5.0, "L2"),
    )
    out = apply_safety_rules(Plan("comfort"), ctx, SafetyLimits(phase_limit_kw=3.3))
    # L1 = 4.0 kW > 3.3: p4 (b) goes first, which is enough; L2 is alone at 5 kW.
    assert _acts(out) == {"b": "off", "d": "off"}


def test_phase_shedding_continues_up_priorities_and_spares_protected():
    ctx = _ctx(
        a=S("other", "p0", True, 2.0, "L1"),
        r=S("fridge", "p4", True, 1.0, "L1", 99999),
        b=S("other", "p4", True, 1.0, "L1"),
        c=S("other", "p3", True, 1.0, "L1"),
    )
    out = apply_safety_rules(Plan("comfort"), ctx, SafetyLimits(phase_limit_kw=3.0))
    assert _acts(out) == {"b": "off", "c": "off"}


def test_phase_shedding_counts_planned_off_and_respects_allowed():
    ctx = _ctx(
        a=S("other", "p4", True, 2.0, "L1"),
        b=S("other", "p3", True, 2.0, "L1", allowed_actions=frozenset({"pause"})),
    )
    out = apply_safety_rules(_plan(a="off"), ctx, SafetyLimits(phase_limit_kw=3.0))
    assert _acts(out) == {"a": "off"}
    out = apply_safety_rules(Plan("x"), ctx, SafetyLimits(phase_limit_kw=3.0))
    assert _acts(out) == {"a": "off"}
    out = apply_safety_rules(Plan("x"), ctx, SafetyLimits(phase_limit_kw=1.0))
    assert _acts(out) == {"a": "off", "b": "pause"}


def test_phase_shedding_skips_compressor_in_dwell():
    ctx = _ctx(
        c=S("compressor", "p4", True, 5.0, "L1", 10),
        o=S("other", "p3", True, 1.0, "L1"),
    )
    out = apply_safety_rules(Plan("x"), ctx, SafetyLimits(phase_limit_kw=4.0))
    assert _acts(out) == {"o": "off"}


@pytest.mark.parametrize(
    ("kind", "off_s", "forced"),
    [
        ("boiler", 8 * H, True),
        ("boiler", 8 * H - 1, False),
        ("fridge", 4 * H, True),
        ("fridge", 4 * H - 1, False),
        ("freezer", 2 * H, True),
        ("freezer", 2 * H - 1, False),
    ],
)
def test_max_off_time_forces_on_even_if_plan_says_off(kind, off_s, forced):
    ctx = _ctx(d=S(kind, "p4", False, seconds_in_state=off_s))
    out = apply_safety_rules(_plan(d="off"), ctx)
    assert _acts(out) == ({"d": "on"} if forced else {"d": "off"})


def test_freezer_limit_is_shorter_than_fridge():
    ctx = _ctx(
        fr=S("fridge", "p4", False, seconds_in_state=3 * H),
        fz=S("freezer", "p4", False, seconds_in_state=3 * H),
    )
    out = apply_safety_rules(Plan("vital"), ctx)
    assert _acts(out) == {"fz": "on"}


def test_unchanged_plan_and_metadata_preserved():
    plan = _plan(x="pause")
    assert apply_safety_rules(plan, _ctx()) == plan
