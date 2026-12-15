"""The unknown emergency next change says ``no_change_planned`` when it is."""

from __future__ import annotations

import dataclasses
from types import SimpleNamespace

import pytest

from custom_components.alpha_ems_manager.data_provider.reasons import REASON_CODES
from custom_components.alpha_ems_manager.ems.emergency_reserve.types import (
    RiskAssessment,
    RiskLevel,
)
from custom_components.alpha_ems_manager.sensor_provider import (
    UNAVAILABLE_REASONS,
    unavailable_reason,
)
from tests.test_emergency_reserve_sensors import NOW, _decision


def _code(decision) -> str:
    coordinator = SimpleNamespace(emergency_reserve=decision)
    return unavailable_reason(coordinator, "emergency_next_change")["code"]


def _no_change(decision):
    return dataclasses.replace(decision, next_change_at=None, next_change_frac=None)


def test_code_is_catalogued() -> None:
    assert "no_change_planned" in REASON_CODES
    assert "no_change_planned" in UNAVAILABLE_REASONS


def test_on_raised_without_next_change() -> None:
    assert _code(_no_change(_decision())) == "no_change_planned"


def test_on_not_raised_without_next_change() -> None:
    not_raised = dataclasses.replace(
        _no_change(_decision()),
        risk=RiskAssessment(RiskLevel.NORMAL, "normal", "", NOW, NOW, None, NOW),
    )
    assert _code(not_raised) == "no_change_planned"


def test_reserve_off_or_without_decision() -> None:
    assert _code(None) == "no_reserve_projection"
    off = dataclasses.replace(_no_change(_decision()), enabled=False)
    assert _code(off) == "no_reserve_projection"


def test_every_source_failed() -> None:
    decision = _no_change(_decision())
    failed = tuple(dataclasses.replace(s, status="failed") for s in decision.sources)
    if not failed:
        pytest.skip("fixture has no sources")
    assert (
        _code(dataclasses.replace(decision, sources=failed)) == "no_reserve_projection"
    )
