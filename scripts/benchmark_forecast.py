#!/usr/bin/env python3
"""Benchmark: forecast error per lead bucket (pure functions, plain lists).

Every function takes a forecast list, an actual list and a lead list (lead in
quarters of an hour, 4 per hour) of equal length, and returns MAE and bias per
lead bucket. Only aggregates leave this module: `forecast_mae_by_horizon_block`
builds the flat `<forecast>_<lead_bucket>_mae` dict of a history row. A bucket
without data (or without any valid pair) is None, never 0. The forecast kinds
and buckets come from `benchmark_fixed`; see
docs/ems-ng/BENCHMARK_FORECAST_MEASURES.md for the inventory.
"""

from __future__ import annotations

import importlib.util
import math
import sys
from collections.abc import Sequence
from pathlib import Path

_spec = importlib.util.spec_from_file_location(
    "benchmark_fixed", Path(__file__).resolve().with_name("benchmark_fixed.py")
)
assert _spec is not None and _spec.loader is not None
bf = importlib.util.module_from_spec(_spec)
sys.modules.setdefault("benchmark_fixed", bf)
_spec.loader.exec_module(bf)

FORECAST_KINDS = bf.FORECAST_KINDS
LEAD_BUCKETS = bf.LEAD_BUCKETS

QUARTERS_PER_HOUR = 4
# Upper edge in hours of each bucket of LEAD_BUCKETS (the last is open).
_UPPER_HOURS = (1, 6, 24, None)


def _finite(value: object) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(value)
    )


def lead_bucket(lead_quarters: float) -> str | None:
    """Bucket name for a lead in quarters; None for a negative or bad lead."""
    if not _finite(lead_quarters) or lead_quarters < 0:
        return None
    hours = lead_quarters / QUARTERS_PER_HOUR
    for name, upper in zip(LEAD_BUCKETS, _UPPER_HOURS, strict=True):
        if upper is None or hours < upper:
            return name
    return None


def mae_bias_by_bucket(
    forecast: Sequence[float | None],
    actual: Sequence[float | None],
    lead_quarters: Sequence[float],
) -> dict[str, dict[str, float | int | None]]:
    """MAE and bias (mean forecast - actual) per lead bucket.

    Always returns every bucket: {"mae": None, "bias": None, "n": 0} when no
    valid pair falls in it. Pairs with a missing or non-finite value, or a
    negative lead, are skipped. Sequences of unequal length give all-None
    buckets (no partial guess)."""
    errors: dict[str, list[float]] = {name: [] for name in LEAD_BUCKETS}
    if len(forecast) == len(actual) == len(lead_quarters):
        for f, a, lead in zip(forecast, actual, lead_quarters, strict=True):
            name = lead_bucket(lead)
            if name is None or not _finite(f) or not _finite(a):
                continue
            errors[name].append(f - a)
    out: dict[str, dict[str, float | int | None]] = {}
    for name, errs in errors.items():
        n = len(errs)
        out[name] = {
            "mae": sum(abs(e) for e in errs) / n if n else None,
            "bias": sum(errs) / n if n else None,
            "n": n,
        }
    return out


# One function per forecast kind. They share the implementation; the units
# differ (kW for load, PV and airco; kW for the EV charger; EUR/kWh for prices)
# and the lead is always in quarters (see the inventory document).
def load_error_by_bucket(forecast, actual, lead_quarters):
    return mae_bias_by_bucket(forecast, actual, lead_quarters)


def pv_error_by_bucket(forecast, actual, lead_quarters):
    return mae_bias_by_bucket(forecast, actual, lead_quarters)


def airco_error_by_bucket(forecast, actual, lead_quarters):
    return mae_bias_by_bucket(forecast, actual, lead_quarters)


def ev_error_by_bucket(forecast, actual, lead_quarters):
    return mae_bias_by_bucket(forecast, actual, lead_quarters)


def price_error_by_bucket(forecast, actual, lead_quarters):
    return mae_bias_by_bucket(forecast, actual, lead_quarters)


_BY_KIND = {
    "load": load_error_by_bucket,
    "pv": pv_error_by_bucket,
    "airco": airco_error_by_bucket,
    "ev": ev_error_by_bucket,
    "price": price_error_by_bucket,
}


def forecast_mae_by_horizon_block(series: dict | None) -> dict[str, float | None]:
    """Flat `<forecast>_<lead_bucket>_mae` dict for the row.

    `series` maps a forecast kind to (forecast, actual, lead_quarters); a kind
    that is absent gives None for all its buckets. Unknown kinds are rejected.
    Bias is not stored."""
    series = series or {}
    unknown = sorted(set(series) - set(FORECAST_KINDS))
    if unknown:
        raise ValueError(f"unknown forecast kinds: {', '.join(unknown)}")
    block: dict[str, float | None] = {}
    for kind in FORECAST_KINDS:
        triple = series.get(kind)
        if triple is None:
            result = mae_bias_by_bucket([], [], [])
        else:
            result = _BY_KIND[kind](*triple)
        for bucket in LEAD_BUCKETS:
            block[f"{kind}_{bucket}_mae"] = result[bucket]["mae"]
    return block
