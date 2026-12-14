"""Central read-only provider of the household load (no sensor is wired to it yet).

One place that answers "what did the house use today?" with typed values and
one sum invariant: ``total = base + ev + components`` (+ ``residual``, the small
meter noise the base-load clamp absorbs). The measured **total includes the EV**:
the house meter already contains it, so the EV is split out of the total and
never added on top of it. The base load is the legacy ``baseline`` (total minus
EV). Every source may be missing; a missing source gives ``None`` fields and
never an exception.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any

from homeassistant.util import dt as dt_util

from .ems.energy.load_flow import DEFAULT_TOLERANCE_KWH, assert_sums, separate

#: Tolerance of the sum invariant, in kWh.
SUM_TOLERANCE_KWH = 1e-6


@dataclass(frozen=True)
class HouseholdLoad:
    """Today's household load in kWh; ``None`` where the source is missing."""

    #: Measured whole-house energy, EV included.
    total_kwh: float | None = None
    #: Measured total minus EV (the forecast baseline).
    base_kwh: float | None = None
    #: Measured EV (flexible load) energy.
    ev_kwh: float | None = None
    #: Other measured components. The day record carries none yet, so this is
    #: empty; the invariant is ``total = base + ev + sum(components)``.
    components_kwh: dict[str, float] = field(default_factory=dict)
    #: ``total - base - ev - components``: clamp noise, normally 0.0.
    residual_kwh: float | None = None
    #: LP plan expectation for the rest of today (EV included), if a plan exists.
    lp_remainder_kwh: float | None = None
    #: Components of the LP remainder, by name.
    lp_components_kwh: dict[str, float] = field(default_factory=dict)
    #: Whether the sum invariant holds within :data:`SUM_TOLERANCE_KWH`.
    sums_ok: bool | None = None


def household_load_from_record(record: Any) -> HouseholdLoad:
    """Return the measured load of one ``DayRecord`` over its valid quarters.

    Only quarters with a usable total and, where an EV is expected, a usable EV
    reading count, so total, base and EV always cover the same quarters.
    """
    if record is None:
        return HouseholdLoad()
    total: list[float | None] = []
    ev: list[float | None] = []
    for index in range(record.interval_count):
        quarter = record.total_load_at(index)
        total.append(quarter)
        ev.append(None if quarter is None else (record.ev[index] or 0.0))
    valid = [i for i, value in enumerate(total) if value is not None]
    if not valid:
        return HouseholdLoad()
    flow = separate([total[i] for i in valid], {"ev": [ev[i] for i in valid]})
    # A quarter whose EV exceeds the house total has no trusted base split
    # (base is None), but the meter total and the EV reading are still real
    # energy: keep both, with base 0 and the difference as (negative) residual,
    # so the measured total never drops an EV quarter.
    kept = [i for i, base in enumerate(flow.base) if base is not None]
    odd = [i for i, base in enumerate(flow.base) if base is None]
    total_kwh = sum(flow.total[i] for i in range(len(valid)))  # type: ignore[misc]
    base_kwh = sum(flow.base[i] for i in kept)  # type: ignore[misc]
    ev_kwh = sum(flow.components["ev"][i] for i in range(len(valid)))  # type: ignore[misc]
    residual = sum(flow.residual[i] for i in kept)  # type: ignore[misc]
    residual += sum(
        flow.total[i] - flow.components["ev"][i]  # type: ignore[operator]
        for i in odd
    )
    try:
        assert_sums(flow, DEFAULT_TOLERANCE_KWH)
        sums_ok = abs(total_kwh - base_kwh - ev_kwh - residual) <= SUM_TOLERANCE_KWH
    except ValueError:
        sums_ok = False
    return HouseholdLoad(
        total_kwh=total_kwh,
        base_kwh=base_kwh,
        ev_kwh=ev_kwh,
        residual_kwh=residual,
        sums_ok=sums_ok,
    )


