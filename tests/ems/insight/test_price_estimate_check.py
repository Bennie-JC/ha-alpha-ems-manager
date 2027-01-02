"""Estimated versus later published price: bias, exclusions, import kWh."""

import json
from datetime import UTC, datetime, timedelta

from custom_components.alpha_ems_manager.ems.insight.plan_inputs import COLUMNS
from custom_components.alpha_ems_manager.ems.insight.price_estimate_check import (
    check_price_estimates,
)

NOW = datetime(2026, 1, 10, 12, 0, tzinfo=UTC)
DAY = datetime(2026, 1, 8, 10, 0, tzinfo=UTC)


def _record(made, start, prices, flags):
    rows = []
    for price, flag in zip(prices, flags, strict=True):
        row = [None] * len(COLUMNS)
        row[COLUMNS.index("market_price")] = price
        row[COLUMNS.index("price_estimated")] = flag
        rows.append(row)
    return {
        "t": made.isoformat(),
        "start": start.isoformat(),
        "step_h": 0.25,
        "steps": len(rows),
        "columns": list(COLUMNS),
        "rows": rows,
    }


def _q(at, net):
    return {"quarter_start": at.isoformat(), "grid_net_kwh": net}


def test_bias_is_estimate_minus_later_published_price() -> None:
    est = _record(DAY - timedelta(hours=20), DAY, [0.33] * 4, [1] * 4)
    pub = _record(DAY - timedelta(hours=2), DAY, [0.27] * 4, [0] * 4)
    out = check_price_estimates([pub, est], [], NOW)
    assert out["days"] == 1
    assert out["mean_bias_eur_kwh"] == 0.06
    assert out["rows"][0]["mean_bias_eur_kwh"] == 0.06
    assert out["rows"][0]["compared_quarters"] == 4
    assert out["estimated_quarters"] == 4


def test_quarters_without_later_published_price_are_excluded_and_counted() -> None:
    est = _record(DAY - timedelta(hours=20), DAY, [0.33] * 4, [1] * 4)
    pub = _record(DAY - timedelta(hours=2), DAY, [0.27, 0.27], [0, 0])
    out = check_price_estimates([est, pub], [], NOW)
    row = out["rows"][0]
    assert (row["compared_quarters"], row["unpublished_quarters"]) == (2, 2)
    assert out["mean_bias_eur_kwh"] == 0.06
    # Only an earlier published record does not count as later.
    early = _record(DAY - timedelta(hours=30), DAY, [0.1] * 4, [0] * 4)
    none = check_price_estimates([early, est], [], NOW)
    assert none["mean_bias_eur_kwh"] is None
    assert none["reason"] == "no_later_published_price"
    assert none["rows"][0]["unpublished_quarters"] == 4


def test_import_kwh_counts_only_positive_net_on_estimated_quarters() -> None:
    est = _record(DAY - timedelta(hours=20), DAY, [0.3] * 4, [1, 1, 1, 0])
    step = timedelta(minutes=15)
    quarters = [
        _q(DAY, 1.5),
        _q(DAY + step, -2.0),
        _q(DAY + 2 * step, None),
        _q(DAY + 3 * step, 9.0),  # published, not estimated: not counted
    ]
    out = check_price_estimates([est], quarters, NOW)
    assert out["grid_import_kwh_on_estimated"] == 1.5
    assert out["rows"][0]["missing_net"] == 1
    assert out["estimated_quarters"] == 3


def test_missing_archive_gives_none_with_reason() -> None:
    for records, reason in (
        ([], "no_plan_input_record"),
        ([{"t": "x", "start": None, "rows": []}], "plan_input_v1"),
        ([None, "junk", {"columns": 3}], "no_plan_input_record"),
    ):
        out = check_price_estimates(records, [], NOW)
        assert out["reason"] == reason
        assert out["mean_bias_eur_kwh"] is None and out["rows"] == []
    flagless = _record(DAY, DAY, [0.3], [0])
    assert check_price_estimates([flagless], [], NOW)["reason"] == (
        "no_estimated_quarters"
    )


def test_at_most_14_rows_and_json_safe() -> None:
    records = []
    for d in range(20):
        start = datetime(2025, 12, 1, 10, tzinfo=UTC) + timedelta(days=d)
        records.append(_record(start - timedelta(hours=9), start, [0.3], [1]))
        records.append(_record(start - timedelta(hours=1), start, [0.2], [0]))
    out = check_price_estimates(records, [], NOW)
    assert out["days"] == len(out["rows"]) == 14
    assert out["rows"][-1]["date"] == "2025-12-20"
    json.dumps(out)
