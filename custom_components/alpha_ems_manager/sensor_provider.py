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
    # A quarter whose EV exceeds the house total is not trusted (base is None).
    kept = [i for i, base in enumerate(flow.base) if base is not None]
    if not kept:
        return HouseholdLoad()
    total_kwh = sum(flow.total[i] for i in kept)  # type: ignore[misc]
    base_kwh = sum(flow.base[i] for i in kept)  # type: ignore[misc]
    ev_kwh = sum(flow.components["ev"][i] for i in kept)  # type: ignore[misc]
    residual = sum(flow.residual[i] for i in kept)  # type: ignore[misc]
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
REASON_NO_PRICE_DATA = "no_price_data"
REASON_NO_TARIFF_RULES = "no_tariff_rules"
REASON_PRICE_CALCULATION_FAILED = "price_calculation_failed"
REASON_NO_PLAN_YET = "no_plan_yet"
REASON_NO_PV = "no_pv"
REASON_NO_RESERVE_PROJECTION = "no_reserve_projection"
REASON_NO_LEARNED_EFFICIENCY = "no_learned_efficiency"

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
}

#: Sensor keys ``unavailable_reason`` explains (the import and export price).
PRICE_KEYS = frozenset({"import_price", "export_price"})

#: Sensor key of the learned-versus-configured battery efficiency.
EFFICIENCY_KEY = "battery_efficiency"


def reason_payload(code: str) -> dict[str, str]:
    """Return ``{"code", "text"}`` for a code of ``UNAVAILABLE_REASONS``."""
    return {"code": code, "text": UNAVAILABLE_REASONS[code]}


def price_unavailable_reason(coordinator: Any) -> str | None:
    """Pure reason code for unknown price sensors; None when nothing explains it.

    Order: own price source off, a configured supplier that cannot be resolved,
    a failed price calculation, unconfirmed tariff rules, no supplier at all,
    then no stored prices. Never raises; reads only attributes of the coordinator
    and its config.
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
        if resolution is None or resolution.profile is None:
            return REASON_SUPPLIER_UNRESOLVED
    if getattr(coordinator, "priced_quarters_error", None):
        return REASON_PRICE_CALCULATION_FAILED
    if getattr(coordinator, "tariff_rules_missing", False) is True:
        return REASON_NO_TARIFF_RULES
    if not supplier:
        return REASON_NO_SUPPLIER
    return REASON_NO_PRICE_DATA


def unavailable_reason(coordinator: Any, key: str) -> dict[str, str] | None:
    """Explain why sensor ``key`` is unknown; None for an unexplained key.

    Call it only while the state is None. Never raises.
    """
    if key == EFFICIENCY_KEY:
        return reason_payload(REASON_NO_LEARNED_EFFICIENCY)
    if key not in PRICE_KEYS:
        return None
    return reason_payload(price_unavailable_reason(coordinator) or REASON_NO_PRICE_DATA)


def battery_efficiency(coordinator: Any) -> dict[str, float | None]:
    """Configured, learned and effective round-trip efficiency, in percent.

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
    if isinstance(configured, (int, float)):
        try:
            from .ems_bridge import resolve_coordinator_efficiency

            effective = resolve_coordinator_efficiency(coordinator).value_pct
        except Exception:
            effective = None
    return efficiency_consistency(configured, learned, effective)
