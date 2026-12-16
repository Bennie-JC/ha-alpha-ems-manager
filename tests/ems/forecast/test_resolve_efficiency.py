"""resolve_efficiency: override, learned (proven), last trusted, default."""

from __future__ import annotations

from datetime import date, timedelta

import pytest

from custom_components.alpha_ems_manager.const import (
    LAST_TRUSTED_MAX_AGE_DAYS,
    MIN_TRUSTED_WINDOWS,
)
from custom_components.alpha_ems_manager.const import (
    MIN_LEARNED_EFFICIENCY_CONFIDENCE as GATE,
)
from custom_components.alpha_ems_manager.ems.forecast.efficiency_resolve import (
    LastTrusted,
    resolve_efficiency,
)

TODAY = date(2027, 3, 10)
W = MIN_TRUSTED_WINDOWS


def test_no_data_returns_configured():
    r = resolve_efficiency(88.0, None, None, None)
    assert (r.value_pct, r.source) == (88.0, "default")


@pytest.mark.parametrize("conf", [None, 0.0, GATE - 0.01, float("nan")])
def test_low_or_missing_confidence_returns_configured(conf):
    r = resolve_efficiency(88.0, None, 0.80, conf)
    assert (r.value_pct, r.source) == (88.0, "default")


def test_learned_used_at_threshold():
    r = resolve_efficiency(88.0, None, 0.80, GATE, windows_valid=W)
    assert r.value_pct == pytest.approx(80.0)
    assert (r.source, r.confidence) == ("learned", GATE)


@pytest.mark.parametrize("learned", [0.2, 0.70, 0.95, 1.4])
def test_learned_outside_ac_range_is_not_used(learned):
    r = resolve_efficiency(88.0, None, learned, 0.9, windows_valid=W)
    assert (r.value_pct, r.source) == (88.0, "default")
    assert r.not_used_reason == "out_of_range"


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


def _lt(value=82.0, days=5, conf=0.8):
    return LastTrusted(value, conf, TODAY - timedelta(days=days))


@pytest.mark.parametrize("windows", [None, 0, W - 1])
def test_thin_evidence_keeps_the_configured_anchor(windows):
    r = resolve_efficiency(88.0, None, 0.80, 0.99, windows_valid=windows)
    assert (r.value_pct, r.source) == (88.0, "default")
    assert r.not_used_reason == "insufficient_evidence"


def test_legacy_call_without_windows_does_not_use_learned():
    r = resolve_efficiency(88.0, None, 0.80, 0.99)
    assert r.source == "default"
    assert r.not_used_reason == "insufficient_evidence"


def test_proven_value_is_learned_without_reason():
    r = resolve_efficiency(88.0, None, 0.82, 0.9, windows_valid=W)
    assert (r.source, r.not_used_reason, r.age_days) == ("learned", None, None)
    assert r.value_pct == pytest.approx(82.0)


@pytest.mark.parametrize(
    ("learned", "conf", "windows", "reason"),
    [
        (0.99, 0.9, W, "out_of_range"),
        (0.80, 0.1, W, "low_confidence"),
        (0.80, 0.9, 1, "insufficient_evidence"),
        (None, None, None, "no_learned_value"),
    ],
)
def test_rejected_value_falls_back_to_last_trusted(learned, conf, windows, reason):
    r = resolve_efficiency(
        88.0, None, learned, conf, windows_valid=windows,
        last_trusted=_lt(days=5), today=TODAY,
    )  # fmt: skip
    assert (r.value_pct, r.source, r.age_days) == (82.0, "last_trusted", 5)
    assert r.confidence == 0.8
    assert r.not_used_reason == reason


def test_last_trusted_valid_on_last_day_expired_after():
    kw = {"windows_valid": 0, "today": TODAY}
    on = resolve_efficiency(
        88.0, None, 0.8, 0.9, last_trusted=_lt(days=LAST_TRUSTED_MAX_AGE_DAYS), **kw
    )
    assert (on.source, on.age_days) == ("last_trusted", LAST_TRUSTED_MAX_AGE_DAYS)
    off = resolve_efficiency(
        88.0, None, 0.8, 0.9,
        last_trusted=_lt(days=LAST_TRUSTED_MAX_AGE_DAYS + 1), **kw,
    )  # fmt: skip
    assert (off.value_pct, off.source, off.age_days) == (88.0, "default", None)


@pytest.mark.parametrize("value", [60.0, 70.0, 95.0, 99.0, float("nan")])
def test_last_trusted_outside_ac_range_is_ignored(value):
    r = resolve_efficiency(88.0, None, None, None, last_trusted=_lt(value), today=TODAY)
    assert (r.value_pct, r.source) == (88.0, "default")


def test_last_trusted_needs_today_and_rejects_future_day():
    assert resolve_efficiency(88.0, None, None, None, last_trusted=_lt()).source == (
        "default"
    )
    r = resolve_efficiency(
        88.0, None, None, None, last_trusted=_lt(days=-1), today=TODAY
    )
    assert r.source == "default"


def test_proven_learned_beats_last_trusted():
    r = resolve_efficiency(
        88.0, None, 0.84, 0.9, windows_valid=W, last_trusted=_lt(), today=TODAY
    )
    assert (r.source, r.age_days) == ("learned", None)


def test_override_beats_last_trusted_and_as_sourced_passes_source():
    r = resolve_efficiency(88.0, 92.0, 0.8, 0.9, last_trusted=_lt(), today=TODAY)
    assert (r.value_pct, r.source) == (92.0, "override")
    lt = resolve_efficiency(88.0, None, None, None, last_trusted=_lt(), today=TODAY)
    assert lt.as_sourced().source == "learned"
