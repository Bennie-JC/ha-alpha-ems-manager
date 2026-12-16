"""resolve_efficiency: override, learned (confidence-gated, clamped), default."""

from __future__ import annotations

import pytest

from custom_components.alpha_ems_manager.const import (
    MIN_LEARNED_EFFICIENCY_CONFIDENCE as GATE,
)
from custom_components.alpha_ems_manager.ems.forecast.efficiency_resolve import (
    resolve_efficiency,
)


def test_no_data_returns_configured():
    r = resolve_efficiency(88.0, None, None, None)
    assert (r.value_pct, r.source) == (88.0, "default")


@pytest.mark.parametrize("conf", [None, 0.0, GATE - 0.01, float("nan")])
def test_low_or_missing_confidence_returns_configured(conf):
    r = resolve_efficiency(88.0, None, 0.80, conf)
    assert (r.value_pct, r.source) == (88.0, "default")


def test_learned_used_at_threshold():
    r = resolve_efficiency(88.0, None, 0.80, GATE)
    assert r.value_pct == pytest.approx(80.0)
    assert (r.source, r.confidence) == ("learned", GATE)


@pytest.mark.parametrize(("learned", "expected"), [(0.2, 50.0), (1.4, 100.0)])
def test_learned_is_clamped(learned, expected):
    assert resolve_efficiency(88.0, None, learned, 0.9).value_pct == expected


def test_non_finite_learned_returns_configured():
    r = resolve_efficiency(88.0, None, float("inf"), 0.9)
    assert r.source == "default"


def test_override_wins_even_with_low_confidence():
    r = resolve_efficiency(88.0, 92.0, 0.80, 0.1)
    assert (r.value_pct, r.source) == (92.0, "override")


@pytest.mark.parametrize(("override", "expected"), [(10.0, 50.0), (150.0, 100.0)])
def test_override_is_clamped(override, expected):
    assert resolve_efficiency(88.0, override, 0.8, 0.9).value_pct == expected


def test_bool_override_is_ignored():
    assert resolve_efficiency(88.0, True, None, None).source == "default"


def test_learned_at_bound_resolves_default_via_estimate():
    from custom_components.alpha_ems_manager.ems.forecast.battery_learn import (
        estimate,
    )
    from tests.ems.forecast.test_battery_learn import CONFIGURED, simulate

    est = estimate(simulate(rt=1.3, discharge_ac=0.7), CONFIGURED)
    res = resolve_efficiency(
        90.0, None, est.round_trip, est.confidence.get("round_trip")
    )
    assert res.source == "default"
    assert res.value_pct == 90.0


def test_ac_out_of_range_reason_is_a_defined_constant():
    from custom_components.alpha_ems_manager.ems.forecast import battery_learn
    from custom_components.alpha_ems_manager.ems.forecast.efficiency_resolve import (
        REJECTED_AC_OUT_OF_RANGE,
        REJECTED_AT_BOUND,
    )

    assert REJECTED_AC_OUT_OF_RANGE == "ac_out_of_range"
    assert REJECTED_AC_OUT_OF_RANGE == battery_learn.REJECTED_AC_OUT_OF_RANGE
    assert REJECTED_AT_BOUND == battery_learn.REJECTED_AT_BOUND


def test_rejected_learned_uses_the_visible_range():
    from custom_components.alpha_ems_manager.ems.forecast.efficiency_resolve import (
        REJECTED_AT_BOUND,
        rejected_learned,
    )

    assert rejected_learned(0.98, 0.0) is None
    assert rejected_learned(0.995, 0.0) == (99.5, REJECTED_AT_BOUND)
    assert rejected_learned(0.70, 0.0) == (70.0, REJECTED_AT_BOUND)
    assert rejected_learned(0.975, 0.0) is None
    assert rejected_learned(0.98, 0.8) is None
