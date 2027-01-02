"""Pure converters and deterministic serialisation for the learning store.

No Home Assistant and no I/O: functions take plain dicts and return plain dicts.
The output for a month is a pure function of the old documents, so a partition
rewritten after a crash is byte-identical and replaces the file whole.
"""

from __future__ import annotations

import copy
import hashlib
import json
from collections.abc import Mapping
from typing import Any

from .storage import _KWH_PRECISION

#: Per-day quarter series kept in an S1 month partition.
S1_SERIES_KEYS = ("m", "e", "x", "s", "p", "gi", "gx", "ra", "rb", "rd")
#: Scalar per-day fields kept in an S1 month partition.
S1_SCALAR_KEYS = ("tz", "n", "st")
#: Per-day totals of S2, derived from the series: name -> series key.
S2_TOTAL_SOURCES = {"load": "m", "pv": "p", "import": "gi", "export": "gx"}
#: Ledger sources converted to week aggregates (``dp`` is dropped).
LEDGER_SOURCES = ("lp", "baseline")
#: Ledger sources whose replay cursor moves to the runtime store (``dp`` included).
CURSOR_SOURCES = ("dp", "lp", "baseline")
#: Top-level ``.learning`` keys copied verbatim into the runtime document.
RUNTIME_LEARNING_KEYS = (
    "balance",
    "open_integration",
    "last_finalized",
    "execution",
    "forecast_error_trend",
    "achievable_power",
    "wear_exposure",
    "capacity_trend",
    "advice_state",
    "bias_correction",
    "bias_evidence",
    "flex_bias_shadow",
    "load_alignment",
    "reserve_raise",
    "backup_reserve",
    "legionella",
    "load_since_install",
    "battery_counter_samples",
)


def canonical_bytes(document: Any) -> bytes:
    """Serialise ``document`` to canonical JSON bytes (sorted keys, no spaces)."""
    return json.dumps(
        _round_floats(document),
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
        allow_nan=False,
    ).encode()


def sha256_hex(document: Any) -> str:
    """Return the sha256 of the canonical bytes of ``document``."""
    return hashlib.sha256(canonical_bytes(document)).hexdigest()


def _round_floats(value: Any) -> Any:
    if isinstance(value, float):
        return round(value, _KWH_PRECISION)
    if isinstance(value, Mapping):
        return {str(key): _round_floats(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_round_floats(item) for item in value]
    return value


def _round_series(series: Any) -> Any:
    if not isinstance(series, (list, tuple)):
        return series
    return [
        round(item, _KWH_PRECISION)
        if isinstance(item, float)
        else item  # ints (flags) and None stay as they are
        for item in series
    ]


def month_of(day: str) -> str:
    """Return the ``YYYY-MM`` month of an ISO day string."""
    return day[:7]


def _s1_day(record: Mapping[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {k: record[k] for k in S1_SCALAR_KEYS if k in record}
    for key in S1_SERIES_KEYS:
        if key in record:
            out[key] = _round_series(record[key])
    return out


def _total(series: Any) -> float:
    if not isinstance(series, (list, tuple)):
        return 0.0
    return round(sum(v for v in series if v is not None), _KWH_PRECISION)


def _s2_day(record: Mapping[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {
        "tot": {name: _total(record.get(key)) for name, key in S2_TOTAL_SOURCES.items()}
    }
    out["tot"]["n"] = record.get("n")
    for key in ("bf", "ov"):
        if key in record:
            out[key] = _round_floats(record[key])
    return out


def convert_learning(document: Mapping[str, Any]) -> dict[str, Any]:
    """Split a ``.learning`` document into S1 month partitions and S2 rows.

    Returns ``{"s1": {month: {"days": {day: ...}}}, "s2": {"days", "sealed"}}``.
    ``None`` samples stay ``None``, the quarter count ``n`` (92/96/100) is kept and
    ``sealed`` is carried over 1:1, so lifetime figures do not move. A day lives in
    exactly one month and one S2 row (dict keys), so nothing is counted twice.
    """
    days = document.get("days") or {}
    s1: dict[str, dict[str, Any]] = {}
    s2_days: dict[str, Any] = {}
    for day in sorted(days):
        record = days[day]
        s1.setdefault(month_of(day), {"days": {}})["days"][day] = _s1_day(record)
        s2_days[day] = _s2_day(record)
    s2: dict[str, Any] = {"days": s2_days}
    if "sealed" in document:
        s2["sealed"] = _round_floats(document["sealed"])
    return {"s1": s1, "s2": s2}


def convert_ledger(document: Mapping[str, Any]) -> dict[str, Any]:
    """Convert ledger ``lp``/``baseline`` week rows into week aggregates.

    A source row is ``[year, week, *values]``; rows of the same ISO week are
    summed per value position. ``dp`` is dropped. Returns
    ``{source: {"YYYY-Www": [values...]}}``.
    """
    weeks = document.get("weeks") or {}
    out: dict[str, dict[str, list[float]]] = {}
    for source in LEDGER_SOURCES:
        agg: dict[str, list[float]] = {}
        for row in weeks.get(source) or []:
            key = f"{int(row[0]):04d}-W{int(row[1]):02d}"
            values = list(row[2:])
            if key in agg:
                agg[key] = [a + b for a, b in zip(agg[key], values, strict=True)]
            else:
                agg[key] = values
        out[source] = _round_floats(agg)
    return out


def convert_runtime(
    learning: Mapping[str, Any], ledger: Mapping[str, Any]
) -> dict[str, Any]:
    """Build the runtime document from old ``.learning`` and ``.ledger`` documents.

    Pure and deterministic. ``balance``, ``open_integration``, ``last_finalized``
    and ``execution`` are deep-copied unchanged (no rounding, so they round-trip
    exactly); keys absent in the old document stay absent. ``cursor`` maps each
    ledger source to its old ``last_slot_start`` string, so a replay after the
    migration cannot count a committed slot twice.
    """
    out: dict[str, Any] = {
        key: copy.deepcopy(learning[key])
        for key in RUNTIME_LEARNING_KEYS
        if key in learning
    }
    last = ledger.get("last_slot_start") or {}
    out["cursor"] = {
        source: last[source]
        for source in CURSOR_SOURCES
        if isinstance(last.get(source), str)
    }
    return out
