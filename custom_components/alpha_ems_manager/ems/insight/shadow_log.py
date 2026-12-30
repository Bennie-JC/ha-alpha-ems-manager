"""Pure row builder and summary of the per-quarter shadow log.

One compact row per quarter and component (``ev``, ``climate``, ``boiler``, ``ev_q``)::

    {"q": epoch minutes UTC of the quarter start, "c": component,
     "wk": kWh the shadow would have used, "ak": kWh measured,
     "p": price EUR/kWh, "r": reason code or None}

``ev`` is one row per closed charge session (keyed by its start quarter);
``ev_q`` is one row per finished quarter of a running charge run.

A climate row also carries ``"rm"``, the room id: one row per quarter and room.

An unknown input is ``None`` and the reason names it, never 0. Derived values
are computed at read time by :func:`expand` and stay ``None`` when an input is
``None``. Nothing here touches storage or Home Assistant.
"""

from __future__ import annotations

import json
import math
from collections.abc import Iterable, Mapping
from datetime import UTC as _UTC
from datetime import datetime
from typing import Any

COMPONENT_EV = "ev"
COMPONENT_CLIMATE = "climate"
COMPONENT_BOILER = "boiler"
#: One row per finished quarter of a running EV charge run (planned vs measured).
COMPONENT_EV_QUARTER = "ev_q"
COMPONENTS = (
    COMPONENT_EV,
    COMPONENT_CLIMATE,
    COMPONENT_BOILER,
    COMPONENT_EV_QUARTER,
)

#: Reason codes of the boiler component (shared vocabulary of the boiler
#: settlement).
REASON_NO_PLAN = "no_plan"
REASON_NO_MEASURED_SERIES = "no_measured_series"
REASON_NO_PRICES = "no_prices"

#: Several unknown inputs are joined in this fixed order.
_REASON_ORDER = (REASON_NO_PLAN, REASON_NO_MEASURED_SERIES, REASON_NO_PRICES)

#: Number of expanded rows shown in the diagnostics summary.
RECENT_ROWS = 8

_MINUTES_PER_DAY = 1440
_QUARTER_MINUTES = 15

#: Caps of the boiler export in diagnostics (independent of the store's own
#: byte cap). The day cap (``const.BOILER_EXPORT_MAX_DAYS``, equal to the
#: retention days) is passed in by the caller: insight modules import no const.
BOILER_EXPORT_MAX_WINDOWS_PER_DAY = 12
BOILER_EXPORT_MAX_BYTES = 24576

#: Optional boolean fields of a boiler row; a row stored before they existed
#: lacks them and reads as ``None``.
_FLAGS = ("ev", "bgc", "ocl")


def _number(value: Any) -> float | None:
    """A finite float, or None for anything else (bool included)."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    return round(number, 6) if math.isfinite(number) else None


def _flag(value: Any) -> bool | None:
    """A real bool, or None for anything else."""
    return value if isinstance(value, bool) else None


def quarter_minutes(slot_start: datetime) -> int:
    """Epoch minutes (UTC) of a timezone-aware quarter start."""
    return int(slot_start.timestamp() // 60)


def build_row(
    slot_start: datetime,
    component: str,
    would_kwh: Any,
    actual_kwh: Any,
    price_eur_per_kwh: Any,
    *,
    reasons: Mapping[str, str] | None = None,
    room: str | None = None,
    simultaneity: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Build one compact row; an unknown field is ``None`` and sets ``r``.

    ``simultaneity`` (boiler rows) carries ``ev_charging``, ``battery_grid_charging``
    (bool or ``None``), ``grid_peak_kw`` and ``connection_limit_kw`` (number or
    ``None``); it stores ``ev``, ``bgc``, ``gp`` and ``ocl`` (over the connection
    limit; ``None`` when the limit or the peak is unknown). Unknown stays ``None``.

    ``reasons`` maps an unknown field (``wk``, ``ak``, ``p``) to its reason code;
    an unknown field without one gets the boiler default of that field.
    """
    values = {
        "wk": _number(would_kwh),
        "ak": _number(actual_kwh),
        "p": _number(price_eur_per_kwh),
    }
    defaults = {
        "wk": REASON_NO_PLAN,
        "ak": REASON_NO_MEASURED_SERIES,
        "p": REASON_NO_PRICES,
    }
    given = reasons or {}
    codes = {given.get(f) or defaults[f] for f, v in values.items() if v is None}
    ordered = [c for c in _REASON_ORDER if c in codes]
    ordered += sorted(codes - set(_REASON_ORDER))
    row: dict[str, Any] = {
        "q": quarter_minutes(slot_start),
        "c": component,
        **values,
        "r": ",".join(ordered) or None,
    }
    if room is not None:
        row["rm"] = room
    if simultaneity is not None:
        peak = _number(simultaneity.get("grid_peak_kw"))
        limit = _number(simultaneity.get("connection_limit_kw"))
        row["ev"] = _flag(simultaneity.get("ev_charging"))
        row["bgc"] = _flag(simultaneity.get("battery_grid_charging"))
        row["gp"] = peak
        row["ocl"] = None if peak is None or limit is None else peak > limit
    return row


def row_key(row: Mapping[str, Any]) -> tuple[int, str, str]:
    """Identity of a row: quarter, component and room (empty without a room)."""
    return (row["q"], row["c"], row.get("rm") or "")


