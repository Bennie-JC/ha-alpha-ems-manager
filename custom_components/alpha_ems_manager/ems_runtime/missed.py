"""Missed value and shadow curtailment per closed local day (insight only).

The LP solves run in the executor, never in the event loop. Nothing here writes
to the inverter. A day with a gap in its inputs is skipped and the previous
report is kept.
"""

from __future__ import annotations

import logging
import math
from dataclasses import replace
from datetime import date, datetime, timedelta
from functools import partial
from types import SimpleNamespace
from typing import Any

from homeassistant.util import dt as dt_util

from ..const import (
    CONF_CONTRACT_ID,
    CONF_PV_CURTAIL_SUPPORTED,
    CONF_REGRET_GAP_TOLERANT_ISSUED,
    CONF_REGRET_ISSUED_MIN_COVERAGE,
    CONF_SUPPLIER_ID,
    clamp_regret_min_coverage,
)
from ..ems.assets.pv import InverterSpec
from ..ems.insight.baseline import (
    self_consumption_net_return,
    simulate_self_consumption_flows,
)
from ..ems.insight.daily_evaluation import (
    SECTION_EVALUATION,
    build_record,
    not_computed_record,
)
from ..ems.insight.daily_evaluation import read_record as read_evaluation_record
from ..ems.insight.day_history import (
    EVALUATION_FIELDS,
    evaluation_fields,
    fault_causes_from_sections,
    missed_split_fields,
    planned_cost_from_regret,
    rolling_missed,
)
from ..ems.insight.decision_row import build_decision_row
from ..ems.insight.findings import SECTION_FINDINGS, build_findings
from ..ems.insight.missed import curtailment_value, missed_value
from ..ems.insight.regret_attribution import SECTION_ATTRIBUTION, build_attribution
from ..ems.insight.regret_ladder import (
    REASON_ISSUED_COVERAGE_BELOW_MIN,
    REASON_NO_ISSUED_PLAN,
    SECTION_REGRET,
    STEP_CONSTRAINED,
    STEP_ISSUED,
    STEP_UNCONSTRAINED,
    issued_coverage,
    issued_plan_from_evidence,
    ladder_from_flows,
    replay_issued,
    unavailable_record,
)
from ..ems_bridge import (
    _battery,
    baseline_battery_spec,
    entry_options,
    settlement_assumptions,
    snapshot_from_coordinator,
    wear_for_battery,
)
from ..ems_finance_day_store import (
    OPEN_PLANNED_COST_REASONS,
    REPAIRABLE_PLANNED_COST_REASONS,
)
from ..ems_insight_inputs import (
    MIN_HINDSIGHT_COVERAGE_QUARTERS,
    build_day_inputs,
    build_missed_problem,
    count_covered_quarters,
)
from ..metrics import window_from_summaries
from ..pv_forecast import pv_error_metrics
from ..storage import interval_start_utc
from ..storage_reader import learned_days
from .finance_regime import regime_of as finance_regime_of
from .learned import flex_shadow_days

_LOGGER = logging.getLogger(__name__)

#: ``price_source`` of the two fallbacks when ``_prices_for_day`` resolves nothing.
SOURCE_CAPTURE = "capture"
SOURCE_STORED = "stored_quarters"


def on_day_close(coord: Any, day: date, tz: Any) -> None:
    """Schedule the replay of the closed ``day``; never raises."""
    try:
        coord.hass.async_create_task(async_close_day(coord, day, tz))
    except Exception as err:
        _LOGGER.warning(
            "Missed value for %s not scheduled (%s: %s)", day, type(err).__name__, err
        )


def _day_prices(
    coord: Any, day: date, interval_count: int, tz: Any
) -> tuple[dict[Any, tuple[float, float]], str | None]:
    """Quarter prices of ``day`` from ONE source, with the source's name.

    First the same resolution the realised window uses (``_prices_for_day``);
    its ``basis`` is the source name. Only when that resolves nothing: the
    in-memory capture (``capture``), else the stored quarters priced from the
    price options (``stored_quarters``). Quarters of two sources are never
    mixed. The source is ``None`` when no quarter was found.
    """
    try:
        resolved = coord._prices_for_day(day, interval_count)
    except Exception:
        resolved = None
    if resolved is not None:
        buy, sell, basis = resolved
        return {
            interval_start_utc(day, i, tz): (buy[i], sell[i])
            for i in range(min(interval_count, len(buy), len(sell)))
            if buy[i] is not None and sell[i] is not None
        }, str(basis)
    prices = dict(coord._day_prices.get(day, {}))
    if prices:
        return prices, SOURCE_CAPTURE
    try:
        rows = coord.display_price_rows()
    except Exception:
        return {}, None
    stored = {
        start: (imp, exp)
        for start, _market, imp, exp in rows
        if imp is not None and exp is not None and start.astimezone(tz).date() == day
    }
    return stored, SOURCE_STORED if stored else None


