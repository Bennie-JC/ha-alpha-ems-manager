"""Tests for the outage action plan."""

from __future__ import annotations

from datetime import UTC, datetime
from itertools import product

import pytest

from custom_components.alpha_ems_manager.ems.outage.const import (
    OUTAGE_ACTIONS,
    OUTAGE_MODES,
    OUTAGE_PRIORITIES,
)
from custom_components.alpha_ems_manager.ems.outage.modes import ModeDecision
from custom_components.alpha_ems_manager.ems.outage.plan import build_plan
from custom_components.alpha_ems_manager.ems.outage.resolver import ResolvedDevice

NOW = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
CTX = ModeDecision("comfort", "fits", NOW)
ALL = ("limit", "pause", "off")


def _r(prio, actions=ALL):
    return ResolvedDevice(prio, frozenset(actions))


def _acts(plan):
    return {a.target_id: a.action for a in plan.actions}


def test_comfort_confirmed_switches_p4_off() -> None:
    plan = build_plan("comfort", {"a": _r("p4"), "b": _r("p3")}, True, CTX)
    assert _acts(plan) == {"a": "off", "b": "pause"}
    assert plan.next_check_at == NOW


def test_not_confirmed_proposes_nothing() -> None:
    for mode in OUTAGE_MODES:
        plan = build_plan(mode, {"a": _r("p4")}, False, CTX)
        assert plan.actions == ()
        assert plan.next_check_at == NOW


def test_mode_table() -> None:
    t = {p: _r(p) for p in OUTAGE_PRIORITIES}
    assert _acts(build_plan("normal", t, True)) == {}
    assert _acts(build_plan("saving", t, True)) == {
        "p4": "off",
        "p3": "off",
        "p2": "pause",
    }
    assert _acts(build_plan("survival", t, True)) == {
        "p4": "off",
        "p3": "off",
        "p2": "off",
        "p1": "limit",
    }
    assert _acts(build_plan("vital", t, True)) == {
        "p1": "off",
        "p2": "off",
        "p3": "off",
        "p4": "off",
    }


def test_falls_back_to_milder_allowed_or_none() -> None:
    t = {"a": _r("p4", ("limit",)), "b": _r("p4", ("pause",)), "c": _r("p4", ())}
    assert _acts(build_plan("comfort", t, True)) == {"a": "limit", "b": "pause"}
    # survival p1 only limits; pause/off alone is not enough
    assert _acts(build_plan("survival", {"x": _r("p1", ("off", "pause"))}, True)) == {}


def test_unselected_targets_skipped() -> None:
    assert build_plan("vital", {"a": None}, True).actions == ()


def test_unknown_mode_raises() -> None:
    with pytest.raises(ValueError, match="unknown outage mode"):
        build_plan("bogus", {}, True)


@pytest.mark.parametrize("mode", OUTAGE_MODES)
def test_p0_never_acted_on_and_actions_allowed(mode) -> None:
    # every priority x every subset of allowed actions
    subsets = [
        tuple(a for a, keep in zip(OUTAGE_ACTIONS, mask, strict=True) if keep)
        for mask in product((False, True), repeat=3)
    ]
    targets = {
        f"{p}-{i}": _r(p, s) for p in OUTAGE_PRIORITIES for i, s in enumerate(subsets)
    }
    plan = build_plan(mode, targets, True, CTX)
    assert plan == build_plan(mode, targets, True, CTX)
    assert plan.actions == tuple(sorted(plan.actions, key=lambda a: a.target_id))
    for a in plan.actions:
        assert not a.target_id.startswith("p0-")
        assert a.action in targets[a.target_id].allowed_actions
        assert a.reason
    if mode in ("comfort", "saving", "survival", "vital"):
        assert plan.actions  # situation armed: the checks above ran on entries
