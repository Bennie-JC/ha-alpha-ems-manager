"""Audit step 6: totals per strategy per local day, month and year.

Pure aggregation over the per-quarter columns of ``audit_hindsight``: the three
strategies are the actual run, the hindsight optimum and the self-consumption
baseline (``actual_cost_eur``, ``hindsight_cost_eur``, ``selfcons_cost_eur``).
The quarters are valued by the price step (2026: annual netting cap, from
2027-01-01 per quarter), so a day, a month and a year are plain sums of the
quarters; a month is the sum of its days and a year the sum of its months.
The local date is Europe/Amsterdam, so 31 December and 1 January never share a
year. Only ``checked`` quarters count; a period with no checked quarter has no
figure (``None``), never zero.

End state of charge: when the frame carries ``<strategy>_end_soc_kwh`` columns
(the SoC at the end of each quarter, in kWh) the end SoC of every period is the
value of its last quarter. Each day's cost already books the terminal value of
the strategy's own end SoC. To compare strategies that end with different SoC,
``corrected_cost_eur = cost + value * (end_soc - reference_soc)`` re-values every
strategy at the reference SoC (the actual run's) with ONE valuation
``soc_value_eur_kwh``. Without the SoC columns, no end SoC and no correction are
reported.
"""

from __future__ import annotations

import math

import pandas as pd

TIMEZONE = "Europe/Amsterdam"
STRATEGIES = {
    "actual": "actual_cost_eur",
    "hindsight": "hindsight_cost_eur",
    "selfcons": "selfcons_cost_eur",
}
REFERENCE = "actual"
PERIODS = ("day", "month", "year")


def _soc_column(strategy: str) -> str:
    return f"{strategy}_end_soc_kwh"


def _key(local: pd.DatetimeIndex, period: str) -> pd.Index:
    if period == "day":
        return pd.Index(local.strftime("%Y-%m-%d"))
    if period == "month":
        return pd.Index(local.strftime("%Y-%m"))
    return pd.Index(local.strftime("%Y"))


def _num(v, nd: int = 6):
    if v is None or (isinstance(v, float) and math.isnan(v)):
        return None
    return round(float(v), nd)


def strategy_totals(
    frame: pd.DataFrame, soc_value_eur_kwh: float = 0.0
) -> dict[str, dict[str, dict[str, dict]]]:
    """``{period: {label: {strategy: {...}}}}`` for day, month and year.

    ``frame`` has a tz-aware time index and the cost columns of
    ``audit_hindsight`` plus ``status``; the ``*_end_soc_kwh`` columns are
    optional. Each strategy entry holds ``cost_eur``, ``quarters`` and, with SoC
    columns, ``end_soc_kwh`` and ``corrected_cost_eur``.
    """
    missing = [c for c in STRATEGIES.values() if c not in frame.columns]
    if missing or "status" not in frame.columns:
        raise ValueError(f"frame lacks columns: {missing or ['status']}")
    ok = frame[frame["status"] == "checked"].sort_index()
    local = ok.index.tz_convert(TIMEZONE)
    with_soc = all(_soc_column(s) in ok.columns for s in STRATEGIES)
    out: dict[str, dict] = {}
    for period in PERIODS:
        keys = _key(local, period)
        labels: dict[str, dict] = {}
        for label in sorted(set(keys)):
            part = ok[keys == label]
            entry = {}
            for name, col in STRATEGIES.items():
                row = {
                    "cost_eur": _num(part[col].sum()),
                    "quarters": int(part[col].notna().sum()),
                }
                if with_soc:
                    row["end_soc_kwh"] = _num(part[_soc_column(name)].iloc[-1])
                entry[name] = row
            if with_soc:
                ref = entry[REFERENCE]["end_soc_kwh"]
                for row in entry.values():
                    soc = row["end_soc_kwh"]
                    if soc is None or ref is None:
                        row["corrected_cost_eur"] = None
                    else:
                        row["corrected_cost_eur"] = _num(
                            row["cost_eur"] + soc_value_eur_kwh * (soc - ref)
                        )
            labels[label] = entry
        out[period] = labels
    return out
