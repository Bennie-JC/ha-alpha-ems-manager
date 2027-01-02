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
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Any

from homeassistant.util import dt as dt_util

from . import storage_reader as _storage_reader
from .const import (
    CONF_EV_CONTROL_STAGE,
    CONF_USER_TERMS,
    DEFAULT_EV_CONTROL_STAGE,
    EV_CONTROL_STAGE_SHADOW,
    FINANCE_DAY_RETENTION_DAYS,
    PAYBACK_DAY_MINUTES,
    PAYBACK_MIN_DAY_COVERAGE,
    ROI_MIN_SAMPLE_DAYS,
    ROI_TRAILING_LONG_DAYS,
    ROI_UNAVAILABLE_NO_HISTORY,
    SENSOR_NG_DESTINATION_EXPLANATION,
    resolve_battery_investment,
)
from .data_provider.reasons import (
    REASON_ACTIVE_PREDICTOR_MISSING,
    REASON_BATTERY_INVESTMENT_NOT_CONFIGURED,
    REASON_BOILER_INVALID_OPTIONS,
    REASON_BOILER_LEGIONELLA_UNREACHABLE,
    REASON_BOILER_NO_TEMPERATURE_SIGNAL,
    REASON_CHARGER_NO_DATA,
    REASON_COMPARISON_DISABLED,
    REASON_DESTINATION_EXPLANATION_MISSING,
    REASON_EV_SHADOW_ONLY,
    REASON_FIRST_DAY_IN_PROGRESS,
    REASON_INSUFFICIENT_HISTORY,
    REASON_LEARNED_REJECTED,
    REASON_LEARNING_IN_PROGRESS,
    REASON_LEGACY_BASELINE_PENDING,
    REASON_NO_AIRCO_HISTORY,
    REASON_NO_CHALLENGER_FORECAST,
    REASON_NO_CHANGE_PLANNED,
    REASON_NO_DAY_DATA,
    REASON_NO_DAY_SCORED_YET,
    REASON_NO_DECISION_YET,
    REASON_NO_DEFERRABLE_DEVICE,
    REASON_NO_EV_SPEC,
    REASON_NO_FLOWS_YET,
    REASON_NO_HEALTH_CHECK_YET,
    REASON_NO_INVESTMENT,
    REASON_NO_LEARNED_EFFICIENCY,
    REASON_NO_LEDGER_YET,
    REASON_NO_PERIOD_APPLIED,
    REASON_NO_PLAN_YET,
    REASON_NO_PRICE_DATA,
    REASON_NO_PRICE_FOR_CURRENT_QUARTER,
    REASON_NO_PV,
    REASON_NO_PV_FORECAST_ISSUED,
    REASON_NO_REALISED_BENEFIT,
    REASON_NO_REALISED_SOURCE,
    REASON_NO_RESERVE_PROJECTION,
    REASON_NO_SELF_CONSUMPTION_BASELINE,
    REASON_NO_SOC_SOURCE,
    REASON_NO_SUPPLIER,
    REASON_NO_TARIFF_RULES,
    REASON_NO_USABLE_CAPACITY,
    REASON_NOT_CONFIGURED,
    REASON_NOT_CONNECTED,
    REASON_NOT_PLANNED,
    REASON_NOT_REACHED_WITHIN_HORIZON,
    REASON_OUTAGE_DISABLED,
    REASON_OWN_PRICE_SOURCE_OFF,
    REASON_PATTERN_UNRELIABLE,
    REASON_PLAN_NOT_AVAILABLE,
    REASON_PRICE_CALCULATION_FAILED,
    REASON_RECOGNITION_NOT_OK,
    REASON_SEALING_PENDING,
    REASON_SHADOW_JOINT_FAILED,
    REASON_SHADOW_JOINT_PENDING,
    REASON_SUPPLIER_UNCONFIRMED,
    REASON_SUPPLIER_UNRESOLVED,
    REASON_TARIFFS_UNCONFIRMED,
    REASON_TOO_FEW_SAMPLES,
    REASON_TOO_FEW_SESSIONS,
    REASON_TREND_BIAS_MISSING,
)
from .data_provider.types import Kind, Reading, reading
from .ems.energy.load_flow import DEFAULT_TOLERANCE_KWH, assert_sums, separate
from .ems.ev.plan_view import REASON_INPUT_PROBLEM as _EV_REASON_INPUT_PROBLEM
from .ems.ev.plan_view import REASON_NOT_CONNECTED as _EV_REASON_NOT_CONNECTED
from .ems.insight.accounting import NetReturn
from .ems.insight.finance_cells import (
    REASON_NOT_SEALED_YET,
    build_cells,
    provisional_today,
    reason_code,
    usable_today,
)
from .ems.insight.return_levels import (
    BASELINE_NO_BATTERY,
    BASELINE_PLAIN_SELF_CONSUMPTION,
)
from .ems.insight.returns import (
    DAYS_PER_YEAR,
    FORECAST_BASIS,
    DeviceReturn,
    device_return,
    device_roi,
    net_return_after_wear,
    payback_seasonal,
    savings_vs_baseline,
    summarize,
)
from .ems.insight.self_consumption_saving import savings_vs_self_consumption
from .ems.outage.const import CONF_OUTAGE_ENABLED
from .ems_runtime.tariff_applied import last_applied
from .ems_runtime.tariff_auto_confirm import has_confirmation
from .net_return import SealedDay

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

    Every measured quarter counts in the total. A quarter where an EV is expected
    but its sample is missing has an unknown base/EV split: its total goes into
    ``total_kwh`` and ``residual_kwh`` and nothing into base or EV, so
    ``total = base + ev + residual`` still holds.
    """
    if record is None:
        return HouseholdLoad()
    total: list[float | None] = []
    ev: list[float | None] = []
    unsplit_kwh = 0.0
    for index in range(record.interval_count):
        quarter = record.total_load_at(index)
        if quarter is not None and record.is_ev_unsplit(index):
            unsplit_kwh += quarter
            quarter = None
        total.append(quarter)
        ev.append(None if quarter is None else (record.ev[index] or 0.0))
    valid = [i for i, value in enumerate(total) if value is not None]
    if not valid:
        if unsplit_kwh:
            return HouseholdLoad(
                total_kwh=unsplit_kwh,
                base_kwh=0.0,
                ev_kwh=0.0,
                residual_kwh=unsplit_kwh,
                sums_ok=True,
            )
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
    total_kwh += unsplit_kwh
    residual += unsplit_kwh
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
    REASON_NO_PRICE_FOR_CURRENT_QUARTER: (
        "Prices are stored, but none covers the current quarter."
    ),
    REASON_NO_TARIFF_RULES: (
        "The statutory tariff rules are not confirmed for today. Set the tariff "
        "rules date in the supplier and prices options."
    ),
    REASON_PRICE_CALCULATION_FAILED: (
        "The all-in price could not be calculated from the tariff options."
    ),
    REASON_NO_PLAN_YET: "No plan has been made yet.",
    REASON_OUTAGE_DISABLED: (
        "Outage detection is set up, but outage handling is switched off."
    ),
    REASON_NO_DECISION_YET: (
        "Outage handling is on, but no decision has been made yet."
    ),
    REASON_NO_PV: "No PV forecast is available.",
    REASON_NOT_REACHED_WITHIN_HORIZON: (
        "The plan does not take the battery to the minimum state of charge "
        "within its horizon."
    ),
    REASON_NO_RESERVE_PROJECTION: "No reserve projection could be formed.",
    REASON_NO_CHANGE_PLANNED: (
        "The emergency reserve floor does not change within the planning horizon."
    ),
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
    ROI_UNAVAILABLE_NO_HISTORY: (
        "No finalised day is available yet, so there is no value to show."
    ),
    REASON_NO_SOC_SOURCE: (
        "The battery state of charge or capacity is not available, so the net "
        "return cannot be accounted yet."
    ),
    REASON_NO_USABLE_CAPACITY: (
        "The battery capacity is not known, so equivalent cycles cannot be calculated."
    ),
    REASON_NO_SELF_CONSUMPTION_BASELINE: (
        "The battery could not be described when the days were sealed, so "
        "plain self-consumption cannot be rebuilt from the measured flows."
    ),
    REASON_LEGACY_BASELINE_PENDING: (
        "The saved days predate the self-consumption comparison, so a value "
        "appears once a day has been sealed with it."
    ),
    REASON_NO_FLOWS_YET: "No energy flows have been measured yet.",
    REASON_NOT_CONFIGURED: "This is not configured, so there is no value to show.",
    REASON_NO_DEFERRABLE_DEVICE: (
        "No deferrable device is set up, so there is nothing to plan."
    ),
    REASON_LEARNING_IN_PROGRESS: (
        "The system is still learning this value, so it is not available yet."
    ),
    REASON_NO_CHALLENGER_FORECAST: (
        "No weather-based comparison forecast has been issued yet (the weather "
        "model is not ready), so no day can be scored."
    ),
    REASON_COMPARISON_DISABLED: (
        "The weather-based comparison forecast is switched off by design (the "
        "airco is modelled as its own asset, or the weather option is off), so "
        "it is not issued."
    ),
    REASON_NO_PV_FORECAST_ISSUED: (
        "No PV forecast has been issued yet, so no day can be scored."
    ),
    REASON_NO_DAY_SCORED_YET: (
        "Forecasts are being issued, but no closed day has been scored yet."
    ),
    REASON_TOO_FEW_SAMPLES: (
        "Fewer than 96 scored quarter-hours are available, which is too few "
        "to call a reliability."
    ),
    REASON_TREND_BIAS_MISSING: (
        "The load forecast error trend has enough samples but no bias value, "
        "so no reliability can be derived."
    ),
    REASON_ACTIVE_PREDICTOR_MISSING: (
        "The load forecast error trend names no active predictor, so no "
        "reliability can be derived."
    ),
    REASON_PLAN_NOT_AVAILABLE: "There is no current plan to take this value from.",
    REASON_NOT_PLANNED: "Nothing is planned for this period.",
    REASON_NOT_CONNECTED: "No car is connected, so there is no EV plan.",
    REASON_CHARGER_NO_DATA: (
        "The EV charger delivers no usable data, so there is no EV plan."
    ),
    REASON_EV_SHADOW_ONLY: (
        "EV charging is only planned in shadow mode, so the live plan holds no "
        "EV need. See the EV charge plan sensor."
    ),
    REASON_RECOGNITION_NOT_OK: (
        "The shadow joint plan was skipped because the EV charging pattern is not "
        "recognised reliably yet, so there is no destination to explain."
    ),
    REASON_NO_EV_SPEC: (
        "The shadow joint plan was skipped because no EV charger specification is "
        "known, so there is no destination to explain."
    ),
    REASON_SHADOW_JOINT_FAILED: (
        "The shadow joint calculation failed, so there is no destination to explain."
    ),
    REASON_SHADOW_JOINT_PENDING: (
        "The shadow joint calculation has not produced a result yet, so there is no "
        "destination to explain."
    ),
    REASON_DESTINATION_EXPLANATION_MISSING: (
        "The shadow joint result is ok, but the prices needed to explain the "
        "destination are missing."
    ),
    REASON_BOILER_INVALID_OPTIONS: (
        "The boiler planning options are invalid, so the boiler is not planned."
    ),
    REASON_BOILER_NO_TEMPERATURE_SIGNAL: (
        "There is no usable boiler temperature reading, so the boiler is not planned."
    ),
    REASON_BOILER_LEGIONELLA_UNREACHABLE: (
        "The boiler cannot reach the legionella temperature within the "
        "planning horizon, so the boiler is not planned."
    ),
    REASON_NO_HEALTH_CHECK_YET: "The health checks have not run yet.",
    REASON_NO_PERIOD_APPLIED: (
        "No supplier period has been applied yet, so there is no update time to show."
    ),
    REASON_NO_AIRCO_HISTORY: (
        "No measured airco energy is available yet, so there is no airco expectation."
    ),
    REASON_PATTERN_UNRELIABLE: (
        "The charging history is too short or too irregular to expect a value."
    ),
    REASON_TOO_FEW_SESSIONS: (
        "No car is connected and fewer than 3 charge sessions are stored, "
        "so there are too few sessions to expect a value."
    ),
    REASON_FIRST_DAY_IN_PROGRESS: (
        "The first day is still in progress, so there is no complete value yet."
    ),
    REASON_SEALING_PENDING: (
        "Finalised days exist, but the net return has not sealed one yet; "
        "the next day is sealed after the next day change."
    ),
    REASON_NO_INVESTMENT: (
        "No investment amount is configured, so there is no return to show."
    ),
    REASON_NO_REALISED_BENEFIT: (
        "No benefit has been realised yet, so there is no payback to show."
    ),
    REASON_BATTERY_INVESTMENT_NOT_CONFIGURED: (
        "No battery investment is set and the option to require one is on, so "
        "there is no return or payback to show."
    ),
    REASON_NO_REALISED_SOURCE: (
        "No measured saving for this device yet, so there is no payback to show yet."
    ),
    REASON_INSUFFICIENT_HISTORY: (
        "Fewer than 30 complete days of measured return are available, "
        "so there is no payback to show yet."
    ),
}

#: Sensor keys ``unavailable_reason`` explains (the import and export price).
PRICE_KEYS = frozenset({"import_price", "export_price"})

#: Net-return sensor keys, and the battery throughput and cycles keys, that
#: ``unavailable_reason`` explains from the insight snapshot.
NET_RETURN_KEYS = frozenset(
    {
        "ng_net_return_today",
        "ng_net_return_month",
        "ng_net_return_week",
        "ng_net_return_year",
    }
)
#: Financial sensors that stay unknown while the supplier terms are unconfirmed.
#: The allow-list: the only keys that may carry ``tariffs_unconfirmed``.
EXPECTED_ENERGY_COST_KEY = "expected_energy_cost"
TARIFF_DEPENDENT_KEYS = frozenset({EXPECTED_ENERGY_COST_KEY, *NET_RETURN_KEYS})
THROUGHPUT_KEY = "battery_throughput"
CYCLES_KEY = "ng_equivalent_cycles_today"

#: Realised savings keys: summed over the sealed days of the measured ledger.
SAVINGS_NO_BATTERY_KEY = "savings_vs_no_battery"
SAVINGS_SELF_CONSUMPTION_KEY = "savings_vs_self_consumption"
# The three savings levels (docs/en/economics.md "Four savings figures"):
# cash only, cash plus stored value, and the net return after wear.
SAVINGS_LEVEL_REALISED_CASH = "realised_cash"
SAVINGS_LEVEL_INCL_STORED_VALUE = "realised_incl_stored_value"
SAVINGS_LEVEL_AFTER_WEAR = "after_wear"
SAVINGS_LEVELS = (
    SAVINGS_LEVEL_REALISED_CASH,
    SAVINGS_LEVEL_INCL_STORED_VALUE,
    SAVINGS_LEVEL_AFTER_WEAR,
)
#: Comparison basis per realised savings key (docs/ems-ng/FINANCIAL_DEFINITIONS.md).
SAVINGS_BASIS: dict[str, dict[str, Any]] = {
    SAVINGS_NO_BATTERY_KEY: {
        "baseline": BASELINE_NO_BATTERY,
        "level": SAVINGS_LEVEL_REALISED_CASH,
        "wear_included": False,
        "stored_value_included": False,
    },
    SAVINGS_SELF_CONSUMPTION_KEY: {
        "baseline": BASELINE_PLAIN_SELF_CONSUMPTION,
        "level": SAVINGS_LEVEL_INCL_STORED_VALUE,
        "wear_included": True,
        "stored_value_included": True,
    },
}
#: Evaluation definition of the self-consumption saving (a sensor attribute).
SAVINGS_SELF_CONSUMPTION_DEFINITION = (
    "sum over the sealed ledger days that carry self_consumption_total_eur of "
    "total_eur - self_consumption_total_eur (the saving_vs_plain_self_consumption "
    "definition of return_levels)"
)
REALISED_SAVINGS_KEYS = frozenset(
    {SAVINGS_NO_BATTERY_KEY, SAVINGS_SELF_CONSUMPTION_KEY}
)
#: Net return after wear, and the payback sensors (per device and total).
NET_RETURN_AFTER_WEAR_KEY = "net_return_after_wear"
PAYBACK_TOTAL_KEY = "payback_total"
#: Device -> payback sensor key. Only the battery has a measured return in
#: the ledger; the other devices have an amount but no realised return yet.
PAYBACK_DEVICE_KEYS: dict[str, str] = {
    "battery": "payback_battery",
    "boiler": "payback_boiler",
    "pv": "payback_pv",
    "heat_pump": "payback_heat_pump",
}
PAYBACK_KEYS = frozenset({PAYBACK_TOTAL_KEY, *PAYBACK_DEVICE_KEYS.values()})
#: Config fields holding the invested amount per device.
_INVESTMENT_FIELDS: dict[str, str] = {
    "battery": "battery_investment_eur",
    "boiler": "boiler_investment_eur",
    "pv": "pv_investment_eur",
    "heat_pump": "heat_pump_investment_eur",
}

#: Start-advice sensor key and the two expected-EV keys.
START_ADVICE_KEY = "ng_start_advice_time"
EV_EXPECTED_KEYS = frozenset({"expected_ev_today", "expected_ev_tomorrow"})
AIRCO_EXPECTED_KEYS = frozenset({"expected_airco_today", "expected_airco_tomorrow"})

#: Sensor key of the learned-versus-configured battery efficiency.
EFFICIENCY_KEY = "battery_efficiency"


def reason_payload(code: str) -> dict[str, str]:
    """Return ``{"code", "text"}`` for a code of ``UNAVAILABLE_REASONS``."""
    return {"code": code, "text": UNAVAILABLE_REASONS[code]}


_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
_QUARTER = timedelta(minutes=15)


def _current_quarter_unpriced(coordinator: Any) -> bool:
    """True when the store holds quarters but the current one has no all-in price.

    Either no stored quarter starts at the current quarter, or its row exists
    with an unknown import or export price. An empty store is not this case.
    Never raises.
    """
    try:
        market = coordinator.market_quarters()
        if not market:
            return False
        now = dt_util.utcnow().astimezone(UTC)
        current = now - (now - _EPOCH) % _QUARTER
        if not any(start == current for start, _ in market):
            return True
        priced = coordinator.priced_quarters()
        row = next((r for r in priced if r[0] == current), None)
        return row is not None and (row[2] is None or row[3] is None)
    except Exception:
        return False


def price_unavailable_reason(
    coordinator: Any, *, check_current_quarter: bool = True
) -> str | None:
    """Pure reason code for unknown price sensors; None when nothing explains it.

    Order: own price source off, a configured supplier that cannot be resolved
    or is unconfirmed, a failed price calculation, unconfirmed tariff rules, no
    supplier at all, then stored prices without a price for the current quarter,
    then no stored prices. Never raises; reads only attributes of the coordinator
    and its config. ``priced_quarters`` itself passes ``check_current_quarter=False``
    because the last check reads it back.
    """
    if getattr(coordinator, "price_service", None) is None:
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
    if check_current_quarter and _current_quarter_unpriced(coordinator):
        return REASON_NO_PRICE_FOR_CURRENT_QUARTER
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


def learned_history_exists(coordinator: Any) -> bool:
    """True when a learned day record carries a finalised benefit; never raises."""
    try:
        return any(
            record.benefit_eur_final is not None
            for record in _storage_reader.all_days(coordinator)
        )
    except Exception:
        return False


def has_sealed_day(coordinator: Any) -> bool:
    """True when the net-return accumulator holds a sealed day; never raises."""
    try:
        return bool(coordinator.ems_shadow.net_return.sealed_days())
    except Exception:
        return False


def _first_day_reason_applies(coordinator: Any) -> bool:
    """First day in progress and no learned history that would contradict it."""
    return net_return_first_day_in_progress(coordinator) and not learned_history_exists(
        coordinator
    )


def no_measured_minute_today(snapshot: Any) -> bool:
    """True when no minute of the local day so far was measured.

    ``elapsed`` is the whole minutes since local midnight (the local clock the
    insight snapshot's incomplete-minute counter is keyed on). Nothing was
    measured when ``elapsed <= 0`` or all elapsed minutes are incomplete; the
    day's flow sums are then 0.0 by absence of data, not a real zero.
    """
    incomplete = getattr(snapshot, "incomplete_minutes_today", 0.0)
    if isinstance(incomplete, bool) or not isinstance(incomplete, (int, float)):
        incomplete = 0.0
    now = dt_util.now()
    elapsed = now.hour * 60 + now.minute
    return elapsed <= 0 or incomplete >= elapsed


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
        if _first_day_reason_applies(coordinator):
            return REASON_FIRST_DAY_IN_PROGRESS
        if learned_history_exists(coordinator) and not has_sealed_day(coordinator):
            return REASON_SEALING_PENDING
        return REASON_NO_DAY_DATA
    net = getattr(snapshot, "net_today", None)
    if (
        net is None
        or getattr(net, "throughput_dc_kwh", None) is None
        or no_measured_minute_today(snapshot)
    ):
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
#: ``ev_status`` is not one: it is never unknown (``not_configured``/``no_plan``).
EV_PLAN_KEYS = frozenset(
    {
        "ev_charge_plan",
        "ev_expected_soc_at_departure",
        "ev_expected_cost",
        "expected_ev_need",
        "ev_connection_status",
    }
)
BOILER_PLAN_KEY = "expected_boiler"
BOILER_LEGIONELLA_NEXT_KEY = "boiler_legionella_next"
FALLBACK_REASON_KEY = "ng_fallback_reason"
TARIFFS_UPDATED_KEY = "ng_tariffs_updated"


_BOILER_STATE_REASONS: dict[str, str] = {
    "invalid_options": REASON_BOILER_INVALID_OPTIONS,
    "no_temperature_signal": REASON_BOILER_NO_TEMPERATURE_SIGNAL,
    "legionella_unreachable": REASON_BOILER_LEGIONELLA_UNREACHABLE,
}


def _boiler_state_reason(coordinator: Any, options: Any) -> str:
    """Why the boiler is not in the plan; ``not_planned`` when it is active.

    Read per refresh (the temperature signal is runtime data); never raises.
    """
    from .ems_runner import boiler_planning_state

    try:
        state = boiler_planning_state(coordinator, options)
    except Exception:
        return REASON_NOT_PLANNED
    return _BOILER_STATE_REASONS.get(state, REASON_NOT_PLANNED)


def ev_not_connected(coordinator: Any) -> bool:
    """True while the EV plan view says no car is connected; never raises.

    Same source as the ``ev_decision_reason`` sensor (``sensor._ev_view``).
    """
    try:
        view = getattr(getattr(coordinator, "ems_shadow", None), "ev_view", None)
        return view is not None and view.reason == _EV_REASON_NOT_CONNECTED
    except Exception:
        return False


def ev_no_data(coordinator: Any) -> bool:
    """True while the EV plan view says the charger gives no usable data.

    The plan view's ``input_problem`` bucket (an unmapped or missing charger
    reason code); never raises.
    """
    try:
        view = getattr(getattr(coordinator, "ems_shadow", None), "ev_view", None)
        return view is not None and view.reason == _EV_REASON_INPUT_PROBLEM
    except Exception:
        return False


#: Classes of an empty (unknown or unavailable) sensor in the diagnostics.
CLASS_EXPECTED_EMPTY = "expected_empty"
CLASS_FAULT = "fault"

#: Reason codes that make an empty sensor expected, per key group. Any code
#: that is not listed is a fault. ``not_planned`` on an EV plan key is
#: conditional and handled in ``classify_empty``.
EXPECTED_EMPTY_REASONS: dict[str, frozenset[str]] = {
    "payback": frozenset({REASON_INSUFFICIENT_HISTORY, REASON_NO_REALISED_SOURCE}),
    "ev_plan": frozenset(
        {
            REASON_NOT_CONNECTED,
            REASON_EV_SHADOW_ONLY,
            REASON_PATTERN_UNRELIABLE,
            REASON_NOT_CONFIGURED,
        }
    ),
    "airco_expected": frozenset({REASON_NO_AIRCO_HISTORY}),
    # Boiler plan: an empty plan (``not_planned``) or planning off
    # (``not_configured``) is normal; the other boiler reasons are faults.
    "boiler_plan": frozenset({REASON_NOT_PLANNED, REASON_NOT_CONFIGURED}),
    # Forecast reliability: too little history or no challenger forecast yet
    # is normal; every other reason stays a fault.
    "forecast_reliability": frozenset(
        {REASON_TOO_FEW_SAMPLES, REASON_NO_CHALLENGER_FORECAST}
    ),
    "ev_expected": frozenset(
        {
            REASON_NOT_CONNECTED,
            REASON_EV_SHADOW_ONLY,
            REASON_PATTERN_UNRELIABLE,
            REASON_TOO_FEW_SESSIONS,
        }
    ),
    "destination": frozenset(
        {
            REASON_SHADOW_JOINT_PENDING,
            REASON_RECOGNITION_NOT_OK,
            REASON_NO_EV_SPEC,
        }
    ),
}


def _empty_group(key: str) -> str | None:
    if key in PAYBACK_KEYS:
        return "payback"
    if key in EV_PLAN_KEYS:
        return "ev_plan"
    if key == BOILER_PLAN_KEY:
        return "boiler_plan"
    if key == "forecast_reliability":
        return "forecast_reliability"
    if key in EV_EXPECTED_KEYS:
        return "ev_expected"
    if key in AIRCO_EXPECTED_KEYS:
        return "airco_expected"
    if key == SENSOR_NG_DESTINATION_EXPLANATION:
        return "destination"
    return None


def classify_empty(coordinator: Any, key: str, reason_code: str | None) -> str:
    """Return ``expected_empty`` or ``fault`` for an empty sensor; never raises."""
    try:
        group = _empty_group(key)
        if group is None or not reason_code:
            return CLASS_FAULT
        if reason_code in EXPECTED_EMPTY_REASONS[group]:
            return CLASS_EXPECTED_EMPTY
        if group == "ev_plan" and reason_code == REASON_NOT_PLANNED:
            from .ems_runner import ev_options

            stage = ev_options(coordinator).get(
                CONF_EV_CONTROL_STAGE, DEFAULT_EV_CONTROL_STAGE
            )
            if ev_not_connected(coordinator) or stage == EV_CONTROL_STAGE_SHADOW:
                return CLASS_EXPECTED_EMPTY
    except Exception:
        return CLASS_FAULT
    return CLASS_FAULT


def _plan_sensor_reason(coordinator: Any, key: str) -> str:
    """``not_configured`` without the device, ``not_connected`` without a car."""
    from .const import CONF_BOILER_PLANNING_ENABLED, CONF_EV_CHARGER_ENTITY
    from .ems_bridge import entry_options

    options = entry_options(coordinator)
    if key == BOILER_PLAN_KEY:
        present = options.get(CONF_BOILER_PLANNING_ENABLED, False) is True
        if present:
            return _boiler_state_reason(coordinator, options)
    else:
        present = bool(
            getattr(coordinator, "ev_configured", False)
            or options.get(CONF_EV_CHARGER_ENTITY)
        )
    if not present:
        return REASON_NOT_CONFIGURED
    if key != BOILER_PLAN_KEY and ev_not_connected(coordinator):
        return REASON_NOT_CONNECTED
    if key != BOILER_PLAN_KEY and ev_no_data(coordinator):
        return REASON_CHARGER_NO_DATA
    return REASON_NOT_PLANNED


TREND_KEYS: dict[str, str] = {
    "forecast_error_trend_cop": "cop",
    "forecast_error_trend_load": "load",
    "forecast_error_trend_pv": "pv",
    "forecast_reliability": "load",
}
#: Same threshold as ``sensor.FORECAST_RELIABILITY_MIN_SAMPLES``; pinned by
#: ``test_reliability_threshold_matches_the_sensor_constant``.
_RELIABILITY_MIN_SAMPLES = 96


def _trend_samples(coordinator: Any, quantity: str) -> int:
    """Most scored intervals any trend window of ``quantity`` holds; 0 on error."""
    try:
        summary = coordinator.forecast_error_trend.summary(dt_util.now())
        per = summary.get("quantities", {}).get(quantity) or {}
        return max(
            (
                int((entry.get(name) or {}).get("n") or 0)
                for entry in per.values()
                for name in ("24h", "7d", "30d")
            ),
            default=0,
        )
    except Exception:
        return 0


def _reliability_trend_reason(coordinator: Any) -> str | None:
    """The reliability-only reason: no active predictor, or enough samples, no bias."""
    try:
        summary = coordinator.forecast_error_trend.summary(dt_util.now())
        per = summary.get("quantities", {}).get("load") or {}
        active = (summary.get("active") or {}).get("load")
        if active not in per and len(per) == 1:
            active = next(iter(per))
        if not per:
            return None
        if active not in per:
            return REASON_ACTIVE_PREDICTOR_MISSING
        for name in ("7d", "30d"):
            window = per[active].get(name) or {}
            if (
                window.get("bias_pct") is None
                and (window.get("n") or 0) >= _RELIABILITY_MIN_SAMPLES
            ):
                return REASON_TREND_BIAS_MISSING
    except Exception:
        return None
    return None


#: Fixed values of ``too_few_samples_reason`` (diagnostics only, no translation).
SAMPLES_NO_ISSUED_VALUE = "no_issued_value_stored"
SAMPLES_FEWER_THAN_MIN = "fewer_than_96_scored_quarters"
SAMPLES_ENOUGH = "enough_scored_quarters"


def too_few_samples_reason(coordinator: Any) -> tuple[int, str]:
    """``(scored quarters, reason)`` behind a ``too_few_samples`` load reliability."""
    samples = _trend_samples(coordinator, "load")
    if samples >= _RELIABILITY_MIN_SAMPLES:
        return samples, SAMPLES_ENOUGH
    if not getattr(coordinator, "_ems_issued_challenger", None) and samples == 0:
        return samples, SAMPLES_NO_ISSUED_VALUE
    return samples, SAMPLES_FEWER_THAN_MIN


def _trend_reason(coordinator: Any, key: str) -> str:
    """Why a trend or reliability sensor has no value, from the stored state."""
    quantity = TREND_KEYS[key]
    if key == "forecast_reliability":
        specific = _reliability_trend_reason(coordinator)
        if specific is not None:
            return specific
    samples = _trend_samples(coordinator, quantity)
    if samples > 0:
        if key == "forecast_reliability" and samples < _RELIABILITY_MIN_SAMPLES:
            return REASON_TOO_FEW_SAMPLES
        return REASON_LEARNING_IN_PROGRESS
    issued = "_ems_issued_pv" if quantity == "pv" else "_ems_issued_challenger"
    if not getattr(coordinator, issued, None):
        if quantity == "pv":
            return REASON_NO_PV_FORECAST_ISSUED
        if getattr(coordinator, "_ems_comparison_disabled", False) is True:
            return REASON_COMPARISON_DISABLED
        return REASON_NO_CHALLENGER_FORECAST
    return REASON_NO_DAY_SCORED_YET


def _keys(code: str, *keys: str) -> dict[str, str]:
    return dict.fromkeys(keys, code)


#: Sensors that stay unknown (not unavailable) until the outage shadow decides.
OUTAGE_DECISION_KEYS = ("outage_shadow_decision", "outage_state", "outage_status")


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
    **_keys(REASON_NO_AIRCO_HISTORY, "expected_airco_today", "expected_airco_tomorrow"),
    **_keys(REASON_NO_SOC_SOURCE, "battery_soc"),
    **_keys(REASON_NO_USABLE_CAPACITY, "battery_usable_energy"),
    **_keys(REASON_NOT_CONFIGURED, "battery_owner"),
    **_keys(
        REASON_NO_DAY_DATA,
        "battery_grid_charged_today",
        "battery_pv_charged_today",
    ),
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
    **_keys(
        REASON_NOT_CONFIGURED,
        "outage_autonomy",
        "outage_mode",
        "outage_savings",
    ),
    **_keys(REASON_NO_DECISION_YET, *OUTAGE_DECISION_KEYS),
    **_keys(REASON_NO_HEALTH_CHECK_YET, "system_status"),
}


MINIMUM_SOC_FORECAST_KEY = "minimum_soc_forecast"


def _tariffs_updated_reason(coordinator: Any) -> dict[str, str] | None:
    """``no_period_applied`` only while nothing is applied or confirmed."""
    entry = getattr(coordinator, "entry", None)
    hass = getattr(coordinator, "hass", None)
    if entry is not None and hass is not None:
        if last_applied(hass, entry.entry_id):
            return None
        if has_confirmation(
            (getattr(entry, "options", None) or {}).get(CONF_USER_TERMS)
        ):
            return None
    return reason_payload(REASON_NO_PERIOD_APPLIED)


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
    if key in REALISED_SAVINGS_KEYS:
        reading = realised_savings(coordinator, key)
        return reason_payload(reading.reason) if reading.reason else None
    if key == NET_RETURN_AFTER_WEAR_KEY:
        reading = net_return_after_wear_reading(coordinator)
        return reason_payload(reading.reason) if reading.reason else None
    if key in PAYBACK_KEYS:
        reading = payback_reading(coordinator, key)
        return reason_payload(reading.reason) if reading.reason else None
    if key in EV_EXPECTED_KEYS:
        if ev_not_connected(coordinator):
            # The sensor asks the stored sessions first, so an empty value
            # without a car means there are too few of them.
            return reason_payload(REASON_TOO_FEW_SESSIONS)
        if ev_no_data(coordinator):
            return reason_payload(REASON_CHARGER_NO_DATA)
        return reason_payload(REASON_PATTERN_UNRELIABLE)
    if key == START_ADVICE_KEY:
        return reason_payload(_start_advice_reason(coordinator))
    if key == TARIFFS_UPDATED_KEY:
        return _tariffs_updated_reason(coordinator)
    if key == FALLBACK_REASON_KEY:
        if getattr(coordinator, "insight", None) is None:
            return reason_payload(REASON_NO_PLAN_YET)
        return reason_payload(REASON_PLAN_NOT_AVAILABLE)
    if key in EV_PLAN_KEYS or key == BOILER_PLAN_KEY:
        return reason_payload(_plan_sensor_reason(coordinator, key))
    if key == BOILER_LEGIONELLA_NEXT_KEY:
        return reason_payload(REASON_LEARNING_IN_PROGRESS)
    if key == MINIMUM_SOC_FORECAST_KEY:
        projection_fn = getattr(coordinator, "plan_projection", None)
        projection = (projection_fn() if callable(projection_fn) else None) or {}
        if projection.get(
            "reserve_floor_reason"
        ) == REASON_NOT_REACHED_WITHIN_HORIZON and not projection.get(
            "reserve_floor_reached_at"
        ):
            return reason_payload(REASON_NOT_REACHED_WITHIN_HORIZON)
        return reason_payload(DEFAULT_REASONS[key])
    if key in OUTAGE_DECISION_KEYS:
        options = getattr(getattr(coordinator, "entry", None), "options", None) or {}
        if not options.get(CONF_OUTAGE_ENABLED):
            return reason_payload(REASON_OUTAGE_DISABLED)
        return reason_payload(REASON_NO_DECISION_YET)
    if key in TREND_KEYS:
        return reason_payload(_trend_reason(coordinator, key))
    if key in DEFAULT_REASONS:
        return reason_payload(DEFAULT_REASONS[key])
    if key not in PRICE_KEYS:
        return None
    return reason_payload(price_unavailable_reason(coordinator) or REASON_NO_PRICE_DATA)


def measured_sealed_days(coordinator: Any) -> tuple[Any, ...] | None:
    """Sealed days of the measured net-return ledger; ``None`` without one.

    Never the LP plan: the accumulator is fed from the metered flows alone.
    """
    try:
        accumulator = coordinator.ems_shadow.net_return
        return tuple(accumulator.sealed_days())
    except Exception:
        return None


def _no_sealed_day_reason(coordinator: Any) -> str:
    """Why no day is sealed: no SoC source, first day running, or no finalised day.

    With learned history the book is simply waiting for its first sealed day
    (sealed at the first refresh after local midnight): ``sealing_pending``,
    the same code the LP ledger and net-return sensors use. Callers reach this
    only when no day is sealed. ``first_day_in_progress`` stays for a genuine
    first day without learned history.
    """
    accumulator = coordinator.ems_shadow.net_return
    if getattr(accumulator, "no_soc_source", False) is True:
        return REASON_NO_SOC_SOURCE
    if learned_history_exists(coordinator):
        return REASON_SEALING_PENDING
    try:
        if accumulator.snapshot_fields().get("net_today") is not None:
            return REASON_FIRST_DAY_IN_PROGRESS
    except Exception:
        pass
    return REASON_NO_DAY_DATA


def _payback_empty_reason(coordinator: Any) -> str:
    """Reason for a payback without a sealed day (shared with the savings sensors)."""
    return _no_sealed_day_reason(coordinator)


def _summed_net(days: tuple[Any, ...]) -> NetReturn:
    # A day sealed without a price has no stored-value term: it adds its cash
    # and wear only (``realized_eur``), never an invented SoC value.
    return NetReturn(
        math.fsum(d.import_saving_eur for d in days),
        math.fsum(d.export_gain_eur for d in days),
        math.fsum(d.wear_eur for d in days),
        math.fsum(d.soc_adjust_eur or 0.0 for d in days),
        math.fsum(d.realized_eur if d.total_eur is None else d.total_eur for d in days),
    )


def net_return_after_wear_reading(coordinator: Any) -> Reading:
    """Import saving plus export gain plus wear (stored negative) over sealed days.

    Wear is included even when zero; conversion losses are already inside the
    realised grid flows. It never reads a plan.
    """
    days = measured_sealed_days(coordinator)
    if days is None:
        return reading(
            "net_return_after_wear",
            Kind.REALISED,
            None,
            "EUR",
            reason=REASON_NO_LEDGER_YET,
        )
    if not days:
        return reading(
            "net_return_after_wear",
            Kind.REALISED,
            None,
            "EUR",
            reason=_no_sealed_day_reason(coordinator),
        )
    return net_return_after_wear(
        _summed_net(days), period=f"{days[0].date}/{days[-1].date}"
    )


SIX_FIGURE_NAMES: tuple[str, ...] = (
    "bill_saving_eur",
    "wear_cost_eur",
    "net_return_eur",
    "solar_benefit_eur",
    "battery_benefit_eur",
    "ems_extra_eur",
    "feed_in_revenue_eur",
    "battery_loss_eur",
)
SIX_FIGURE_SCOPES: tuple[str, ...] = (
    "day",
    "month",
    "year",
    "yesterday",
    "last_month",
    "last_year",
    "lifetime",
)
#: The running day has no read-only source: finance rows hold sealed days only.
SIX_FIGURE_TODAY_REASON = (
    "today is not sealed yet: finance rows hold sealed days only, no value is guessed"
)


#: Regimes in calendar order (oldest first); an unknown regime sorts last.
_SIX_FIGURE_REGIME_ORDER = ("netting_2026", "post_netting_2027")


def _scope_regime(six: dict[str, Any], scope: str) -> str | None:
    """Regime whose block fills the unprefixed keys of ``scope``.

    The only regime of the scope's own ``by_regime``; with several (lifetime
    across the year boundary) the latest in calendar order.
    """
    regimes = list((six.get(scope) or {}).get("by_regime") or {})
    if not regimes:
        return None
    return max(
        regimes,
        key=lambda r: (
            _SIX_FIGURE_REGIME_ORDER.index(r)
            if r in _SIX_FIGURE_REGIME_ORDER
            else len(_SIX_FIGURE_REGIME_ORDER),
            r,
        ),
    )


def _sum_regime_blocks(blocks: list[dict[str, Any]]) -> dict[str, Any]:
    """One block holding the sum over ``blocks`` (the regimes of a scope).

    A figure is summed only when every regime block holds a value for it;
    otherwise it is ``None`` with the reason of the first regime that lacks it,
    never a partial sum presented as complete. ``days_used`` and ``days`` are
    summed. A single block is returned unchanged.
    """
    if len(blocks) == 1:
        return blocks[0]
    days = [b.get("days") for b in blocks]
    out: dict[str, Any] = {
        "days": (
            sum(d for d in days if isinstance(d, (int, float)))
            if all(isinstance(d, (int, float)) for d in days)
            else None
        )
    }
    for name in SIX_FIGURE_NAMES:
        figs = [b.get(name) for b in blocks]
        if not all(isinstance(f, dict) for f in figs):
            continue
        used = [f.get("days_used") for f in figs]
        firsts = [f["missing_first"] for f in figs if f.get("missing_first")]
        lasts = [f["missing_last"] for f in figs if f.get("missing_last")]
        summed: dict[str, Any] = {
            "unit": figs[0].get("unit"),
            "days_used": (
                sum(used) if all(isinstance(u, (int, float)) for u in used) else None
            ),
            "missing_first": min(firsts) if firsts else None,
            "missing_last": max(lasts) if lasts else None,
        }
        values = [f.get("value") for f in figs]
        if all(isinstance(v, (int, float)) for v in values):
            summed["value"] = sum(values)
        else:
            lacking = next(f for f in figs if f.get("value") is None)
            summed["value"] = None
            summed["reason"] = lacking.get("reason") or "no value"
        if name == "battery_loss_eur":
            summed["partial"] = any(f.get("partial") for f in figs)
            summed["basis"] = figs[0].get("basis")
            comps: dict[str, Any] = {}
            for comp, info in (figs[0].get("components") or {}).items():
                vals = [((f.get("components") or {}).get(comp) or {}) for f in figs]
                cvals = [v.get("value") for v in vals]
                comps[comp] = {
                    "position": info.get("position"),
                    "value": (
                        sum(cvals)
                        if all(isinstance(v, (int, float)) for v in cvals)
                        else None
                    ),
                }
            summed["components"] = comps
        out[name] = summed
    return out


def _scope_block(six: dict[str, Any], scope: str) -> dict[str, Any]:
    """Block that fills the unprefixed keys of ``scope``.

    Lifetime is the sum over all its regimes (2026 + 2027); every other scope
    takes the block of its own regime (``_scope_regime``), never a sum.
    """
    by_regime = (six.get(scope) or {}).get("by_regime") or {}
    if scope == "lifetime" and by_regime:
        return _sum_regime_blocks([b or {} for b in by_regime.values()])
    return by_regime.get(_scope_regime(six, scope)) or {}


#: Suffixes of the six-figure attribute families kept out of the recorder (see
#: ``unrecorded_six_figure_attributes``).
_UNRECORDED_FIGURE_SUFFIXES: tuple[str, ...] = (
    "_reason",
    "_missing_first",
    "_missing_last",
)


def unrecorded_six_figure_attributes() -> frozenset[str]:
    """Names of the bulky six-figure attributes that stay live-only.

    Home Assistant matches exact attribute names, so they are generated from
    the scopes, figures and regimes. Measured on a full fixture (sealed days
    in all scopes, two regimes, three figures without a value): 36183 bytes in
    total; per-regime ``_reason`` 8135, ``_reason`` 4735, per-regime
    ``_reason_code`` 3571, ``_missing_first`` 2946, ``_missing_last`` 2890,
    the rest (values, ``_days_used``, ``_reason_code``) about 12 kB. The five
    largest families are dropped (the smallest largest-first set under the
    16384-byte limit): about 13.9 kB stay recorded. Figure values,
    ``_days_used`` and the scope-level ``_reason_code`` stay recorded.
    """
    names: set[str] = {"lifetime_first_day_reason"}
    for name in SIX_FIGURE_NAMES:
        for scope in (*SIX_FIGURE_SCOPES, "today"):
            names.add(f"{scope}_{name}_reason")
        for scope in SIX_FIGURE_SCOPES:
            for suffix in _UNRECORDED_FIGURE_SUFFIXES:
                names.add(f"{scope}_{name}{suffix}")
            for regime in _SIX_FIGURE_REGIME_ORDER:
                names.add(f"{scope}_{regime}_{name}_reason")
                names.add(f"{scope}_{regime}_{name}_reason_code")
    return frozenset(names)


def flat_six_figures(
    six: dict[str, Any], provisional: Mapping[str, Any] | None = None
) -> dict[str, Any]:
    """Flatten ``six_figures`` output to ``<scope>_<figure>`` attributes.

    The unprefixed keys of each scope take the block of that scope's own regime
    (``<scope>_regime``, see ``_scope_regime``), so a period that lies in an
    older regime (``last_year`` on 1-1) keeps its value. ``lifetime_<figure>``
    is the exception: it sums all regimes of the lifetime scope (None with a
    reason when one regime lacks the figure). ``six_figures_regime``
    stays the regime of the first scope that holds a sealed day. Each scope
    also publishes every regime it covers under ``<scope>_<regime>_<figure>``
    and lists them in ``<scope>_regimes``.
    ``<scope>_<figure>_days_used`` is the number of sealed days the figure
    summed, ``<scope>_days_total`` the sealed days of the scope's own regime
    block and ``lifetime_first_day`` the first sealed day with data.
    ``<scope>_<figure>_missing_first`` and ``..._missing_last`` are the first and
    last ISO day the figure left out (``None`` when no day is left out).
    A figure without a value gets a sibling ``<scope>_<figure>_reason`` and a
    closed ``..._reason_code`` next to it (same condition).
    ``cells`` lists one flat row per scope and figure (value, source, kind and
    reason code, see ``ems.insight.finance_cells``). It is for tests and tools
    only: the sensor does not publish it as a state attribute (entity contract,
    at most 8 items per array attribute; the 64 rows would bloat the recorder).
    ``provisional`` (running-day values, see ``provisional_today``) fills
    ``today_<figure>`` with kind ``provisional`` whenever it is reliable, judged
    by the regime of today itself (``today_regime``), not by the published
    regime of the sealed periods (on 1-1 yesterday is sealed in 2026 while today
    runs in 2027); without a reliable value ``today_*`` stays empty with a
    reason. Today is never summed into a period.
    """
    regimes: dict[str, Any] = {}
    for first in ("day", "yesterday", "month", *SIX_FIGURE_SCOPES):
        regimes = (six.get(first) or {}).get("by_regime") or {}
        if regimes:
            break
    regime = next(iter(regimes), None)
    attrs: dict[str, Any] = {"six_figures_regime": regime}
    for scope in SIX_FIGURE_SCOPES:
        scope_regime = _scope_regime(six, scope)
        attrs[f"{scope}_regime"] = scope_regime
        block = _scope_block(six, scope)
        scope_reason = (six.get(scope) or {}).get("reason") or (
            "no sealed day of the current regime in this period"
        )
        attrs[f"{scope}_days_total"] = block.get("days")
        for name in SIX_FIGURE_NAMES:
            figure = block.get(name)
            key = f"{scope}_{name}"
            attrs[f"{key}_days_used"] = (
                figure.get("days_used") if isinstance(figure, dict) else None
            )
            for edge in ("first", "last"):
                attrs[f"{key}_missing_{edge}"] = (
                    figure.get(f"missing_{edge}") if isinstance(figure, dict) else None
                )
            if not isinstance(figure, dict):
                attrs[key] = None
                attrs[f"{key}_reason"] = scope_reason
                attrs[f"{key}_reason_code"] = reason_code(
                    scope_reason, name, SIX_FIGURE_NAMES, scope_level=True
                )
                continue
            attrs[key] = figure.get("value")
            if name == "battery_loss_eur":
                attrs[f"{key}_partial"] = figure.get("partial")
                attrs[f"{key}_basis"] = figure.get("basis")
                for comp, info in (figure.get("components") or {}).items():
                    attrs[f"{scope}_{comp}_{info.get('position')}"] = info.get("value")
            if figure.get("value") is None:
                fig_reason = figure.get("reason") or "no value"
                attrs[f"{key}_reason"] = fig_reason
                attrs[f"{key}_reason_code"] = reason_code(
                    fig_reason, name, SIX_FIGURE_NAMES, scope_level=False
                )
    lifetime = six.get("lifetime") or {}
    attrs["lifetime_first_day"] = lifetime.get("from")
    if attrs["lifetime_first_day"] is None:
        first_reason = lifetime.get("reason") or "no sealed day yet"
        attrs["lifetime_first_day_reason"] = first_reason
        attrs["lifetime_first_day_reason_code"] = reason_code(
            first_reason, "lifetime_first_day", SIX_FIGURE_NAMES, scope_level=True
        )
    for scope in SIX_FIGURE_SCOPES:
        # Per-regime values of the period: realised and theoretical regimes are
        # kept apart and never summed into one cross-regime total.
        scope_regimes = (six.get(scope) or {}).get("by_regime") or {}
        attrs[f"{scope}_regimes"] = sorted(scope_regimes)
        for reg, reg_block in sorted(scope_regimes.items()):
            for name in SIX_FIGURE_NAMES:
                figure = (reg_block or {}).get(name)
                key = f"{scope}_{reg}_{name}"
                value = figure.get("value") if isinstance(figure, dict) else None
                attrs[key] = value
                if value is None:
                    reg_reason = (
                        figure.get("reason") if isinstance(figure, dict) else None
                    ) or "no value"
                    attrs[f"{key}_reason"] = reg_reason
                    attrs[f"{key}_reason_code"] = reason_code(
                        reg_reason, name, SIX_FIGURE_NAMES, scope_level=False
                    )
    usable = usable_today(provisional, regime)
    today_values = (usable or {}).get("values") or {}
    for name in SIX_FIGURE_NAMES:
        value = today_values.get(name)
        attrs[f"today_{name}"] = value
        if value is None:
            attrs[f"today_{name}_reason"] = SIX_FIGURE_TODAY_REASON
            attrs[f"today_{name}_reason_code"] = REASON_NOT_SEALED_YET
    if usable is not None:
        attrs["today_kind"] = "provisional"
        attrs["today_regime"] = usable.get("regime")
        attrs["today_incomplete_minutes"] = usable.get("incomplete_minutes")
    life_block = _scope_block(six, "lifetime")
    cell_six = {**six, "lifetime": {**lifetime, "by_regime": {regime: life_block}}}
    attrs["cells"] = build_cells(
        cell_six, regime, SIX_FIGURE_SCOPES, SIX_FIGURE_NAMES, provisional
    )
    return attrs


def six_figures_attributes(coordinator: Any) -> dict[str, Any]:
    """Flat six-figure attributes from the stored finance day rows (read-only)."""
    from .ems.insight.day_history import decode_row
    from .ems.insight.six_figures import six_figures
    from .ems_runtime.missed import regime_of

    rows: list[Any] = []
    store = getattr(coordinator, "finance_day_store", None)
    if store is not None:
        try:
            rows = store.rows()
        except Exception:
            rows = []
    decoded = [d for d in map(decode_row, rows) if d is not None]
    today = dt_util.now().date()
    try:
        provisional = provisional_today(
            getattr(coordinator, "insight", None),
            getattr(coordinator.ems_shadow.net_return, "no_soc_source", False),
            today,
            regime_of(today),
            dt_util.get_default_time_zone(),
        )
    except Exception:
        provisional = None
    return flat_six_figures(
        six_figures(
            decoded,
            regime_of,
            today=today,
            overlay=getattr(coordinator, "correction_overlay", None),
        ),
        provisional,
    )


def _config_number(coordinator: Any, name: str) -> float | None:
    value = getattr(getattr(coordinator, "config", None), name, None)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if math.isfinite(value) else None


def battery_investment_unknown_reason(coordinator: Any) -> str | None:
    """Reason code when the battery amount must be read as unknown, else ``None``.

    Only with the default-off option ``battery_investment_require_configured`` and
    no owner amount. An owner value of 0 is a set value. The planner and the wear
    derivation never read this; they keep ``resolve_battery_investment``.
    """
    config = getattr(coordinator, "config", None)
    if getattr(config, "battery_investment_require_configured", False) is not True:
        return None
    if _config_number(coordinator, "battery_investment_eur") is not None:
        return None
    return REASON_BATTERY_INVESTMENT_NOT_CONFIGURED


def device_investments(coordinator: Any) -> dict[str, float | None]:
    """Invested amount per device; the battery's is net of subsidy and credit.

    ``None`` means unknown, never zero.
    """
    amounts = {
        device: _config_number(coordinator, name)
        for device, name in _INVESTMENT_FIELDS.items()
    }
    if battery_investment_unknown_reason(coordinator) is not None:
        amounts["battery"] = None
        return amounts
    gross, subsidy = resolve_battery_investment(
        amounts["battery"], _config_number(coordinator, "battery_subsidy_eur")
    )
    credit = _config_number(coordinator, "other_one_time_credit_eur") or 0.0
    amounts["battery"] = gross - subsidy - credit
    return amounts


def _investment_date(coordinator: Any, device: str) -> date | None:
    """Purchase date; only the battery has one configured."""
    if device != "battery":
        return None
    raw = getattr(getattr(coordinator, "config", None), "battery_investment_date", None)
    try:
        return date.fromisoformat(raw) if isinstance(raw, str) else None
    except ValueError:
        return None


#: Realised-benefit sources per device: ``source(coordinator)`` returns the
#: sealed per-day saving (tuples with ``date``, ``realized_eur``, ``complete``)
#: or None when nothing is available. The battery and the panels have one; the
#: boiler source plugs in here (shadow: reporting only, no plan effect).
_REALISED_DAY_SOURCES: dict[str, Callable[[Any], tuple[Any, ...] | None]] = {
    "battery": lambda coordinator: battery_sealed_days(coordinator),
    "pv": lambda coordinator: pv_sealed_days(coordinator),
}


def finance_row_sealed_days(coordinator: Any) -> tuple[Any, ...] | None:
    """Battery days rebuilt from the closed finance day rows; ``None`` without any.

    Only rows with every required money field and the net result, cash saving,
    wear and stored value count. The row's cash saving sits in the import leg,
    its wear is stored negative and its stored value is the SoC term, so the
    day total is the row's ``net_result_eur``. Reporting only.
    """
    from .ems.insight.day_history import decode_row

    store = getattr(coordinator, "finance_day_store", None)
    if store is None:
        return None
    try:
        rows = list(store.rows())
    except Exception:
        return None
    by_date: dict[str, SealedDay] = {}
    for raw in rows:
        row = decode_row(raw)
        if (
            row is None
            or not row.complete
            or row.net_result_eur is None
            or row.cash_saving_eur is None
            or row.wear_eur is None
            or row.stored_value_eur is None
        ):
            continue
        by_date[row.date] = SealedDay(
            row.date,
            row.cash_saving_eur,
            0.0,
            -abs(row.wear_eur),
            row.stored_value_eur,
            row.net_result_eur,
            0,
            0.0,
            True,
        )
    return tuple(by_date[k] for k in sorted(by_date)) or None


def battery_sealed_days(coordinator: Any) -> tuple[Any, ...] | None:
    """Battery days for the payback: the net-return ledger, else the finance rows.

    The fallback applies only when the ledger returns no days (for example after
    a restart without a net-return document). Display only, never read by a plan.
    """
    days = measured_sealed_days(coordinator)
    if days:
        return days
    return finance_row_sealed_days(coordinator) or days


def pv_sealed_days(coordinator: Any) -> tuple[Any, ...] | None:
    """Sealed per-day saving of the panels, from the stored finance day rows.

    Per day: self-consumed PV kWh at the import price plus exported kWh at the
    export price, priced per quarter with the integration's own prices. The
    stored rows carry it as the cash of the whole load without panels and
    battery (``cost_no_solar_no_battery_eur``) minus the cash of the same load
    with the panels and no battery (``cost_without_battery_eur``); the two
    differ by exactly those two terms. Only a day with a measured PV meter
    (``pv_kwh``) and both costs counts; nothing is estimated. ``None`` when no
    day qualifies. Reporting only, never read by the plan.
    """
    from .ems.insight.day_history import decode_row

    store = getattr(coordinator, "finance_day_store", None)
    if store is None:
        return None
    try:
        rows = store.rows()
    except Exception:
        return None
    days: list[SealedDay] = []
    for raw in rows:
        row = decode_row(raw)
        if (
            row is None
            or row.pv_kwh is None
            or row.cost_no_solar_no_battery_eur is None
            or row.cost_without_battery_eur is None
        ):
            continue
        saving = row.cost_no_solar_no_battery_eur - row.cost_without_battery_eur
        # The two terms are not stored apart: the whole saving sits in the
        # import leg; wear and stored value are zero (no battery involved).
        days.append(SealedDay(row.date, saving, 0.0, 0.0, 0.0, saving, 0, 0.0, True))
    return tuple(days) or None


def device_realised_days(coordinator: Any, device: str) -> tuple[Any, ...] | None:
    """Sealed per-day realised saving of a device, or None without a source."""
    source = _REALISED_DAY_SOURCES.get(device)
    return source(coordinator) if source is not None else None


def measured_return_devices() -> frozenset[str]:
    """Devices that have a realised-benefit source."""
    return frozenset(_REALISED_DAY_SOURCES)


def _device_returns(
    coordinator: Any, today: date
) -> tuple[dict[str, DeviceReturn], int, str | None]:
    """DeviceReturn of every device with a known investment and a measured return."""
    days_by_device = {
        device: device_realised_days(coordinator, device)
        for device in sorted(measured_return_devices())
    }
    available = {d: v for d, v in days_by_device.items() if v is not None}
    if not available:
        return {}, 0, REASON_NO_LEDGER_YET
    if not any(available.values()):
        return {}, 0, _payback_empty_reason(coordinator)
    sealed = max(len(v) for v in available.values())
    investments = device_investments(coordinator)
    result: dict[str, DeviceReturn] = {}
    for device, days in available.items():
        if not days or not _known_investment(investments.get(device)):
            continue
        invested_on = _investment_date(coordinator, device)
        # The ledger counts from the investment date when one is configured.
        counted = tuple(
            d for d in days if invested_on is None or d.date >= invested_on.isoformat()
        )
        window = [d for d in counted if day_counts_for_payback(d)][
            -ROI_TRAILING_LONG_DAYS:
        ]
        mean = payback_window_mean(window)
        result[device] = device_return(
            device,
            _summed_net(counted),
            period_days=float(max(len(counted), 1)),
            investment_eur=investments[device],
            invested_on=invested_on,
            as_of=today,
            device_class=device,
            period=f"{counted[0].date}/{counted[-1].date}" if counted else None,
            trailing_mean_eur_per_day=mean,
            sample_days=len(window),
            window_dates=tuple(date.fromisoformat(d.date) for d in window),
        )
    return result, sealed, None


def _known_investment(amount: float | None) -> bool:
    return amount is not None and amount > 0


def _years(days_reading: Reading) -> Reading:
    """The same payback in years (a unit change, not a second calculation)."""
    value = None if days_reading.value is None else days_reading.value / DAYS_PER_YEAR
    return reading(
        "payback_time",
        Kind.REALISED,
        value,
        "y",
        period=days_reading.period,
        reason=days_reading.reason,
        basis=days_reading.basis,
    )


def payback_reading(coordinator: Any, key: str, today: date | None = None) -> Reading:
    """Expected payback in years, per device or in total (kind realised).

    A number only with a known investment, a purchase date and a positive
    running net-return rate over the sealed days; otherwise a catalogue reason,
    never a guess. A device without a registered realised source (boiler, heat
    pump) has an amount but nothing to recover it with: ``no_realised_source``.
    A device with a source but no metered days keeps ``no_realised_benefit``.
    The total counts only devices with a known amount and a measured return.
    """
    today = today or dt_util.now().date()
    investments = device_investments(coordinator)
    device = next((d for d, k in PAYBACK_DEVICE_KEYS.items() if k == key), None)
    battery_unknown = battery_investment_unknown_reason(coordinator)
    if device is not None and not _known_investment(investments.get(device)):
        if device == "battery" and battery_unknown is not None:
            return _years_none(battery_unknown)
        return _years_none(REASON_NO_INVESTMENT)
    if device is not None and device not in measured_return_devices():
        return _years_none(REASON_NO_REALISED_SOURCE)
    counted = [
        d for d in measured_return_devices() if _known_investment(investments[d])
    ]
    if device is None and not counted:
        return _years_none(battery_unknown or REASON_NO_INVESTMENT)
    returns, sealed, empty_reason = _device_returns(coordinator, today)
    if empty_reason is not None:
        return _years_none(empty_reason)
    if device is not None:
        one = returns.get(device)
        if one is None:
            return _years_none(REASON_NO_REALISED_BENEFIT)
        return _years(one.payback_days)
    summary = summarize(
        returns.values(),
        {d: investments[d] for d in returns},
        period_days=float(sealed),
    )
    return _years(summary.total.payback_days)


def _years_none(reason: str) -> Reading:
    return reading("payback_time", Kind.REALISED, None, "y", reason=reason)


def payback_attributes(
    coordinator: Any, key: str, today: date | None = None
) -> dict[str, Any]:
    """Residual value with its provenance, basis and (for the total) the devices."""
    today = today or dt_util.now().date()
    investments = device_investments(coordinator)
    returns, sealed, _reason = _device_returns(coordinator, today)
    device = next((d for d, k in PAYBACK_DEVICE_KEYS.items() if k == key), None)
    if device is None:
        included = sorted(returns)
        total_investment = (
            math.fsum(investments[d] or 0.0 for d in returns) if returns else None
        )
        total_attributes = {
            "devices_included": included,
            "basis": "net_return_after_wear",
            "devices_without_investment": sorted(
                d for d, a in investments.items() if not _known_investment(a)
            ),
            "devices_without_measured_return": sorted(
                d
                for d, a in investments.items()
                if _known_investment(a)
                and (
                    d not in measured_return_devices()
                    or not device_realised_days(coordinator, d)
                )
            ),
            "residual_value_eur": _total_residual(returns, investments, sealed),
            "investment_eur": total_investment,
            **_realised_roi_attributes(
                total_investment,
                math.fsum(r.cumulative_net_eur or 0.0 for r in returns.values())
                if returns
                and all(r.cumulative_net_eur is not None for r in returns.values())
                else None,
                sealed,
                REASON_NO_INVESTMENT,
            ),
            "recovered_pct": _total_recovered_pct(returns, investments, sealed),
            **_provenance(returns.values()),
            "sealed_days": sealed,
            **_forecast_roi_attributes(
                total_investment,
                math.fsum(r.cumulative_net_eur or 0.0 for r in returns.values())
                if returns
                and all(r.cumulative_net_eur is not None for r in returns.values())
                else None,
                math.fsum(r.trailing_mean_eur_per_day or 0.0 for r in returns.values())
                if returns
                and all(
                    r.trailing_mean_eur_per_day is not None for r in returns.values()
                )
                else None,
                min((r.sample_days for r in returns.values()), default=0),
                REASON_INSUFFICIENT_HISTORY,
            ),
            **_seasonal_attributes(
                summarize(
                    returns.values(),
                    {d: investments[d] for d in returns},
                    period_days=float(max(sealed, 1)),
                ).total
                if returns
                else None,
                math.fsum(investments[d] or 0.0 for d in returns)
                if returns and all(_known_investment(investments[d]) for d in returns)
                else None,
            ),
        }
        _add_history_status(
            total_attributes,
            payback_reading(coordinator, key, today),
            min((r.sample_days for r in returns.values()), default=0),
        )
        return total_attributes
    one = returns.get(device)
    residual = one.residual_value if one is not None else None
    payback = one.payback_days if one is not None else None
    attributes: dict[str, Any] = {
        "investment_eur": investments.get(device),
        "residual_value_eur": None if residual is None else residual.value,
        **_provenance([one] if one is not None else []),
        "recovered": _recovered(payback),
        "recovered_pct": _recovered_pct(
            one.cumulative_net_eur if one is not None else None,
            investments.get(device),
        ),
        "sealed_days": sealed,
        **_seasonal_attributes(one, investments.get(device)),
    }
    attributes.update(
        _realised_roi_attributes(
            investments.get(device) if one is not None else None,
            one.cumulative_net_eur if one is not None else None,
            _counted_complete_days(coordinator, device) if one is not None else 0,
            REASON_NO_REALISED_SOURCE
            if device not in measured_return_devices()
            and _known_investment(investments.get(device))
            else (
                battery_investment_unknown_reason(coordinator)
                if device == "battery"
                else None
            )
            or REASON_NO_INVESTMENT,
        )
    )
    attributes.update(
        _forecast_roi_attributes(
            investments.get(device),
            one.cumulative_net_eur if one is not None else None,
            one.trailing_mean_eur_per_day if one is not None else None,
            one.sample_days if one is not None else 0,
            REASON_NO_REALISED_SOURCE
            if device not in measured_return_devices()
            else REASON_INSUFFICIENT_HISTORY,
        )
    )
    if payback is not None and payback.reason == REASON_INSUFFICIENT_HISTORY:
        # The count the threshold compares (complete days in the trailing
        # window), not ``sealed_days``; progress towards the minimum.
        attributes["sample_days"] = one.sample_days
        attributes["needed_days"] = ROI_MIN_SAMPLE_DAYS
        attributes["complete_days"] = _counted_complete_days(coordinator, device)
        attributes["incomplete_day_details"] = _incomplete_day_details(
            coordinator, device
        )
    _add_history_status(
        attributes,
        payback,
        one.sample_days if one is not None else 0,
    )
    return attributes


def _add_history_status(
    attributes: dict[str, Any], payback: Reading | None, days_collected: int
) -> None:
    """Say ``insufficient_history`` with the day counts while the state is None.

    The state stays ``None`` (a numeric sensor with a unit cannot hold text).
    Also set when only the seasonal payback lacks history. Display only.
    """
    if payback is not None and payback.value is not None:
        return
    if (
        getattr(payback, "reason", None) == REASON_INSUFFICIENT_HISTORY
        or attributes.get("payback_seasonal_reason") == REASON_INSUFFICIENT_HISTORY
    ):
        attributes["history_status"] = REASON_INSUFFICIENT_HISTORY
        attributes["history_days_collected"] = days_collected
        attributes["history_days_needed"] = ROI_MIN_SAMPLE_DAYS


def payback_day_coverage(day: Any) -> float:
    """Share of the day's minutes that were measured (1.0 for a complete day)."""
    if day.complete:
        return 1.0
    missing = float(day.incomplete_minutes)
    return min(1.0, max(0.0, 1.0 - missing / PAYBACK_DAY_MINUTES))


