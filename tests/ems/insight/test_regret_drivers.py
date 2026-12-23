"""Top planning-regret quarters of the last closed day (synthetic data only)."""

from __future__ import annotations

import json
import math

import pytest

from custom_components.alpha_ems_manager.ems.insight.regret_drivers import (
    planning_regret_drivers,
)
from custom_components.alpha_ems_manager.ems.insight.report import _comparison


def _cell(v: float) -> dict:
    return {"value": v}


def _regret(per_q: dict[str, tuple[float, float]], split="computed") -> dict:
    fc = sum(a for a, _ in per_q.values())
    mt = sum(b for _, b in per_q.values())
    return {
        "split": split,
        "components": {
            "execution": _cell(0.1),
            "forecast": _cell(fc),
            "model_threshold": _cell(mt),
        },
        "quarters": {
            k: {"execution": 0.0, "forecast": a, "model_threshold": b}
            for k, (a, b) in per_q.items()
        },
    }


def _seven():
    return {
        f"q{i}": (v, w)
        for i, (v, w) in enumerate(
            [
                (0.1, 0.01),
                (0.3, 0.02),
                (-0.05, 0.0),
                (0.2, 0.2),
                (0.0, 0.5),
                (0.04, 0.03),
                (0.011111111, 0.0),
            ]
        )
    }


def test_top_five_sorted_descending_with_stored_values():
    out = planning_regret_drivers(_regret(_seven()))
    assert [q["quarter"] for q in out["quarters"]] == ["q4", "q3", "q1", "q0", "q5"]
    assert out["quarters_total"] == 7
    first = out["quarters"][0]
    assert first == {
        "quarter": "q4",
        "forecast_eur": 0.0,
        "model_threshold_eur": 0.5,
        "planning_eur": 0.5,
    }
    planning = [q["planning_eur"] for q in out["quarters"]]
    assert planning == sorted(planning, reverse=True)
    json.dumps(out)


def test_values_not_rounded_again():
    r = _regret({"a": (0.123456789, 0.0), "b": (0.0, 0.0)})
    out = planning_regret_drivers(r)
    assert out["quarters"][0]["forecast_eur"] == 0.123456789


def test_top_share_finite_and_computed():
    out = planning_regret_drivers(_regret(_seven()))
    total = out["planning_total_eur"]
    top = sum(q["planning_eur"] for q in out["quarters"])
    assert math.isfinite(out["top_share"])
    assert out["top_share"] == pytest.approx(top / total)


def test_top_share_none_when_total_about_zero():
    out = planning_regret_drivers(_regret({"a": (0.2, 0.0), "b": (-0.2, 0.0)}))
    assert out["top_share"] is None
    assert len(out["quarters"]) == 2


def test_fewer_quarters_than_n():
    out = planning_regret_drivers(_regret({"a": (0.2, 0.1)}))
    assert len(out["quarters"]) == 1 and out["top_share"] == pytest.approx(1.0)


@pytest.mark.parametrize(
    "regret",
    [
        None,
        "x",
        {},
        _regret({"a": (1.0, 1.0)}, split="unavailable"),
        {**_regret({"a": (1.0, 1.0)}), "quarters": None},
        {**_regret({"a": (1.0, 1.0)}), "quarters": {}},
        {**_regret({"a": (1.0, 1.0)}), "quarters": {"a": 3}},
        {**_regret({"a": (1.0, 1.0)}), "quarters": {"a": {"forecast": 1.0}}},
        {
            **_regret({"a": (1.0, 1.0)}),
            "quarters": {"a": {"forecast": "x", "model_threshold": 1}},
        },
        {
            **_regret({"a": (1.0, 1.0)}),
            "quarters": {"a": {"forecast": float("nan"), "model_threshold": 1}},
        },
        {"split": "computed", "components": {}, "quarters": {"a": {}}},
    ],
)
def test_unavailable_or_malformed_is_none(regret):
    assert planning_regret_drivers(regret) is None


def _record():
    return {"realised_cost_eur": {"value": 1.0, "label": "derived"}}


def test_comparison_exposes_field_and_keeps_other_keys():
    regret = _regret(_seven())
    with_regret = _comparison("2026-01-01", _record(), regret)
    without = _comparison("2026-01-01", _record(), None)
    assert with_regret["planning_regret_drivers"] == planning_regret_drivers(regret)
    assert without["planning_regret_drivers"] is None
    a = {k: v for k, v in with_regret.items() if k != "planning_regret_drivers"}
    b = {k: v for k, v in without.items() if k != "planning_regret_drivers"}
    assert a == b
    assert _comparison(None, None, regret)["planning_regret_drivers"] is None


def test_docs_name_the_field_in_both_languages():
    from pathlib import Path

    for lang in ("en", "nl"):
        text = Path(f"docs/{lang}/diagnostics.md").read_text()
        assert "planning_regret_drivers" in text
