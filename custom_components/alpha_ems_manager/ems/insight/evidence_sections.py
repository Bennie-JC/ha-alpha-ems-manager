"""Evidence sections for a closed quarter (pure, no HA imports).

Turns a closed ``QuarterTrace`` and the committed ledger samples of that
quarter into JSON dicts for the evidence store: a ``plans`` and an
``execution`` section per day. Every value carries its label from
``value_labels``; a figure that could not be measured is ``not computed`` with
a reason, never 0. No prices and no settings are stored.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Iterable
from datetime import UTC, date, datetime, timedelta, tzinfo
from typing import Any

from .battery_flow_allocation import ensure_reason, is_reason_only
from .meter_basis import meter_basis_eur
from .plan_execution import (
    ACTION_HOLD,
    ACTION_NATIVE,
    QuarterTrace,
    hold_adjustment,
    hold_leak_kwh,
)
from .value_labels import LABEL_MEASURED, LABEL_MODEL, not_computed

SECTION_PLANS = "plans"
SECTION_EXECUTION = "execution"
SECTION_QUARTER_HISTORY = "quarter_history"
SECTION_BATTERY_ALLOCATION = "battery_allocation"

#: Hours in one quarter: planned kW is planned kWh divided by this.
_QUARTER_H = 0.25

#: A planned charge counts as executed from this share of the plan upwards.
EXECUTION_GAP_FRACTION = 0.25


#: Minimum disagreement (kWh) between measured and SoC-implied energy that
#: counts as a mismatch: the SoC samples do not align to the quarter edges.
SOC_MISMATCH_FLOOR_KWH = 0.3
#: Share of the SoC-implied energy that is tolerated on top: AC (measured)
#: energy differs from DC (SoC) energy by the conversion loss.
SOC_MISMATCH_FRACTION = 0.35


#: A planned battery energy below this (kWh) is not an EMS command: a
#: ``self_consume`` quarter that planned (almost) nothing.
RAW_COMMAND_EPSILON_KWH = 0.005


def raw_command_flag(trace: QuarterTrace) -> bool:
    """True when the quarter had an EMS battery command.

    ``hold``, ``native`` and a planned-but-unexecuted ``self_consume`` (planned
    battery energy below ``RAW_COMMAND_EPSILON_KWH``) are no command.
    """
    if trace.planned_action in (ACTION_HOLD, ACTION_NATIVE):
        return False
    if abs(trace.planned_battery_kwh) < RAW_COMMAND_EPSILON_KWH:
        return False
    return trace.command_written is True


def _is_number(value: Any) -> bool:
    """A finite int or float (bool excluded)."""
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(value)
    )


def soc_cross_check(
    measured_kwh: float | None,
    soc_start_pct: float | None,
    soc_end_pct: float | None,
    capacity_kwh: float | None,
) -> tuple[float | None, bool | None]:
    """Return ``(soc_delta_kwh, soc_mismatch)``; charge positive.

    ``(None, None)`` when an input is missing, the capacity is not positive or
    the quarter was not measured (an unmeasured quarter is never a mismatch).
    A mismatch is a flag only; the measured value is never changed.
    """
    if (
        measured_kwh is None
        or soc_start_pct is None
        or soc_end_pct is None
        or capacity_kwh is None
        or capacity_kwh <= 0
    ):
        return None, None
    delta = (soc_end_pct - soc_start_pct) / 100.0 * capacity_kwh
    limit = max(SOC_MISMATCH_FLOOR_KWH, SOC_MISMATCH_FRACTION * abs(delta))
    return delta, abs(measured_kwh - delta) > limit


def _value(value: float | int | None, label: str, reason: str) -> dict[str, Any]:
    if value is None:
        return not_computed(reason)
    return {"value": value, "label": label}


def quarter_key(trace: QuarterTrace, tz: tzinfo) -> tuple[str, str]:
    """Return the local ISO day and ``HH:MM`` key of the quarter."""
    local = trace.slot_start.astimezone(tz)
    return local.date().isoformat(), local.strftime("%H:%M")


def plan_entry(trace: QuarterTrace, committed: Iterable[Any]) -> dict[str, Any]:
    """The ``plans`` entry: planned battery kWh and the plan as it carries it."""
    own = [c for c in committed if c.sample.slot_start == trace.slot_start]
    return {
        "planned_battery_kwh": _value(
            trace.planned_battery_kwh, LABEL_MODEL, "no_plan"
        ),
        "sources": sorted({c.sample.source for c in own}),
        "sequence": max((c.sequence for c in own), default=None),
    }


def execution_gap(trace: QuarterTrace) -> str | None:
    """Why a planned charge was not executed, or None (executed/unknown).

    A hold quarter that measurably discharged returns ``hold_leak``: exactly
    the quarters ``plan_execution.hold_leak_kwh`` flags.
    """
    if hold_leak_kwh(trace.planned_action, trace) is not None:
        return "hold_leak"
    planned = trace.planned_battery_kwh
    measured = trace.measured_battery_kwh
    if planned is None or measured is None or planned <= 0:
        return None
    if measured < 0:
        return "discharged_instead"
    if measured >= EXECUTION_GAP_FRACTION * planned:
        return None
    if trace.command_written is False:
        return "not_commanded"
    return "not_executed"


def execution_entry(trace: QuarterTrace) -> dict[str, Any]:
    """The ``execution`` entry: planned versus measured, per quarter."""
    return {
        "planned_battery_kwh": _value(
            trace.planned_battery_kwh, LABEL_MODEL, "no_plan"
        ),
        "measured_battery_kwh": _value(
            trace.measured_battery_kwh,
            LABEL_MEASURED,
            trace.measured_reason or "no_samples",
        ),
        "commanded_battery_kw": _value(
            trace.commanded_battery_kw, LABEL_MODEL, "no_command"
        ),
        "measured_battery_kw": _value(
            trace.measured_battery_kw,
            LABEL_MEASURED,
            trace.measured_reason or "no_samples",
        ),
        "measured_grid_kw": _value(
            trace.measured_grid_kw, LABEL_MEASURED, "no_grid_samples"
        ),
        "samples": trace.samples,
        "first_response_s": _value(
            trace.first_response_s, LABEL_MEASURED, "no_response"
        ),
        "execution_gap": execution_gap(trace),
        "measured_source": trace.measured_source,
        **over_limit_fields(trace),
        **hold_leak_adjustment_fields(trace),
    }


def hold_leak_adjustment_fields(trace: QuarterTrace) -> dict[str, Any]:
    """Over-limit energy kept out of the hold-leak evidence (never control).

    Both fields are ``None`` for a quarter the hold-leak rule does not look at;
    ``hold_leak_adjustment`` is ``applied``, ``counter_basis`` or
    ``no_over_limit_data``. ``hold_leak_kwh_excluded`` is the over-limit energy
    as measured, also when it is larger than the loss.
    """
    found = hold_adjustment(trace.planned_action or "", trace)
    return {
        "hold_leak_kwh_excluded": None if found is None else round(found[1], 4),
        "hold_leak_adjustment": None if found is None else found[2],
    }


def over_limit_fields(trace: QuarterTrace) -> dict[str, Any]:
    """Over-limit evidence of a quarter (raw flow meter basis, evidence only).

    All five fields are always present; unknown values are ``None`` and
    ``over_limit_reason`` says why (``None`` when filled). Only comparable with
    ``measured_battery_kwh`` when ``measured_source`` is ``integrated``.
    """
    return {
        "over_limit_samples": trace.over_limit_samples,
        "over_limit_discharge_kwh": trace.over_limit_discharge_kwh,
        "over_limit_charge_kwh": trace.over_limit_charge_kwh,
        "peak_w": trace.peak_w,
        "over_limit_reason": trace.over_limit_reason,
    }


def dispatch_diagnostic_fields(trace: QuarterTrace | None = None) -> dict[str, Any]:
    """The planned row fields and the last dispatch clamp of a quarter.

    Diagnostics only. ``dispatch_limit_reason`` is the ``DISPATCH_LIMIT_*`` value
    that last bounded the setpoint (None when no clamp applied or unknown) and
    ``dispatch_pre_clamp_kw`` the value before that clamp. Rows stored before
    these keys existed simply lack them; readers use ``.get``.
    """
    return {
        "grid_export_target_kwh": getattr(trace, "grid_export_target_kwh", None),
        "battery_kwh": getattr(trace, "row_battery_kwh", None),
        "dispatch_limit_reason": getattr(trace, "dispatch_limit_reason", None),
        "dispatch_pre_clamp_kw": getattr(trace, "dispatch_pre_clamp_kw", None),
        "dispatch_path": getattr(trace, "dispatch_path", None),
        "dispatch_fallback_reason": getattr(trace, "dispatch_fallback_reason", None),
        "direction_gate_on_planned_export": getattr(
            trace, "direction_gate_on_planned_export", None
        ),
    }


def history_entry(
    trace: QuarterTrace,
    capacity_kwh: float | None = None,
    meter_basis: tuple[float | None, str | None] = (None, None),
    raw_flow: tuple[float, float] | None = None,
    prices: tuple[Any, Any, Any, Any] | None = None,
    grid_p1_net_kwh: float | None = None,
    counter_fill: tuple[float | None, float | None] | None = None,
) -> dict[str, Any]:
    """The ``quarter_history`` row: plain numbers, strings, bools or None.

    Every field is always present; a value that was not measured is None and
    ``measured_reason`` says why (None when measured).
    ``planned_battery_kw`` is ``planned_battery_kwh / 0.25`` (charge positive).
    ``steering`` is ``lp``, ``own_mode`` or ``recovery_gate`` and ``battery_held``
    says the managed reserve's fresh read-back was at or above the SoC (None when
    unknown); a quarter the LP did not steer carries ``planned_action`` ``native``.
    ``value_eur`` is ``-measured_battery_kwh * price``: the measured kWh has
    charge positive, so a discharge (negative kWh) is a positive value
    delivered; None when either input is missing. ``held_value_eur_per_kwh`` is
    the plan step's hold value per kWh (None when unknown).
    ``meter_basis`` is ``(kwh, reason)`` of P1 net import minus the alt grid
    source's net import; ``meter_basis_diff_eur`` is that kWh times the price.
    ``raw_flow`` is ``(charge_kwh, discharge_kwh)`` integrated without the noise
    floor, None without enough coverage; ``raw_battery_command`` says the quarter
    had an EMS battery command. ``raw_battery_source`` is ``meter`` when the raw
    fields come from the meter, ``counter_delta`` when only the counter estimate
    ``counter_fill`` (charge, discharge kWh of the allocation record) exists, None
    when neither; the counter fields are None when the meter supplied the flow.
    The row reflects what is known at close and is not rewritten by a backfill.
    ``prices`` is ``(export_price, market_price, price_estimated,
    price_estimated_reason)`` (None: all unknown). ``grid_net_kwh`` is
    the P1 quarter integral (import minus export kWh, ``grid_p1_net_kwh``) when
    it is a number, with ``grid_net_source`` ``p1_integral``; otherwise
    ``measured_grid_kw * 0.25`` (``sample_mean``, an approximate equal-weight mean
    of instant samples), None when neither is known. Import is positive, export
    negative. ``grid_net_sample_mean_kwh`` always holds the sample mean and
    ``grid_net_samples`` its sample count (None when unknown). Diagnostics only.
    """
    export_price, market_price, estimated, estimated_reason = prices or (
        None,
        None,
        None,
        None,
    )
    grid_kw = getattr(trace, "measured_grid_kw", None)
    sample_mean = grid_kw * _QUARTER_H if _is_number(grid_kw) else None
    if _is_number(grid_p1_net_kwh):
        grid_net, grid_source = float(grid_p1_net_kwh), "p1_integral"
    elif sample_mean is not None:
        grid_net, grid_source = sample_mean, "sample_mean"
    else:
        grid_net, grid_source = None, None
    planned = trace.planned_battery_kwh
    soc_delta, soc_mismatch = soc_cross_check(
        trace.measured_battery_kwh,
        trace.soc_start_pct,
        trace.soc_end_pct,
        capacity_kwh,
    )
    measured = trace.measured_battery_kwh
    price = trace.price
    value = (
        -measured * price + 0.0 if _is_number(measured) and _is_number(price) else None
    )
    reason = trace.measured_reason or (
        "no_samples" if trace.measured_battery_kwh is None else None
    )
    last_at = trace.last_value_at
    counter = (
        (None, None)
        if raw_flow is not None or counter_fill is None
        else (tuple(c if _is_number(c) else None for c in counter_fill))
    )
    if raw_flow is not None:
        raw_source = "meter"
    elif any(c is not None for c in counter):
        raw_source = "counter_delta"
    else:
        raw_source = None
    return {
        "quarter_start": trace.slot_start.astimezone(UTC).isoformat(),
        "planned_action": trace.planned_action,
        "first_planned_action": trace.first_planned_action,
        "plan_solve_count": trace.plan_solve_count,
        "lp_row_action": trace.lp_row_action,
        "lp_row_kwh": trace.lp_row_kwh,
        "planned_battery_kw": None if planned is None else planned / _QUARTER_H,
        "planned_battery_kwh": planned,
        "price": trace.price,
        "export_price_eur_kwh": export_price if _is_number(export_price) else None,
        "market_price_eur_kwh": market_price if _is_number(market_price) else None,
        "grid_net_kwh": grid_net,
        "grid_net_source": grid_source,
        "grid_net_sample_mean_kwh": sample_mean,
        "grid_net_samples": getattr(trace, "grid_samples", None),
        "price_estimated": estimated,
        "price_estimated_reason": estimated_reason,
        "measured_battery_kw": trace.measured_battery_kw,
        "measured_battery_kwh": trace.measured_battery_kwh,
        "measured_source": trace.measured_source,
        "measured_reason": reason,
        "source_entity_id": trace.source_entity_id if reason else None,
        "last_value": trace.last_value if reason else None,
        "last_value_at": (
            last_at.astimezone(UTC).isoformat() if reason and last_at else None
        ),
        "counter_reason": trace.counter_reason,
        "measured_coverage": trace.measured_coverage,
        "soc_start_pct": trace.soc_start_pct,
        "soc_end_pct": trace.soc_end_pct,
        "soc_delta_kwh": soc_delta,
        "soc_mismatch": soc_mismatch,
        "command_written": trace.command_written,
        "steering": trace.steering,
        "battery_held": trace.battery_held,
        "value_eur": value,
        "held_value_eur_per_kwh": trace.hold_value_eur_kwh,
        "meter_basis_diff_kwh": meter_basis[0],
        "meter_basis_diff_eur": meter_basis_eur(meter_basis[0], trace.price),
        "meter_basis_reason": meter_basis[1],
        "raw_battery_charge_kwh": None if raw_flow is None else raw_flow[0],
        "raw_battery_discharge_kwh": None if raw_flow is None else raw_flow[1],
        "raw_battery_command": None if raw_flow is None else raw_command_flag(trace),
        "raw_battery_source": raw_source,
        "counter_battery_charge_kwh": counter[0],
        "counter_battery_discharge_kwh": counter[1],
        **over_limit_fields(trace),
        "ev_charger_kw": trace.ev_charger_kw,
        "ev_charger_kwh": trace.ev_charger_kwh,
        "ev_charger_reason": trace.ev_charger_reason
        or ("no_samples" if trace.ev_charger_kw is None else None),
        **dispatch_diagnostic_fields(trace),
    }


def merge_quarter(
    existing: dict[str, Any] | None, key: str, entry: dict[str, Any]
) -> dict[str, Any]:
    """Return the day section with ``entry`` stored under ``key`` (replaces)."""
    quarters = dict((existing or {}).get("quarters") or {})
    quarters[key] = entry
    return {"quarters": dict(sorted(quarters.items()))}


def merge_allocation_quarter(
    existing: dict[str, Any] | None, key: str, entry: dict[str, Any]
) -> dict[str, Any]:
    """Like :func:`merge_quarter` for the battery allocation section.

    A reason-only record (all four register fields None) never replaces an
    entry that has register figures; a real record replaces a reason-only one.
    A record with unknown loss and no reason is stored with ``reason_missing``.
    """
    entry = ensure_reason(entry)
    old = ((existing or {}).get("quarters") or {}).get(key)
    if old is not None and is_reason_only(entry) and not is_reason_only(old):
        return merge_quarter(existing, key, old)
    return merge_quarter(existing, key, entry)


NO_TRACE_REASON = "no_trace"
#: A quarter that had samples but no plan record (never a ``hold``).
NO_PLAN_REASON = "no_plan"


def no_trace_history_entry(
    slot_start: datetime,
    steering: str | None = None,
    battery_held: bool | None = None,
    reason: str = NO_TRACE_REASON,
    measured_battery_kw: float | None = None,
    grid_p1_net_kwh: float | None = None,
) -> dict[str, Any]:
    """A ``quarter_history`` row for a quarter that left no closed trace.

    ``grid_p1_net_kwh`` (the accepted P1 quarter integral, when there is one)
    fills ``grid_net_kwh`` with source ``p1_integral``; without it both stay
    None (never 0, and no sample mean without a trace).

    ``reason`` is ``no_trace`` (no samples) or ``no_plan`` (samples, no plan;
    ``measured_battery_kw`` is then the meter value when it gave one).

    ``planned_action`` stays None (never ``hold``); ``steering`` and
    ``battery_held`` are what the runner noted for the quarter, else None.
    """
    p1 = _is_number(grid_p1_net_kwh)
    return {
        "quarter_start": slot_start.astimezone(UTC).isoformat(),
        "planned_action": None,
        "first_planned_action": None,
        "plan_solve_count": None,
        "lp_row_action": None,
        "lp_row_kwh": None,
        "planned_battery_kw": None,
        "planned_battery_kwh": None,
        "price": None,
        "export_price_eur_kwh": None,
        "market_price_eur_kwh": None,
        "grid_net_kwh": float(grid_p1_net_kwh) if p1 else None,
        "grid_net_source": "p1_integral" if p1 else None,
        "grid_net_sample_mean_kwh": None,
        "grid_net_samples": None,
        "price_estimated": None,
        "price_estimated_reason": None,
        "measured_battery_kw": measured_battery_kw,
        "measured_battery_kwh": None,
        "measured_source": None,
        "measured_reason": reason,
        "source_entity_id": None,
        "last_value": None,
        "last_value_at": None,
        "counter_reason": None,
        "measured_coverage": None,
        "soc_start_pct": None,
        "soc_end_pct": None,
        "soc_delta_kwh": None,
        "soc_mismatch": None,
        "command_written": None,
        "steering": steering,
        "battery_held": battery_held,
        "value_eur": None,
        "held_value_eur_per_kwh": None,
        "meter_basis_diff_kwh": None,
        "meter_basis_diff_eur": None,
        "meter_basis_reason": reason,
        "raw_battery_charge_kwh": None,
        "raw_battery_discharge_kwh": None,
        "raw_battery_command": None,
        "raw_battery_source": None,
        "counter_battery_charge_kwh": None,
        "counter_battery_discharge_kwh": None,
        "over_limit_samples": None,
        "over_limit_discharge_kwh": None,
        "over_limit_charge_kwh": None,
        "peak_w": None,
        "over_limit_reason": None,
        "ev_charger_kw": None,
        "ev_charger_kwh": None,
        "ev_charger_reason": reason,
        **dispatch_diagnostic_fields(),
    }


#: Charger power (kW) from which a quarter counts as an EV charging quarter.
EV_CHARGING_MIN_KW = 0.5
#: Measured battery discharge (kWh, negative) beyond which it is not noise.
EV_DISCHARGE_TOLERANCE_KWH = 0.05


def battery_discharged_during_ev(row: dict[str, Any]) -> bool:
    """True when a quarter row shows battery discharge while the EV charges.

    Read only; evidence that the home battery fed the charger. A row without
    the ``ev_charger_*`` fields (old format) or with unmeasured values is never
    flagged.
    """
    ev_kw = row.get("ev_charger_kw")
    battery_kwh = row.get("measured_battery_kwh")
    if not _is_number(ev_kw) or not _is_number(battery_kwh):
        return False
    return ev_kw >= EV_CHARGING_MIN_KW and battery_kwh < -EV_DISCHARGE_TOLERANCE_KWH


def ev_discharge_quarters(rows: Iterable[dict[str, Any]]) -> list[str]:
    """``quarter_start`` of every row flagged by ``battery_discharged_during_ev``."""
    return [
        str(row.get("quarter_start"))
        for row in rows
        if isinstance(row, dict) and battery_discharged_during_ev(row)
    ]


def no_plan_history_entry(
    slot_start: datetime,
    measured_battery_kw: float | None,
    steering: str | None = None,
    battery_held: bool | None = None,
    grid_p1_net_kwh: float | None = None,
) -> dict[str, Any]:
    """A ``quarter_history`` row for a quarter with samples but no plan."""
    return no_trace_history_entry(
        slot_start,
        steering,
        battery_held,
        reason=NO_PLAN_REASON,
        measured_battery_kw=measured_battery_kw,
        grid_p1_net_kwh=grid_p1_net_kwh,
    )


def missing_history_rows(
    existing: dict[str, Any] | None,
    day: str,
    tz: tzinfo,
    before: datetime | None = None,
    steering_of: Callable[[datetime], tuple[str | None, bool | None]] | None = None,
) -> dict[str, dict[str, Any]]:
    """No-trace rows for the local quarters of ``day`` that have no row yet.

    Only quarters starting before ``before`` (all when None) are filled, and a
    key already present is never returned, so an existing row is kept.
    ``steering_of`` maps a quarter start to its noted (steering, battery_held).
    """
    have = (existing or {}).get("quarters") or {}
    local_day = date.fromisoformat(day)
    slot = datetime.combine(local_day, datetime.min.time(), tzinfo=tz).astimezone(UTC)
    rows: dict[str, dict[str, Any]] = {}
    while slot.astimezone(tz).date() == local_day:
        if before is not None and slot >= before:
            break
        key = slot.astimezone(tz).strftime("%H:%M")
        if key not in have and key not in rows:
            noted = steering_of(slot) if steering_of is not None else (None, None)
            rows[key] = no_trace_history_entry(slot, *noted)
        slot += timedelta(minutes=15)
    return rows