def day_counts_for_payback(day: Any) -> bool:
    """A sealed day counts when coverage is at least 95% and nothing was unpriced.

    Serves every device's days. Shared by the payback window, the counted-days
    count and the diagnostics block so they always agree.
    """
    if day.complete:
        return True
    reasons = getattr(day, "incomplete_reasons", None) or {}
    if reasons.get("unpriced_quarter", 0.0) > 0:
        return False
    return payback_day_coverage(day) >= PAYBACK_MIN_DAY_COVERAGE - 1e-9


def payback_window_mean(window: Iterable[Any]) -> float | None:
    """Mean EUR per measured day: sum of ``realized_eur`` / sum of coverage.

    No fill-in of the missing minutes; a 96% day weighs 0.96 of a day.
    """
    days = list(window)
    weight = math.fsum(payback_day_coverage(d) for d in days)
    if not days or weight <= 0:
        return None
    return math.fsum(d.realized_eur for d in days) / weight


def payback_day_reasons(day: Any) -> dict[str, float]:
    """Minutes per cause of an incomplete day; ``{}`` for a complete day.

    Shared by the diagnostics payback window and the payback sensor attributes.
    Minutes without a stored cause (or a day sealed before causes were stored)
    count as ``unattributed``.
    """
    if day.complete:
        return {}
    total = float(day.incomplete_minutes)
    recorded = dict(getattr(day, "incomplete_reasons", None) or {})
    rest = total - math.fsum(recorded.values())
    if rest > 1e-6 or not recorded:
        recorded["unattributed"] = max(rest, 0.0) if recorded else total
    return recorded


