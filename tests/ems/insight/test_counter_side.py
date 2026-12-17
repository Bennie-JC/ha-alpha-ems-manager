"""Counter-side classification: synthetic windows, pure."""

from __future__ import annotations

from itertools import pairwise

import pytest

from custom_components.alpha_ems_manager.ems.insight.counter_side import (
    CounterSample,
    CounterWindow,
    classify_counter_side,
    delta_problem,
)

FALLBACK = 50.0


def _s(h, c, d, soc, acc, acd) -> CounterSample:
    return CounterSample(h, c, d, soc, acc, acd)


def _classify(samples, charge_kw=5.0, discharge_kw=5.0):
    return classify_counter_side(samples, charge_kw, discharge_kw, FALLBACK)


def test_counters_matching_soc_energy_give_dc() -> None:
    # Charged 8 kWh, discharged 2 kWh on the DC side: SoC +6. The AC flow
    # integral shows 9 / 1.5 (losses), net 7.5.
    samples = [
        _s(0.0, 100.0, 50.0, 4.0, 0.0, 0.0),
        _s(2.0, 104.0, 51.0, 7.0, 4.5, 0.8),
        _s(4.0, 108.0, 52.0, 10.0, 9.0, 1.5),
        _s(4.25, 108.0, 52.0, 10.0, 9.0, 1.5),
    ]
    # window 4.25 h; counter net = 8 - 2 = 6 == SoC delta 6; AC net 7.5
    result = _classify(samples)
    assert result.side == "dc"
    assert result.reason == "matches_soc_energy"


def test_counters_matching_ac_balance_give_ac() -> None:
    # Counter net 7.5 == AC net; SoC delta only 6.
    samples = [
        _s(0.0, 100.0, 50.0, 4.0, 0.0, 0.0),
        _s(2.0, 104.5, 50.8, 7.0, 4.5, 0.8),
        _s(4.0, 109.0, 51.5, 10.0, 9.0, 1.5),
    ]
    result = _classify(samples)
    assert result.side == "ac"
    assert result.reason == "matches_ac_balance"


def test_both_matching_is_ambiguous_and_neither_is_no_match() -> None:
    same = [
        _s(0.0, 0.0, 0.0, 4.0, 0.0, 0.0),
        _s(2.0, 2.0, 0.0, 6.0, 2.0, 0.0),
        _s(4.0, 4.0, 0.0, 8.0, 4.0, 0.0),
    ]
    assert _classify(same).reason == "ambiguous"
    neither = [
        _s(0.0, 0.0, 0.0, 4.0, 0.0, 0.0),
        _s(2.0, 4.0, 0.0, 6.0, 2.0, 0.0),
        _s(4.0, 8.0, 0.0, 8.0, 4.0, 0.0),
    ]
    assert _classify(neither).side == "undetermined"
    assert _classify(neither).reason == "no_match"


@pytest.mark.parametrize(
    ("previous", "current", "reason"),
    [
        (10.0, 9.9, "negative_delta"),
        (10.0, 12.0, "over_power_delta"),  # 2 kWh in 15 min at 5 kW (1.25 max)
        (10.0, "unavailable", "non_numeric"),
        (None, 10.0, "non_numeric"),
        (10.0, float("nan"), "non_numeric"),
        (10.0, True, "non_numeric"),
        (10.0, 11.0, None),
    ],
)
def test_delta_problem(previous, current, reason) -> None:
    assert delta_problem(previous, current, 0.25, 5.0) == reason


@pytest.mark.parametrize(
    ("bad", "reason"),
    [
        (99.0, "negative_delta"),
        (None, "non_numeric"),
        ("unknown", "non_numeric"),
        (140.0, "over_power_delta"),
    ],
)
def test_bad_step_is_rejected_never_counted_as_zero(bad, reason) -> None:
    samples = [
        _s(0.0, 100.0, 50.0, 4.0, 0.0, 0.0),
        _s(2.0, bad, 51.0, 7.0, 4.5, 0.8),
        _s(4.0, 108.0, 52.0, 10.0, 9.0, 1.5),
    ]
    result = _classify(samples)
    assert result.side == "undetermined"
    assert result.reason == reason


def test_unset_limit_falls_back_to_the_global_ceiling() -> None:
    samples = [
        _s(0.0, 0.0, 0.0, 4.0, 0.0, 0.0),
        _s(2.0, 40.0, 0.0, 7.0, 4.5, 0.0),  # 40 kWh in 2 h: 20 kW
        _s(4.0, 80.0, 0.0, 10.0, 9.0, 0.0),
    ]
    assert _classify(samples, None, None).reason != "over_power_delta"
    assert _classify(samples, 5.0, 5.0).reason == "over_power_delta"


def test_short_window_small_delta_and_missing_inputs_are_undetermined() -> None:
    assert _classify([]).reason == "window_too_short"
    short = [_s(0.0, 0, 0, 4, 0, 0), _s(1.0, 1, 0, 5, 1, 0)]
    assert _classify(short).reason == "window_too_short"
    small = [_s(0.0, 0, 0, 4, 0, 0), _s(4.0, 0.2, 0, 4, 0, 0)]
    assert _classify(small).reason == "delta_too_small"
    no_soc = [_s(0.0, 0, 0, None, 0, 0), _s(4.0, 4, 0, None, 4, 0)]
    assert _classify(no_soc).reason == "no_soc"
    no_ac = [_s(0.0, 0, 0, 4, None, None), _s(4.0, 4, 0, 8, None, None)]
    assert _classify(no_ac).reason == "no_balance"