def valid_row(row: Any) -> bool:
    """Whether a stored row has the compact shape."""
    return (
        isinstance(row, dict)
        and isinstance(row.get("q"), int)
        and not isinstance(row.get("q"), bool)
        and row.get("c") in COMPONENTS
        and all(
            row.get(k) is None or _number(row.get(k)) is not None
            for k in ("wk", "ak", "p")
        )
        and all(row.get(k) is None or isinstance(row.get(k), bool) for k in _FLAGS)
        and (row.get("gp") is None or _number(row.get("gp")) is not None)
        and (row.get("r") is None or isinstance(row.get("r"), str))
        and (row.get("rm") is None or isinstance(row.get("rm"), str))
    )


def expand(row: Mapping[str, Any]) -> dict[str, Any]:
    """The readable row; derived values are ``None`` when an input is."""
    wk, ak, price = row.get("wk"), row.get("ak"), row.get("p")
    would_cost = None if wk is None or price is None else wk * price
    actual_cost = None if ak is None or price is None else ak * price
    out = {
        "quarter_start_utc": datetime.fromtimestamp(row["q"] * 60, tz=_UTC).isoformat(),
        "component": row.get("c"),
        "would_kwh": wk,
        "would_kw": None if wk is None else wk * 4,
        "actual_kwh": ak,
        "price_eur_per_kwh": price,
        "would_cost_eur": would_cost,
        "actual_cost_eur": actual_cost,
        "delta_kwh": None if wk is None or ak is None else ak - wk,
        "delta_eur": (
            None
            if would_cost is None or actual_cost is None
            else actual_cost - would_cost
        ),
        "reason": row.get("r"),
    }
    if row.get("rm") is not None:
        out["room"] = row["rm"]
    if row.get("c") == COMPONENT_BOILER:
        out["ev_charging"] = row.get("ev")
        out["battery_grid_charging"] = row.get("bgc")
        out["grid_peak_kw"] = row.get("gp")
        out["over_connection_limit"] = row.get("ocl")
    return out


def summarise(
    rows: Iterable[Mapping[str, Any]], retention_days_effective: float
) -> dict[str, Any]:
    """Entries, days covered, unknown reasons and the last expanded rows."""
    rows = sorted(rows, key=row_key)
    unknown: dict[str, int] = {}
    for row in rows:
        for code in (row.get("r") or "").split(","):
            if code:
                unknown[code] = unknown.get(code, 0) + 1
    return {
        "entries": len(rows),
        "days_covered": len({r["q"] // _MINUTES_PER_DAY for r in rows}),
        "unknown": unknown,
        "retention_days_effective": retention_days_effective,
        "recent": [expand(r) for r in rows[-RECENT_ROWS:]],
    }


def _iso(minutes: int) -> str:
    return datetime.fromtimestamp(minutes * 60, tz=_UTC).isoformat()


def _window(quarters: list[Mapping[str, Any]]) -> dict[str, Any]:
    """One merged window of consecutive boiler-on quarters (``start`` = UTC HH:MM)."""
    kwh = sum(r["wk"] for r in quarters)
    priced = [r for r in quarters if r.get("p") is not None]
    priced_kwh = sum(r["wk"] for r in priced)
    avg = (
        round(sum(r["wk"] * r["p"] for r in priced) / priced_kwh, 6)
        if priced_kwh > 0
        else None
    )
    out: dict[str, Any] = {
        "start": _iso(quarters[0]["q"])[11:16],
        "quarters": len(quarters),
        "kwh": round(kwh, 6),
        "price": avg,
    }
    # P-2433 flags (ev, bgc, ocl) per window; omitted when unknown in every row.
    for key in ("ev", "bgc", "ocl"):
        values = [r.get(key) for r in quarters if r.get(key) is not None]
        if values:
            out[key] = any(values)
    return out


def boiler_days(
    rows: Iterable[Mapping[str, Any]],
    *,
    max_days: int | None = None,
    max_windows_per_day: int = BOILER_EXPORT_MAX_WINDOWS_PER_DAY,
    max_bytes: int = BOILER_EXPORT_MAX_BYTES,
) -> dict[str, Any]:
    """Per UTC day the boiler on-moments as merged windows, kWh and price.

    Read-side only. Consecutive quarters with ``wk > 0`` merge into a window;
    the newest ``max_windows_per_day`` windows of a day are kept
    (``windows_dropped``). Only the newest ``max_days`` days (all when None) are
    exported and,
    when the JSON size exceeds ``max_bytes``, the oldest days go first
    (``days_dropped``).
    """
    by_day: dict[int, list[Mapping[str, Any]]] = {}
    for row in sorted(rows, key=row_key):
        wk = row.get("wk")
        if row.get("c") == COMPONENT_BOILER and wk is not None and wk > 0:
            by_day.setdefault(row["q"] // _MINUTES_PER_DAY, []).append(row)
    days: dict[str, Any] = {}
    for day in sorted(by_day):
        windows: list[list[Mapping[str, Any]]] = []
        for row in by_day[day]:
            if windows and row["q"] - windows[-1][-1]["q"] <= _QUARTER_MINUTES:
                windows[-1].append(row)
            else:
                windows.append([row])
        kept = windows[-max_windows_per_day:] if max_windows_per_day > 0 else []
        quarters = [r for w in windows for r in w]
        label = _iso(day * _MINUTES_PER_DAY)[:10]
        days[label] = {
            "on_quarters": len(quarters),
            "kwh": round(sum(r["wk"] for r in quarters), 6),
            "windows": [_window(w) for w in kept],
            "windows_dropped": len(windows) - len(kept),
        }
    keys = sorted(days)
    dropped = 0 if max_days is None else max(0, len(keys) - max(0, max_days))
    keys = keys[dropped:]

    def block() -> dict[str, Any]:
        return {"days": {k: days[k] for k in keys}, "days_dropped": dropped}

    while keys and len(json.dumps(block(), separators=(",", ":"))) > max_bytes:
        keys.pop(0)
        dropped += 1
    return block()