#: Cap of ``incomplete_day_details`` (recorder attribute size).
INCOMPLETE_DAY_DETAILS_MAX = 31


def _incomplete_day_details(coordinator: Any, device: str) -> list[dict[str, Any]]:
    """The last sealed days with missing minutes and their main cause (display only).

    Same purchase-date filter as ``_counted_complete_days``. ``counts_for_payback``
    comes from ``day_counts_for_payback`` (a day with at least 95% coverage counts).
    """
    invested_on = _investment_date(coordinator, device)
    listed = [
        d
        for d in device_realised_days(coordinator, device) or ()
        if d.incomplete_minutes > 0
        and (invested_on is None or d.date >= invested_on.isoformat())
    ]
    details: list[dict[str, Any]] = []
    for d in listed[-INCOMPLETE_DAY_DETAILS_MAX:]:
        reasons = payback_day_reasons(d) or {"unattributed": 0.0}
        details.append(
            {
                "date": d.date,
                "incomplete_minutes": float(d.incomplete_minutes),
                "reason": max(reasons, key=lambda r: reasons[r]),
                "covered_share": round(payback_day_coverage(d), 4),
                "counts_for_payback": day_counts_for_payback(d),
            }
        )
    return details


def _counted_complete_days(coordinator: Any, device: str) -> int:
    """Days counting for payback on or after the purchase date.

    Capped at the trailing window (``ROI_TRAILING_LONG_DAYS``) like the sensor
    window and the diagnostics block, so it always equals ``sample_days``.
    """
    invested_on = _investment_date(coordinator, device)
    counted = sum(
        1
        for d in device_realised_days(coordinator, device) or ()
        if day_counts_for_payback(d)
        and (invested_on is None or d.date >= invested_on.isoformat())
    )
    return min(counted, ROI_TRAILING_LONG_DAYS)


