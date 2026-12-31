"""Proven practice events for the diagnostics block ``practice_evidence``.

Pure and read only: the builder gets the plain snapshot dict of the managed
backup reserve writer, plain quarter dicts and ``now``; it never reads a writer
object and never writes. The block is derived at diagnostics time, so
``events`` holds only what the current inputs prove. Unmeasured or missing
values are never success. Field reference: docs/ems-ng/PRACTICE_EVIDENCE_FIELDS.md.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from datetime import UTC, datetime, timedelta
from typing import Any, Final
from zoneinfo import ZoneInfo

from ..assets.battery import BatterySpec
from ..execution.translate import (
    ACTION_CHARGE,
    ACTION_DISCHARGE,
    ACTION_EXPORT,
    ACTION_HOLD,
)
from .window_energy import QuarterEnergy, window_energy

SCHEMA: Final = 1
TIMEZONE: Final = "Europe/Amsterdam"
#: Upper bound of ``events``; newest kept.
MAX_EVENTS: Final = 50

KIND_HOLD_KEPT = "hold_kept_after_restart"
KIND_READBACK_MATCHES = "reserve_readback_matches_write"
KIND_DISCHARGE_EXECUTED = "planned_discharge_executed"
KIND_DISCHARGE_PARTIAL = "planned_discharge_partial"
KIND_CHARGE_CONFIRMED = "charge_confirmed_by_soc"
KINDS: Final = (
    KIND_HOLD_KEPT,
    KIND_READBACK_MATCHES,
    KIND_DISCHARGE_EXECUTED,
    KIND_DISCHARGE_PARTIAL,
    KIND_CHARGE_CONFIRMED,
)

#: Value of ``restored_hold_state`` that proves a restored hold is kept
#: (``backup_reserve.RESTORED_KEPT``; ``waiting`` and ``ended`` prove nothing).
RESTORED_KEPT: Final = "kept"
#: A read-back older than this (seconds) is not evidence.
PRACTICE_READBACK_MAX_AGE_S: Final = 600.0
#: Allowed difference (percentage points) between written level and read-back.
PRACTICE_READBACK_TOLERANCE_PCT: Final = 0.5
#: Measured battery energy per quarter (kWh) that counts as an executed
#: discharge; same size as ``plan_execution.HOLD_BATTERY_THRESHOLD_KWH``.
PRACTICE_DISCHARGE_MIN_KWH: Final = 0.1
#: Measured over planned discharge of a quarter (ratio) from which the quarter
#: counts as executed; below it the quarter is booked as a partial discharge.
#: Only applies when the plan holds a planned discharge (negative kWh).
PRACTICE_DISCHARGE_MIN_RATIO: Final = 0.5
#: D-0558: a zero or wrong-sign measurement on a planned discharge is booked
#: as partial too, with ratio 0 and the full planned kWh as ``shortfall_kwh``.
#: SoC rise per quarter (percentage points) that confirms a charge.
PRACTICE_CHARGE_SOC_RISE_MIN_PCT: Final = 0.5
#: A plan-execution hold counts as "kept after a restart" only in this many
#: quarters from the restart (``armed_at``); later holds were written later.
PRACTICE_RESTART_WINDOW_QUARTERS: Final = 4
#: Largest SoC change (percentage points) over a quarter that still is a hold;
#: also the margin that makes a hold "on the reserve floor".
PRACTICE_HOLD_SOC_TOLERANCE_PCT: Final = 0.5
#: Same value as ``const.REASON_BELOW_RESERVE`` (insight stays free of const).
REASON_BELOW_RESERVE: Final = "below_reserve"
REASON_PLAN_HOLD: Final = "plan_hold"
_QUARTER_HOURS: Final = 0.25


def _num(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if value == value else None


def _fresh_readback(inputs: Mapping[str, Any]) -> float | None:
    readback = _num(inputs.get("readback_pct"))
    age = _num(inputs.get("readback_age_s"))
    if readback is None or age is None or not 0 <= age <= PRACTICE_READBACK_MAX_AGE_S:
        return None
    return readback


def _reserve_events(inputs: Mapping[str, Any], now: datetime) -> list[dict[str, Any]]:
    readback = _fresh_readback(inputs)
    written = _num(inputs.get("last_written_pct"))
    if readback is None or written is None:
        return []
    age = _num(inputs.get("readback_age_s")) or 0.0
    at = (now.timestamp() - age, now.tzinfo)
    read_at = datetime.fromtimestamp(at[0], tz=at[1]).isoformat()
    events = []
    if inputs.get("restored_hold_state") == RESTORED_KEPT and readback >= written:
        events.append(
            {
                "kind": KIND_HOLD_KEPT,
                "at": read_at,
                "evidence": {
                    "restored_hold_state": RESTORED_KEPT,
                    "held_pct": written,
                    "readback_pct": readback,
                    "readback_age_s": age,
                },
            }
        )
    if abs(readback - written) <= PRACTICE_READBACK_TOLERANCE_PCT:
        events.append(
            {
                "kind": KIND_READBACK_MATCHES,
                "at": read_at,
                "evidence": {
                    "last_written_pct": written,
                    "readback_pct": readback,
                    "readback_age_s": age,
                    "last_write_at": inputs.get("last_write_at"),
                    "tolerance_pct": PRACTICE_READBACK_TOLERANCE_PCT,
                },
            }
        )
    return events


def _discharge_kwh(trace: Mapping[str, Any]) -> float | None:
    """Measured discharge energy of the quarter in kWh (positive), or None."""
    kwh = _num(trace.get("measured_battery_kwh"))
    if kwh is None:
        kw = _num(trace.get("measured_battery_kw"))
        kwh = None if kw is None else kw * _QUARTER_HOURS
    return None if kwh is None else -kwh


def _hold_event(
    trace: Mapping[str, Any],
    at: Any,
    soc_start: float | None,
    soc_end: float | None,
) -> dict[str, Any] | None:
    """A plan-execution hold that survived a restart, or None."""
    if (
        trace.get("planned_action") != ACTION_HOLD
        or trace.get("command_written") is not True
        or trace.get("after_restart") is not True
        or trace.get("battery_held") is not True
        or soc_start is None
        or soc_end is None
        or abs(soc_end - soc_start) > PRACTICE_HOLD_SOC_TOLERANCE_PCT
    ):
        return None
    reserve = _num(trace.get("reserve_pct"))
    below = reserve is not None and soc_end <= reserve + PRACTICE_HOLD_SOC_TOLERANCE_PCT
    return {
        "kind": KIND_HOLD_KEPT,
        "at": at,
        "evidence": {
            "reason": REASON_BELOW_RESERVE if below else REASON_PLAN_HOLD,
            "soc_start_pct": soc_start,
            "soc_end_pct": soc_end,
            "reserve_pct": reserve,
            "after_restart": True,
        },
    }


def _quarter_key(at: Any) -> str:
    """ISO start of the quarter containing ``at`` (UTC), or ``""``."""
    try:
        moment = datetime.fromisoformat(str(at))
    except ValueError:
        return ""
    if moment.tzinfo is None:
        return ""
    moment = moment.astimezone(UTC)
    return moment.replace(
        minute=moment.minute // 15 * 15, second=0, microsecond=0
    ).isoformat()


def _discharge_verdict(
    trace: Mapping[str, Any],
) -> tuple[str, float, dict[str, Any]] | None:
    """Judge a closed discharge/export quarter: ``(kind, discharged, fields)``.

    Released rule (#4955): a measured discharge of at least
    ``PRACTICE_DISCHARGE_MIN_KWH`` is executed; when the plan holds a discharge
    and measured over planned is below ``PRACTICE_DISCHARGE_MIN_RATIO`` it is
    partial instead. D-0558 adds ``shortfall_kwh`` to a partial quarter and
    books a zero or wrong-sign measurement on a planned discharge as partial
    with ratio 0. A discharge above 0 but below the floor stays unrecorded.
    """
    discharged = _discharge_kwh(trace)
    if discharged is None:
        return None
    planned_kwh = _num(trace.get("planned_battery_kwh"))
    planned = -planned_kwh if planned_kwh is not None and planned_kwh < 0 else None
    if discharged >= PRACTICE_DISCHARGE_MIN_KWH:
        if planned is None:
            return KIND_DISCHARGE_EXECUTED, discharged, {"ratio": None}
        ratio = discharged / planned
        if ratio >= PRACTICE_DISCHARGE_MIN_RATIO:
            return KIND_DISCHARGE_EXECUTED, discharged, {"ratio": round(ratio, 4)}
        return (
            KIND_DISCHARGE_PARTIAL,
            discharged,
            {"ratio": round(ratio, 4), "shortfall_kwh": round(planned - discharged, 4)},
        )
    if planned is not None and discharged <= 0:
        return (
            KIND_DISCHARGE_PARTIAL,
            discharged,
            {"ratio": 0.0, "shortfall_kwh": round(planned, 4)},
        )
    return None


def _trace_events(
    traces: Iterable[Mapping[str, Any]], skip_hold_slots: frozenset[str] = frozenset()
) -> list[dict[str, Any]]:
    events = []
    for trace in traces:
        at = trace.get("slot_start")
        if at is None:
            continue
        soc_start = _num(trace.get("soc_start_pct"))
        soc_end = _num(trace.get("soc_end_pct"))
        action = trace.get("planned_action")
        if _quarter_key(at) not in skip_hold_slots:
            hold = _hold_event(trace, at, soc_start, soc_end)
            if hold is not None:
                events.append(hold)
        if action in (ACTION_DISCHARGE, ACTION_EXPORT) and not trace.get(
            "measured_reason"
        ):
            verdict = _discharge_verdict(trace)
            if verdict is not None:
                kind, discharged, judged = verdict
                events.append(
                    {
                        "kind": kind,
                        "at": at,
                        "evidence": {
                            "planned_action": action,
                            "planned_kwh": _num(trace.get("planned_battery_kwh")),
                            "measured_kwh": round(-discharged, 4) + 0.0,
                            **judged,
                            "min_ratio": PRACTICE_DISCHARGE_MIN_RATIO,
                            "soc_start_pct": soc_start,
                            "soc_end_pct": soc_end,
                            "min_kwh": PRACTICE_DISCHARGE_MIN_KWH,
                        },
                    }
                )
        commanded = _num(trace.get("commanded_battery_kw"))
        charge_plan = action == ACTION_CHARGE or (
            commanded is not None and commanded > 0 and trace.get("command_written")
        )
        if charge_plan and soc_start is not None and soc_end is not None:
            rise = soc_end - soc_start
            if rise >= PRACTICE_CHARGE_SOC_RISE_MIN_PCT:
                events.append(
                    {
                        "kind": KIND_CHARGE_CONFIRMED,
                        "at": at,
                        "evidence": {
                            "planned_kwh": _num(trace.get("planned_battery_kwh")),
                            "soc_start_pct": soc_start,
                            "soc_end_pct": soc_end,
                            "soc_rise_pct": round(rise, 4),
                            "min_rise_pct": PRACTICE_CHARGE_SOC_RISE_MIN_PCT,
                        },
                    }
                )
    return events


#: Upper bound of ``discharge_blocks``; newest kept.
MAX_DISCHARGE_BLOCKS: Final = 8
_QUARTER_DELTA: Final = timedelta(minutes=15)
_UNMEASURED_REASONS: Final = frozenset({"no_samples", "no_meter", "low_coverage"})
PRICE_BASIS_EXPORT: Final = "export_price_eur_kwh"
PRICE_BASIS_UNKNOWN: Final = "export_price_unknown"


def _block_quarter(
    trace: Mapping[str, Any], prices: Mapping[str, float | None]
) -> dict[str, Any]:
    """Planned/executed kWh of one discharge/export quarter."""
    reason = trace.get("measured_reason")
    if reason == "pending":
        return {"pending": True}
    planned_kwh = _num(trace.get("planned_battery_kwh"))
    planned = 0.0 if planned_kwh is None else max(-planned_kwh, 0.0)
    executed = 0.0
    partial = False
    if not reason:
        discharged = _discharge_kwh(trace)
        executed = 0.0 if discharged is None else max(discharged, 0.0)
        verdict = _discharge_verdict(trace)
        partial = verdict is not None and verdict[0] == KIND_DISCHARGE_PARTIAL
    price = prices.get(_quarter_key(trace.get("slot_start")))
    return {
        "pending": False,
        "planned": planned,
        "executed": executed,
        "shortfall": max(planned - executed, 0.0),
        "partial": partial,
        "price": price if isinstance(price, int | float) else None,
    }


def _block_planned(
    run: list[tuple[datetime, Mapping[str, Any]]], spec: Any
) -> tuple[float, float, bool | None, bool]:
    """``(capped, raw, over_feasible, cap_unknown)`` planned discharge of a block."""
    energy = [
        QuarterEnergy(
            start,
            _num(t.get("planned_battery_kwh")),
            None,
            _num(t.get("soc_start_pct")),
            _num(t.get("soc_end_pct")),
        )
        for start, t in run
    ]
    raw = sum(max(-e.planned_kwh, 0.0) for e in energy if e.planned_kwh is not None)
    if not isinstance(spec, BatterySpec):
        return raw, raw, None, True
    d = window_energy(energy, spec)["discharge"]
    if d["cap_unknown"]:
        return raw, raw, None, True
    return d["planned_capped_kwh"], d["planned_raw_kwh"], d["over_feasible"], False


def _discharge_blocks(
    traces: Iterable[Mapping[str, Any]],
    export_prices: Mapping[str, float | None],
    spec: Any = None,
) -> list[dict[str, Any]]:
    """One summary per run of consecutive planned discharge/export quarters."""
    tz = ZoneInfo(TIMEZONE)
    rows: list[tuple[datetime, Mapping[str, Any]]] = []
    for trace in traces:
        try:
            start = datetime.fromisoformat(str(trace.get("slot_start")))
        except ValueError:
            continue
        if start.tzinfo is None:
            continue
        rows.append((start.astimezone(UTC), trace))
    rows.sort(key=lambda r: r[0])
    runs: list[list[tuple[datetime, Mapping[str, Any]]]] = []
    previous: datetime | None = None
    for start, trace in rows:
        if trace.get("planned_action") not in (ACTION_DISCHARGE, ACTION_EXPORT):
            previous = None
            continue
        if previous is None or start - previous != _QUARTER_DELTA:
            runs.append([])
        runs[-1].append((start, trace))
        previous = start
    blocks: list[dict[str, Any]] = []
    for run in runs:
        quarters = [_block_quarter(t, export_prices) for _, t in run]
        if any(q["pending"] for q in quarters):
            continue
        planned, planned_raw, over, cap_unknown = _block_planned(run, spec)
        executed = sum(q["executed"] for q in quarters)
        shortfall = sum(q["shortfall"] for q in quarters)
        scale = 1.0
        if planned < planned_raw:
            capped_shortfall = max(planned - executed, 0.0)
            scale = capped_shortfall / shortfall if shortfall > 0 else 0.0
            shortfall = capped_shortfall
        ratio = None if planned <= 0 else round(executed / planned, 4)
        known = all(q["price"] is not None for q in quarters)
        euro = (
            round(scale * sum(q["shortfall"] * q["price"] for q in quarters), 4)
            if known
            else None
        )
        first, last = run[0][0], run[-1][0]
        blocks.append(
            {
                "day": first.astimezone(tz).date().isoformat(),
                "start": first.isoformat(),
                "end": (last + _QUARTER_DELTA).isoformat(),
                "quarters": len(run),
                "planned_kwh": round(planned, 4),
                "planned_raw_kwh": round(planned_raw, 4),
                "planned_over_feasible": over,
                "planned_cap_unknown": cap_unknown,
                "executed_kwh": round(executed, 4),
                "shortfall_kwh": round(shortfall, 4),
                "ratio": ratio,
                "passed": ratio is None or ratio >= PRACTICE_DISCHARGE_MIN_RATIO,
                "partial_quarters": sum(1 for q in quarters if q["partial"]),
                "shortfall_eur_indicative": None if euro is None else euro + 0.0,
                "price_basis": PRICE_BASIS_EXPORT if known else PRICE_BASIS_UNKNOWN,
            }
        )
    return blocks[-MAX_DISCHARGE_BLOCKS:]


def build_practice_evidence(
    inputs: Mapping[str, Any],
    now: datetime,
    traces: Iterable[Mapping[str, Any]] = (),
    export_prices: Mapping[str, float | None] | None = None,
    battery_spec: Any = None,
) -> dict[str, Any]:
    """Return ``{schema, day, events, counts_today, last_by_kind, discharge_blocks}``.

    ``export_prices`` maps a UTC quarter key (``_quarter_key``) to the export
    price in EUR/kWh; it only feeds the indicative euro of ``discharge_blocks``.
    ``battery_spec`` caps each block's planned kWh from its SoC path; without it
    (or without SoC) the raw sum is kept and the block says ``planned_cap_unknown``.
    """
    traces = list(traces)
    tz = ZoneInfo(TIMEZONE)
    day = now.astimezone(tz).date()
    reserve_events = _reserve_events(inputs, now)
    # A quarter the backup-reserve source already counted is not counted again.
    counted = frozenset(
        _quarter_key(e["at"]) for e in reserve_events if e["kind"] == KIND_HOLD_KEPT
    )
    events = reserve_events + _trace_events(traces, counted)
    events.sort(key=lambda e: str(e["at"]))
    events = events[-MAX_EVENTS:]
    counts = dict.fromkeys(KINDS, 0)
    last: dict[str, str | None] = dict.fromkeys(KINDS)
    for event in events:
        kind = event["kind"]
        last[kind] = event["at"]
        try:
            local = datetime.fromisoformat(str(event["at"]))
            if local.tzinfo is None:
                local = local.replace(tzinfo=tz)
            if local.astimezone(tz).date() == day:
                counts[kind] += 1
        except ValueError:
            continue
    return {
        "schema": SCHEMA,
        "day": day.isoformat(),
        "events": events,
        "counts_today": counts,
        "last_by_kind": last,
        "discharge_blocks": _discharge_blocks(
            traces, export_prices or {}, battery_spec
        ),
    }
