"""Old against new hold-gate rule: per decision and per local day (diagnostics).

Pure and read only: no Home Assistant import, no clock (callers hand in the
timestamp and the local day key). The old rule values the hold run with the
per-quarter cap summed, the new rule with one cumulative energy budget (the
``hold_value_cumulative`` option). Both are judged against the same write
threshold. Nothing here steers a write.

A decision record is a plain dict; a day record is a plain dict with a schema
version, so a store can persist it as it is. Unknown stays ``None``: an
unavailable sample is never turned into 0.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from datetime import datetime, tzinfo
from typing import Any, Final

from .plan_execution import HOLD_LEAK_KWH_THRESHOLD

SCHEMA_VERSION: Final = 1
#: The new rule settling worse than the old one by more than this (EUR/day) flags.
WORSE_MARGIN_EUR: Final = 0.10
#: SoC at or below this is the owner's protection level (never lowered).
SOC_PROTECTION_PCT: Final = 10.0
MAX_DECISIONS_PER_DAY: Final = 96
MAX_HOLDS_PER_DAY: Final = 96
MAX_DAYS: Final = 60

DRIVER_OLD: Final = "old"
DRIVER_NEW: Final = "new"
DRIVER_NONE: Final = "none"


def _num(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return float(value) if math.isfinite(value) else None


def day_key(now: datetime, tz: tzinfo) -> str:
    """The local calendar day (ISO date) of ``now`` in ``tz``."""
    return now.astimezone(tz).date().isoformat()


def gate_benefit(plan: Any, value: Any) -> float | None:
    """The benefit the write gate judges: the plan benefit, else the hold value."""
    plan_eur = _num(plan)
    return plan_eur if plan_eur is not None else _num(value)


def _outcome(
    benefit: float | None,
    threshold: float,
    window_ok: bool,
    worthy_threshold: float,
    protects: bool,
) -> dict[str, bool | None]:
    write = None if benefit is None else bool(window_ok and benefit >= threshold)
    worthy = bool(protects) or (
        benefit is not None and window_ok and benefit >= worthy_threshold
    )
    return {"write": write, "worthy": worthy}


def make_decision(
    now: datetime,
    *,
    plan_benefit: Any,
    value_old: Any,
    value_new: Any,
    threshold: float,
    worthy_threshold: float,
    window_ok: bool,
    protects: bool,
    actual_write: bool,
    window_key: str,
) -> dict[str, Any]:
    """One hold-gate decision under both rules.

    ``driver`` names the rule that drove the actual write: ``none`` when nothing
    was written, ``old`` when the old rule would have written too, ``new`` when
    only the new rule lets it through.
    """
    old_value = gate_benefit(plan_benefit, value_old)
    new_value = gate_benefit(plan_benefit, value_new)
    old = _outcome(old_value, threshold, window_ok, worthy_threshold, protects)
    new = _outcome(new_value, threshold, window_ok, worthy_threshold, protects)
    if not actual_write:
        driver = DRIVER_NONE
    elif old["write"]:
        driver = DRIVER_OLD
    else:
        driver = DRIVER_NEW
    return {
        "ts": now.isoformat(),
        "window": window_key,
        "old_value_eur": old_value,
        "new_value_eur": new_value,
        "threshold_eur": float(threshold),
        "old": old,
        "new": new,
        "differs": old["write"] != new["write"] or old["worthy"] != new["worthy"],
        "driver": driver,
        "reserve_readback_pct": None,
        "discharge_w_max": None,
        "soc_pct_min": None,
        "samples": 0,
    }


def new_day(day: str) -> dict[str, Any]:
    return {
        "schema": SCHEMA_VERSION,
        "day": day,
        "decisions": 0,
        "differing": 0,
        "holds": {},
        "settled_old_eur": 0.0,
        "settled_new_eur": 0.0,
        "discharge_kwh_hold": 0.0,
        "min_soc_pct": None,
        "below_reserve_minutes": 0,
        "last_below_minute": None,
        "last_sample_ts": None,
        "recent": [],
    }


def _resettle(record: dict[str, Any]) -> None:
    """Settled EUR per rule: each hold window counts once, where the rule writes."""
    holds = record["holds"]
    for name in ("old", "new"):
        total = sum(
            h[f"{name}_eur"]
            for h in holds.values()
            if h.get(f"{name}_write") and _num(h.get(f"{name}_eur")) is not None
        )
        record[f"settled_{name}_eur"] = round(total, 6)


def fold_decision(record: dict[str, Any], decision: dict[str, Any]) -> dict[str, Any]:
    """Fold ``decision`` into the day ``record`` (a new dict is returned)."""
    out = {**record, "holds": dict(record["holds"]), "recent": list(record["recent"])}
    out["decisions"] = int(out["decisions"]) + 1
    out["differing"] = int(out["differing"]) + (1 if decision["differs"] else 0)
    out["holds"][decision["window"]] = {
        "old_eur": decision["old_value_eur"],
        "new_eur": decision["new_value_eur"],
        "old_write": bool(decision["old"]["write"]),
        "new_write": bool(decision["new"]["write"]),
    }
    if len(out["holds"]) > MAX_HOLDS_PER_DAY:
        for key in sorted(out["holds"])[: len(out["holds"]) - MAX_HOLDS_PER_DAY]:
            del out["holds"][key]
    out["recent"].append(decision)
    del out["recent"][:-MAX_DECISIONS_PER_DAY]
    _resettle(out)
    return out


def fold_sample(
    record: dict[str, Any],
    now: datetime,
    discharge_w: Any,
    soc_pct: Any,
    reserve_pct: Any,
    holding: bool,
) -> dict[str, Any]:
    """Fold one physical sample (1 s) into the day record and its latest decision.

    Discharge energy is integrated only while ``holding`` (an executed hold
    covers ``now``); a sample after a gap above 10 s adds no energy. Negative
    power is charge and is not discharge. Unknown values change nothing.
    """
    out = {**record, "recent": list(record["recent"])}
    soc = _num(soc_pct)
    reserve = _num(reserve_pct)
    power = _num(discharge_w)
    previous = out.get("last_sample_ts")
    out["last_sample_ts"] = now.isoformat()
    if soc is not None:
        low = _num(out.get("min_soc_pct"))
        out["min_soc_pct"] = soc if low is None else min(low, soc)
        if reserve is not None and soc < reserve:
            minute = now.replace(second=0, microsecond=0).isoformat()
            if out.get("last_below_minute") != minute:
                out["last_below_minute"] = minute
                out["below_reserve_minutes"] = int(out["below_reserve_minutes"]) + 1
    if holding and power is not None and previous:
        try:
            gap = (now - datetime.fromisoformat(previous)).total_seconds()
        except (TypeError, ValueError):
            gap = None
        if gap is not None and 0 < gap <= 10 and power > 0:
            out["discharge_kwh_hold"] = round(
                float(out["discharge_kwh_hold"]) + power * gap / 3_600_000.0, 9
            )
    if holding and out["recent"]:
        latest = dict(out["recent"][-1])
        latest["samples"] = int(latest.get("samples") or 0) + 1
        if reserve is not None:
            latest["reserve_readback_pct"] = reserve
        if power is not None:
            top = _num(latest.get("discharge_w_max"))
            latest["discharge_w_max"] = power if top is None else max(top, power)
        if soc is not None:
            low = _num(latest.get("soc_pct_min"))
            latest["soc_pct_min"] = soc if low is None else min(low, soc)
        out["recent"][-1] = latest
    return out


def evaluate_flags(record: Mapping[str, Any]) -> dict[str, bool | None]:
    """The four fallback flags; ``None`` when the needed input is unknown."""
    soc = _num(record.get("min_soc_pct"))
    have_samples = record.get("last_sample_ts") is not None
    old = _num(record.get("settled_old_eur"))
    new = _num(record.get("settled_new_eur"))
    kwh = _num(record.get("discharge_kwh_hold"))
    minutes = record.get("below_reserve_minutes")
    return {
        "below_reserve": (int(minutes) > 0)
        if have_samples and soc is not None
        else None,
        "soc_at_or_below_protection": None
        if soc is None
        else soc <= SOC_PROTECTION_PCT,
        "hold_discharge_above_leak": (
            (kwh > HOLD_LEAK_KWH_THRESHOLD)
            if have_samples and kwh is not None
            else None
        ),
        "new_rule_worse": (
            None
            if old is None or new is None
            else round(old - new, 6) > WORSE_MARGIN_EUR
        ),
    }


def encode_day(record: Mapping[str, Any]) -> dict[str, Any]:
    """The stored form of a day record (flags included for readers)."""
    return {**record, "flags": evaluate_flags(record)}


def decode_day(raw: Any, day: str | None = None) -> dict[str, Any] | None:
    """A day record from stored data; older or partial records get defaults."""
    if not isinstance(raw, Mapping):
        return None
    key = raw.get("day", day)
    if not isinstance(key, str):
        return None
    out = new_day(key)
    for name in out:
        if name in raw and name not in ("schema", "day"):
            out[name] = raw[name]
    holds = out["holds"] if isinstance(out["holds"], dict) else {}
    out["holds"] = {str(k): v for k, v in holds.items() if isinstance(v, Mapping)}
    out["recent"] = [d for d in out["recent"] if isinstance(d, dict)][
        -MAX_DECISIONS_PER_DAY:
    ]
    for name in ("decisions", "differing", "below_reserve_minutes"):
        out[name] = int(_num(out[name]) or 0)
    for name in ("settled_old_eur", "settled_new_eur", "discharge_kwh_hold"):
        out[name] = _num(out[name]) or 0.0
    return out


def prune_days(days: dict[str, Any]) -> dict[str, Any]:
    """Keep only the newest ``MAX_DAYS`` days."""
    return {k: days[k] for k in sorted(days)[-MAX_DAYS:]}