def test_window_integrates_ac_flow_and_resets_on_a_silence() -> None:
    window = CounterWindow(min_gap_hours=0.25)
    for i in range(0, 61):  # one tick per minute (1/60 h) at 3 kW charge
        window.record(i / 60.0, i * 0.05, 0.0, 5.0, 3.0, 0.0)
    samples = window.samples
    assert samples[0].ac_charge_kwh == 0.0
    assert samples[-1].ac_charge_kwh == pytest.approx(3.0)
    assert all(b.hours - a.hours >= 0.25 - 1e-9 for a, b in pairwise(samples))
    window.record(10.0, 0.0, 0.0, 5.0, 3.0, 0.0)  # long silence
    assert len(window.samples) == 1


def _ac_window(charge=9.0, discharge=7.2, soc_gain=0.0):
    # AC counters: charge/discharge deltas match the AC balance of the window.
    return [
        _s(0.0, 100.0, 50.0, 4.0, 0.0, 0.0),
        _s(
            2.0,
            100.0 + charge / 2,
            50.0 + discharge / 2,
            4.0 + soc_gain / 2,
            charge / 2,
            discharge / 2,
        ),
        _s(4.0, 100.0 + charge, 50.0 + discharge, 4.0 + soc_gain, charge, discharge),
    ]


def test_ac_round_trip_from_known_counters() -> None:
    from custom_components.alpha_ems_manager.ems.insight.counter_side import (
        SOURCE_COUNTERS,
        ac_round_trip,
    )

    samples = _ac_window(charge=9.0, discharge=7.2)  # 7.2 / 9.0 = 0.8
    verdict = _classify(samples)
    assert verdict.side == "ac"
    found = ac_round_trip(samples, verdict)
    assert found.value == pytest.approx(0.8, abs=1e-6)
    assert 0 < found.confidence <= 0.6
    assert SOURCE_COUNTERS == "counters"


def test_ac_round_trip_corrects_for_stored_energy() -> None:
    from custom_components.alpha_ems_manager.ems.insight.counter_side import (
        ac_round_trip,
    )

    # 10 in, 2 stored, 6.4 out: 6.4 / 8 = 0.8
    samples = _ac_window(charge=10.0, discharge=6.4, soc_gain=2.0)
    verdict = _classify(samples)
    assert verdict.side == "ac"
    assert ac_round_trip(samples, verdict).value == pytest.approx(0.8, abs=1e-6)


def test_ac_round_trip_needs_an_ac_verdict() -> None:
    from custom_components.alpha_ems_manager.ems.insight.counter_side import (
        CounterSide,
        ac_round_trip,
    )

    samples = _ac_window()
    for side in ("dc", "undetermined"):
        found = ac_round_trip(samples, CounterSide(side, "x"))
        assert found.value is None
        assert found.reason == f"side_{side}"


def test_ac_round_trip_rejects_bad_input_never_zero() -> None:
    from custom_components.alpha_ems_manager.ems.insight.counter_side import (
        CounterSide,
        ac_round_trip,
    )

    ac = CounterSide("ac", "matches_ac_balance")
    samples = _ac_window()
    # Negative delta.
    neg = [samples[0], _s(4.0, 90.0, 57.2, 4.0, 9.0, 7.2)]
    assert ac_round_trip(neg, ac).reason == "negative_delta"
    # Non numeric.
    bad = [samples[0], _s(4.0, None, 57.2, 4.0, 9.0, 7.2)]
    assert ac_round_trip(bad, ac).reason == "non_numeric"
    # Ratio above 1 (discharge more than what went in).
    over = _ac_window(charge=5.0, discharge=6.0)
    assert ac_round_trip(over, ac).reason == "implausible_ratio"
    # Too little energy; too short.
    assert ac_round_trip(_ac_window(charge=0.5, discharge=0.4), ac).value is None
    assert ac_round_trip(samples[:1], ac).reason == "window_too_short"


# --- QuarterCounterDelta -------------------------------------------------

from datetime import UTC, datetime, timedelta  # noqa: E402

from custom_components.alpha_ems_manager.ems.insight.counter_side import (  # noqa: E402
    QuarterCounterDelta,
)

Q0 = datetime(2026, 12, 1, 10, 0, tzinfo=UTC)


def _feed_counters(rec, readings):
    for minutes, c, d in readings:
        rec.record(Q0 + timedelta(minutes=minutes), c, d)


def test_quarter_delta_is_last_reading_minus_previous_quarters_last() -> None:
    rec = QuarterCounterDelta()
    _feed_counters(
        rec,
        [(-1, 100.0, 50.0), (5, 100.2, 50.0), (14, 100.5, 50.25), (15, 100.6, 50.3)],
    )
    assert rec.delta(Q0) == pytest.approx((0.5, 0.25))


def test_quarter_delta_negative_is_a_reset() -> None:
    rec = QuarterCounterDelta()
    _feed_counters(rec, [(-1, 100.0, 50.0), (14, 0.1, 50.1)])
    assert rec.delta(Q0) == "counter_reset"


def test_quarter_delta_missing_boundary_or_unavailable_counter() -> None:
    rec = QuarterCounterDelta()
    _feed_counters(rec, [(14, 100.5, 50.0)])
    assert rec.delta(Q0) == "counter_missing"
    _feed_counters(rec, [(-1, 100.0, 50.0), (10, None, 50.1)])
    # the only reading of the quarter is 4 min... but 14 stays valid here
    assert rec.delta(Q0) == pytest.approx((0.5, 0.0))
    stale = QuarterCounterDelta()
    _feed_counters(stale, [(-1, 100.0, 50.0), (3, 100.1, 50.0), (14, None, None)])
    assert stale.delta(Q0) == "counter_missing"