#: Evidence section that carries the price coverage of a closed day until the
#: finance row exists (the row is sealed on a later refresh than the close).
SECTION_PRICE_COVERAGE = "price_coverage"


def _store_price_coverage(
    coord: Any,
    day: date,
    priced: int,
    expected: int,
    source: str | None,
) -> None:
    """Persist price source, coverage and tariff of ``day``; never raises.

    The figures go to the day's evidence record first, so a finance row sealed
    after the close still gets them (``apply_price_coverage``); a row that
    already exists is completed at once.
    """
    try:
        options = entry_options(coord)
        supplier = options.get(CONF_SUPPLIER_ID)
        contract = options.get(CONF_CONTRACT_ID)
        tariff = f"{supplier}:{contract}" if supplier and contract else None
        record: dict[str, Any] = {
            "priced_quarters": priced,
            "expected_quarters": expected,
            "price_source": source,
            "tariff": tariff,
            "regime": _regime_of(day),
            "tax_year": day.year,
            "reasons": (
                {"priced_quarters": "partial_coverage"} if priced < expected else {}
            ),
        }
        evidence = getattr(coord, "evidence_store", None)
        if evidence is not None:
            evidence.merge_section(day.isoformat(), SECTION_PRICE_COVERAGE, record)
        else:
            finance = getattr(coord, "finance_day_store", None)
            if finance is not None:
                finance.complete_extra_fields(
                    day.isoformat(), record, record["reasons"]
                )
            return
        apply_price_coverage(coord, day)
    except Exception:
        _LOGGER.debug("Price coverage of %s not stored", day, exc_info=True)


def apply_price_coverage(coord: Any, day: date | str) -> bool:
    """Fill the coverage fields of the finance row of ``day`` from the evidence.

    Used at the close (row already sealed) and right after a row is sealed
    (close came first). Only absent values are set. Never raises.
    """
    try:
        finance = getattr(coord, "finance_day_store", None)
        evidence = getattr(coord, "evidence_store", None)
        if finance is None or evidence is None:
            return False
        iso = day.isoformat() if isinstance(day, date) else str(day)
        record = (evidence.get_day(iso) or {}).get(SECTION_PRICE_COVERAGE)
        if not isinstance(record, dict):
            return False
        reasons = record.get("reasons")
        return bool(
            finance.complete_extra_fields(
                iso, record, reasons if isinstance(reasons, dict) else None
            )
        )
    except Exception:
        _LOGGER.debug("Price coverage of %s not applied", day, exc_info=True)
        return False


def _store_evaluation(coord: Any, day: date, record: dict[str, Any]) -> None:
    """Replace the ``evaluation`` section of ``day`` (never raises)."""
    try:
        store = getattr(coord, "evidence_store", None)
        if store is not None:
            store.merge_section(day.isoformat(), SECTION_EVALUATION, record)
    except Exception:
        _LOGGER.debug("Evaluation record for %s not stored", day, exc_info=True)


def apply_shadow_missed(coord: Any, day: date | str) -> bool:
    """Store the rolling missed value of ``day`` in its row, once (never raises).

    Shadow signal: nothing reads it. Waits until the row has its own
    ``missed_eur``; called after the evaluation completes the row and after a
    row is sealed, so both orders of close and seal are covered.
    """
    try:
        finance = getattr(coord, "finance_day_store", None)
        if finance is None:
            return False
        iso = day.isoformat() if isinstance(day, date) else str(day)
        row = finance.get_row(iso)
        if row is None or row.get("missed_eur") is None:
            return False
        if row.get("shadow_missed") is not None:
            return False
        shadow = rolling_missed(finance.rows(), iso, _regime_of)
        return bool(finance.complete_extra_fields(iso, {"shadow_missed": shadow}))
    except Exception:
        _LOGGER.debug("Shadow missed of %s not stored", day, exc_info=True)
        return False


