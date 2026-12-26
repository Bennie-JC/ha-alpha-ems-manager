"""``summarize`` carries the reason and params of each failing check."""

from __future__ import annotations

import json

from custom_components.alpha_ems_manager.ems.health import (
    SEVERITY_OK,
    SEVERITY_WARNING,
    CheckResult,
)
from custom_components.alpha_ems_manager.ems_runtime.health_collect import summarize


def _solver(key: str, **params: object) -> CheckResult:
    return CheckResult("solver", "system", SEVERITY_WARNING, key, params)


def test_failing_solver_carries_reason_and_params() -> None:
    summary = summarize([_solver("health.solve_fallback", reason="infeasible")])
    assert summary["failing"] == [
        {
            "group": "system",
            "check": "solver",
            "severity": "warning",
            "reason": "health.solve_fallback",
            "params": {"reason": "infeasible"},
        }
    ]
    assert summary["status"] == "warning"
    assert (summary["ok"], summary["warning"], summary["problem"]) == (0, 1, 0)


def test_none_and_all_ok_inputs() -> None:
    assert summarize(None) is None
    ok = CheckResult("solver", "system", SEVERITY_OK, "health.ok")
    summary = summarize([ok])
    assert summary["failing"] == []
    assert summary["ok"] == 1


def test_two_results_of_one_check_give_two_ordered_items() -> None:
    slow = _solver("health.solve_slow", seconds=9)
    fallback = _solver("health.solve_fallback", reason="infeasible")
    first = summarize([slow, fallback])
    again = summarize([fallback, slow, slow])
    assert [i["reason"] for i in first["failing"]] == [
        "health.solve_fallback",
        "health.solve_slow",
    ]
    assert first["failing"] == again["failing"]
    assert first["warning"] == 2


def test_summary_is_json_serialisable_with_odd_params() -> None:
    summary = summarize([_solver("health.x", obj=object(), n=1, f=0.5)])
    params = summary["failing"][0]["params"]
    assert params["n"] == 1 and params["f"] == 0.5
    assert isinstance(params["obj"], str)
    json.dumps(summary)
