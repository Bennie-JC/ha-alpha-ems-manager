"""Pure helpers of the per-site PV shadow block."""

from __future__ import annotations

from datetime import datetime

import pytest

from custom_components.alpha_ems_manager.ems.forecast.pv_site_shadow import (
    day_part_kwh,
    site_rows_block,
    site_split_verdict,
)


@pytest.mark.parametrize(
    ("azimuths", "expected"),
    [
        ([90, 270], "yes"),
        ([180, 200], "no"),
        ([350, 10], "no"),  # circular: 20 degrees apart
        ([0, 60], "yes"),
        ([180], "unknown"),
        ([], "unknown"),
        ([90, None], "unknown"),
        ([None, None], "unknown"),
        ([90, None, 270], "yes"),
    ],
)
def test_site_split_verdict(azimuths, expected) -> None:
    assert site_split_verdict(azimuths) == expected


def _starts(n: int) -> list[datetime]:
    return [datetime(2026, 6, 1, h) for h in range(n)]


def test_day_part_kwh_sums_to_day_total_and_skips_none() -> None:
    vals = [None] * 6 + [0.5] * 6 + [1.0] * 4 + [0.25] * 8
    parts = day_part_kwh(vals, _starts(24))
    assert parts == {"morning": 2.5, "midday": 3.5, "afternoon": 3.0}
    assert sum(parts.values()) == pytest.approx(sum(v for v in vals if v))


def test_shares_sum_to_one_and_zero_total_is_none() -> None:
    east = day_part_kwh([1.0] * 24, _starts(24))
    west = day_part_kwh([0.0] * 12 + [3.0] * 12, _starts(24))
    rows = site_rows_block(
        [
            {"site_id": "e", "azimuth": 90, "tilt": 30, "capacity_kw": 3, "kwh": east},
            {"site_id": "w", "azimuth": 270, "tilt": 30, "capacity_kw": 3, "kwh": west},
        ]
    )
    for part in ("morning", "midday", "afternoon"):
        total = sum(r["day_parts"][part]["share"] for r in rows)
        assert total == pytest.approx(1.0, abs=1e-3)
    for row in rows:
        assert sum(p["kwh"] for p in row["day_parts"].values()) == pytest.approx(
            sum(row_kwh for row_kwh in [24.0 if row["site_id"] == "e" else 36.0])
        )
    zero = {"morning": 0.0, "midday": 0.0, "afternoon": 0.0}
    only = site_rows_block(
        [
            {
                "site_id": "a",
                "azimuth": None,
                "tilt": None,
                "capacity_kw": None,
                "kwh": zero,
            }
        ]
    )
    assert only[0]["day_parts"]["morning"]["share"] is None