def household_load_today(coordinator: Any) -> HouseholdLoad:
    """Return today's household load from the coordinator; never raises."""
    store = getattr(coordinator, "store", None)
    days = getattr(store, "days", None)
    record = None
    if days is not None:
        try:
            record = days.get(dt_util.now().date())
        except Exception:
            record = None
    load = household_load_from_record(record)
    day = _lp_today(coordinator)
    if day is None:
        return load
    return HouseholdLoad(
        total_kwh=load.total_kwh,
        base_kwh=load.base_kwh,
        ev_kwh=load.ev_kwh,
        components_kwh=load.components_kwh,
        residual_kwh=load.residual_kwh,
        lp_remainder_kwh=day.total_kwh,
        lp_components_kwh=dict(day.components_kwh),
        sums_ok=load.sums_ok,
    )


def _lp_today(coordinator: Any) -> Any:
    """Return the LP expectation of today, or ``None`` without a plan."""
    view_fn = getattr(coordinator, "lp_plan_view", None)
    if view_fn is None:
        return None
    try:
        view = view_fn()
        expectation = None if view is None else view.expectation
        return None if expectation is None else expectation.today
    except Exception:
        return None


#: Reason codes of ``unavailable_reason``. One fixed set, reused by every sensor
#: that explains an unknown state; the plain-language text sits next to the code.
REASON_OWN_PRICE_SOURCE_OFF = "own_price_source_off"
REASON_NO_SUPPLIER = "no_supplier"
REASON_SUPPLIER_UNRESOLVED = "supplier_unresolved"
REASON_SUPPLIER_UNCONFIRMED = "supplier_unconfirmed"
REASON_TARIFFS_UNCONFIRMED = "tariffs_unconfirmed"
REASON_NO_PRICE_DATA = "no_price_data"
REASON_NO_TARIFF_RULES = "no_tariff_rules"
REASON_PRICE_CALCULATION_FAILED = "price_calculation_failed"
REASON_NO_PLAN_YET = "no_plan_yet"
REASON_NO_PV = "no_pv"
REASON_NO_RESERVE_PROJECTION = "no_reserve_projection"
REASON_NO_LEARNED_EFFICIENCY = "no_learned_efficiency"
REASON_NO_LEDGER_YET = "no_ledger_yet"
REASON_NO_DAY_DATA = "no_day_data"
REASON_NO_USABLE_CAPACITY = "no_usable_capacity"

UNAVAILABLE_REASONS: dict[str, str] = {
    REASON_OWN_PRICE_SOURCE_OFF: (
        "The own price source is switched off, so there are no prices to show."
    ),
    REASON_NO_SUPPLIER: (
        "No supplier is configured, so there is no supplier-based price. Choose a "
        "supplier in the supplier and prices options."
    ),
    REASON_SUPPLIER_UNRESOLVED: (
        "The configured supplier and contract cannot be resolved to a price "
        "profile. Check the supplier in the supplier and prices options."
    ),
    REASON_SUPPLIER_UNCONFIRMED: (
        "The supplier profile has not been confirmed yet, so there is no price "
        "profile to use. Confirm the supplier terms on the economics page of the "
        "options."
    ),
    REASON_TARIFFS_UNCONFIRMED: (
        "The supplier terms have not been confirmed yet, so this financial value "
        "cannot be calculated. Confirm the supplier terms on the economics page "
        "of the options."
    ),
    REASON_NO_PRICE_DATA: "No day-ahead prices have been stored yet.",
    REASON_NO_TARIFF_RULES: (
        "The statutory tariff rules are not confirmed for today. Set the tariff "
        "rules date in the supplier and prices options."
    ),
    REASON_PRICE_CALCULATION_FAILED: (
        "The all-in price could not be calculated from the tariff options."
    ),
    REASON_NO_PLAN_YET: "No plan has been made yet.",
    REASON_NO_PV: "No PV forecast is available.",
    REASON_NO_RESERVE_PROJECTION: "No reserve projection could be formed.",
    REASON_NO_LEARNED_EFFICIENCY: (
        "The battery round-trip efficiency has not been learned yet; only the "
        "configured value is known."
    ),
    REASON_NO_LEDGER_YET: (
        "The energy ledger has not produced a result yet, so there is no value to show."
    ),
    REASON_NO_DAY_DATA: (
        "The ledger has no data for this period yet, so there is no value to show."
    ),
    REASON_NO_USABLE_CAPACITY: (
        "The battery capacity is not known, so equivalent cycles cannot be calculated."
    ),
}

