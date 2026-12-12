"""Outage shadow decision report: mode, counts and reason codes only."""

from __future__ import annotations

import json
from types import SimpleNamespace

from custom_components.alpha_ems_manager.ems.outage import report as mod
from custom_components.alpha_ems_manager.ems.outage.plan import Plan, PlannedAction

# Synthetic ids that must never surface in a report.
_IDS = ("switch.secret_boiler", "climate.living_room_zone", "Garage Heater")


def _decision(actions=(), mode="saving", **kw):
    base = {
        "mode": mode,
        "state": "confirmed",
        "shadow": True,
        "state_reason": "all sources lost",
        "mode_reason": "budget low",
        "plan": Plan(mode, tuple(actions)),
    }
    base.update(kw)
    return SimpleNamespace(**base)


def test_report_has_mode_counts_and_reason_codes_only():
    actions = [
        PlannedAction(_IDS[0], "off", f"saving mode: p4 target off {_IDS[0]}"),
        PlannedAction(_IDS[1], "off", "x"),
        PlannedAction(_IDS[2], "pause", "x"),
    ]
    out = mod.build_report(_decision(actions))
    assert out == {
        "mode": "saving",
        "state": "confirmed",
        "shadow": True,
        "applied": False,
        "action_counts": {"off": 2, "pause": 1},
        "action_total": 3,
        "reasons": {"state": "all sources lost", "mode": "budget low"},
    }
    text = json.dumps(out)
    for ident in _IDS:
        assert ident not in text


def test_entity_like_or_odd_reasons_collapse_to_other():
    out = mod.build_report(
        _decision(
            state_reason="lost sensor.grid_voltage_l1",
            mode_reason="x" * 500,
        )
    )
    assert out["reasons"] == {"state": "other", "mode": "other"}
    assert mod.reason_code("Garage Heater!") == "other"
    assert mod.reason_code(None) == "none"
    assert mod.reason_code(5) == "other"


def test_report_is_bounded_and_survives_missing_plan():
    many = [PlannedAction(f"t{i}", f"a{i}", "r") for i in range(100)]
    out = mod.build_report(_decision(many))
    assert len(out["action_counts"]) == mod.MAX_ACTIONS
    assert out["action_total"] == 100
    assert len(json.dumps(out)) < 600
    bare = mod.build_report(_decision(plan=None))
    assert bare["action_counts"] == {} and bare["action_total"] == 0
