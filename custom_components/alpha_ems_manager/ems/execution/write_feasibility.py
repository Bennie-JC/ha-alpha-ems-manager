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
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from ...backup_reserve import (
    FINANCIAL_MAX_RAISE_S,
    financial_level_needs_write,
    financial_plan_slots,
    financial_write_level,
    would_be_worthy,
    write_gate_rules,
)
from .financial_reserve_target import (
    HOLD_EPSILON_KW,
    _grid_fed_charge,
    _instant,
    _is_hold,
    _is_value_discharge,
    _number,
)

REASON_BUDGET_SPENT = "hold_budget_spent"
REASON_LAST_SLOT_RESERVED = "hold_last_slot_reserved"
REASON_BELOW_MIN_BENEFIT = "hold_below_min_benefit"
REASON_TOO_SHORT = "hold_too_short"
REASON_INTERVAL_BLOCKED = "hold_interval_blocked"
REASON_BENEFIT_UNKNOWN = "hold_benefit_unknown"

ESTIMATE_BASIS = "plan_rows_import_price_spread_shared_budget_v2"

_QUARTER_S = 15 * 60.0
#: Estimates are rounded to 4 decimals.
_EUR_SCALE = 10_000.0


@dataclass(frozen=True)
class PlannedHold:
    """One hold window of the plan (UTC epoch seconds)."""

    start_ts: float
    window_s: float
    benefit_eur: float | None = None
    hold_value_eur: float | None = None
    protects_charge: bool = False
    #: Planned SoC (%) at the hold start; None: unknown, so the hold needs a write.
    soc_pct: float | None = None
    #: Another charge follows the hold start before the next value discharge
    #: (``charge_before_discharge`` seen from the hold start).
    charge_follows: bool = False
    #: A value discharge lies between now and the hold start.
    discharge_before: bool = False
    #: End (epoch s) of the raise a write for this hold would make.
    until_ts: float | None = None
    #: Estimated value (EUR) lost when this hold cannot be written (shadow only);
    #: None when the plan rows do not allow an estimate.
    lost_value_eur: float | None = None
    #: Energy (kWh) behind ``lost_value_eur``; None when no estimate exists.
    at_risk_kwh: float | None = None


@dataclass(frozen=True)
class ActiveRaise:
    """The financial raise in place (read from the writer and the coordinator)."""

    level: int
    until_ts: float
    #: The remembered target (``_financial_last``), None when not known.
    remembered: float | None = None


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
    #: The raise in place; None: no raise, so every hold needs a write.
    active_raise: ActiveRaise | None = None
    #: ``financial_hold_between_charges`` (#5058): a hold window of at least two
    #: quarters writes the held SoC instead of keeping the remembered level.
    hold_between_charges: bool = True
    #: ``release_last_slot_without_night_charge``: a not-worthy hold may take the
    #: last slot when no grid-fed charge lies ahead and no day hold is planned.
    release_last_slot_without_night_charge: bool = False
    #: A day-long hold is planned (slot protection); keeps the last slot back.
    day_hold_planned: bool = False
    #: Energy (kWh) above the current reserve that all infeasible holds share for
    #: ``lost_value_eur_total`` (``energy_above_reserve_kwh``); None: no budget.
    budget_kwh: float | None = None


@dataclass(frozen=True)
class HoldVerdict:
    start_ts: float
    feasible: bool
    reason: str | None
    lost_value_eur: float | None = None
    at_risk_kwh: float | None = None


@dataclass(frozen=True)
class FeasibilityResult:
    verdicts: tuple[HoldVerdict, ...]
    writes_needed: int
    writes_used_today: int
    #: Shared energy budget (kWh) of ``lost_value_eur_total``; None: plain sum.
    budget_kwh: float | None = None

    def _lost_value_total(self) -> float:
        """Sum of the lost values; with a budget the holds share one energy.

        Infeasible holds in start order each claim ``min(at_risk_kwh, remaining)``
        at their own rate (``lost_value_eur / at_risk_kwh``). Holds without a
        value or without energy at risk add nothing. Without a budget the total
        is the plain sum of the non-null figures.
        """
        if self.budget_kwh is None:
            return sum(
                v.lost_value_eur
                for v in self.infeasible
                if v.lost_value_eur is not None
            )
        remaining = max(self.budget_kwh, 0.0)
        total = 0.0
        for v in self.infeasible:
            if v.lost_value_eur is None or not v.at_risk_kwh or v.at_risk_kwh <= 0:
                continue
            claimed = min(v.at_risk_kwh, remaining)
            remaining -= claimed
            total += claimed * (v.lost_value_eur / v.at_risk_kwh)
        return total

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
                {
                    "start_ts": v.start_ts,
                    "reason": v.reason,
                    "lost_value_eur": v.lost_value_eur,
                    "estimate_basis": ESTIMATE_BASIS,
                }
                for v in self.infeasible
            ],
            "lost_value_eur_total": round(self._lost_value_total() * _EUR_SCALE)
            / _EUR_SCALE,
        }


