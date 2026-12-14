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

from .data_provider.reasons import (
    REASON_FIRST_DAY_IN_PROGRESS,
    REASON_LEARNED_REJECTED,
    REASON_LEARNING_IN_PROGRESS,
    REASON_NO_DAY_DATA,
    REASON_NO_DEFERRABLE_DEVICE,
    REASON_NO_FLOWS_YET,
    REASON_NO_HEALTH_CHECK_YET,
    REASON_NO_INVESTMENT,
    REASON_NO_LEARNED_EFFICIENCY,
    REASON_NO_LEDGER_YET,
    REASON_NO_PERIOD_APPLIED,
    REASON_NO_PLAN_YET,
    REASON_NO_PRICE_DATA,
    REASON_NO_PV,
    REASON_NO_REALISED_BENEFIT,
    REASON_NO_RESERVE_PROJECTION,
    REASON_NO_SOC_SOURCE,
    REASON_NO_SUPPLIER,
    REASON_NO_TARIFF_RULES,
    REASON_NO_USABLE_CAPACITY,
    REASON_NOT_CONFIGURED,
    REASON_NOT_PLANNED,
    REASON_OWN_PRICE_SOURCE_OFF,
    REASON_PATTERN_UNRELIABLE,
    REASON_PLAN_NOT_AVAILABLE,
    REASON_PRICE_CALCULATION_FAILED,
    REASON_SUPPLIER_UNCONFIRMED,
    REASON_SUPPLIER_UNRESOLVED,
    REASON_TARIFFS_UNCONFIRMED,
)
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
    REASON_LEARNED_REJECTED: (
        "The learned efficiency is not used by the plan, because of low "
        "confidence or a manual override."
    ),
    REASON_NO_LEDGER_YET: (
        "The energy ledger has not produced a result yet, so there is no value to show."
    ),
    REASON_NO_DAY_DATA: (
        "The ledger has no data for this period yet, so there is no value to show."
    ),
    REASON_NO_SOC_SOURCE: (
        "The battery state of charge or capacity is not available, so the net "
        "return cannot be accounted yet."
    ),
    REASON_NO_USABLE_CAPACITY: (
        "The battery capacity is not known, so equivalent cycles cannot be calculated."
    ),
    REASON_NO_FLOWS_YET: "No energy flows have been measured yet.",
    REASON_NOT_CONFIGURED: "This is not configured, so there is no value to show.",
    REASON_NO_DEFERRABLE_DEVICE: (
        "No deferrable device is set up, so there is nothing to plan."
    ),
    REASON_LEARNING_IN_PROGRESS: (
        "The system is still learning this value, so it is not available yet."
    ),
    REASON_PLAN_NOT_AVAILABLE: "There is no current plan to take this value from.",
    REASON_NOT_PLANNED: "Nothing is planned for this period.",
    REASON_NO_HEALTH_CHECK_YET: "The health checks have not run yet.",
    REASON_NO_PERIOD_APPLIED: (
        "No supplier period has been applied yet, so there is no update time to show."
    ),
    REASON_PATTERN_UNRELIABLE: (
        "The charging history is too short or too irregular to expect a value."
    ),
    REASON_FIRST_DAY_IN_PROGRESS: (
        "The first day is still in progress, so there is no complete value yet."
    ),
    REASON_NO_INVESTMENT: (
        "No investment amount is configured, so there is no return to show."
    ),
    REASON_NO_REALISED_BENEFIT: (
        "No benefit has been realised yet, so there is no payback to show."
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

#: Start-advice sensor key and the two expected-EV keys.
START_ADVICE_KEY = "ng_start_advice_time"
EV_EXPECTED_KEYS = frozenset({"expected_ev_today", "expected_ev_tomorrow"})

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


def net_return_first_day_in_progress(coordinator: Any) -> bool:
    """True while the accumulator has a started day and no sealed day; never raises."""
    try:
        return coordinator.ems_shadow.net_return.first_day_in_progress is True
    except Exception:
        return False


def _ledger_reason(coordinator: Any, key: str) -> str:
    """Code for a ledger-based sensor, tied to the None branch of its value."""
    snapshot = getattr(coordinator, "insight", None)
    if snapshot is None:
        return REASON_NO_LEDGER_YET
    if key in NET_RETURN_KEYS:
        try:
            if coordinator.ems_shadow.net_return.no_soc_source is True:
                return REASON_NO_SOC_SOURCE
        except Exception:
            pass
        if net_return_first_day_in_progress(coordinator):
            return REASON_FIRST_DAY_IN_PROGRESS
        return REASON_NO_DAY_DATA
    net = getattr(snapshot, "net_today", None)
    if net is None or getattr(net, "throughput_dc_kwh", None) is None:
        return REASON_NO_DAY_DATA
    return REASON_NO_USABLE_CAPACITY


def _start_advice_reason(coordinator: Any) -> str:
    """No deferrable device configured, else no advice (plan) available yet."""
    from .ems.forecast.device_roles import resolve_device_roles
    from .ems_bridge import entry_options

    try:
        roles = resolve_device_roles(entry_options(coordinator))
    except Exception:
        roles = {}
    if "deferrable" in roles.values():
        return REASON_PLAN_NOT_AVAILABLE
    return REASON_NO_DEFERRABLE_DEVICE


#: Sensor keys of the plan sensors that read ``not_configured`` or ``not_planned``.
EV_PLAN_KEYS = frozenset(
    {"ev_charge_plan", "ev_expected_soc_at_departure", "expected_ev_need"}
)
BOILER_PLAN_KEY = "expected_boiler"
FALLBACK_REASON_KEY = "ng_fallback_reason"
TARIFFS_UPDATED_KEY = "ng_tariffs_updated"


def _plan_sensor_reason(coordinator: Any, key: str) -> str:
    """``not_configured`` without the device, else ``not_planned``."""
    from .const import CONF_BOILER_PLANNING_ENABLED, CONF_EV_CHARGER_ENTITY
    from .ems_bridge import entry_options

    options = entry_options(coordinator)
    if key == BOILER_PLAN_KEY:
        present = options.get(CONF_BOILER_PLANNING_ENABLED, False) is True
    else:
        present = bool(
            getattr(coordinator, "ev_configured", False)
            or options.get(CONF_EV_CHARGER_ENTITY)
        )
    return REASON_NOT_PLANNED if present else REASON_NOT_CONFIGURED


def _keys(code: str, *keys: str) -> dict[str, str]:
    return dict.fromkeys(keys, code)


#: Default reason per sensor key, used when no specific branch of
#: ``unavailable_reason`` explains it. Every sensor that can be unknown has one.
DEFAULT_REASONS: dict[str, str] = {
    **_keys(
        REASON_NO_PLAN_YET,
        "expected_base_load",
        "expected_base_load_today",
        "expected_base_load_tomorrow",
        "expected_energy_cost",
        "expected_heating_cooling",
        "expected_house_load_today",
        "expected_house_load_tomorrow",
        "expected_net_export",
        "expected_net_import",
        "expected_pv",
        "expected_remaining_load",
        "lp_plan_series",
        "next_planned_action",
        "minimum_soc_forecast",
        "economic_action",
        "economic_value",
        "battery_planned_power",
        "control_state",
        "ng_active_strategy",
        "ng_decision_explanation",
        "ng_decision_reason",
        "ng_next_action",
        "ng_plan_horizon",
        "ng_plan_net_cost",
        "ng_solve_time",
    ),
    **_keys(
        REASON_NO_FLOWS_YET,
        "battery_power",
        "grid_power",
        "house_load_power",
        "solar_power",
    ),
    **_keys(REASON_NO_SOC_SOURCE, "battery_soc"),
    **_keys(REASON_NO_USABLE_CAPACITY, "battery_usable_energy"),
    **_keys(REASON_NOT_CONFIGURED, "battery_owner"),
    **_keys(REASON_NO_INVESTMENT, "battery_roi"),
    **_keys(REASON_NOT_PLANNED, "campaign_starts_today"),
    **_keys(REASON_NO_DAY_DATA, "actual_load_so_far", "measured_load_so_far"),
    **_keys(
        REASON_LEARNING_IN_PROGRESS,
        "forecast_error_trend_cop",
        "forecast_error_trend_load",
        "forecast_error_trend_pv",
        "forecast_reliability",
    ),
    **_keys(REASON_NO_RESERVE_PROJECTION, "emergency_next_change"),
    **_keys(
        REASON_NOT_CONFIGURED,
        "outage_autonomy",
        "outage_mode",
        "outage_savings",
        "outage_shadow_decision",
        "outage_state",
        "outage_status",
    ),
    **_keys(REASON_NO_HEALTH_CHECK_YET, "system_status"),
}


def unavailable_reason(coordinator: Any, key: str) -> dict[str, str] | None:
    """Explain why sensor ``key`` is unknown; None for an unexplained key.

    Call it only while the state is None. Never raises.
    """
    if key == EFFICIENCY_KEY:
        report = battery_efficiency(coordinator)
        if report["learned_pct"] is not None and report["applied_source"] != "learned":
            return reason_payload(REASON_LEARNED_REJECTED)
        return reason_payload(REASON_NO_LEARNED_EFFICIENCY)
    if key == EXPECTED_ENERGY_COST_KEY:
        if price_unavailable_reason(coordinator) == REASON_SUPPLIER_UNCONFIRMED:
            return reason_payload(REASON_TARIFFS_UNCONFIRMED)
        return reason_payload(DEFAULT_REASONS[key])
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
    if key in EV_EXPECTED_KEYS:
        return reason_payload(REASON_PATTERN_UNRELIABLE)
    if key == START_ADVICE_KEY:
        return reason_payload(_start_advice_reason(coordinator))
    if key == TARIFFS_UPDATED_KEY:
        return reason_payload(REASON_NO_PERIOD_APPLIED)
    if key == FALLBACK_REASON_KEY:
        if getattr(coordinator, "insight", None) is None:
            return reason_payload(REASON_NO_PLAN_YET)
        return reason_payload(REASON_PLAN_NOT_AVAILABLE)
    if key in EV_PLAN_KEYS or key == BOILER_PLAN_KEY:
        return reason_payload(_plan_sensor_reason(coordinator, key))
    if key in DEFAULT_REASONS:
        return reason_payload(DEFAULT_REASONS[key])
    if key not in PRICE_KEYS:
        return None
    return reason_payload(price_unavailable_reason(coordinator) or REASON_NO_PRICE_DATA)


def battery_efficiency(coordinator: Any) -> dict[str, Any]:
    """Configured, learned and effective round-trip efficiency, in percent.

    Also ``source`` of the effective value, and ``learned_rejected`` with
    ``rejected_reason`` when the learner's raw value was rejected at its bound.
    ``applied_pct``, ``applied_source`` and ``confidence`` come from the
    resolution the plan uses; the learned value is applied only when
    ``applied_source`` is ``learned``.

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
    confidence = None
    rejected = None
    if isinstance(configured, (int, float)):
        try:
            from .ems.forecast.efficiency_resolve import rejected_learned
            from .ems_bridge import resolve_coordinator_efficiency

            resolution = resolve_coordinator_efficiency(coordinator)
            effective = resolution.value_pct
            source = resolution.source
            confidence = resolution.confidence
            lb = getattr(coordinator, "learned_battery", None)
            conf = getattr(lb, "confidence", None)
            rejected = rejected_learned(
                getattr(lb, "round_trip_raw", None),
                conf.get("round_trip") if isinstance(conf, dict) else None,
            )
        except Exception:
            effective = source = confidence = rejected = None
    report: dict[str, Any] = dict(
        efficiency_consistency(configured, learned, effective)
    )
    report["source"] = source
    report["applied_pct"] = effective
    report["applied_source"] = source
    report["confidence"] = confidence
    report["learned_rejected"] = rejected[0] if rejected else None
    report["rejected_reason"] = rejected[1] if rejected else None
    return report
