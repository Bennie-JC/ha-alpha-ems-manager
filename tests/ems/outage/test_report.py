"""Outage shadow decision report: mode, counts and reason codes only."""

from __future__ import annotations

import json
from types import SimpleNamespace

from custom_components.alpha_ems_manager.ems.outage import report as mod
from custom_components.alpha_ems_manager.ems.outage.plan import Plan, PlannedAction

# Synthetic ids that must never surface in a report.
_IDS = ("switch.test_secret_boiler", "climate.test_zone_a", "Garage Heater")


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
            state_reason="lost sensor.test_grid_voltage_l1",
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


def _step(minute, mode, actions=()):
    from datetime import UTC, datetime

    return _decision(
        actions, mode=mode, at=datetime(2026, 1, 1, 12, minute, tzinfo=UTC)
    )


def test_export_summary_counts_durations_modes_and_safety_hits():
    s = mod.ShadowSummary()
    s.observe(_step(0, "normal"))
    s.observe(
        _step(
            5,
            "saving",
            [
                PlannedAction(_IDS[0], "on", "safety: frost risk, heating kept alive"),
                PlannedAction(_IDS[1], "on", "safety: phase L1 above 3 kW, x"),
                PlannedAction(_IDS[2], "off", "saving mode: ordinary"),
            ],
        )
    )
    s.observe(_step(15, "saving"))
    out = mod.export_summary(s)
    assert out["cycles"] == 3
    assert out["modes_visited"] == ["normal", "saving"]
    assert out["mode_cycles"] == {"normal": 1, "saving": 2}
    assert out["mode_seconds"] == {"normal": 300, "saving": 600}
    assert out["safety_hits"] == {"frost_protection": 1, "phase_limit": 1}
    assert out["safety_hit_total"] == 2
    assert set(out) == {
        "cycles",
        "modes_visited",
        "mode_cycles",
        "mode_seconds",
        "safety_hits",
        "safety_hit_total",
    }
    text = json.dumps(out)
    for ident in _IDS:
        assert ident not in text


def test_export_summary_empty_has_the_same_keys():
    empty = mod.export_summary(None)
    assert empty == mod.export_summary(mod.ShadowSummary())
    assert empty["cycles"] == 0 and empty["safety_hit_total"] == 0
    assert set(empty) == set(mod.export_summary(_filled()))


def _filled():
    s = mod.ShadowSummary()
    s.observe(_step(0, "normal"))
    return s


def test_long_gap_is_not_counted_as_mode_time():
    s = mod.ShadowSummary()
    s.observe(_step(0, "normal"))
    from datetime import UTC, datetime

    s.observe(_decision(mode="saving", at=datetime(2026, 1, 1, 20, 0, tzinfo=UTC)))
    assert mod.export_summary(s)["mode_seconds"]["normal"] == 0
