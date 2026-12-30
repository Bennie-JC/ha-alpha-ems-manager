"""Pure cloudiness shadow: bounds, alpha, minimum days, unknown class, classifier."""

from __future__ import annotations

import pytest

from custom_components.alpha_ems_manager.ems.forecast import pv, pv_cloud_shadow
from custom_components.alpha_ems_manager.ems.forecast import pv_day_class as cls
from custom_components.alpha_ems_manager.ems.forecast.pv_cloud_shadow import (
    MIN_CELL_DAYS,
    CloudRatio,
    cloud_shadow_block,
    learn,
)

DAYLIGHT = [24 <= i < 72 for i in range(96)]
VALID = ["valid"] * 96


def _day(kind: str, factor: float) -> dict:
    """A synthetic day whose actual is ``factor`` times the forecast."""
    pred = [1.0 if d else 0.0 for d in DAYLIGHT]
    if kind == "cloudy":
        pred = [p * (1.0 if i % 2 else 0.2) for i, p in enumerate(pred)]
    actual = [p * factor for p in pred]
    return {"predicted": pred, "actual": actual, "status": VALID, "daylight": DAYLIGHT}


def test_synthetic_days_have_the_expected_class() -> None:
    d = _day("clear", 1.0)
    assert cls.classify_day(d["actual"], d["daylight"], d["status"]) == "clear"
    d = _day("cloudy", 1.0)
    assert cls.classify_day(d["actual"], d["daylight"], d["status"]) == "cloudy"


def test_ratio_is_bounded_and_uses_the_array_correction_alpha() -> None:
    model = CloudRatio()
    assert model.alpha == pv.ArrayCorrection().alpha == pv.DEFAULT_ALPHA
    for _ in range(40):
        d = _day("clear", 10.0)
        model.update_day("clear", d["predicted"], d["actual"], d["status"])
    assert model.ratio("clear", "midday") == pv.FACTOR_MAX
    low = CloudRatio()
    for _ in range(40):
        d = _day("clear", 0.01)
        low.update_day("clear", d["predicted"], d["actual"], d["status"])
    assert low.ratio("clear", "midday") == pv.FACTOR_MIN


def test_one_step_matches_array_correction() -> None:
    model = CloudRatio()
    d = _day("clear", 1.2)
    model.update_day("clear", d["predicted"], d["actual"], d["status"])
    expected = (1 - pv.DEFAULT_ALPHA) * 1.0 + pv.DEFAULT_ALPHA * 1.2
    assert model._ratio[("clear", "midday")] == pytest.approx(expected)


def test_cell_below_five_days_has_no_ratio() -> None:
    days = [_day("clear", 1.2) for _ in range(MIN_CELL_DAYS - 1)]
    model = learn(days)
    assert model.ratio("clear", "midday") is None
    block = cloud_shadow_block(days)
    cell = block["classes"]["clear"]["midday"]
    assert cell == {"status": "insufficient_days", "days": MIN_CELL_DAYS - 1}
    assert "ratio" not in cell
    assert block["classes"]["cloudy"]["midday"]["days"] == 0
    only = block["yesterday"]["day_parts"]["midday"]
    assert only["status"] == "insufficient_days"
    assert "would_be_kwh" not in only and "ratio" not in only


def test_fifth_day_makes_the_cell_report_a_ratio() -> None:
    block = cloud_shadow_block([_day("clear", 1.2) for _ in range(MIN_CELL_DAYS)])
    cell = block["classes"]["clear"]["midday"]
    assert cell["status"] == "ok" and cell["days"] == MIN_CELL_DAYS
    assert 1.0 < cell["ratio"] <= 1.5


def test_unknown_days_never_update_a_ratio() -> None:
    unknown = {
        "predicted": [1.0] * 96,
        "actual": [2.0] * 96,
        "status": ["actual_missing"] * 96,
        "daylight": DAYLIGHT,
    }
    assert cls.classify_day(unknown["actual"], DAYLIGHT, unknown["status"]) == "unknown"
    model = learn([unknown] * 10)
    assert model.to_dict()["cells"] == []
    direct = CloudRatio()
    direct.update_day("unknown", [1.0] * 96, [2.0] * 96, VALID)
    assert direct.to_dict()["cells"] == []
    block = cloud_shadow_block([unknown] * 10)
    assert block["yesterday"]["class"] == "unknown"
    assert all(
        c["status"] == "insufficient_days"
        for k in pv_cloud_shadow.CLASSES
        for c in block["classes"][k].values()
    )


def test_would_be_uses_only_earlier_days_and_scales_the_live_series() -> None:
    days = [_day("clear", 1.2) for _ in range(MIN_CELL_DAYS)] + [_day("clear", 1.2)]
    part = cloud_shadow_block(days)["yesterday"]["day_parts"]["midday"]
    prior = learn(days[:-1]).ratio("clear", "midday")
    assert part["ratio"] == pytest.approx(prior, abs=1e-4)
    assert part["would_be_kwh"] == pytest.approx(part["live_kwh"] * prior, abs=1e-3)
    assert part["would_be_error_kwh"] == pytest.approx(
        part["would_be_kwh"] - part["actual_kwh"], abs=1e-3
    )
    assert part["live_error_kwh"] == pytest.approx(
        part["live_kwh"] - part["actual_kwh"], abs=1e-3
    )
    assert abs(part["would_be_error_kwh"]) < abs(part["live_error_kwh"])


def test_state_round_trip_and_empty_history() -> None:
    model = learn([_day("cloudy", 0.8) for _ in range(6)])
    assert CloudRatio.from_dict(model.to_dict()).to_dict() == model.to_dict()
    assert cloud_shadow_block([])["yesterday"] is None
    with pytest.raises(ValueError, match="alpha"):
        CloudRatio(alpha=2.0)


def test_classifier_is_the_one_from_pv_day_class() -> None:
    assert pv_cloud_shadow.classify_day is cls.classify_day
    from custom_components.alpha_ems_manager.ems.forecast import pv_error_report

    assert pv_cloud_shadow.classify_day is pv_error_report.classify_day