def _finite(value: Any) -> float | None:
    """``value`` as a float when it is a finite number, else ``None``."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    return number if math.isfinite(number) else None


def _sealed_rates(coord: Any, day: date) -> tuple[float | None, float | None]:
    """Sealed ``(stored_value_rate, wear_rate)`` of ``day``; ``None`` when open.

    Looks in the finance row first, then in the sealed day of the net-return
    accumulator (a day may close before its finance row is sealed). Each rate
    counts only when it is a finite number (never raises).
    """
    iso = day.isoformat()
    value = wear = None
    try:
        finance = getattr(coord, "finance_day_store", None)
        row = finance.get_row(iso) if finance is not None else None
        if row:
            value = _finite(row.get("stored_value_rate_eur_kwh"))
            wear = _finite(row.get("wear_rate_eur_per_dc_kwh"))
    except Exception:
        _LOGGER.debug("Sealed rates of %s not read from the row", day, exc_info=True)
    if value is not None and wear is not None:
        return value, wear
    try:
        accumulator = getattr(getattr(coord, "ems_shadow", None), "net_return", None)
        sealed_days = getattr(accumulator, "sealed_days", None)
        for sealed in sealed_days() if callable(sealed_days) else ():
            if getattr(sealed, "date", None) == iso:
                if value is None:
                    value = _finite(getattr(sealed, "stored_value_rate_eur_kwh", None))
                if wear is None:
                    wear = _finite(getattr(sealed, "wear_rate_eur_per_dc_kwh", None))
                break
    except Exception:
        _LOGGER.debug("Sealed rates of %s not read from net return", day, exc_info=True)
    return value, wear


def apply_missed_split(coord: Any, day: date | str) -> bool:
    """Store the execution/planning split of ``day`` in its row (never raises).

    Reads the stored ``regret`` section; only absent values are set. Called
    after the regret is stored and after a row is sealed, so both orders of
    close and seal are covered.
    """
    try:
        finance = getattr(coord, "finance_day_store", None)
        evidence = getattr(coord, "evidence_store", None)
        if finance is None or evidence is None:
            return False
        iso = day.isoformat() if isinstance(day, date) else str(day)
        regret = (evidence.get_day(iso) or {}).get(SECTION_REGRET)
        if not isinstance(regret, dict):
            return False
        values, reasons = missed_split_fields(regret)
        return bool(finance.complete_extra_fields(iso, values, reasons))
    except Exception:
        _LOGGER.debug("Missed split of %s not stored", day, exc_info=True)
        return False


def apply_fault_causes(coord: Any, day: date | str) -> bool:
    """Complete ``fault_causes`` of the sealed row of ``day`` (never raises).

    A row sealed before the regret split exists keeps ``{}`` with the reason
    ``split_unavailable``. Once the stored sections give causes they are set and
    the reason dropped; with the split still unavailable the row stays as it is.
    """
    try:
        finance = getattr(coord, "finance_day_store", None)
        evidence = getattr(coord, "evidence_store", None)
        if finance is None or evidence is None:
            return False
        iso = day.isoformat() if isinstance(day, date) else str(day)
        causes, reason = fault_causes_from_sections(evidence.get_day(iso))
        return bool(finance.complete_fault_causes(iso, causes, reason))
    except Exception:
        _LOGGER.debug("Fault causes of %s not stored", day, exc_info=True)
        return False


def apply_planned_cost(coord: Any, day: date | str, *, repair: bool = False) -> bool:
    """Store the issued plan cost of ``day`` in its row once the regret exists.

    The row can be sealed before the regret section is written; this completes
    ``planned_net_cost_eur`` (set once) or refreshes its reason (never raises).
    """
    try:
        finance = getattr(coord, "finance_day_store", None)
        evidence = getattr(coord, "evidence_store", None)
        if finance is None or evidence is None:
            return False
        iso = day.isoformat() if isinstance(day, date) else str(day)
        regret = (evidence.get_day(iso) or {}).get(SECTION_REGRET)
        if not isinstance(regret, dict):
            return False
        value, reason = planned_cost_from_regret(regret)
        changed = bool(finance.complete_planned_cost(iso, value, reason, repair=repair))
        if changed:
            try:
                # A late fill of a closed month: refresh its month and year
                # record. A failure here never hides the fill.
                if finance.has_month_record(iso[:7]):
                    finance.rebuild_periods(iso[:7])
            except Exception:
                _LOGGER.warning("Period refresh of %s failed", iso, exc_info=True)
        return changed
    except Exception:
        _LOGGER.debug("Planned cost of %s not stored", day, exc_info=True)
        return False


def _regime_of(local_date: date) -> str:
    return finance_regime_of(local_date)


def regime_of(local_date: date) -> str:
    """Tariff regime of ``local_date`` (public wrapper for the diagnostics)."""
    return _regime_of(local_date)


def complete_finance_row(coord: Any, day: date | str, *, repair: bool = False) -> bool:
    """Fill the open evaluation figures of the sealed finance row of ``day``.

    Reads the stored evaluation of the day; returns whether the row changed
    (never raises).
    """
    try:
        finance = getattr(coord, "finance_day_store", None)
        evidence = getattr(coord, "evidence_store", None)
        if finance is None or evidence is None:
            return False
        iso = day.isoformat() if isinstance(day, date) else str(day)
        apply_price_coverage(coord, iso)
        evaluation = read_evaluation_record(evidence.get_day(iso))
        changed = False
        if evaluation is not None:
            values, reasons = evaluation_fields(evaluation)
            changed = bool(finance.complete_row(iso, values, reasons))
        split = apply_missed_split(coord, iso)
        causes = apply_fault_causes(coord, iso)
        planned = apply_planned_cost(coord, iso, repair=repair)
        return apply_shadow_missed(coord, iso) or split or causes or planned or changed
    except Exception:
        _LOGGER.debug("Finance row of %s not completed", day, exc_info=True)
        return False


def _load_error_drivers(
    coord: Any, day: date, predicted: float, actual: float
) -> dict[str, Any]:
    """Drivers of the day's load forecast error; record only, never raises.

    Energy per role comes from the learning day record (``role_kwh`` and ``ev``),
    the same history the airco and EV expectation sensors read. A part without a
    source is ``None`` with a reason, never 0.
    """
    from ..ems.forecast.holidays import is_dutch_public_holiday

    reasons: dict[str, str] = {}
    out: dict[str, Any] = {
        "error_kwh": round(predicted - actual, 4),
        "actual_kwh": round(actual, 4),
        "weekday": day.weekday(),
        "holiday": is_dutch_public_holiday(day),
        "reasons": reasons,
    }
    record = None
    try:
        record = next((r for r in learned_days(coord) if r.day == day), None)
    except Exception:
        _LOGGER.debug("Learning day of %s not read", day, exc_info=True)

    def total(series: Any) -> float | None:
        vals = [v for v in (series or ()) if isinstance(v, (int, float))]
        return round(math.fsum(vals), 4) if vals else None

    sources = {
        "airco_kwh": lambda: record.role_kwh.get("airco"),
        "boiler_kwh": lambda: record.role_kwh.get("boiler"),
        "deferrable_kwh": lambda: record.role_kwh.get("deferrable"),
        "ev_kwh": lambda: record.ev,
    }
    for key, pick in sources.items():
        out[key] = total(pick()) if record is not None else None
        if out[key] is None:
            reasons[key] = "no_record" if record is None else "no_role_series"
    out["absent"] = None
    try:
        for row in flex_shadow_days(coord):
            if row.get("day") == day.isoformat() and isinstance(
                row.get("absence_flag"), bool
            ):
                out["absent"] = row["absence_flag"]
    except Exception:
        _LOGGER.debug("Absence flag of %s not read", day, exc_info=True)
    if out["absent"] is None:
        reasons["absent"] = "no_shadow_row"
    out["outdoor_mean_c"] = None
    try:
        from ..ems_runner import _day_mean_temps

        if record is not None:
            view = SimpleNamespace(
                today=day + timedelta(days=1), tz=dt_util.DEFAULT_TIME_ZONE
            )
            out["outdoor_mean_c"] = _day_mean_temps(coord, [record], view).get(day)
    except Exception:
        _LOGGER.debug("Outdoor mean of %s not read", day, exc_info=True)
    if out["outdoor_mean_c"] is None:
        reasons["outdoor_mean_c"] = "no_source"
    return out


def _decision_external(coord: Any, day: date) -> dict[str, Any]:
    """Bias, WAPE and regime of ``day`` from the stored forecast history."""
    out: dict[str, Any] = {"regime": _regime_of(day)}
    out["battery_spec"] = baseline_battery_spec(coord, dt_util.utcnow())
    try:
        delta, flag = coord.daily_charge_counter_delta(day)
        out["battery_charged_total_kwh"] = delta
        out["battery_charged_total_reason"] = flag
    except Exception:
        out["battery_charged_total_reason"] = "counter_missing"
    history = getattr(coord, "history", None)
    if history is None:
        return out
    try:
        summary = getattr(history.row(day), "summary", None)
        if isinstance(summary, dict) and not summary.get("fg"):
            window = window_from_summaries([summary])
            if window.actual_kwh and window.actual_kwh > 0:
                out["load_forecast_bias_pct"] = round(
                    100.0
                    * (window.predicted_kwh - window.actual_kwh)
                    / window.actual_kwh,
                    2,
                )
            out["load_forecast_wape_pct"] = window.wape_percent
            if window.actual_kwh is not None and window.predicted_kwh is not None:
                out["load_error_drivers"] = _load_error_drivers(
                    coord, day, window.predicted_kwh, window.actual_kwh
                )
    except Exception:
        _LOGGER.debug("Load forecast error of %s not read", day, exc_info=True)
    try:
        metrics = pv_error_metrics(
            history.latest_pv_snapshot(day), history.pv_outcome(day)
        )
        if metrics.get("comparable"):
            actual = metrics.get("actual_kwh")
            if actual and actual > 0:
                out["pv_forecast_bias_pct"] = round(
                    100.0 * metrics["signed_error_kwh"] / actual, 2
                )
            out["pv_forecast_wape_pct"] = metrics.get("wape_percent")
            _pv_error_split(coord, day, history, out)
    except Exception:
        _LOGGER.debug("PV forecast error of %s not read", day, exc_info=True)
    return out


def _pv_error_split(coord: Any, day: date, history: Any, out: dict[str, Any]) -> None:
    """Day-part split and EUR weight of the PV error; record only, never raises.

    Uses the pure helpers of ``pv_error_report`` on the same snapshot and outcome
    as the percentages. A day without a comparable snapshot is left out (None).
    """
    from ..ems.forecast import pv_error_report as rep

    snapshot = history.latest_pv_snapshot(day)
    outcome = history.pv_outcome(day)
    if snapshot is None or outcome is None:
        return
    entry = {
        "predicted": list(snapshot.predicted),
        "actual": list(outcome.actual),
        "status": list(outcome.status),
    }
    parts: dict[str, Any] = {}
    for bucket, stats in rep.per_day_part([entry]).items():
        total = stats.get("actual_kwh") or 0
        signed = stats.get("signed_error_kwh") or 0
        wape = stats.get("wape")
        parts[bucket] = {
            "bias_pct": round(100.0 * signed / total, 2) if total > 0 else None,
            "wape_pct": round(100.0 * wape, 2) if wape is not None else None,
            "actual_kwh": round(total, 4),
            "n": stats.get("n"),
        }
    if parts:
        out["pv_error_day_parts"] = parts
    finance = getattr(coord, "finance_day_store", None)
    row = finance.get_row(day.isoformat()) if finance is not None else None
    value = row.get("missed_forecast_eur") if isinstance(row, dict) else None
    out["pv_error_eur"] = rep.missed_eur_summary([{"missed_forecast_eur": value}])


def write_decision_row(coord: Any, day: date | str) -> bool:
    """Build the decision row of ``day`` and merge it into the store (never raises).

    A stored row keeps its filled fields; only ``None`` fields are completed, so
    this is also the late-completion path.
    """
    try:
        store = getattr(coord, "decision_day_store", None)
        if store is None:
            return False
        local = day if isinstance(day, date) else date.fromisoformat(str(day))
        iso = local.isoformat()
        evidence = getattr(coord, "evidence_store", None)
        sections = (evidence.get_day(iso) if evidence is not None else None) or {}
        finance = getattr(coord, "finance_day_store", None)
        finance_row = finance.get_row(iso) if finance is not None else None
        external = _decision_external(coord, local)
        stored = store.get_row(iso) or {}
        if isinstance(stored.get("gap_counts"), dict):
            external["gap_counts"] = stored["gap_counts"]  # stored count only
        if isinstance(stored.get("minutes_below_reserve"), (int, float)):
            external["minutes_below_reserve"] = stored["minutes_below_reserve"]
        cycles = finance_row.get("cycle_details") if finance_row else None
        if isinstance(cycles, list):
            external["cycle_details"] = cycles
            external["cycle_wear_eur_per_dc_kwh"] = settlement_assumptions(coord).get(
                "wear_eur_per_dc_kwh"
            )
        row = build_decision_row(iso, sections, finance_row, external)
        return bool(store.put_row(iso, row))
    except Exception:
        _LOGGER.warning("Decision row of %s not written", day, exc_info=True)
        return False


def finance_row_needs_completion(row: dict[str, Any]) -> bool:
    """Whether a sealed row has an open evaluation field or planned cost."""
    if any(row.get(name) is None for name, _key in EVALUATION_FIELDS):
        return True
    reasons = row.get("reasons")
    reason = reasons.get("planned_net_cost_eur") if isinstance(reasons, dict) else None
    return (
        row.get("planned_net_cost_eur") is None and reason in OPEN_PLANNED_COST_REASONS
    )


def complete_open_finance_rows(coord: Any) -> int:
    """Complete every sealed finance row with open evaluation figures (never raises)."""
    done = 0
    try:
        finance = getattr(coord, "finance_day_store", None)
        if finance is None:
            return 0
        for row in finance.rows():
            if finance_row_needs_completion(row) and complete_finance_row(
                coord, str(row.get("date") or "")
            ):
                done += 1
            write_decision_row(coord, str(row.get("date") or ""))
    except Exception:
        _LOGGER.debug("Open finance rows not completed", exc_info=True)
    return done


def _store_regret(coord: Any, day: date, record: dict[str, Any]) -> None:
    """Replace the `regret` section of `day` (never raises)."""
    try:
        store = getattr(coord, "evidence_store", None)
        if store is not None:
            store.merge_section(day.isoformat(), SECTION_REGRET, record)
    except Exception:
        _LOGGER.debug("Regret record for %s not stored", day, exc_info=True)


def _store_findings(coord: Any, day: date, regret: dict[str, Any]) -> None:
    """Replace the `findings` section of `day` from its regret (never raises)."""
    try:
        store = getattr(coord, "evidence_store", None)
        if store is not None:
            store.merge_section(
                day.isoformat(), SECTION_FINDINGS, build_findings(regret)
            )
    except Exception:
        _LOGGER.debug("Findings for %s not stored", day, exc_info=True)


def _attribution_evidence(
    sections: dict[str, Any] | None, actuals: Any, tz: Any
) -> dict[str, dict[str, float]]:
    """Per-quarter planned vs actual inputs for the attribution (never raises).

    The planned side comes from the newest stored ``plan_inputs`` record issued
    at or before the quarter whose horizon covers it, and the issued battery kWh
    from the ``plans`` section. A quarter without them gets no key, so the
    attribution marks its forecast share ``unknown``.
    """
    out: dict[str, dict[str, float]] = {}
    sections = sections or {}
    records = (sections.get("plan_inputs") or {}).get("records")
    records = records if isinstance(records, list) else []
    parsed: list[tuple[Any, dict[str, Any]]] = []
    for rec in records:
        try:
            t = datetime.fromisoformat(rec["t"])
            t = t.replace(minute=t.minute - t.minute % 15, second=0, microsecond=0)
            if isinstance(rec.get("rows"), list):
                parsed.append((t, rec))
        except Exception:
            continue
    parsed.sort(key=lambda item: item[0])
    plans = (sections.get("plans") or {}).get("quarters")
    plans = plans if isinstance(plans, dict) else {}
    for a in actuals:
        label = a.start.astimezone(tz).strftime("%H:%M")
        row: dict[str, float] = {
            "load_actual_kwh": a.load_kwh,
            "pv_actual_kwh": a.pv_kwh,
            "price_actual": a.import_price,
        }
        for t, rec in reversed(parsed):
            if t > a.start:
                continue
            idx = round((a.start - t).total_seconds() / 900)
            rows = rec["rows"]
            if 0 <= idx < len(rows) and len(rows[idx]) >= 3:
                load, pv, price = rows[idx][:3]
                if None not in (load, pv, price):
                    row.update(
                        load_planned_kwh=load, pv_planned_kwh=pv, price_planned=price
                    )
                    break
        cell = (plans.get(label) or {}).get("planned_battery_kwh")
        value = cell.get("value") if isinstance(cell, dict) else None
        if isinstance(value, int | float) and not isinstance(value, bool):
            row["battery_planned_kwh"] = float(value)
        out[label] = row
    return out


def _store_attribution(
    coord: Any,
    day: date,
    regret: dict[str, Any],
    actuals: Any = (),
    tz: Any = None,
) -> None:
    """Replace the `attribution` section of `day` from its regret (never raises)."""
    try:
        store = getattr(coord, "evidence_store", None)
        if store is None:
            return
        sections = store.get_day(day.isoformat())
        evidence = _attribution_evidence(sections, actuals, tz) if actuals else None
        store.merge_section(
            day.isoformat(), SECTION_ATTRIBUTION, build_attribution(regret, evidence)
        )
    except Exception:
        _LOGGER.debug("Attribution for %s not stored", day, exc_info=True)


def _gap_tolerant_min_coverage(coord: Any) -> float | None:
    """The minimum issued coverage when the report-only option is on, else None."""
    options = entry_options(coord)
    if options.get(CONF_REGRET_GAP_TOLERANT_ISSUED) is not True:
        return None
    return clamp_regret_min_coverage(options.get(CONF_REGRET_ISSUED_MIN_COVERAGE))


def _regret_record(
    coord: Any,
    day: date,
    tz: Any,
    inputs: Any,
    report: Any,
    battery: Any,
    wear: float,
    make_problem: Any,
    reserve_frac: float | None,
    stored_value: float,
) -> dict[str, Any]:
    """The cost ladder of the day (runs in the executor, never raises)."""
    failures: dict[str, str] = {}
    issued = constrained = None
    min_coverage = _gap_tolerant_min_coverage(coord)
    filled: int | None = None
    coverage: float | None = None
    try:
        store = getattr(coord, "evidence_store", None)
        day_sections = store.get_day(day.isoformat()) if store is not None else None
        plan = issued_plan_from_evidence(
            (day_sections or {}).get("plans"), [a.start for a in inputs.actuals], tz
        )
        if min_coverage is not None:
            coverage = issued_coverage(plan)
            filled = sum(1 for v in plan if v is None)
        issued = replay_issued(
            plan,
            inputs.actuals,
            battery,
            inputs.run.soc_start_kwh,
            **({} if min_coverage is None else {"min_coverage": min_coverage}),
        )
    except ValueError as err:
        text = str(err) or REASON_NO_ISSUED_PLAN
        if text.startswith(REASON_ISSUED_COVERAGE_BELOW_MIN):
            text = REASON_ISSUED_COVERAGE_BELOW_MIN
        failures[STEP_ISSUED] = text
    except Exception as err:
        failures[STEP_ISSUED] = type(err).__name__
    try:
        if reserve_frac is None or reserve_frac <= battery.min_soc_frac:
            constrained = report.perfect_flows
        else:
            reserved = replace(
                battery, min_soc_frac=min(reserve_frac, battery.max_soc_frac - 0.01)
            )
            constrained = missed_value(
                inputs.run,
                inputs.actuals,
                partial(make_problem, battery=reserved),
                wear,
                stored_value,
                False,
            ).perfect_flows
    except Exception as err:
        failures[STEP_CONSTRAINED] = type(err).__name__
    return ladder_from_flows(
        inputs.run.flows,
        inputs.actuals,
        inputs.run.soc_start_kwh,
        wear,
        stored_value,
        tz,
        issued_flows=issued,
        constrained_flows=constrained,
        unconstrained_flows=report.perfect_flows or None,
        issued_filled_quarters=filled,
        issued_coverage=coverage,
        failures={
            **failures,
            **({} if report.perfect_flows else {STEP_UNCONSTRAINED: "no_hindsight"}),
        },
    )


REPAIR_MAX_DAYS = 7


def repairable_planned_cost_days(coord: Any) -> list[date]:
    """The last ``REPAIR_MAX_DAYS`` sealed days whose planned cost can be redone.

    A day qualifies when its row has no ``planned_net_cost_eur`` with a repairable
    reason and the day record still exists. Oldest first; never raises.
    """
    days: list[date] = []
    try:
        finance = getattr(coord, "finance_day_store", None)
        if finance is None:
            return days
        for row in finance.rows():
            if row.get("planned_net_cost_eur") is not None:
                continue
            reasons = row.get("reasons")
            reason = (
                reasons.get("planned_net_cost_eur")
                if isinstance(reasons, dict)
                else None
            )
            if reason not in REPAIRABLE_PLANNED_COST_REASONS:
                continue
            try:
                day = date.fromisoformat(str(row.get("date")))
            except ValueError:
                continue
            if day in coord.store.days:
                days.append(day)
    except Exception:
        _LOGGER.debug("Repairable planned-cost days not listed", exc_info=True)
        return []
    return days[-REPAIR_MAX_DAYS:]


async def async_repair_planned_cost(coord: Any, tz: Any) -> int:
    """Redo the day close of recent sealed days without a planned cost (never raises).

    Only with the report-only option ``regret_gap_tolerant_issued`` on; with it
    off nothing is read or written. Days run strictly one after another through
    the normal day-close path, then the row is completed with ``repair`` so the
    first reason stays in ``planned_net_cost_eur_previous``. Returns the number of
    rows that gained a value.
    """
    repaired = 0
    try:
        if entry_options(coord).get(CONF_REGRET_GAP_TOLERANT_ISSUED) is not True:
            return 0
        finance = getattr(coord, "finance_day_store", None)
        for day in repairable_planned_cost_days(coord):
            try:
                iso = day.isoformat()
                finance.note_previous_planned_reason(iso)
                await async_close_day(coord, day, tz)
                complete_finance_row(coord, iso, repair=True)
                row = finance.get_row(iso) or {}
                if row.get("planned_net_cost_eur") is not None:
                    repaired += 1
            except Exception:
                _LOGGER.debug("Planned cost of %s not repaired", day, exc_info=True)
    except Exception:
        _LOGGER.debug("Planned-cost repair failed", exc_info=True)
    return repaired


async def async_close_day(coord: Any, day: date, tz: Any) -> None:
    """Close ``day`` and write its compact decision row (the row never raises)."""
    try:
        await _async_close_day(coord, day, tz)
    finally:
        write_decision_row(coord, day)


async def _async_close_day(coord: Any, day: date, tz: Any) -> None:
    """Compute and store the reports of one closed day; never raises."""
    try:
        record = coord.store.days.get(day)
        if record is None:
            return
        capacity = getattr(coord.config, "battery_capacity_kwh", None)
        prices, price_source = _day_prices(coord, day, record.interval_count, tz)
        _store_price_coverage(
            coord, day, len(prices), record.interval_count, price_source
        )
        previous = coord.store.days.get(day - timedelta(days=1))
        prev_soc = None
        if previous is not None and previous.interval_count > 0:
            prev_soc = previous.soc_at(previous.interval_count - 1)
        inputs = (
            build_day_inputs(
                record,
                prices,
                float(capacity),
                prev_soc,
                tz,
                MIN_HINDSIGHT_COVERAGE_QUARTERS,
            )
            if capacity
            else None
        )
        if inputs is None:
            _LOGGER.debug("Missed value for %s skipped: incomplete inputs", day)
            reason = (
                "no_battery_capacity"
                if not capacity
                else "no_prices"
                if not prices
                else "incomplete_inputs"
            )
            counts: dict[str, int] = {}
            if reason == "incomplete_inputs":
                counts = {
                    "coverage_quarters": count_covered_quarters(record, prices, tz),
                    "min_coverage_quarters": MIN_HINDSIGHT_COVERAGE_QUARTERS,
                }
            _store_evaluation(
                coord,
                day,
                not_computed_record(
                    reason, assumptions=settlement_assumptions(coord), **counts
                ),
            )
            unavailable = unavailable_record(reason)
            _store_regret(coord, day, unavailable)
            _store_attribution(coord, day, unavailable)
            return
        options = entry_options(coord)
        snapshot = snapshot_from_coordinator(coord, dt_util.utcnow())
        battery = _battery(snapshot)
        if battery is None:
            _LOGGER.debug("Missed value for %s skipped: no battery model", day)
            _store_evaluation(
                coord, day, not_computed_record("no_battery_model", len(inputs.actuals))
            )
            unavailable = unavailable_record("no_battery_model", len(inputs.actuals))
            _store_regret(coord, day, unavailable)
            _store_attribution(coord, day, unavailable)
            return
        sealed_value, sealed_wear = _sealed_rates(coord, day)
        wear = (
            sealed_wear
            if sealed_wear is not None
            else wear_for_battery(snapshot, battery).eur_per_dc_kwh
        )
        battery = replace(battery, wear_eur_per_dc_kwh=wear)
        # One stored-value price for every figure of the evaluation (both sides
        # of each comparison value the end SoC the same way). A day that is
        # already sealed uses its sealed rate, like the seal path; an open day
        # uses the live price; 0.0 without a runner.
        accumulator = getattr(getattr(coord, "ems_shadow", None), "net_return", None)
        if sealed_value is not None:
            stored_value = sealed_value
        else:
            stored_value = (
                float(accumulator.stored_value_now())
                if accumulator is not None
                else 0.0
            )
        ac = snapshot.inverter_max_ac_kw
        if ac is None:
            ac = battery.max_charge_kw + battery.max_discharge_kw
        make_problem = partial(
            build_missed_problem,
            battery=battery,
            inverter=InverterSpec(max_ac_kw=ac, curtail_supported=False),
            # Retrospective: the configured cap, never the live export gate.
            max_export_kw=snapshot.max_export_kw,
        )
        report = await coord.hass.async_add_executor_job(
            missed_value,
            inputs.run,
            inputs.actuals,
            make_problem,
            wear,
            stored_value,
            False,
        )
        coord.insight_reports["missed"] = report
        base_return = base_end_soc = None
        try:
            step_prices = [(a.import_price, a.export_price) for a in inputs.actuals]
            soc0 = inputs.run.soc_start_kwh
            base_return = self_consumption_net_return(
                inputs.run.flows,
                step_prices,
                battery,
                soc0,
                wear,
                stored_value_eur_kwh=stored_value,
            ).total_eur
            base_end_soc = simulate_self_consumption_flows(
                inputs.run.flows, battery, soc0
            )[-1].soc_end_kwh
        except Exception as err:
            _LOGGER.debug("Baseline for %s not computed (%s)", day, err)
        _store_evaluation(
            coord,
            day,
            build_record(
                report,
                base_return,
                base_end_soc,
                len(inputs.actuals),
                assumptions=settlement_assumptions(coord),
                coverage_quarters=inputs.coverage_quarters,
                day_quarters=record.interval_count,
            ),
        )
        complete_finance_row(coord, day)
        try:
            reserve = coord._reserve_percent_now()
            reserve_frac = None if reserve is None else float(reserve) / 100.0
        except Exception:
            reserve_frac = None
        try:
            regret = await coord.hass.async_add_executor_job(
                _regret_record,
                coord,
                day,
                tz,
                inputs,
                report,
                battery,
                wear,
                make_problem,
                reserve_frac,
                stored_value,
            )
        except Exception as err:
            regret = unavailable_record(type(err).__name__, len(inputs.actuals))
        _store_regret(coord, day, regret)
        _store_findings(coord, day, regret)
        _store_attribution(coord, day, regret, inputs.actuals, tz)
        complete_finance_row(coord, day)
        if options.get(CONF_PV_CURTAIL_SUPPORTED, False) is True:
            try:
                coord.insight_reports[
                    "curtailment"
                ] = await coord.hass.async_add_executor_job(
                    curtailment_value,
                    inputs.actuals,
                    inputs.run.soc_start_kwh,
                    inputs.run.end_soc_kwh,
                    make_problem,
                )
            except Exception as err:
                _LOGGER.warning(
                    "Curtailment value for %s failed (%s: %s)",
                    day,
                    type(err).__name__,
                    err,
                )
    except Exception as err:
        _LOGGER.warning(
            "Missed value for %s failed (%s: %s)", day, type(err).__name__, err
        )
