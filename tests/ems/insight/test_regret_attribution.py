"""Tests for the regret attribution (pure, synthetic numbers only)."""

from __future__ import annotations

import ast
import math
from pathlib import Path

from custom_components.alpha_ems_manager.ems.insight import regret_attribution as ra

EV = {
    "load_planned_kwh": 1.0,
    "load_actual_kwh": 1.5,
    "pv_planned_kwh": 0.4,
    "pv_actual_kwh": 0.2,
    "price_planned": 0.20,
    "price_actual": 0.30,
    "battery_planned_kwh": 0.5,
}


def _regret(quarters, split="computed", **extra):
    rec = {"split": split, "quarters": quarters}
    rec.update(extra)
    return rec


def _cells():
    return {
        "q1": {"execution": 0.10, "forecast": 0.30, "model_threshold": 0.05},
        "q2": {"execution": -0.02, "forecast": -0.10, "model_threshold": 0.01},
    }


def _total(cells):
    return sum(sum(c.values()) for c in cells.values())


def test_section_name():
    assert ra.SECTION_ATTRIBUTION == "attribution"


def test_sum_equals_ladder_regret():
    cells = _cells()
    out = ra.build_attribution(_regret(cells), {"q1": EV, "q2": EV}, set())
    assert out["split"] == "computed"
    cats = out["categories"]
    total = sum(cats[c]["value"] for c in ra.CATEGORIES if c != ra.CAT_NON_EXECUTABLE)
    assert math.isclose(total, _total(cells), abs_tol=0.01)
    assert cats["unknown"]["value"] == 0
    assert cats["execution"]["value"] == 0.08
    assert cats["model"]["basis"] == "ladder_cell"
    assert cats["price"]["basis"] == "apportioned"
    # q1 weights: load 0.15, pv 0.06, price 0.05
    q1 = out["quarters"]["q1"]
    assert math.isclose(q1["forecast_load"], 0.30 * 0.15 / 0.26, abs_tol=1e-6)
    assert math.isclose(
        q1["forecast_load"] + q1["forecast_pv"] + q1["price"], 0.30, abs_tol=1e-9
    )


def test_negative_cells_keep_sign():
    out = ra.build_attribution(_regret(_cells()), {"q2": EV}, set())
    q2 = out["quarters"]["q2"]
    assert q2["execution"] == -0.02
    assert q2["forecast_load"] < 0 and q2["forecast_pv"] < 0 and q2["price"] < 0


def test_each_missing_input_goes_to_unknown():
    for key in ra.EVIDENCE_KEYS:
        ev = dict(EV)
        del ev[key]
        out = ra.build_attribution(_regret(_cells()), {"q1": ev, "q2": EV}, set())
        q1 = out["quarters"]["q1"]
        assert q1["unknown"] == 0.30, key
        assert q1["unknown_reason"] == "missing_evidence"
        assert q1["forecast_load"] == q1["forecast_pv"] == q1["price"] == 0
    out = ra.build_attribution(_regret(_cells()), {}, set())
    assert out["categories"]["unknown"]["reasons"] == {"missing_evidence": 2}
    assert out["categories"]["forecast_load"]["value"] == 0


def test_none_value_counts_as_missing():
    ev = dict(EV, pv_actual_kwh=None)
    out = ra.build_attribution(_regret(_cells()), {"q1": ev}, set())
    assert out["quarters"]["q1"]["unknown"] == 0.30


def test_all_zero_weights_go_to_unknown():
    ev = dict(EV, load_actual_kwh=1.0, pv_actual_kwh=0.4, price_actual=0.20)
    out = ra.build_attribution(_regret(_cells()), {"q1": ev}, set())
    q1 = out["quarters"]["q1"]
    assert q1["unknown"] == 0.30
    assert q1["unknown_reason"] == "zero_weights"
    assert q1["forecast_load"] == 0


def test_unavailable_ladder():
    reg = _regret(
        {},
        split="unavailable",
        failed_step="issued",
        failure_reasons={"issued": "no_issued_plan"},
    )
    out = ra.build_attribution(reg, {"q1": EV})
    assert out["split"] == "unavailable"
    assert out["reason"] == "no_issued_plan"
    assert out["categories"] == {} and out["quarters"] == {}
    assert ra.build_attribution(None)["split"] == "unavailable"
    assert ra.build_attribution({"split": "computed", "quarters": 5})["reason"]


def test_non_executable_only_when_flagged():
    out = ra.build_attribution(_regret(_cells()), {"q1": EV, "q2": EV}, {"q1"})
    assert out["quarters"]["q1"]["non_executable"] == 0.10
    assert out["quarters"]["q1"]["execution"] == 0
    assert out["quarters"]["q2"]["non_executable"] == 0
    assert out["quarters"]["q2"]["execution"] == -0.02
    assert out["categories"]["non_executable"]["value"] == 0.10
    assert out["categories"]["non_executable"]["basis"] == "caller_flag"


def test_no_flag_set_is_not_computed_not_zero():
    out = ra.build_attribution(_regret(_cells()), {"q1": EV, "q2": EV})
    nx = out["categories"]["non_executable"]
    assert nx["reason"] == "no_signal" and "value" not in nx
    assert out["quarters"]["q1"]["non_executable"] is None
    assert out["quarters"]["q1"]["execution"] == 0.10


def test_ladder_input_not_mutated():
    reg = _regret(_cells())
    before = repr(reg)
    ra.build_attribution(reg, {"q1": EV}, {"q1"})
    assert repr(reg) == before


def test_module_is_pure():
    src = Path(ra.__file__).read_text()
    mods = [
        n.module or ""
        for n in ast.walk(ast.parse(src))
        if isinstance(n, ast.ImportFrom)
    ] + [
        a.name
        for n in ast.walk(ast.parse(src))
        if isinstance(n, ast.Import)
        for a in n.names
    ]
    assert not any("homeassistant" in m or "custom_components" in m for m in mods)
    assert "open(" not in src
