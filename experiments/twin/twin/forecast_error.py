"""Pure PV forecast-error aggregates per anonymous orientation and lead-time bin.

Input per orientation is a history frame with columns ``issued_at``, ``target_at``, ``forecast_kwh`` and
``actual_kwh``. Lead time is ``target_at - issued_at`` in hours; bins are half-open ``[lo, hi)``.

Output: ``{"array_1": [row, ...], ...}`` with rows ``{"lead_from_h", "lead_to_h", "n", "bias_pct", "mae_pct"}``.
Labels follow the sorted input keys, so no input name ever appears in the output. Bins with fewer than
``min_samples`` samples, or with an actual mean below ``MIN_ACTUAL_MEAN_KWH``, are omitted.

Bias sign is forecast minus actual: positive means over-forecast. This module reads no files."""

from __future__ import annotations

import numpy as np
import pandas as pd

LEAD_BINS_H = ((0, 3), (3, 6), (6, 12), (12, 24), (24, 36), (36, 48))
MAX_ORIENTATIONS = 3
MIN_BIN_SAMPLES = 20
MIN_ACTUAL_MEAN_KWH = 0.01
ROW_KEYS = frozenset({"lead_from_h", "lead_to_h", "n", "bias_pct", "mae_pct"})
COLUMNS = ("issued_at", "target_at", "forecast_kwh", "actual_kwh")


def _rows(frame: pd.DataFrame, min_samples: int) -> list[dict]:
    if not all(c in frame.columns for c in COLUMNS):
        raise ValueError("history frame lacks required columns")
    lead = (pd.to_datetime(frame["target_at"]) - pd.to_datetime(frame["issued_at"])).dt.total_seconds() / 3600.0
    f = frame["forecast_kwh"].to_numpy(dtype=float)
    a = frame["actual_kwh"].to_numpy(dtype=float)
    lead = lead.to_numpy(dtype=float)
    ok = np.isfinite(f) & np.isfinite(a) & np.isfinite(lead)
    rows = []
    for lo, hi in LEAD_BINS_H:
        m = ok & (lead >= lo) & (lead < hi)
        n = int(m.sum())
        if n == 0 or n < min_samples:
            continue
        mean_a = float(a[m].mean())
        if mean_a < MIN_ACTUAL_MEAN_KWH:
            continue
        err = f[m] - a[m]
        rows.append({
            "lead_from_h": lo,
            "lead_to_h": hi,
            "n": n,
            "bias_pct": round(100.0 * float(err.sum()) / float(a[m].sum()), 2),
            "mae_pct": round(100.0 * float(np.abs(err).mean()) / mean_a, 2),
        })
    return rows


def aggregate_forecast_error(per_orientation: dict, min_samples: int = MIN_BIN_SAMPLES) -> dict:
    """Aggregate forecast error per anonymous orientation label and lead-time bin (bias = forecast - actual)."""
    if len(per_orientation) > MAX_ORIENTATIONS:
        raise ValueError(f"more than {MAX_ORIENTATIONS} orientations")
    return {
        f"array_{i}": _rows(per_orientation[key], min_samples)
        for i, key in enumerate(sorted(per_orientation), start=1)
    }


def validate_shape(result: dict) -> None:
    """Assert the output shape: at most 3 labels, at most 6 rows each, only the 5 row keys."""
    if len(result) > MAX_ORIENTATIONS:
        raise ValueError("too many labels")
    for rows in result.values():
        if len(rows) > len(LEAD_BINS_H):
            raise ValueError("too many rows")
        for row in rows:
            if set(row) != ROW_KEYS:
                raise ValueError("unexpected row keys")