def _known(value: Any) -> float | None:
    """A finite number as float; bool, NaN, inf and non-numbers are unknown."""
    if (
        isinstance(value, float | int)
        and not isinstance(value, bool)
        and math.isfinite(value)
    ):
        return float(value)
    return None


def hold_gate_benefit_choices(plan: Any, holding: Any) -> dict[str, float | None]:
    """The plan benefit, the holding value and the two gate choices.

    ``legacy_eur`` is the plan benefit, else the holding value. ``candidate_eur``
    is the holding value when the plan benefit is exactly 0.0 and the holding
    value is finite and greater, else the legacy choice.
    """
    plan_eur = _known(plan)
    holding_eur = _known(holding)
    legacy = plan_eur if plan_eur is not None else holding_eur
    candidate = legacy
    if (
        plan_eur is not None
        and plan_eur == 0.0
        and holding_eur is not None
        and holding_eur > plan_eur
    ):
        candidate = holding_eur
    return {
        "plan_benefit_eur": plan_eur,
        "holding_value_eur": holding_eur,
        "legacy_eur": legacy,
        "candidate_eur": candidate,
    }


def _gate_benefit(hold: PlannedHold, hold_value_worthy: bool = False) -> float | None:
    """Benefit the writer's gate judges: the plan benefit, else the holding figure.

    With ``hold_value_worthy`` a zero plan benefit yields to a greater holding value.
    """
    choices = hold_gate_benefit_choices(hold.benefit_eur, hold.hold_value_eur)
    return choices["candidate_eur" if hold_value_worthy else "legacy_eur"]


def _hold_level(
    hold: PlannedHold,
    raise_: ActiveRaise | None,
    hold_between_charges: bool = True,
) -> tuple[float, int] | None:
    """``(target, level)`` the live gate would apply for ``hold``, else ``None``.

    Live order: the remembered-level rule (a higher target while another charge
    follows keeps the remembered target, unless #5058 applies: a hold window of
    at least two quarters above the remembered level writes the held SoC), then
    the SoC cap and the level rule.
    """
    soc = hold.soc_pct
    if soc is None or not math.isfinite(soc):
        return None
    target: float = min(100, math.floor(soc))
    if (
        raise_ is not None
        and raise_.remembered is not None
        and target > raise_.remembered
        and hold.charge_follows
        and not (
            hold_between_charges
            and hold.window_s >= _QUARTER_S + _QUARTER_S
            and math.floor(soc) > raise_.remembered
        )
    ):
        target = int(raise_.remembered)
    choice = financial_write_level(raise_.level if raise_ else None, target, soc)
    if choice is None:
        return None
    return target, choice[0]


def _covered(
    hold: PlannedHold, raise_: ActiveRaise | None, hold_between_charges: bool = True
) -> bool:
    """Whether the raise in place already carries ``hold`` (no write needed)."""
    if raise_ is None or hold.discharge_before or hold.start_ts >= raise_.until_ts:
        return False
    wanted = _hold_level(hold, raise_, hold_between_charges)
    if wanted is None or hold.soc_pct is None:
        return False
    return not financial_level_needs_write(raise_.level, wanted[0], hold.soc_pct)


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
    raise_ = config.active_raise
    for hold in sorted(plan_holds, key=lambda h: h.start_ts):
        if _covered(hold, raise_, config.hold_between_charges):
            # The raise in place carries this hold: no write, no budget slot.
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
        gate_benefit = _gate_benefit(hold, bool(config.hold_value_worthy))
        slots = financial_plan_slots(ahead, protects)
        available = used + reasserts < rules.raise_cap_per_day and used < slots
        # Release: ``charges`` holds grid-fed rows only when the option is on.
        release = bool(
            config.release_last_slot_without_night_charge
            and not ahead
            and not config.day_hold_planned
        )
        reason: str | None = None
        if not available:
            reason = REASON_BUDGET_SPENT
        elif not worthy and used >= slots - 1 and not release:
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
            # The write sets the level the next holds are judged against.
            wanted = _hold_level(hold, raise_, config.hold_between_charges)
            raise_ = (
                None
                if wanted is None or hold.until_ts is None
                else ActiveRaise(wanted[1], hold.until_ts, wanted[0])
            )
        verdicts.append(
            HoldVerdict(
                hold.start_ts,
                reason is None,
                reason,
                None if reason is None else hold.lost_value_eur,
                None if reason is None else hold.at_risk_kwh,
            )
        )
    return FeasibilityResult(
        tuple(verdicts), needed, int(writes_used_today), config.budget_kwh
    )


