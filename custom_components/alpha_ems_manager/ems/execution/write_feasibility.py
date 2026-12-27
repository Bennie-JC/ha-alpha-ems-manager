"""Write-budget feasibility of the planned holds (pure, shadow only).

No Home Assistant import, no I/O, no clock: ``assess`` replays the hold gate of
the execution layer (``backup_reserve.py`` and the hold-skip decision in the
coordinator) over the holds of a plan and reports which ones the writer could
not carry out. Every gate constant is read from ``backup_reserve``; nothing is
copied here. Nothing consumes the result for steering: the plan, the budgets
and all writes stay as they are.

Gate order per hold, as in the live gate: daily budget (reserved restore and
charge-protect slots, last slot only for a worthy hold), then the minimum
benefit, then the minimum number of quarters. The minimum write interval
delays a write; a hold whose window ends before the interval allows its write
is infeasible as ``hold_interval_blocked`` (the live gate records no skip for
this case).

A hold the running raise already covers needs no write: it passes no gate and
uses no slot. It is covered when it starts before the end of the raise (which
ends at the next value discharge at the latest) and the writer's level rule
asks for no write, after the coordinator's remembered-level rule. The start SoC
is the planned one, so this stays an estimate; an unknown SoC, capacity, level
or end counts as "needs a write".
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from typing import Any

from ...backup_reserve import (
    effective_reserve,
    financial_level_needs_write,
    financial_plan_slots,
    would_be_worthy,
    write_gate_rules,
)
from .financial_reserve_target import (
    HOLD_EPSILON_KW,
    _instant,
    _is_hold,
    _is_value_discharge,
    _number,
    charge_before_discharge,
    next_value_discharge,
)

REASON_BUDGET_SPENT = "hold_budget_spent"
REASON_LAST_SLOT_RESERVED = "hold_last_slot_reserved"
REASON_BELOW_MIN_BENEFIT = "hold_below_min_benefit"
REASON_TOO_SHORT = "hold_too_short"
REASON_INTERVAL_BLOCKED = "hold_interval_blocked"
REASON_BENEFIT_UNKNOWN = "hold_benefit_unknown"

_QUARTER_S = 15 * 60.0


@dataclass(frozen=True)
class PlannedHold:
    """One hold window of the plan (UTC epoch seconds)."""

    start_ts: float
    window_s: float
    benefit_eur: float | None = None
    hold_value_eur: float | None = None
    protects_charge: bool = False
    #: Planned SoC percent at the start; None unknown.
    start_soc_pct: float | None = None
    #: A charge follows the start before the next value discharge.
    charge_follows: bool = False
    #: Start of the next value discharge after the hold start (epoch s).
    discharge_ts: float | None = None


@dataclass(frozen=True)
class ActiveRaise:
    """The financial raise in force: its level, remembered target and end."""

    level: int
    until_ts: float
    #: The coordinator's remembered target; None without one.
    target: float | None = None


@dataclass(frozen=True)
class AssessConfig:
    """Inputs the plan does not carry."""

    hold_value_worthy: bool = False
    #: End of the budget day (next local midnight, epoch s); None: 24 h horizon.
    day_end_ts: float | None = None
    #: Seconds before the first hold start since the last write; None unknown.
    seconds_since_last_write: float | None = None
    #: Reassert writes already used today (they share the raise cap).
    reasserts_used_today: int = 0
    now_ts: float = 0.0
    active_raise: ActiveRaise | None = None


@dataclass(frozen=True)
class HoldVerdict:
    start_ts: float
    feasible: bool
    reason: str | None


@dataclass(frozen=True)
class FeasibilityResult:
    verdicts: tuple[HoldVerdict, ...]
    writes_needed: int
    writes_used_today: int

    @property
    def infeasible(self) -> tuple[HoldVerdict, ...]:
        return tuple(v for v in self.verdicts if not v.feasible)

    @property
    def feasible(self) -> bool:
        return not self.infeasible

    def to_dict(self) -> dict[str, Any]:
        by_reason: dict[str, int] = {}
        for v in self.infeasible:
            by_reason[str(v.reason)] = by_reason.get(str(v.reason), 0) + 1
        return {
            "available": True,
            "holds_planned": len(self.verdicts),
            "writes_needed": self.writes_needed,
            "writes_used_today": self.writes_used_today,
            "feasible": self.feasible,
            "infeasible_total": len(self.infeasible),
            "infeasible_by_reason": by_reason,
            "infeasible": [
                {"start_ts": v.start_ts, "reason": v.reason} for v in self.infeasible
            ],
        }


def _gate_benefit(hold: PlannedHold) -> float | None:
    """Benefit the writer's gate judges: the plan benefit, else the holding figure."""
    for value in (hold.benefit_eur, hold.hold_value_eur):
        if (
            isinstance(value, float | int)
            and not isinstance(value, bool)
            and math.isfinite(value)
        ):
            return float(value)
    return None


