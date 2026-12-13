"""Health check engine: ordering, crash isolation, purity."""

from __future__ import annotations

import dataclasses

import pytest

from custom_components.alpha_ems_manager.ems.health import (
    CheckResult,
    HealthInputs,
    register,
    run_checks,
)


class _Fake:
    def __init__(self, group, check_id, severity="ok", boom=False):
        self.group, self.check_id = group, check_id
        self._sev, self._boom = severity, boom

    def run(self, inputs):
        if self._boom:
            raise RuntimeError("secret raw error")
        return [CheckResult(self.check_id, self.group, self._sev, f"k.{self.check_id}")]


def test_sorted_by_group_then_check_id():
    reg: dict = {}
    for g, c in [("b", "z"), ("a", "y"), ("b", "a"), ("a", "b")]:
        register(reg, _Fake(g, c))
    out = run_checks(HealthInputs(), reg)
    assert [(r.group, r.check_id) for r in out] == [
        ("a", "b"),
        ("a", "y"),
        ("b", "a"),
        ("b", "z"),
    ]


def test_crashing_check_is_isolated():
    reg: dict = {}
    register(reg, _Fake("g", "bad", boom=True))
    register(reg, _Fake("g", "good"))
    out = run_checks(HealthInputs(), reg)
    failed = [r for r in out if r.check_id == "check_failed"]
    assert len(failed) == 1
    assert failed[0].severity == "problem"
    assert failed[0].group == "g"
    assert failed[0].params == {"check": "bad"}
    assert "secret raw error" not in repr(failed[0])
    assert any(r.check_id == "good" for r in out)


def test_result_shape_and_frozen():
    r = CheckResult("c", "g", "warning", "health.x", {"n": 1})
    assert r.fix_key == "health.x" and r.params == {"n": 1}
    names = {f.name for f in dataclasses.fields(r)}
    assert names == {"check_id", "group", "severity", "fix_key", "params"}
    with pytest.raises(dataclasses.FrozenInstanceError):
        r.severity = "ok"  # type: ignore[misc]
    with pytest.raises(dataclasses.FrozenInstanceError):
        HealthInputs().now = None  # type: ignore[misc]


def test_empty_registry():
    assert run_checks(HealthInputs(), {}) == []