def _realised_roi_attributes(
    investment: float | None,
    cumulative_net: float | None,
    counted_days: int,
    missing_reason: str,
) -> dict[str, Any]:
    """Realised net saving and annual return (shadow reporting, never read by the plan).

    Delegates to ``device_roi``; its realised block never reads the forecast.
    ``missing_reason`` is used when there is no measured return to report.
    """
    if investment is None or not _known_investment(investment):
        return {
            "realised_net_saving_eur": None,
            "annual_return_pct_realised": None,
            "annual_return_reason": missing_reason,
        }
    realised, _forecast = device_roi(investment, cumulative_net, counted_days, None, 0)
    return {
        "realised_net_saving_eur": realised.realised_net_saving_eur,
        "annual_return_pct_realised": None
        if realised.annual_return_pct is None
        else round(realised.annual_return_pct, 1),
        "annual_return_reason": realised.reason,
    }


def _forecast_roi_attributes(
    investment: float | None,
    cumulative_net: float | None,
    trailing_mean: float | None,
    sample_days: int,
    no_data_reason: str,
) -> dict[str, Any]:
    """The forecast group: five ``forecast_`` keys, never mixed with realised ones.

    Shadow reporting only (the executed plan never reads it). Delegates to the
    forecast block of ``device_roi``. ``no_data_reason`` applies when the
    investment is known but the device has no measured days to forecast from.
    """
    group: dict[str, Any] = {
        "forecast": True,
        "forecast_remaining_payback_years": None,
        "forecast_annual_return_pct": None,
        "forecast_basis": FORECAST_BASIS,
        "forecast_reason": REASON_NO_INVESTMENT,
    }
    if not _known_investment(investment):
        return group
    if trailing_mean is None and sample_days == 0:
        group["forecast_reason"] = no_data_reason
        return group
    _realised, forecast = device_roi(
        investment, cumulative_net, 0, trailing_mean, sample_days
    )
    group["forecast_remaining_payback_years"] = (
        None
        if forecast.remaining_payback_years is None
        else round(forecast.remaining_payback_years, 2)
    )
    group["forecast_annual_return_pct"] = (
        None
        if forecast.forecast_annual_return_pct is None
        else round(forecast.forecast_annual_return_pct, 1)
    )
    group["forecast_reason"] = forecast.reason
    return group