def _runs_at(running: ActiveRaise | None, hold: PlannedHold) -> bool:
    return running is not None and hold.start_ts < running.until_ts


def _live_target(hold: PlannedHold, running: ActiveRaise | None) -> int | None:
    """The target the coordinator would hand over at the start of ``hold``.

    The planned SoC rounded down; while the raise runs and a charge follows, a
    higher value gives way to the remembered level. None with an unknown SoC.
    """
    soc = _number(hold.start_soc_pct)
    if soc is None:
        return None
    target = min(100, math.floor(soc))
    if (
        running is not None
        and _runs_at(running, hold)
        and running.target is not None
        and target > running.target
        and hold.charge_follows
    ):
        return int(running.target)
    return target


def _covered_target(hold: PlannedHold, running: ActiveRaise | None) -> int | None:
    """Target of ``hold`` when ``running`` covers it without a write, else None."""
    target = _live_target(hold, running)
    if target is None or running is None or not _runs_at(running, hold):
        return None
    # The writer's level rule, the SoC cap included.
    soc = float(hold.start_soc_pct)  # type: ignore[arg-type]
    if financial_level_needs_write(running.level, target, soc):
        return None
    return target


def _raise_after_write(
    hold: PlannedHold, running: ActiveRaise | None, max_raise_s: float
) -> ActiveRaise | None:
    """The raise in force after the write of ``hold`` (None: not knowable).

    A write during a running raise keeps its end; a new raise ends at the next
    value discharge, at most ``max_raise_s`` after the hold start.
    """
    target = _live_target(hold, running)
    if target is None:
        return None
    level = effective_reserve(None, target, hold.start_soc_pct)
    if level is None:
        return None
    if running is not None and _runs_at(running, hold):
        until_ts = running.until_ts
    else:
        until_ts = hold.start_ts + max_raise_s
        if hold.discharge_ts is not None:
            until_ts = min(until_ts, hold.discharge_ts)
    return ActiveRaise(level, until_ts, target)


def assess(
    plan_holds: Sequence[PlannedHold],
    charges: Sequence[float],
    writes_used_today: int,
    config: AssessConfig,
) -> FeasibilityResult:
    """Replay the hold gate over ``plan_holds`` in start order.

    ``charges`` are charge start times (epoch s); a charge lying ahead of a hold
    (within the budget day) keeps a slot back unless that hold protects it.
    ``writes_used_today`` counts the financial raise writes already made today.
    ``config.active_raise`` is followed through the replay: an accepted write
    becomes the new raise, a refused hold releases it (as the live gate does).
    """
    rules = write_gate_rules()
    used = int(writes_used_today)
    reasserts = int(config.reasserts_used_today)
    last_write_ts: float | None = (
        None
        if config.seconds_since_last_write is None
        else config.now_ts - config.seconds_since_last_write
    )
    verdicts: list[HoldVerdict] = []
    needed = 0
    running = config.active_raise
    for hold in sorted(plan_holds, key=lambda h: h.start_ts):
        covered = _covered_target(hold, running)
        if running is not None and covered is not None:
            running = replace(running, target=covered)
            verdicts.append(HoldVerdict(hold.start_ts, True, None))
            continue
        end_ts = (
            config.day_end_ts
            if config.day_end_ts is not None
            else hold.start_ts + rules.charge_protect_horizon_s
        )
        ahead = any(hold.start_ts < c <= end_ts for c in charges)
        protects = ahead and hold.protects_charge
        worthy = would_be_worthy(protects, hold.benefit_eur, None, hold.window_s)[
            "worthy"
        ]
        if config.hold_value_worthy:
            worthy = would_be_worthy(
                protects, hold.benefit_eur, hold.hold_value_eur, hold.window_s
            )["would_be_worthy"]
        # The gate's benefit: the plan benefit, else the holding figure.
        gate_benefit = _gate_benefit(hold)
        slots = financial_plan_slots(ahead, protects)
        available = used + reasserts < rules.raise_cap_per_day and used < slots
        reason: str | None = None
        if not available:
            reason = REASON_BUDGET_SPENT
        elif not worthy and used >= slots - 1:
            reason = REASON_LAST_SLOT_RESERVED
        elif gate_benefit is not None and gate_benefit < rules.min_benefit_eur:
            reason = REASON_BELOW_MIN_BENEFIT
        elif hold.window_s < rules.min_quarters * _QUARTER_S:
            reason = REASON_TOO_SHORT
        elif gate_benefit is None:
            # Fail closed like the writer's gate: an unknown benefit never writes.
            reason = REASON_BENEFIT_UNKNOWN
        write_ts = hold.start_ts
        if reason is None and last_write_ts is not None:
            write_ts = max(hold.start_ts, last_write_ts + rules.min_interval_s)
            if write_ts >= hold.start_ts + hold.window_s:
                reason = REASON_INTERVAL_BLOCKED
        if reason is None:
            used += 1
            needed += 1
            last_write_ts = write_ts
            running = _raise_after_write(hold, running, rules.max_raise_s)
        else:
            running = None
        verdicts.append(HoldVerdict(hold.start_ts, reason is None, reason))
    return FeasibilityResult(tuple(verdicts), needed, int(writes_used_today))


