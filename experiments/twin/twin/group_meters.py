"""Loader and aggregates for two PRIVATE electricity sub-meter power histories (HA history CSV export).

PRIVACY: entity ids are read only to build anonymous labels (``group_1``, ``group_2``, sorted by entity id);
they are never returned, logged or written. Only aggregates leave this module (see ``twin.private_groups``).

CSV: header ``entity_id,state,last_changed``; ``state`` = power in W; ``last_changed`` = UTC ISO 8601.
Each row is a STEP FUNCTION until the next row of the same entity; a state is not held across a gap longer
than ``MAX_HOLD`` (those quarters are missing). Rows are streamed; only (time, W) arrays per entity are kept.
"""

from __future__ import annotations

import csv
import math
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd

from .frame import DEFAULT_TZ

MAX_HOLD = 7200.0  # seconds: longest gap a state may be held
QUARTER = 900.0
MIN_COVER = 0.5  # a quarter needs at least this covered fraction, else it is missing
LABEL_PREFIX = "group_"


def read_history(path) -> dict[str, tuple[np.ndarray, np.ndarray]]:
    """Stream the CSV -> {entity_id: (epoch seconds, watts)} sorted by time (last row wins on equal times).
    Non-numeric states (unavailable, unknown) become NaN: they end the previous step without starting a new one."""
    raw: dict[str, tuple[list, list]] = {}
    with open(path, newline="", encoding="utf-8") as fh:
        rd = csv.reader(fh)
        header = next(rd, None)
        if header is None or [h.strip() for h in header[:3]] != ["entity_id", "state", "last_changed"]:
            raise ValueError("history CSV must have the header entity_id,state,last_changed")
        for row in rd:
            if len(row) < 3:
                continue
            try:
                t = datetime.fromisoformat(row[2].strip()).timestamp()
            except ValueError:
                continue
            try:
                w = float(row[1])
                if not math.isfinite(w):
                    w = math.nan
            except ValueError:
                w = math.nan
            ts, ws = raw.setdefault(row[0].strip(), ([], []))
            ts.append(t)
            ws.append(w)
    out = {}
    for ent, (ts, ws) in raw.items():
        t, w = np.asarray(ts, float), np.asarray(ws, float)
        order = np.argsort(t, kind="stable")
        t, w = t[order], w[order]
        keep = np.append(t[1:] != t[:-1], True)  # duplicates: keep the last
        out[ent] = (t[keep], w[keep])
    return out


def resample_quarters(t, w, start: float, n: int) -> np.ndarray:
    """Time-weighted mean power (W) per 15-min bin ``[start + i*900, +900)``; NaN where the step function covers
    less than ``MIN_COVER`` of the bin (gaps > MAX_HOLD, NaN states, outside the data)."""
    t, w = np.asarray(t, float), np.asarray(w, float)
    if len(t) == 0:
        return np.full(n, np.nan)
    nxt = np.append(t[1:], t[-1])  # the last state has no successor: zero length
    end = np.where(nxt - t <= MAX_HOLD, nxt, t)
    ok = (end > t) & np.isfinite(w)
    s, e, v = t[ok], end[ok], w[ok]
    if len(s) == 0:
        return np.full(n, np.nan)
    cum_len = np.concatenate([[0.0], np.cumsum(e - s)])
    cum_en = np.concatenate([[0.0], np.cumsum((e - s) * v)])

    def integral(x):
        j = np.searchsorted(e, x, side="right")  # segments fully ended at or before x
        jj = np.minimum(j, len(s) - 1)
        part = np.where(j < len(s), np.clip(x - s[jj], 0.0, None), 0.0)
        return cum_len[j] + part, cum_en[j] + part * v[jj]

    edges = start + QUARTER * np.arange(n + 1)
    c, en = integral(edges)
    cover, energy = np.diff(c), np.diff(en)
    with np.errstate(invalid="ignore", divide="ignore"):
        mean = energy / cover
    mean[cover < MIN_COVER * QUARTER] = np.nan
    return mean


def load_groups(path) -> tuple[pd.DataFrame, list[str]]:
    """History CSV -> (15-min UTC frame with columns ``group_1``, ``group_2`` ... as mean W, NaN = missing;
    the sorted entity ids). Labels follow the sorted ids. The ids are returned ONLY so the output guard can
    refuse them as substrings; never report or log them."""
    series = read_history(path)
    if not series:
        raise ValueError("history CSV has no usable rows")
    first = min(t[0] for t, _ in series.values())
    last = max(t[-1] for t, _ in series.values())
    start = math.floor(first / QUARTER) * QUARTER
    n = int(math.ceil((last - start) / QUARTER)) + 1
    idx = pd.date_range(pd.Timestamp(start, unit="s", tz="UTC"), periods=n, freq="15min")
    ids = sorted(series)
    cols = {f"{LABEL_PREFIX}{i}": resample_quarters(*series[ent], start, n) for i, ent in enumerate(ids, 1)}
    return pd.DataFrame(cols, index=idx), ids


def quarter_kwh(power_w: pd.Series) -> pd.Series:
    return power_w * 0.25 / 1000.0  # mean W over a quarter hour -> kWh (NaN stays NaN)


def local_index(frame: pd.DataFrame) -> pd.DatetimeIndex:
    return frame.index.tz_convert(DEFAULT_TZ)


def missing_share(power_w: pd.Series) -> float:
    return float(power_w.isna().mean())
