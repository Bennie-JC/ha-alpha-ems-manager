"""Tests for the emergency reserve shared types and constants."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from custom_components.alpha_ems_manager import const
from custom_components.alpha_ems_manager.ems.emergency_reserve.types import (
    ReserveTargets,
    RiskAssessment,
    RiskLevel,
    SourceReport,
    SourceStatus,
    WarningLevel,
)

NOW = datetime(2027, 1, 5, 12, 0, tzinfo=UTC)


def _report(fetched_at, max_age=timedelta(hours=1)):
    return SourceReport("s", SourceStatus.OK, fetched_at, max_age)


def test_defaults_validate():
    ReserveTargets().validate()


@pytest.mark.parametrize(
    "kwargs",
    [
        {"normal": -0.1},
        {"announced": 1.1},
        {"winter": 0.2},
        {"storm": 0.5},
        {"elevated": 0.9},
    ],
)
def test_invalid_targets_rejected(kwargs):
    with pytest.raises(ValueError, match="reserve targets"):
        ReserveTargets(**kwargs).validate()


def test_equal_targets_allowed():
    ReserveTargets(0.5, 0.5, 0.5, 0.5, 0.5).validate()


def test_is_fresh():
    assert not _report(None).is_fresh(NOW)
    assert _report(NOW - timedelta(minutes=59)).is_fresh(NOW)
    assert _report(NOW - timedelta(hours=1)).is_fresh(NOW)
    assert not _report(NOW - timedelta(hours=2)).is_fresh(NOW)


def test_report_defaults_and_frozen():
    r = _report(NOW)
    assert r.warnings == () and r.interruptions == () and r.detail is None
    with pytest.raises(AttributeError):
        r.detail = "x"  # type: ignore[misc]


def test_ordering_and_values():
    assert WarningLevel.YELLOW < WarningLevel.ORANGE < WarningLevel.RED
    assert list(RiskLevel) == sorted(RiskLevel)
    assert [s.value for s in SourceStatus] == [
        "ok",
        "stale",
        "unavailable",
        "not_configured",
        "error",
    ]


def test_constants():
    assert const.DEFAULT_EMERGENCY_RESERVE_ENABLED is False
    assert "other" in const.EMERGENCY_DSO_CHOICES
    targets = ReserveTargets(
        const.DEFAULT_EMERGENCY_TARGET_NORMAL,
        const.DEFAULT_EMERGENCY_TARGET_WINTER,
        const.DEFAULT_EMERGENCY_TARGET_ELEVATED,
        const.DEFAULT_EMERGENCY_TARGET_STORM,
        const.DEFAULT_EMERGENCY_TARGET_ANNOUNCED,
    )
    assert targets == ReserveTargets()


def test_risk_assessment_new_season_fields_default_to_none():
    positional = RiskAssessment(RiskLevel.NORMAL, "normal", "r", None, None, None, NOW)
    assert positional.season_basis is None
    assert positional.season_mean_temp_c is None
    assert positional.season_level is RiskLevel.NORMAL
