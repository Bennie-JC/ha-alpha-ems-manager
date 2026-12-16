"""The runner applies the stored bias correction after a restart (#2388)."""

from __future__ import annotations

from datetime import UTC, date, datetime
from types import SimpleNamespace

import pytest

from custom_components.alpha_ems_manager.ems.forecast.error_trend import (
    BiasCorrectionState,
)
from custom_components.alpha_ems_manager.ems.forecast.types import ForecastSeries
from custom_components.alpha_ems_manager.ems_runner import _bias_scaled

TODAY = date(2027, 1, 10)
START = datetime(2027, 1, 10, tzinfo=UTC)
SERIES = ForecastSeries(START, START, 15, (1.0,), (2.0,), (3.0,))
STORED = {
    "v": 1,
    "load": {
        "factor": 0.9,
        "last_day": "2027-01-09",
        "evidence_days": 6,
        "evidence_day": "2027-01-09",
    },
}


class _Store:
    def __init__(self, section):
        self.section = section

    def get(self, key):
        return self.section if key == "bias_correction" else None


def _call(coord, quantity="load"):
    return _bias_scaled(
        coord, quantity, (SERIES, "learned"), "learned", SimpleNamespace(today=TODAY)
    )


def test_stored_correction_applies_without_a_prior_in_memory_state():
    coord = SimpleNamespace(runtime_store=_Store(STORED))  # no bias_correction yet
    series, source = _call(coord)
    assert source == "learned"
    assert series.p50 == pytest.approx((1.8,))
    assert isinstance(coord.bias_correction, BiasCorrectionState)


def test_no_stored_state_leaves_the_series_unchanged():
    series, _ = _call(SimpleNamespace(runtime_store=_Store(None)))
    assert series is SERIES or series.p50 == (2.0,)


def test_other_source_is_never_scaled():
    coord = SimpleNamespace(runtime_store=_Store(STORED))
    picked = (SERIES, "legacy")
    out = _bias_scaled(coord, "load", picked, "learned", SimpleNamespace(today=TODAY))
    assert out == picked
