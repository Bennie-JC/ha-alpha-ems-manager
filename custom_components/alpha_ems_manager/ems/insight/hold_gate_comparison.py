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

from .hold_settlement import HoldDecision, decode_settlement, settle_hold
from .plan_execution import HOLD_LEAK_KWH_THRESHOLD

SCHEMA_VERSION: Final = 1
#: The new rule settling worse than the old one by more than this (EUR/day) flags.
WORSE_MARGIN_EUR: Final = 0.10
#: SoC at or below this is the owner's protection level (never lowered).
SOC_PROTECTION_PCT: Final = 10.0
MAX_DECISIONS_PER_DAY: Final = 96
#: A readback this far (pp) below the written hold level counts as released.
HOLD_LEVEL_TOLERANCE_PP: Final = 1.0
#: The readback may lag the write: this long after the decision it is not judged.
HOLD_READBACK_GRACE_S: Final = 60.0
#: The reserve is binding while it is at most this far (pp) below the SoC.
RESERVE_BINDING_TOLERANCE_PP: Final = 1.0
MAX_DAYS: Final = 60

DRIVER_OLD: Final = "old"
DRIVER_NEW: Final = "new"
DRIVER_NONE: Final = "none"

OUTCOME_WRITTEN: Final = "written"
OUTCOME_REFUSED: Final = "refused"
OUTCOME_SKIPPED: Final = "skipped"
OUTCOME_NO_WRITE_NEEDED: Final = "no_write_needed"
#: Rows of these outcomes are not an opened hold: samples never fill them.
_NOT_OPENED: Final = (OUTCOME_REFUSED, OUTCOME_NO_WRITE_NEEDED)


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
    outcome: str | None = None,
    reason: str | None = None,
    hold_level_pct: float | None = None,
    worthy_real: bool | None = None,
) -> dict[str, Any]:
    """One hold-gate decision under both rules.

    ``worthy_real`` is the verdict of the real gate. When given, ``worthy`` of
    both rules shows it and the computed value moves to ``worthy_hypothetical``;
    ``differs`` compares the hypothetical values so rule differences stay visible.

    ``outcome`` is ``written``, ``refused``, ``skipped`` or ``no_write_needed``
    (``None`` derives ``written``/``skipped`` from ``actual_write``); ``reason``
    is the gate's skip or refusal code, else ``None``.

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
    old["worthy_hypothetical"] = old["worthy"]
    new["worthy_hypothetical"] = new["worthy"]
    if worthy_real is not None:
        old["worthy"] = new["worthy"] = bool(worthy_real)
    return {
        "ts": now.isoformat(),
        "window": window_key,
        "old_value_eur": old_value,
        "new_value_eur": new_value,
        "threshold_eur": float(threshold),
        "old": old,
        "new": new,
        "differs": old["write"] != new["write"]
        or old["worthy_hypothetical"] != new["worthy_hypothetical"],
        "worthy_real": None if worthy_real is None else bool(worthy_real),
        "driver": driver,
        "outcome": outcome or (OUTCOME_WRITTEN if actual_write else OUTCOME_SKIPPED),
        "reason": reason,
        "reserve_readback_pct": None,
        "hold_level_pct": _num(hold_level_pct),
        "discharge_kwh": 0.0,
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
        "settled_old_eur": None,
        "settled_new_eur": None,
        "settled_holds": 0,
        "unsettled_holds": 0,
        "discharge_kwh_hold": 0.0,
        "discharge_kwh_gap": 0.0,
        "discharge_kwh_above_reserve": 0.0,
        "discharge_kwh_hold_peak": 0.0,
        "min_soc_pct": None,
        "below_reserve_minutes": 0,
        "last_below_minute": None,
        "last_sample_ts": None,
        "recent": [],
    }


def settle_rules(entry: Any) -> tuple[float, float] | None:
    """Settlement in EUR of one stored hold under the old and the new rule.

    ``entry`` is a stored hold settlement of the runner. The old rule values the
    whole hold quantity (per-quarter cap summed, uncapped); the new rule values
    the quantity left by the cumulative energy budget (``settled_kwh``). Both
    go through ``settle_hold`` with the same prices, wear and efficiency: the
    per-kWh legs of the stored settlement are fed back as unit prices, so no
    assumption is added or changed. ``None`` when the entry is not settled.
    """
    settlement = decode_settlement(entry)
    if settlement is None:
        return None
    decision = settlement.decision
    hold = _num(decision.hold_kwh)
    capped = _num(settlement.settled_kwh)
    if capped is None:
        capped = hold  # an older schema had no cap
    realised = _num(settlement.realised_eur)
    counter = _num(settlement.counterfactual_eur)
    if (
        hold is None
        or capped is None
        or capped <= 0
        or realised is None
        or counter is None
        or settlement.reason is not None
    ):
        return None
    leg_end, leg_start = realised / capped, counter / capped
    wear = max(0.0, -min(leg_end, leg_start))
    prices = {
        decision.start_quarter: leg_start + wear,
        decision.end_quarter: leg_end + wear,
    }
    base = HoldDecision(
        decision.start_quarter,
        decision.end_quarter,
        decision.soc_start_pct,
        decision.soc_end_pct,
        hold,
    )
    old = settle_hold(base, prices, wear, 100.0)
    new = settle_hold(base, prices, wear, 100.0, max_dischargeable_kwh=capped)
    if old.settlement_eur is None or new.settlement_eur is None:
        return None
    return old.settlement_eur, new.settlement_eur


def apply_settlements(record: dict[str, Any], entries: Any) -> dict[str, Any]:
    """The day ``record`` with the settled EUR under both rules from ``entries``.

    ``entries`` are the runner's stored hold settlements of the same local day.
    ``None`` figures stay ``None`` while no hold of the day is settled.
    """
    out = dict(record)
    old_total = new_total = 0.0
    settled = unsettled = 0
    for entry in entries if isinstance(entries, list | tuple) else ():
        pair = settle_rules(entry)
        if pair is None:
            unsettled += 1
            continue
        settled += 1
        old_total += pair[0]
        new_total += pair[1]
    out["settled_holds"] = settled
    out["unsettled_holds"] = unsettled
    out["settled_old_eur"] = round(old_total, 6) if settled else None
    out["settled_new_eur"] = round(new_total, 6) if settled else None
    return out


def fold_decision(record: dict[str, Any], decision: dict[str, Any]) -> dict[str, Any]:
    """Fold ``decision`` into the day ``record`` (a new dict is returned)."""
    out = {**record, "recent": list(record["recent"])}
    out["decisions"] = int(out["decisions"]) + 1
    out["differing"] = int(out["differing"]) + (1 if decision["differs"] else 0)
    out["recent"].append(decision)
    del out["recent"][:-MAX_DECISIONS_PER_DAY]
    return out


def is_repeat(record: Mapping[str, Any], decision: Mapping[str, Any]) -> bool:
    """Whether the newest row of ``record`` already holds this decision.

    Same window, outcome and reason: a refresh cycle adds no second row.
    """
    recent = record.get("recent")
    if not recent or not isinstance(recent[-1], Mapping):
        return False
    last = recent[-1]
    return all(last.get(k) == decision.get(k) for k in ("window", "outcome", "reason"))


def _released(
    decision: Mapping[str, Any], reserve: float | None, now: datetime
) -> bool:
    """Whether the reserve readback shows the hold's raise already released.

    Unknown readback or hold level, and the first ``HOLD_READBACK_GRACE_S`` of
    a hold (the readback may lag the write), count as still holding.
    """
    level = _num(decision.get("hold_level_pct"))
    if level is None or reserve is None:
        return False
    if reserve >= level - HOLD_LEVEL_TOLERANCE_PP:
        return False
    try:
        age = (now - datetime.fromisoformat(str(decision.get("ts")))).total_seconds()
    except (TypeError, ValueError):
        return False
    return age > HOLD_READBACK_GRACE_S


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
    index = next(
        (
            i
            for i in range(len(out["recent"]) - 1, -1, -1)
            if out["recent"][i].get("outcome") not in _NOT_OPENED
        ),
        None,
    )
    latest = dict(out["recent"][index]) if holding and index is not None else None
    if holding and power is not None and previous:
        try:
            gap = (now - datetime.fromisoformat(previous)).total_seconds()
        except (TypeError, ValueError):
            gap = None
        if gap is not None and 0 < gap <= 10 and power > 0 and latest is not None:
            kwh = power * gap / 3_600_000.0
            if _released(latest, reserve, now):
                out["discharge_kwh_gap"] = round(
                    float(out.get("discharge_kwh_gap") or 0.0) + kwh, 9
                )
            elif not (
                reserve is None
                or soc is None
                or reserve >= soc - RESERVE_BINDING_TOLERANCE_PP
            ):
                # The reserve lies well below the SoC: it does not bind, the
                # house load is covered from a battery that was free to run.
                out["discharge_kwh_above_reserve"] = round(
                    float(out.get("discharge_kwh_above_reserve") or 0.0) + kwh, 9
                )
            else:
                out["discharge_kwh_hold"] = round(
                    float(out["discharge_kwh_hold"]) + kwh, 9
                )
                mine = round(float(_num(latest.get("discharge_kwh")) or 0.0) + kwh, 9)
                latest["discharge_kwh"] = mine
                peak = _num(out.get("discharge_kwh_hold_peak"))
                if out.get("discharge_kwh_hold_peak") is not None:
                    out["discharge_kwh_hold_peak"] = max(peak or 0.0, mine)
    if latest is not None and index is not None:
        latest["samples"] = int(latest.get("samples") or 0) + 1
        if reserve is not None:
            latest["reserve_readback_pct"] = reserve
        if power is not None:
            top = _num(latest.get("discharge_w_max"))
            latest["discharge_w_max"] = power if top is None else max(top, power)
        if soc is not None:
            low = _num(latest.get("soc_pct_min"))
            latest["soc_pct_min"] = soc if low is None else min(low, soc)
        out["recent"][index] = latest
    return out


def evaluate_flags(record: Mapping[str, Any]) -> dict[str, bool | None]:
    """The four fallback flags; ``None`` when the needed input is unknown."""
    soc = _num(record.get("min_soc_pct"))
    have_samples = record.get("last_sample_ts") is not None
    old = _num(record.get("settled_old_eur"))
    new = _num(record.get("settled_new_eur"))
    # Judged per hold: the largest single hold, not the day sum. Records stored
    # before the peak existed fall back to the day sum.
    kwh = _num(record.get("discharge_kwh_hold_peak"))
    if kwh is None:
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
    out["recent"] = [d for d in out["recent"] if isinstance(d, dict)][
        -MAX_DECISIONS_PER_DAY:
    ]
    for name in (
        "decisions",
        "differing",
        "below_reserve_minutes",
        "settled_holds",
        "unsettled_holds",
    ):
        out[name] = int(_num(out[name]) or 0)
    out["discharge_kwh_hold"] = _num(out["discharge_kwh_hold"]) or 0.0
    out["discharge_kwh_gap"] = _num(out["discharge_kwh_gap"]) or 0.0
    out["discharge_kwh_above_reserve"] = _num(out["discharge_kwh_above_reserve"]) or 0.0
    # Old records have no peak: None keeps the day-sum fallback in the flag.
    out["discharge_kwh_hold_peak"] = (
        _num(raw.get("discharge_kwh_hold_peak"))
        if "discharge_kwh_hold_peak" in raw
        else None
    )
    for name in ("settled_old_eur", "settled_new_eur"):
        out[name] = _num(out[name])
    return out


def prune_days(days: dict[str, Any]) -> dict[str, Any]:
    """Keep only the newest ``MAX_DAYS`` days."""
    return {k: days[k] for k in sorted(days)[-MAX_DAYS:]}