def _seasonal_attributes(
    one: DeviceReturn | None, investment: float | None
) -> dict[str, Any]:
    """``payback_seasonal_days`` (estimate, see ``returns.payback_seasonal``).

    Reporting only: no dispatch decision reads it. ``None`` plus a reason and a
    basis when fewer calendar months than required were observed.
    """
    if one is None:
        return {}
    seasonal = payback_seasonal(
        investment,
        one.cumulative_net_eur,
        one.trailing_mean_eur_per_day,
        one.sample_days,
        one.window_dates,
    )
    return {
        "payback_seasonal_days": seasonal.value,
        "payback_seasonal_reason": seasonal.reason,
        "payback_seasonal_basis": seasonal.basis,
    }


def _recovered(payback: Reading | None) -> bool | None:
    basis = None if payback is None else payback.basis
    return basis.get("recovered") if isinstance(basis, dict) else None


def _recovered_pct(
    cumulative_net: float | None, investment: float | None
) -> float | None:
    """Cumulative net return as a percentage of the net investment (not clamped)."""
    if cumulative_net is None or investment is None or investment <= 0:
        return None
    return round(cumulative_net / investment * 100.0, 2)


def _total_recovered_pct(
    returns: dict[str, DeviceReturn],
    investments: dict[str, float | None],
    sealed: int,
) -> float | None:
    if not returns or not sealed:
        return None
    if not all(_known_investment(investments[d]) for d in returns):
        return None
    summary = summarize(
        returns.values(),
        {d: investments[d] for d in returns},
        period_days=float(sealed),
    )
    return _recovered_pct(
        summary.total.cumulative_net_eur,
        math.fsum(investments[d] or 0.0 for d in returns),
    )