#: Sensor keys ``unavailable_reason`` explains (the import and export price).
PRICE_KEYS = frozenset({"import_price", "export_price"})

#: Net-return sensor keys, and the battery throughput and cycles keys, that
#: ``unavailable_reason`` explains from the insight snapshot.
NET_RETURN_KEYS = frozenset({"ng_net_return_today", "ng_net_return_month"})
#: Financial sensors that stay unknown while the supplier terms are unconfirmed.
#: The allow-list: the only keys that may carry ``tariffs_unconfirmed``.
EXPECTED_ENERGY_COST_KEY = "expected_energy_cost"
TARIFF_DEPENDENT_KEYS = frozenset(
    {EXPECTED_ENERGY_COST_KEY, "ng_net_return_today", "ng_net_return_month"}
)
THROUGHPUT_KEY = "battery_throughput"
CYCLES_KEY = "ng_equivalent_cycles_today"

#: Sensor key of the learned-versus-configured battery efficiency.
EFFICIENCY_KEY = "battery_efficiency"


def reason_payload(code: str) -> dict[str, str]:
    """Return ``{"code", "text"}`` for a code of ``UNAVAILABLE_REASONS``."""
    return {"code": code, "text": UNAVAILABLE_REASONS[code]}


def price_unavailable_reason(coordinator: Any) -> str | None:
    """Pure reason code for unknown price sensors; None when nothing explains it.

    Order: own price source off, a configured supplier that cannot be resolved
    or is unconfirmed, a failed price calculation, unconfirmed tariff rules, no
    supplier at all, then no stored prices. Never raises; reads only attributes of
    the coordinator and its config.
    """
    if getattr(coordinator, "price_store", None) is None:
        return REASON_OWN_PRICE_SOURCE_OFF
    cfg = getattr(coordinator, "config", None)
    supplier = getattr(cfg, "supplier_id", "") or ""
    if supplier:
        from .ems_runtime.registry_notice import resolve_supplier

        try:
            resolution = resolve_supplier(cfg)
        except Exception:
            resolution = None
        if resolution is None:
            return REASON_SUPPLIER_UNRESOLVED
        if resolution.profile is None:
            if resolution.needs_confirmation:
                return REASON_SUPPLIER_UNCONFIRMED
            return REASON_SUPPLIER_UNRESOLVED
    if getattr(coordinator, "priced_quarters_error", None):
        return REASON_PRICE_CALCULATION_FAILED
    if getattr(coordinator, "tariff_rules_missing", False) is True:
        return REASON_NO_TARIFF_RULES
    if not supplier:
        return REASON_NO_SUPPLIER
    return REASON_NO_PRICE_DATA


def unconfirmed_components(coordinator: Any) -> tuple[str, ...]:
    """Kinds of the supplier components still unconfirmed; empty without any.

    A component the user confirmed or gave an amount counts as settled. Never
    raises and never carries an amount.
    """
    cfg = getattr(coordinator, "config", None)
    if not (getattr(cfg, "supplier_id", "") or ""):
        return ()
    from .ems.tariffs.terms import unconfirmed_kinds
    from .ems_runtime.registry_notice import resolve_supplier

    try:
        resolution = resolve_supplier(cfg)
        return unconfirmed_kinds(resolution.profile if resolution else None)
    except Exception:
        return ()


def _ledger_reason(coordinator: Any, key: str) -> str:
    """Code for a ledger-based sensor, tied to the None branch of its value."""
    snapshot = getattr(coordinator, "insight", None)
    if snapshot is None:
        return REASON_NO_LEDGER_YET
    if key in NET_RETURN_KEYS:
        return REASON_NO_DAY_DATA
    net = getattr(snapshot, "net_today", None)
    if net is None or getattr(net, "throughput_dc_kwh", None) is None:
        return REASON_NO_DAY_DATA
    return REASON_NO_USABLE_CAPACITY


