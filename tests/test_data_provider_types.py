"""Invariants of the data provider foundation types."""

from __future__ import annotations

import ast
import dataclasses
from pathlib import Path

import pytest

from custom_components.alpha_ems_manager.data_provider import reasons
from custom_components.alpha_ems_manager.data_provider.types import (
    Kind,
    Reading,
    reading,
)

PKG = Path(reasons.__file__).parent


def test_none_without_reason_raises():
    with pytest.raises(ValueError, match="reason"):
        reading("q", Kind.MEASURED, None)


def test_value_with_reason_raises():
    with pytest.raises(ValueError, match="reason"):
        reading("q", Kind.MEASURED, 1.0, "kWh", reason="x")


def test_valid_combinations():
    assert reading("q", Kind.FORECAST, 1.0, "kWh").value == 1.0
    r = reading("q", Kind.PLANNED, None, reason=reasons.REASON_NOT_PLANNED)
    assert r.reason == "not_planned" and r.value is None
    assert reading("q", Kind.REALISED, 0.0).value == 0.0


def test_kind_members_and_frozen():
    assert {k.value for k in Kind} == {"measured", "forecast", "planned", "realised"}
    r = reading("q", Kind.MEASURED, 1.0)
    with pytest.raises(dataclasses.FrozenInstanceError):
        r.value = 2.0  # type: ignore[misc]
    assert isinstance(r, Reading)


def test_reason_codes():
    expected = {
        "no_flows_yet",
        "not_configured",
        "no_deferrable_device",
        "learning_in_progress",
        "plan_not_available",
        "not_planned",
        "learned_rejected",
        "first_day_in_progress",
        "no_investment_configured",
        "no_realised_benefit",
        "no_realised_source",
        "battery_investment_not_configured",
    }
    assert expected <= set(reasons.REASON_CODES)
    # The catalogue also holds every code of sensor_provider.
    assert {"no_soc_source", "no_plan_yet", "no_pv"} <= set(reasons.REASON_CODES)


def test_no_homeassistant_import():
    for path in PKG.glob("*.py"):
        for node in ast.walk(ast.parse(path.read_text())):
            names = []
            if isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom):
                names = [node.module or ""]
            assert not any(n.split(".")[0] == "homeassistant" for n in names), path


def test_every_reason_code_has_english_en_and_nl_text():
    import json

    from custom_components.alpha_ems_manager import sensor_provider

    root = Path(sensor_provider.__file__).parent / "translations"
    codes = set(reasons.REASON_CODES)
    assert codes == set(sensor_provider.UNAVAILABLE_REASONS)
    for lang in ("en", "nl"):
        data = json.loads((root / f"{lang}.json").read_text())
        options = data["selector"]["unavailable_reason"]["options"]
        assert codes <= set(options), (lang, codes - set(options))