def _total_residual(
    returns: dict[str, DeviceReturn],
    investments: dict[str, float | None],
    sealed: int,
) -> float | None:
    if not returns or not sealed:
        return None
    summary = summarize(
        returns.values(),
        {d: investments[d] for d in returns},
        period_days=float(sealed),
    )
    return summary.total.residual_value.value


def _provenance(items: Any) -> dict[str, Any]:
    """Flat attributes: the depreciation rule and where its life comes from.

    ``provenance`` is the origin of the life (the documented default is an
    unconfirmed assumption, a user-entered life is ``user``).
    """
    for item in items:
        basis = item.residual_value.basis
        if isinstance(basis, dict) and "origin" in basis:
            origin = basis["origin"]
            return {
                "depreciation_rule": "straight_line",
                "life_years": basis.get("life_years"),
                "provenance": getattr(origin, "value", str(origin)),
            }
    return {
        "depreciation_rule": "straight_line",
        "life_years": None,
        "provenance": None,
    }


def _system_total_sum(days: Any) -> float:
    """Sum of ``total_eur`` (``realized_eur`` when it is None) over ``days``."""
    return math.fsum(
        d.realized_eur if d.total_eur is None else d.total_eur for d in days
    )


def _baseline_total_sum(days: Any) -> float:
    """Sum of the stored plain self-consumption total over ``days``."""
    return math.fsum(d.self_consumption_total_eur or 0.0 for d in days)