def unavailable_reason(coordinator: Any, key: str) -> dict[str, str] | None:
    """Explain why sensor ``key`` is unknown; None for an unexplained key.

    Call it only while the state is None. Never raises.
    """
    if key == EFFICIENCY_KEY:
        return reason_payload(REASON_NO_LEARNED_EFFICIENCY)
    if key == DYNAMIC_RESERVE_KEY:
        code = reserve_view(coordinator)["unavailable_reason"]
        return None if code is None else reason_payload(code)
    if key == EXPECTED_ENERGY_COST_KEY:
        if price_unavailable_reason(coordinator) == REASON_SUPPLIER_UNCONFIRMED:
            return reason_payload(REASON_TARIFFS_UNCONFIRMED)
        return None
    if key in NET_RETURN_KEYS:
        snapshot = getattr(coordinator, "insight", None)
        if (
            snapshot is not None
            and getattr(snapshot, "net_today", None) is not None
            and price_unavailable_reason(coordinator) == REASON_SUPPLIER_UNCONFIRMED
        ):
            return reason_payload(REASON_TARIFFS_UNCONFIRMED)
        return reason_payload(_ledger_reason(coordinator, key))
    if key in (THROUGHPUT_KEY, CYCLES_KEY):
        return reason_payload(_ledger_reason(coordinator, key))
    if key not in PRICE_KEYS:
        return None
    return reason_payload(price_unavailable_reason(coordinator) or REASON_NO_PRICE_DATA)


#: Sensor key of the dynamic reserve; ``unavailable_reason`` explains it too.
DYNAMIC_RESERVE_KEY = "dynamic_battery_reserve"

#: One unit set for every reserve figure: stored DC energy in kWh, the same figure
#: as a percent of capacity in the ``*_percent`` field, and outage time in hours.
RESERVE_VIEW_UNITS = {"energy": "kWh", "percent": "% of capacity", "duration": "h"}

RESERVE_SOURCE_LP = "lp_plan"
RESERVE_SOURCE_LEGACY = "legacy_projection"
RESERVE_SOURCE_NONE = "none"

FLOOR_CONFIGURED = "configured_min_soc"
FLOOR_EMERGENCY = "emergency_reserve"
FLOOR_DYNAMIC = "dynamic_reserve"