def _start_soc_pct(row: dict[str, Any], capacity_kwh: float | None) -> float | None:
    """Planned SoC (%) at the start of ``row``; None when it cannot be known."""
    pct = _number(row.get("soc_start_pct"))
    if pct is not None:
        return pct
    kwh = _number(row.get("soc_start_kwh"))
    cap = _number(capacity_kwh)
    if kwh is None or cap is None or cap <= 0:
        return None
    return kwh / cap * 100.0


def _lost_value_eur(
    window: Sequence[tuple[datetime, dict[str, Any]]],
    later: Sequence[tuple[datetime, dict[str, Any]]],
    soc_floor_kwh: float | None,
    discharge_efficiency: float | None,
) -> tuple[float, float] | None:
    """Rough value (EUR) lost when a hold is not written (shadow estimate).

    ``window`` are the hold rows, ``later`` the rows after the window end and
    ``soc_floor_kwh`` the lowest ``soc_start_kwh`` the plan reaches from now on.
    kWh at risk is ``min(sum(house_load_kw * 0.25 over the window),
    soc_start_kwh at the hold start - floor)``, at least 0. The loss is
    ``kwh_at_risk * max(later_price * eta - price_now, 0)`` with the
    ``import_price`` of the first later value-discharge row and of the first
    window row, ``eta`` the discharge efficiency (1.0 when unknown), rounded to
    4 decimals. Any missing input (SoC, house load, price, later value
    discharge) gives None. Returns ``(lost_eur, at_risk_kwh)``. Not the LP
    objective: a spread estimate only.
    """
    if not window or soc_floor_kwh is None:
        return None
    soc_start = _number(window[0][1].get("soc_start_kwh"))
    price_now = _number(window[0][1].get("import_price"))
    if soc_start is None or price_now is None:
        return None
    energy = 0.0
    for _t, r in window:
        load = _number(r.get("house_load_kw"))
        if load is None:
            return None
        energy += load * (_QUARTER_S / 3600.0)
    later_price = next(
        (_number(r.get("import_price")) for _t, r in later if _is_value_discharge(r)),
        None,
    )
    if later_price is None:
        return None
    eta = _number(discharge_efficiency)
    if eta is None:
        eta = 1.0
    at_risk = max(min(energy, soc_start - soc_floor_kwh), 0.0)
    lost = at_risk * max(later_price * eta - price_now, 0.0)
    return round(lost * _EUR_SCALE) / _EUR_SCALE, at_risk


def energy_above_reserve_kwh(
    rows: Sequence[dict[str, Any]], now: datetime, reserve_kwh: float | None
) -> float | None:
    """Energy (kWh) above the reserve at ``now``: ``max(soc - reserve, 0)``.

    ``soc`` is ``soc_start_kwh`` of the plan row that covers ``now`` (the last
    row starting at or before ``now``). None when the row, its SoC or the
    reserve is unknown.
    """
    reserve = _number(reserve_kwh)
    if reserve is None:
        return None
    current = None
    for r in rows:
        start = _instant(r.get("start")) if isinstance(r, dict) else None
        if (
            start is not None
            and start <= now
            and (current is None or start >= current[0])
        ):
            current = (start, r)
    soc = _number(current[1].get("soc_start_kwh")) if current else None
    if soc is None:
        return None
    return max(soc - reserve, 0.0)