def _ledger_savings(coordinator: Any, key: str) -> Reading:
    """Realised savings in EUR over the sealed ledger days (kind realised).

    ``savings_vs_no_battery``: import saving plus export gain versus no battery
    and no smart boiler. ``savings_vs_self_consumption``: realised return after
    wear of the system minus that of plain self-consumption rebuilt from the
    same measured flows (``ems.insight.baseline``); only days that carry that
    baseline count, on both sides. Both go through ``returns.savings_vs_baseline``.
    Without a value there is a catalogue reason, never a zero. Never raises.
    """
    days = measured_sealed_days(coordinator)
    quantity = (
        "savings_vs_self_consumption"
        if key == SAVINGS_SELF_CONSUMPTION_KEY
        else "savings_vs_no_battery"
    )
    if days is None:
        return reading(
            quantity, Kind.REALISED, None, "EUR", reason=REASON_NO_LEDGER_YET
        )
    used = days
    if key == SAVINGS_SELF_CONSUMPTION_KEY:
        used = tuple(d for d in days if d.self_consumption_total_eur is not None)
    if not used:
        if days:
            code = REASON_NO_DAY_DATA
            if key == SAVINGS_SELF_CONSUMPTION_KEY:
                # Sealing sets the realised cash and the total together (both
                # None when the battery is not describable). A day with the
                # cash but no total is therefore a legacy day, written before
                # the total existed; a new sealed day fixes it.
                legacy = any(d.self_consumption_realized_eur is not None for d in days)
                code = (
                    REASON_LEGACY_BASELINE_PENDING
                    if legacy
                    else REASON_NO_SELF_CONSUMPTION_BASELINE
                )
        else:
            code = _no_sealed_day_reason(coordinator)
        return reading(quantity, Kind.REALISED, None, "EUR", reason=code)
    if key == SAVINGS_SELF_CONSUMPTION_KEY:
        # The one shared definition (also behind ``return_levels``): the stored
        # total minus the stored baseline total, over the days that carry it.
        saving = savings_vs_self_consumption(used)
        return savings_vs_baseline(
            NetReturn(0.0, 0.0, 0.0, 0.0, saving["eur"]),
            NetReturn(0.0, 0.0, 0.0, 0.0, 0.0),
            period=f"{saving['date_from']}/{saving['date_to']}",
        )
    net = NetReturn(
        math.fsum(d.import_saving_eur for d in used),
        math.fsum(d.export_gain_eur for d in used),
        math.fsum(d.wear_eur for d in used),
        math.fsum(d.soc_adjust_eur or 0.0 for d in used),
        _system_total_sum(used),
    )
    return savings_vs_baseline(net, period=f"{used[0].date}/{used[-1].date}")


