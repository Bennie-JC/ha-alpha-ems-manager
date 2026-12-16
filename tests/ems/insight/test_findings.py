"""Quarter and day findings: thresholds, labels, reasons, 2026 and 2027."""

from __future__ import annotations

import pytest

from custom_components.alpha_ems_manager.ems.insight.findings import (
    DAY_FINDING_MIN_EUR,
    QUARTER_FINDING_MIN_EUR,
    REASON_NO_REGRET,
    build_findings,
    findings_counts,
)
from custom_components.alpha_ems_manager.ems.insight.regret_ladder import (
    STEP_CONSTRAINED,
    STEP_ISSUED,
    STEP_REALISED,
    STEP_UNCONSTRAINED,
    LadderInput,
    build_regret_record,
    unavailable_record,
)

EPS = 0.001


def _record(realised: list[float], issued: list[float] | None = None) -> dict:
    """Regret record: ``issued`` defaults to the realised costs (no execution part)."""
    n = len(realised)
    labels = [f"{i // 4:02d}:{15 * (i % 4):02d}" for i in range(n)]
    zero = [0.0] * n
    costs = {
        STEP_REALISED: realised,
        STEP_ISSUED: realised if issued is None else issued,
        STEP_CONSTRAINED: zero,
        STEP_UNCONSTRAINED: zero,
    }
    return build_regret_record(LadderInput(costs, labels))


def test_constants_are_the_named_values() -> None:
    assert QUARTER_FINDING_MIN_EUR == 0.10
    assert DAY_FINDING_MIN_EUR == 0.50


def test_quarter_exactly_at_threshold_is_listed_just_below_is_not() -> None:
    at = build_findings(_record([QUARTER_FINDING_MIN_EUR, 0.0]))
    below = build_findings(_record([QUARTER_FINDING_MIN_EUR - EPS, 0.0]))
    assert list(at["quarters"]) == ["00:00"]
    assert below["quarters"] == {}


def test_quarter_threshold_applies_to_the_absolute_regret() -> None:
    found = build_findings(_record([-QUARTER_FINDING_MIN_EUR, 0.0]))
    assert found["quarters"]["00:00"]["regret_eur"] == -QUARTER_FINDING_MIN_EUR


def test_day_exactly_at_threshold_is_listed_just_below_is_not() -> None:
    n = 10
    at = build_findings(_record([DAY_FINDING_MIN_EUR / n] * n))
    below = build_findings(_record([(DAY_FINDING_MIN_EUR - EPS) / n] * n))
    assert at["day"]["regret_eur"] == DAY_FINDING_MIN_EUR
    assert below["day"] == {"listed": False}
    assert at["quarters"] == {}  # each quarter is far below its own threshold


def test_each_finding_has_a_value_label_and_a_reason_code() -> None:
    rec = _record([0.6, 0.0, 0.0, 0.0], issued=[0.0, 0.0, 0.0, 0.0])
    out = build_findings(rec)
    for finding in (out["day"], out["quarters"]["00:00"]):
        assert finding["label"] == "model"
        assert finding["reason"] == "dominant_execution"


def test_reason_names_the_dominant_component() -> None:
    out = build_findings(_record([0.5, 0.0], issued=[0.4, 0.0]))
    assert out["quarters"]["00:00"]["reason"] == "dominant_forecast"


def test_uncomputable_quarters_are_not_computed_with_a_reason() -> None:
    out = build_findings(unavailable_record("boom"))
    assert out["quarters"] == {
        "label": "not computed",
        "reason": "split_unavailable:realised",
    }
    assert out["day"]["label"] == "not computed" and out["day"]["reason"]


def test_missing_regret_section_is_not_computed() -> None:
    out = build_findings(None)
    assert out["day"]["reason"] == REASON_NO_REGRET
    assert out["quarters"]["reason"] == REASON_NO_REGRET


def test_failed_middle_step_keeps_day_but_not_quarters() -> None:
    costs = {
        STEP_REALISED: [0.6],
        STEP_ISSUED: None,
        STEP_CONSTRAINED: [0.0],
        STEP_UNCONSTRAINED: [0.0],
    }
    out = build_findings(build_regret_record(LadderInput(costs, ["00:00"])))
    assert out["day"]["regret_eur"] == 0.6
    assert out["quarters"]["label"] == "not computed"


def test_findings_only_use_the_regret_section_figures() -> None:
    rec = _record([0.3, 0.0])
    rec["regret_eur"] = {"value": 7.0, "label": "model"}
    assert build_findings(rec)["day"]["regret_eur"] == 7.0


@pytest.mark.parametrize("year", [2026, 2027])
def test_synthetic_years_apply_thresholds_to_the_labelled_figure(year: int) -> None:
    # The year does not enter the rule; a day record of each year is judged
    # on its own labelled regret figure, never mixed with another figure.
    rec = _record([0.2, 0.0, 0.0, 0.4] + [0.0] * 8)
    rec["regret_eur"]["label"] = "model"
    out = build_findings(rec)
    assert out["day"]["regret_eur"] == 0.6 and out["day"]["label"] == "model"
    assert sorted(out["quarters"]) == ["00:00", "00:45"]
    days = {f"{year}-03-01": out}
    counts = findings_counts(d for d in days.values())
    assert counts == {"findings_quarter": 2, "findings_day": 1}


def test_counts_skip_not_computed_and_below_threshold() -> None:
    sections = [
        build_findings(unavailable_record("x")),
        build_findings(_record([0.01, 0.0])),
        build_findings(None),
        "junk",
    ]
    assert findings_counts(sections) == {"findings_quarter": 0, "findings_day": 0}
