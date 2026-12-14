"""History evidence: alignment, coverage, variation and own exclusion."""

from __future__ import annotations

from custom_components.alpha_ems_manager.ems.discovery import history as h
from custom_components.alpha_ems_manager.ems.discovery.own import build_own_context

STEP = 100.0
END = 1000.0  # ten grid points from 0


def _ramp(n: int = 10) -> list[tuple[float, float]]:
    return [(k * STEP, float(k)) for k in range(n)]


def test_alignment_is_deterministic_and_order_independent() -> None:
    samples = _ramp()
    a = h.align_series(samples, 0, END, STEP)
    b = h.align_series(list(reversed(samples)), 0, END, STEP)
    assert a == b == tuple(float(k) for k in range(10))


def test_forward_fill_is_limited() -> None:
    values = h.align_series([(0.0, 5.0)], 0, END, STEP)
    filled = h.HISTORY_MAX_FFILL_STEPS + 1
    assert values[:filled] == (5.0,) * filled
    assert all(v is None for v in values[filled:])


def test_non_finite_samples_are_dropped() -> None:
    values = h.align_series([(0.0, float("nan")), (0.0, 1.0)], 0, END, STEP)
    assert values[0] == 1.0


def test_good_series_gives_evidence() -> None:
    ev = h.series_evidence("sensor.a", _ramp(), 0, END, STEP)
    assert ev is not None
    assert ev.coverage == 1.0
    assert ev.variation == 9.0
    assert ev.days == 1


def test_low_coverage_gives_no_evidence() -> None:
    # One sample covers 7 of 10 points; widen the window so it is below 0.5.
    assert h.series_evidence("sensor.a", [(0.0, 1.0)], 0, 5000.0, STEP) is None


def test_gap_series_below_min_coverage() -> None:
    samples = [(0.0, 1.0), (50.0, 2.0)]
    assert h.series_evidence("sensor.a", samples, 0, 3000.0, STEP) is None


def test_constant_series_gives_no_evidence() -> None:
    samples = [(k * STEP, 3.0) for k in range(10)]
    assert h.series_evidence("sensor.a", samples, 0, END, STEP) is None


def test_empty_series_gives_no_evidence() -> None:
    assert h.series_evidence("sensor.a", [], 0, END, STEP) is None
    assert h.align_series(_ramp(), 10, 10, STEP) == ()


def test_own_entities_are_excluded() -> None:
    own = build_own_context(["abc"])
    history = {
        "sensor.alpha_ems_price": (None, _ramp()),
        "sensor.nordpool": (None, _ramp()),
    }
    found = h.build_history_evidence(
        history,
        ["sensor.alpha_ems_price", "sensor.nordpool", "sensor.gone"],
        0,
        END,
        own,
        STEP,
    )
    assert list(found) == ["sensor.nordpool"]