def ledger_basis_saving(coordinator: Any) -> Reading:
    """Self-consumption saving over the sealed ledger days (the old sensor figure)."""
    return _ledger_savings(coordinator, SAVINGS_SELF_CONSUMPTION_KEY)


def finance_day_rows(coordinator: Any) -> list[Any] | None:
    """Decoded stored finance-day rows (retained window); ``None`` if unreadable."""
    from .ems.insight.day_history import decode_row

    store = getattr(coordinator, "finance_day_store", None)
    if store is None:
        return None
    try:
        rows = store.rows()[-FINANCE_DAY_RETENTION_DAYS:]
    except Exception:
        return None
    return [d for d in map(decode_row, rows) if d is not None]


def realised_savings(coordinator: Any, key: str) -> Reading:
    """Realised savings in EUR (kind realised); never raises, never a zero.

    ``savings_vs_no_battery``: import saving plus export gain.
    ``savings_vs_self_consumption``: ``ems.insight.self_consumption_saving.
    savings_vs_self_consumption`` over the sealed ledger days, the same figure
    ``return_levels`` shows for the same days.
    """
    return _ledger_savings(coordinator, key)


def sealed_wear_rate_range(days: Any) -> tuple[float | None, float | None]:
    """``(min, max)`` sealed wear rate over days that know it; else ``(None, None)``.

    ``None`` means unknown, never 0.
    """
    rates = [
        d.wear_rate_eur_per_dc_kwh
        for d in days
        if getattr(d, "wear_rate_eur_per_dc_kwh", None) is not None
    ]
    if not rates:
        return None, None
    return min(rates), max(rates)


def _applied_wear_rate_now(coordinator: Any) -> float | None:
    """The applied wear rate now: the same call as ``wear_cost.value``."""
    try:
        from .ems_bridge import WEAR_APPLY_RAISE, resolved_wear_dc

        return resolved_wear_dc(
            coordinator, apply_raise=WEAR_APPLY_RAISE
        ).eur_per_dc_kwh
    except Exception:
        return None


def _reconciliation_attributes(coordinator: Any) -> dict[str, Any]:
    """Last runtime reconciliation of the self-consumption saving, as attributes."""
    last = getattr(coordinator, "_savings_reconciliation", None)
    if not isinstance(last, dict):
        return {
            "reconciliation_status": "unavailable",
            "reconciliation_reason": "not checked yet",
            "reconciliation_excluded_dates": [],
            "reconciliation_excluded_count": 0,
        }
    excluded = [d for d in (last.get("excluded_dates") or ()) if isinstance(d, str)]
    return {
        "reconciliation_status": last.get("status"),
        "reconciliation_reason": last.get("reason"),
        "reconciliation_difference_eur": last.get("difference_eur"),
        "reconciliation_excluded_dates": sorted(excluded)[-8:],
        "reconciliation_excluded_count": last.get("excluded_count") or 0,
    }


def realised_savings_attributes(coordinator: Any, key: str) -> dict[str, Any]:
    """Basis, sealed days and period of a realised savings figure."""
    days = measured_sealed_days(coordinator) or ()
    all_days = days
    legacy = 0
    if key == SAVINGS_SELF_CONSUMPTION_KEY:
        kept = tuple(d for d in days if d.self_consumption_total_eur is not None)
        legacy = len(days) - len(kept)
        days = kept
    result = realised_savings(coordinator, key)
    extra: dict[str, Any] = {}
    if key == SAVINGS_SELF_CONSUMPTION_KEY:
        saving = savings_vs_self_consumption(all_days)
        extra = {
            "definition": SAVINGS_SELF_CONSUMPTION_DEFINITION,
            "dates": saving["dates_used"],
            "days_used": saving["days_used"],
            "date_from": saving["date_from"],
            "date_to": saving["date_to"],
            "excluded_dates": saving["excluded"],
            "excluded_count": len(saving["excluded"]),
            "ledger_basis_saving_eur": result.value,
            "ledger_basis_window": result.period,
            **_reconciliation_attributes(coordinator),
        }
    rate_min, rate_max = sealed_wear_rate_range(days)
    # The summed days and both component sums, so the sensor value can be
    # reproduced and compared with a day list over exactly the same days.
    # ``None`` (never 0) when there is nothing to sum.
    system_sum = _system_total_sum(days) if days else None
    baseline_sum = (
        _baseline_total_sum(days)
        if days and key == SAVINGS_SELF_CONSUMPTION_KEY
        else None
    )
    return {
        **SAVINGS_BASIS[
            SAVINGS_SELF_CONSUMPTION_KEY
            if key == SAVINGS_SELF_CONSUMPTION_KEY
            else SAVINGS_NO_BATTERY_KEY
        ],
        "days": len(extra["dates"]) if extra else len(days),
        "window": result.period,
        "wear_rate_applied_now_eur_per_dc_kwh": _applied_wear_rate_now(coordinator),
        "wear_rate_min_eur_per_dc_kwh": rate_min,
        "wear_rate_max_eur_per_dc_kwh": rate_max,
        "legacy_baseline_days_excluded": legacy,
        "basis": result.basis,
        "sealed_days": len(days),
        "period": result.period,
        "incomplete_days": sum(1 for d in days if not d.complete),
        "sealed_dates": [d.date for d in days],
        "system_total_sum_eur": system_sum,
        "baseline_total_sum_eur": baseline_sum,
        **extra,
    }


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
            from .ems.forecast.efficiency_resolve import rejected_estimate
            from .ems_bridge import resolve_coordinator_efficiency

            resolution = resolve_coordinator_efficiency(coordinator)
            effective = resolution.value_pct
            source = resolution.source
            confidence = resolution.confidence
            lb = getattr(coordinator, "learned_battery", None)
            conf = getattr(lb, "confidence", None)
            rejected = rejected_estimate(
                lb,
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