def active_raise(
    rows: Sequence[dict[str, Any]],
    now: datetime,
    level: int | None,
    target: float | None,
    until_ts: float | None,
) -> ActiveRaise | None:
    """The raise in force, ended by the first value discharge of ``rows``.

    ``None`` without a level or an end, or when the plan discharges now.
    """
    if level is None or until_ts is None:
        return None
    for i, row in enumerate(rows):
        start = _instant(row.get("start"))
        if start is None or not _is_value_discharge(row):
            continue
        following = _instant(rows[i + 1].get("start")) if i + 1 < len(rows) else None
        end = following or start + timedelta(seconds=_QUARTER_S)
        if end > now:
            until_ts = min(until_ts, max(start, now).timestamp())
            break
    if until_ts <= now.timestamp():
        return None
    return ActiveRaise(level, until_ts, target)


def _start_soc_pct(row: dict[str, Any], capacity_kwh: float | None) -> float | None:
    """SoC percent at the start of ``row`` from its start energy."""
    energy = _number(row.get("soc_start_kwh"))
    capacity = _number(capacity_kwh)
    if energy is None or capacity is None or capacity <= 0:
        return None
    return round(energy / capacity * 100.0, 3)


def holds_from_rows(
    rows: Sequence[dict[str, Any]],
    now: datetime,
    day_end: datetime,
    benefit_eur: float | None,
    hold_value_eur: float | None,
    capacity_kwh: float | None = None,
) -> tuple[list[PlannedHold], list[float]]:
    """Hold windows and charge starts of the plan from ``now`` to ``day_end``.

    Every window carries the plan's overall benefit and hold value (the plan
    does not split them per window), so the shadow is an approximation there.
    The start SoC comes from ``soc_start_kwh`` and ``capacity_kwh``.
    """
    starts = [_instant(r.get("start")) if isinstance(r, dict) else None for r in rows]
    items = [(s, r) for s, r in zip(starts, rows, strict=True) if s is not None]
    holds: list[PlannedHold] = []
    charges: list[float] = []
    i = 0
    while i < len(items):
        start, row = items[i]
        row_end = items[i + 1][0] if i + 1 < len(items) else None
        power = _number(row.get("battery_kw"))
        if power is not None and power > HOLD_EPSILON_KW and now < start <= day_end:
            charges.append(start.timestamp())
        if _is_hold(row) and (row_end is None or row_end > now):
            j = i
            while j + 1 < len(items) and _is_hold(items[j + 1][1]):
                j += 1
            after = items[j + 1][1] if j + 1 < len(items) else None
            if j + 1 < len(items):
                window_end = items[j + 1][0]
            else:
                window_end = items[j][0] + timedelta(seconds=_QUARTER_S)
            begin = max(start, now)
            if begin < day_end:
                after_power = _number(after.get("battery_kw")) if after else None
                current = i
                while current < j and items[current + 1][0] <= begin:
                    current += 1
                discharge = next_value_discharge(rows, begin)
                holds.append(
                    PlannedHold(
                        start_ts=begin.timestamp(),
                        window_s=(window_end - begin).total_seconds(),
                        benefit_eur=benefit_eur,
                        hold_value_eur=hold_value_eur,
                        protects_charge=(
                            after_power is not None and after_power > HOLD_EPSILON_KW
                        ),
                        start_soc_pct=_start_soc_pct(items[current][1], capacity_kwh),
                        charge_follows=charge_before_discharge(rows, begin),
                        discharge_ts=(
                            None if discharge is None else discharge.timestamp()
                        ),
                    )
                )
            i = j + 1
            continue
        i += 1
    return holds, charges