def _finite(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    out = float(value)
    return out if math.isfinite(out) else None


def _kwh_percent(kwh: float | None, capacity: float | None) -> float | None:
    if kwh is None or capacity is None or capacity <= 0:
        return None
    return round(kwh / capacity * 100.0, 1)


def reserve_view(coordinator: Any, plan: Any = None) -> dict[str, Any]:
    """The dynamic reserve, the emergency floor and the outage hours as one set.

    Unit set (see ``RESERVE_VIEW_UNITS``): energies in DC kWh with a ``*_percent``
    twin, outage backup in hours. The reserves are **not added**: the effective
    floor is the largest of the active floors (``max``), and ``effective_floor_source``
    names the winner, so both reserves being active never counts a kWh twice. It is
    capped at the capacity. Read-only; never raises.

    ``dynamic_reserve_kwh`` comes from the LP plan horizon (the lowest stored
    energy the plan keeps, start included) and has a value whenever an LP plan
    exists. Without an LP plan the legacy backward recursion is used and
    ``source`` says so; without either it is ``None`` with ``unavailable_reason``.
    ``plan`` is the legacy battery plan; it defaults to this refresh's one.
    """
    config = getattr(coordinator, "config", None)
    capacity = _finite(getattr(config, "battery_capacity_kwh", None))
    if plan is None:
        try:
            plan = (getattr(coordinator, "data", None) or {}).get("battery_plan")
        except Exception:
            plan = None
    if capacity is None or capacity <= 0:
        limits = getattr(getattr(plan, "state", None), "limits", None)
        capacity = _finite(getattr(limits, "capacity_kwh", None))
    if capacity is not None and capacity <= 0:
        capacity = None

    dynamic: float | None = None
    source = RESERVE_SOURCE_NONE
    reason: str | None = None
    view = None
    try:
        view = coordinator.lp_plan_view()
    except Exception:
        view = None
    if view is not None:
        levels = [_finite(getattr(view, "soc0_kwh", None))]
        levels += [
            _finite(getattr(s, "soc_kwh", None))
            for s in getattr(getattr(view, "plan", None), "steps", ())
        ]
        levels = [v for v in levels if v is not None]
        if levels:
            dynamic = max(0.0, min(levels))
            source = RESERVE_SOURCE_LP
    if dynamic is None:
        projection = getattr(plan, "reserve_projection", None)
        required = _finite(getattr(projection, "required_now_dc_kwh", None))
        if required is not None:
            ceiling = _finite(getattr(projection, "ceiling_energy_kwh", None))
            dynamic = required if ceiling is None else min(required, ceiling)
            source = RESERVE_SOURCE_LEGACY
        elif plan is None and view is None:
            reason = REASON_NO_PLAN_YET
        else:
            reason = REASON_NO_RESERVE_PROJECTION

    decision = getattr(coordinator, "emergency_reserve", None)
    emergency_on = bool(getattr(decision, "enabled", False))
    emergency = _finite(getattr(decision, "current_reserve_kwh", None))
    min_soc = _finite(getattr(config, "battery_min_soc_percent", None))
    configured = (
        None
        if min_soc is None or capacity is None or emergency_on
        else min_soc / 100.0 * capacity
    )

    floors: dict[str, float] = {}
    if configured is not None:
        floors[FLOOR_CONFIGURED] = configured
    if emergency_on and emergency is not None:
        floors[FLOOR_EMERGENCY] = emergency
    if dynamic is not None:
        floors[FLOOR_DYNAMIC] = dynamic
    winner = max(floors, key=floors.get) if floors else None
    effective = None if winner is None else floors[winner]
    if effective is not None and capacity is not None:
        effective = min(effective, capacity)
    backup = _finite(getattr(decision, "backup_hours", None))
    return {
        "units": dict(RESERVE_VIEW_UNITS),
        "source": source,
        "capacity_kwh": capacity,
        "dynamic_reserve_kwh": None if dynamic is None else round(dynamic, 3),
        "dynamic_reserve_percent": _kwh_percent(dynamic, capacity),
        "emergency_floor_kwh": (
            None if not emergency_on or emergency is None else round(emergency, 3)
        ),
        "emergency_floor_percent": (
            None if not emergency_on else _kwh_percent(emergency, capacity)
        ),
        "outage_backup_hours": None if backup is None else round(backup, 2),
        "effective_floor_kwh": None if effective is None else round(effective, 3),
        "effective_floor_percent": _kwh_percent(effective, capacity),
        "effective_floor_source": winner,
        "unavailable_reason": reason,
    }


def battery_efficiency(coordinator: Any) -> dict[str, Any]:
    """Configured, learned and effective round-trip efficiency, in percent.

    Also ``source`` of the effective value, and ``learned_rejected`` with
    ``rejected_reason`` when the learner's raw value was rejected at its bound.

    Same source as the diagnostics block: ``gap_pct`` is learned minus
    configured, ``None`` while nothing is learned. Never raises.
    """
    from .ems.insight.efficiency import efficiency_consistency

    configured = getattr(
        getattr(coordinator, "config", None),
        "battery_round_trip_efficiency_percent",
        None,
    )
    learned = getattr(getattr(coordinator, "learned_battery", None), "round_trip", None)
    effective = None
    source = None
    rejected = None
    if isinstance(configured, (int, float)):
        try:
            from .ems.forecast.efficiency_resolve import rejected_learned
            from .ems_bridge import resolve_coordinator_efficiency

            resolution = resolve_coordinator_efficiency(coordinator)
            effective = resolution.value_pct
            source = resolution.source
            lb = getattr(coordinator, "learned_battery", None)
            conf = getattr(lb, "confidence", None)
            rejected = rejected_learned(
                getattr(lb, "round_trip_raw", None),
                conf.get("round_trip") if isinstance(conf, dict) else None,
            )
        except Exception:
            effective = source = rejected = None
    report: dict[str, Any] = dict(
        efficiency_consistency(configured, learned, effective)
    )
    report["source"] = source
    report["learned_rejected"] = rejected[0] if rejected else None
    report["rejected_reason"] = rejected[1] if rejected else None
    return report
