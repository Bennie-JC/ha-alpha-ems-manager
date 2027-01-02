"""Insight block for the diagnostics download (pure Python, aggregates only).

Every unknown value is ``None``. Strings are checked against closed sets, so a
stray entity id or free text can never leave through a shared download.
"""

from __future__ import annotations

import re
from datetime import datetime
from typing import Any

from .decision_text import TRADING_GAIN_TEXT_EN, TRADING_GAIN_TEXT_NL
from .regret_drivers import planning_regret_drivers
from .terminal_share import (
    TERMINAL_SHARE_EXPLAIN_ABOVE,
    terminal_share,
    terminal_share_texts,
)
from .value_labels import VALUE_LABELS

STRATEGIES = frozenset({"lp", "dp", "native", "off"})
CLAMP_BINDINGS = frozenset({"p25", "mean", "tie", "none"})
DAYTYPES = frozenset({"weekday", "weekend", "holiday_period", "mixed"})
SHADOW_REASONS = frozenset({"insufficient_history", "invalid_history", "no_start"})
_DETAIL_ENUMS = {
    "clamp_binding": CLAMP_BINDINGS,
    "daytype_proxy": DAYTYPES,
    "daytype_target": DAYTYPES,
    "shadow_reason": SHADOW_REASONS,
}
TERMINAL_BASES = frozenset(
    {
        "conservative_outlook",
        "horizon_tail",
        "horizon_tail_filled",
        "scenario_tail",
        "none_unconfirmed_tariffs",
        "none",
    }
)
HORIZON_LIMIT_REASONS = frozenset(
    {
        "none",
        "tariff_prefix_unconfirmed",
        "prices_short",
        "pv_forecast_short",
        "load_forecast_short",
    }
)
# Mirrors ``const.NG_FALLBACK_REASON_OPTIONS`` (HA-bound, so not importable
# here); ``tests/ems/insight/test_report.py`` pins that the two stay equal.
FALLBACK_REASONS = frozenset(
    {
        "solver_failed",
        "solver_timeout",
        "inputs_missing",
        "not_configured",
        "stale_prices",
        "stale_pv_forecast",
        "modelled_prices_only",
        "plan_missing",
        "recovering",
        "recovery_timed_out",
        "gate_pending",
        "selector_error",
        "steering_own",
        "no_solver",
        "runner_error",
        "blocked_unconfirmed_tariffs",
        "unknown_fallback",
    }
)
BOUND_LABELS = frozenset({"upper-bound", "near-upper-bound"})
PRICE_SOURCES = frozenset({"supplier", "local_forecast"})
SUPPLIER_STATES = frozenset({"available", "unavailable"})
FORECAST_MODES = frozenset({"profile", "flat", "none"})
FORECAST_QUALITIES = frozenset({"ok", "low"})
#: Why no missed-value figure exists: ``no_closed_day`` (nothing stored yet),
#: ``not_computed`` (stored without a usable reason) or the stored reason.
MISSED_REASONS = frozenset(
    {
        "no_closed_day",
        "not_computed",
        "no_prices",
        "no_battery_model",
        "no_battery_capacity",
        "incomplete_inputs",
        "no_hindsight",
        "no_realised",
        "no_baseline",
        "no_soc",
    }
)
MISSED_SOURCES = frozenset({"memory", "stored"})