def reserve_energy_kwh(
    capacity_kwh: float | None, reserve_percent: float | None
) -> float | None:
    """Energy (kWh) of the reserve: ``capacity * percent / 100``, else None.

    None when the capacity is unknown or not positive, or the percent is unknown.
    """
    cap = _number(capacity_kwh)
    pct = _number(reserve_percent)
    if cap is None or cap <= 0 or pct is None:
        return None
    return cap * pct / 100.0


def holds_from_rows(
    rows: Sequence[dict[str, Any]],
    now: datetime,
    day_end: datetime,
    benefit_eur: float | None,
    hold_value_eur: float | None,
    capacity_kwh: float | None = None,
    discharge_efficiency: float | None = None,
    grid_fed_only: bool = False,
    reserve_kwh: float | None = None,
) -> tuple[list[PlannedHold], list[float]]:
    """Hold windows and charge starts of the plan from ``now`` to ``day_end``.

    Every window carries the plan's overall benefit and hold value (the plan
    does not split them per window), so the shadow is an approximation there.
    The planned SoC at a hold start comes from ``soc_start_pct`` of the row, else
    from ``soc_start_kwh`` and ``capacity_kwh`` (``lp_series_rows`` called
    without limits has no percentage); neither known: ``soc_pct`` stays None.
    ``lost_value_eur`` per hold is a shadow estimate, see ``_lost_value_eur``.
    ``grid_fed_only`` keeps only grid-fed charge rows in ``charges`` (a row with
    unknown import, load or PV still counts as grid-fed).
    ``reserve_kwh`` (shadow only) raises the floor of ``lost_value_eur`` to the
    energy of the current emergency reserve: the floor is the higher of the
    plan's lowest SoC and ``reserve_kwh``. None (the default, also the planner
    caller) keeps the plan's lowest SoC as the floor.
    """
    starts = [_instant(r.get("start")) if isinstance(r, dict) else None for r in rows]
    items = [(s, r) for s, r in zip(starts, rows, strict=True) if s is not None]
    socs = [
        v
        for k, (_t, r) in enumerate(items)
        if (k + 1 >= len(items) or items[k + 1][0] > now)
        and (v := _number(r.get("soc_start_kwh"))) is not None
    ]
    soc_floor = min(socs) if socs else None
    if soc_floor is not None and reserve_kwh is not None:
        soc_floor = max(soc_floor, reserve_kwh)
    holds: list[PlannedHold] = []
    charges: list[float] = []
    i = 0
    while i < len(items):
        start, row = items[i]
        row_end = items[i + 1][0] if i + 1 < len(items) else None
        power = _number(row.get("battery_kw"))
        if (
            power is not None
            and power > HOLD_EPSILON_KW
            and now < start <= day_end
            and (not grid_fed_only or _grid_fed_charge(row, power))
        ):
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
                later = [(t, r) for t, r in items if t > begin]
                discharge_after = next(
                    (t for t, r in later if _is_value_discharge(r)), None
                )
                charge_follows = any(
                    (_number(r.get("battery_kw")) or 0.0) > HOLD_EPSILON_KW
                    and (discharge_after is None or t < discharge_after)
                    for t, r in later
                )
                discharge_before = any(
                    now < t <= begin and _is_value_discharge(r) for t, r in items
                )
                until = (
                    discharge_after
                    if discharge_after is not None
                    else items[-1][0] + timedelta(seconds=_QUARTER_S)
                )
                until_ts = min(
                    until.timestamp(), begin.timestamp() + FINANCIAL_MAX_RAISE_S
                )
                after_power = _number(after.get("battery_kw")) if after else None
                lost, at_risk = _lost_value_eur(
                    items[i : j + 1],
                    [(t, r) for t, r in items if t >= window_end],
                    soc_floor,
                    discharge_efficiency,
                ) or (None, None)
                holds.append(
                    PlannedHold(
                        start_ts=begin.timestamp(),
                        window_s=(window_end - begin).total_seconds(),
                        benefit_eur=benefit_eur,
                        hold_value_eur=hold_value_eur,
                        protects_charge=(
                            after_power is not None and after_power > HOLD_EPSILON_KW
                        ),
                        soc_pct=_start_soc_pct(row, capacity_kwh),
                        charge_follows=charge_follows,
                        discharge_before=discharge_before,
                        until_ts=until_ts,
                        lost_value_eur=lost,
                        at_risk_kwh=at_risk,
                    )
                )
            i = j + 1
            continue
        i += 1
    return holds, charges