def _num(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if value == value and abs(value) != float("inf") else None


def _detail(value: Any) -> dict[str, Any] | None:
    """Shadow block from ``(name, value)`` pairs: finite numbers, lists or None."""
    if not isinstance(value, tuple):
        return None
    out: dict[str, Any] = {}
    for name, item in value:
        if isinstance(item, tuple):
            out[name] = [_num(v) for v in item]
        elif isinstance(item, str):
            out[name] = _enum(item, _DETAIL_ENUMS.get(name, TERMINAL_BASES))
        else:
            out[name] = _num(item)
    return out


def _bool(value: Any) -> bool | None:
    return value if isinstance(value, bool) else None


def _enum(value: Any, allowed: frozenset[str]) -> str | None:
    return value if isinstance(value, str) and value in allowed else None


def _missed(missed: Any, stored_day: Any, stored_record: Any) -> dict[str, Any]:
    """The hindsight missed-value block (never an achievable gain).

    The in-memory report wins; else the newest stored day evaluation; else a
    ``reason``. ``lost_eur`` is numeric or ``None``.
    """
    bound = _enum(getattr(missed, "bound_label", None), BOUND_LABELS)
    out: dict[str, Any] = {
        "lost_eur": None,
        "bound_label": bound,
        "day": None,
        "regret_eur": None,
        "source": None,
        "reason": None,
    }
    if missed is not None:
        out["lost_eur"] = _num(getattr(missed, "lost_eur", None))
        out["source"] = "memory"
        if out["lost_eur"] is None:
            out["reason"] = "not_computed"
        return out
    if not isinstance(stored_record, dict):
        out["reason"] = "no_closed_day"
        return out
    out["day"] = stored_day if isinstance(stored_day, str) else None
    out["source"] = "stored"
    regret = stored_record.get("regret_eur")
    regret = regret if isinstance(regret, dict) else {}
    out["regret_eur"] = out["lost_eur"] = _num(regret.get("value"))
    if out["lost_eur"] is None:
        out["reason"] = _enum(regret.get("reason"), MISSED_REASONS) or "not_computed"
    stored_bound = stored_record.get("bound_label")
    out["bound_label"] = (
        {
            "upper_bound": "upper-bound",
            "near_upper_bound": "near-upper-bound",
        }.get(stored_bound)
        if isinstance(stored_bound, str)
        else None
    )
    return out


COMPARISON_NUMBERS = (
    "realised_cost_eur",
    "baseline_cost_eur",
    "hindsight_cost_eur",
    "regret_eur",
)


def _stored_figure(
    section: Any, key: str
) -> tuple[float | None, str | None, str | None]:
    """``(value, label, reason)`` of one stored ``{value, label}`` figure."""
    item = section.get(key) if isinstance(section, dict) else None
    if not isinstance(item, dict):
        return None, None, None
    value = _num(item.get("value"))
    label = item.get("label")
    label = label if isinstance(label, str) and label in VALUE_LABELS else None
    reason = item.get("reason")
    reason = reason if isinstance(reason, str) and reason in MISSED_REASONS else None
    return value, label if value is not None else None, reason


ASSUMPTIONS_REF = "comparison.assumptions"
#: Section -> the stored figure that carries that section's own input values.
_ASSUMPTION_SECTIONS = {
    "realised": "realised_cost_eur",
    "baseline": "baseline_cost_eur",
    "hindsight": "hindsight_cost_eur",
    "issued_plan": "issued_plan_cost_eur",
}
_ASSUMPTION_FIELDS = ("round_trip_percent", "wear_eur_per_dc_kwh")
_ASSUMPTION_SOURCES = ("round_trip_source", "wear_source")


def _assumption_set(raw: Any) -> dict[str, Any] | None:
    """The one resolved set (numbers and short source names only), or ``None``."""
    if not isinstance(raw, dict):
        return None
    out: dict[str, Any] = {}
    for key in _ASSUMPTION_FIELDS:
        out[key] = _num(raw.get(key))
    for key in _ASSUMPTION_SOURCES:
        value = raw.get(key)
        out[key] = value if isinstance(value, str) and len(value) <= 64 else None
    return out if any(v is not None for v in out.values()) else None


def _comparison(
    stored_day: Any,
    stored_record: Any,
    stored_regret: Any = None,
    *,
    assumptions: Any = None,
    reserve_kwh: float | None = None,
) -> dict[str, Any]:
    """The settlement of the last closed day, in EUR, from the stored records.

    Realised cost, plan-free baseline (self-consumption), hindsight optimum and
    regret come from the stored evaluation; the issued-plan cost from the regret
    ladder when it has it. Each figure keeps the label of its stored record.
    ``saving_vs_baseline_eur`` is baseline minus realised. The end SoC of the
    realised and the baseline run is reported so the cost difference is not
    read without the SoC difference. The baseline has no reserve floor (it
    discharges to the physical floor): ``baseline_reserve_respected`` and
    ``baseline_end_soc_below_reserve_kwh`` compare its end SoC with the
    *current* reserve ``reserve_kwh`` (diagnostic only, no euro amount).
    """
    out: dict[str, Any] = {
        "day": None,
        **dict.fromkeys(COMPARISON_NUMBERS),
        "issued_plan_cost_eur": None,
        "saving_vs_baseline_eur": None,
        "basis": None,
        "realised_end_soc_kwh": None,
        "baseline_end_soc_kwh": None,
        "baseline_reserve_respected": None,
        "baseline_end_soc_below_reserve_kwh": None,
        "labels": {},
        "assumptions": None,
        "sections": {},
        "assumptions_mismatch": False,
        "assumptions_mismatch_fields": [],
        "flags": [],
        "hindsight_vs_baseline": None,
        "reason": None,
        "coverage_quarters": None,
        "planning_regret_drivers": None,
    }
    if not isinstance(stored_record, dict):
        out["reason"] = "no_closed_day"
        return out
    out["day"] = stored_day if isinstance(stored_day, str) else None
    labels: dict[str, str | None] = {}
    reasons: list[str] = []
    for key in COMPARISON_NUMBERS:
        value, label, reason = _stored_figure(stored_record, key)
        out[key] = value
        labels[key] = label
        if value is None:
            reasons.append(reason or "not_computed")
    steps = stored_regret.get("steps") if isinstance(stored_regret, dict) else None
    issued, issued_label, _ = _stored_figure(steps, "issued")
    out["issued_plan_cost_eur"] = issued
    out["planning_regret_drivers"] = planning_regret_drivers(stored_regret)
    labels["issued_plan_cost_eur"] = issued_label
    soc = stored_record.get("end_soc_kwh")
    for name in ("realised", "baseline"):
        value, label, _ = _stored_figure(soc, name)
        out[f"{name}_end_soc_kwh"] = value
        labels[f"{name}_end_soc_kwh"] = label
    realised, baseline = out["realised_cost_eur"], out["baseline_cost_eur"]
    if realised is not None and baseline is not None:
        out["saving_vs_baseline_eur"] = round(baseline - realised, 6)
        out["basis"] = "baseline_cost_minus_realised_cost"
        labels["saving_vs_baseline_eur"] = (
            "derived"
            if labels["realised_cost_eur"] == labels["baseline_cost_eur"] == "derived"
            else "model"
        )
    baseline_soc = out["baseline_end_soc_kwh"]
    if baseline_soc is not None and reserve_kwh is not None:
        below = max(reserve_kwh - baseline_soc, 0.0)
        out["baseline_end_soc_below_reserve_kwh"] = round(below, 6)
        out["baseline_reserve_respected"] = below == 0.0
        labels["baseline_reserve_respected"] = "model"
        labels["baseline_end_soc_below_reserve_kwh"] = "model"
        out["flags"].append("baseline_reserve_is_current_reserve")
    out["labels"] = labels
    out["reason"] = reasons[0] if reasons else None
    block = _assumption_set(
        assumptions if assumptions is not None else stored_record.get("assumptions")
    )
    out["assumptions"] = block
    if block is None:
        out["flags"].append("assumptions_unrecorded")
    coverage = stored_record.get("coverage_quarters")
    out["coverage_quarters"] = (
        coverage
        if isinstance(coverage, int) and not isinstance(coverage, bool)
        else None
    )
    stored_flags = stored_record.get("flags")
    if isinstance(stored_flags, list) and "partial_coverage" in stored_flags:
        out["flags"].append("partial_coverage")
    if (
        isinstance(stored_flags, list)
        and "hindsight_worse_than_baseline" in stored_flags
    ):
        out["flags"].append("hindsight_worse_than_baseline")
    gaps = stored_record.get("hindsight_vs_baseline")
    out["hindsight_vs_baseline"] = dict(gaps) if isinstance(gaps, dict) else None
    fig_sources = {
        "realised": stored_record,
        "baseline": stored_record,
        "hindsight": stored_record,
        "issued_plan": steps,
    }
    differing: list[str] = []
    for name, key in _ASSUMPTION_SECTIONS.items():
        container = fig_sources[name]
        item = (
            container.get("issued")
            if name == "issued_plan" and isinstance(container, dict)
            else container.get(key)
            if isinstance(container, dict)
            else None
        )
        fields = _section_mismatch(block, item)
        out["sections"][name] = {
            "assumptions_ref": ASSUMPTIONS_REF,
            "assumptions_mismatch": bool(fields),
            "assumptions_mismatch_fields": fields,
        }
        differing += [f for f in fields if f not in differing]
    out["assumptions_mismatch"] = bool(differing)
    out["assumptions_mismatch_fields"] = differing
    return out


def _section_mismatch(block: dict[str, Any] | None, item: Any) -> list[str]:
    """Fields where a stored figure recorded another value than the block's set."""
    if block is None or not isinstance(item, dict):
        return []
    fields = []
    for key in _ASSUMPTION_FIELDS:
        own, ref = _num(item.get(key)), block.get(key)
        if own is not None and ref is not None and abs(own - ref) > 1e-9:
            fields.append(key)
    return fields


def _count(value: Any) -> int | None:
    ok = isinstance(value, int) and not isinstance(value, bool) and value >= 0
    return value if ok else None


def _iso(value: Any) -> str | None:
    """An ISO timestamp string as is; anything else (free text) becomes None."""
    if not isinstance(value, str):
        return None
    try:
        datetime.fromisoformat(value)
    except ValueError:
        return None
    return value


def _price_fill(fill: Any) -> dict[str, Any]:
    """Counts and a closed enum only: no entity ids, no free text."""
    get = fill.get if isinstance(fill, dict) else (lambda _key: None)
    return {
        "filled_quarters": _count(get("filled_quarters")),
        "total_quarters": _count(get("total_quarters")),
        "source": _enum(get("source"), PRICE_SOURCES),
        "forecast_first_start": _iso(get("forecast_first_start")),
        "forecast_last_start": _iso(get("forecast_last_start")),
        "supplier_series_end": _iso(get("supplier_series_end")),
        "filled_with_published_market": _count(get("filled_with_published_market")),
        "supplier_today_state": _enum(get("supplier_today_state"), SUPPLIER_STATES),
        "supplier_tomorrow_state": _enum(
            get("supplier_tomorrow_state"), SUPPLIER_STATES
        ),
        "forecast_mode": _enum(get("forecast_mode"), FORECAST_MODES),
        "forecast_history_days": _count(get("forecast_history_days")),
        "forecast_quality": _enum(get("forecast_quality"), FORECAST_QUALITIES),
        "prices_estimated": (
            get("prices_estimated")
            if isinstance(get("prices_estimated"), bool)
            else None
        ),
        "first_estimated_start": _iso(get("first_estimated_start")),
        "estimated_cap_shadow": _estimated_cap_shadow(get("estimated_cap_shadow")),
    }


def _estimated_cap_shadow(shadow: Any) -> dict[str, Any] | None:
    """The read-only estimated-price cap figures: five scalars, or None."""
    if not isinstance(shadow, dict):
        return None
    get = shadow.get
    return {
        "estimated_quarters": _count(get("estimated_quarters")),
        "estimated_mean_eur_kwh": _num(get("estimated_mean_eur_kwh")),
        "capped_mean_eur_kwh": _num(get("capped_mean_eur_kwh")),
        "reference_mean_eur_kwh": _num(get("reference_mean_eur_kwh")),
        "quarters_lowered": _count(get("quarters_lowered")),
    }


def _curtailment(curtail: Any) -> dict[str, Any] | None:
    """The shadow curtailment number; always marked not executable."""
    if curtail is None:
        return None
    return {
        "eur": _num(getattr(curtail, "eur", None)),
        "kwh_curtailed": _num(getattr(curtail, "kwh_curtailed", None)),
        "executable": False,
    }


R2_BASES = frozenset({"holdout", "in_sample"})
_BUCKET_KEY = re.compile(r"^[0-9]{1,3}h$")


def _weather_quality(block: Any) -> dict[str, Any] | None:
    """Serialise the weather quality block; ``None`` without any temperature pair."""
    if not isinstance(block, dict):
        return None
    raw = block.get("mae_by_lead")
    mae: dict[str, float | None] = {}
    if isinstance(raw, dict):
        for key, value in raw.items():
            if isinstance(key, str) and _BUCKET_KEY.match(key):
                mae[key] = _num(value)
    known = [(v, k) for k, v in mae.items() if v is not None]
    worst = max(known) if known else None
    basis = _enum(block.get("r2_basis"), R2_BASES)
    n = block.get("n")
    return {
        "mae_by_lead": mae,
        "worst_bucket": (
            {"bucket": worst[1], "mae": worst[0]} if worst is not None else None
        ),
        "load_r2_with_weather": _num(block.get("load_r2_with_weather")),
        "load_r2_without_weather": _num(block.get("load_r2_without_weather")),
        "r2_basis": basis,
        "n": n if isinstance(n, int) and not isinstance(n, bool) else None,
        "note": (
            "upper estimate (in-sample)"
            if basis == "in_sample"
            else "holdout estimate"
            if basis == "holdout"
            else None
        ),
    }


def insight_report(
    snapshot: Any,
    quality: Any,
    missed: Any,
    price_fill: Any = None,
    curtail: Any = None,
    weather_quality: Any = None,
    trading_gain: Any = None,
    stored_day: Any = None,
    stored_record: Any = None,
    stored_regret: Any = None,
    assumptions: Any = None,
    reserve_kwh: float | None = None,
) -> dict[str, Any]:
    """Return the JSON-serialisable insight block."""

    def snap(name: str) -> Any:
        return getattr(snapshot, name, None)

    cash_today = _num(snap("net_today_eur"))
    stored_today = _num(snap("soc_revaluation_today_eur"))
    calibrated = getattr(quality, "calibrated", None)
    n = getattr(quality, "n", None)
    share = _num(terminal_share(snap("plan_terminal_value_eur"), _num(trading_gain)))
    breakeven = _num(snap("plan_terminal_breakeven_avoided_ac_eur_kwh"))
    return {
        "active_strategy": _enum(snap("active_strategy"), STRATEGIES),
        "fallback_reason": _enum(snap("fallback_reason"), FALLBACK_REASONS),
        "solve_time_ms": _num(snap("solve_time_ms")),
        "plan_horizon_h": _num(snap("plan_horizon_h")),
        "plan_net_cost_eur": _num(snap("plan_net_cost_eur")),
        "plan_terminal_value_eur": _num(snap("plan_terminal_value_eur")),
        "plan_terminal_slope_eur_kwh": _num(snap("plan_terminal_slope_eur_kwh")),
        "plan_terminal_basis": _enum(snap("plan_terminal_basis"), TERMINAL_BASES),
        "plan_terminal_share": share,
        "plan_terminal_detail": _detail(snap("plan_terminal_detail")),
        "plan_objective_breakdown": _detail(snap("plan_objective_breakdown")),
        "plan_terminal_breakeven_avoided_ac_eur_kwh": breakeven,
        "plan_terminal_share_explanation": (
            {"unit": "ratio", **terminal_share_texts(share, breakeven)}
            if share is not None and share > TERMINAL_SHARE_EXPLAIN_ABOVE
            else None
        ),
        "plan_horizon_steps": _num(snap("plan_horizon_steps")),
        "plan_horizon_limit_reason": _enum(
            snap("plan_horizon_limit_reason"), HORIZON_LIMIT_REASONS
        ),
        "plan_day2_pv_used": _bool(snap("plan_day2_pv_used")),
        "net_today_eur": _num(snap("net_today_eur")),
        "net_month_eur": _num(snap("net_month_eur")),
        "cash_result_today_eur": cash_today,
        "stored_value_today_eur": stored_today,
        "net_incl_stored_value_today_eur": (
            None
            if cash_today is None or stored_today is None
            else cash_today + stored_today
        ),
        "comparison": _comparison(
            stored_day,
            stored_record,
            stored_regret,
            assumptions=assumptions,
            reserve_kwh=reserve_kwh,
        ),
        "forecast_quality": {
            "coverage": _num(getattr(quality, "coverage", None)),
            "bias": _num(getattr(quality, "bias", None)),
            "n": n if isinstance(n, int) and not isinstance(n, bool) else None,
            "calibrated": calibrated if isinstance(calibrated, bool) else None,
        },
        "missed": _missed(missed, stored_day, stored_record),
        "price_fill": _price_fill(price_fill),
        "curtailment": _curtailment(curtail),
        "weather_quality": _weather_quality(weather_quality),
        "trading_gain_vs_self_consumption_eur": _num(trading_gain),
        "trading_gain_explanation": {
            "unit": "EUR",
            "en": TRADING_GAIN_TEXT_EN,
            "nl": TRADING_GAIN_TEXT_NL,
        },
    }
