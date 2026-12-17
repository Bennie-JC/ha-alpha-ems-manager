"""Insight block for the diagnostics download (pure Python, aggregates only).

Every unknown value is ``None``. Strings are checked against closed sets, so a
stray entity id or free text can never leave through a shared download.
"""

from __future__ import annotations

import re
from datetime import datetime
from typing import Any

from .decision_text import TRADING_GAIN_TEXT_EN, TRADING_GAIN_TEXT_NL
from .value_labels import VALUE_LABELS

STRATEGIES = frozenset({"lp", "dp", "native", "off"})
TERMINAL_BASES = frozenset(
    {
        "conservative_outlook",
        "horizon_tail",
        "scenario_tail",
        "none_unconfirmed_tariffs",
        "none",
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


def _comparison(
    stored_day: Any, stored_record: Any, stored_regret: Any = None
) -> dict[str, Any]:
    """The settlement of the last closed day, in EUR, from the stored records.

    Realised cost, plan-free baseline (self-consumption), hindsight optimum and
    regret come from the stored evaluation; the issued-plan cost from the regret
    ladder when it has it. Each figure keeps the label of its stored record.
    ``saving_vs_baseline_eur`` is baseline minus realised. The end SoC of the
    realised and the baseline run is reported so the cost difference is not
    read without the SoC difference.
    """
    out: dict[str, Any] = {
        "day": None,
        **dict.fromkeys(COMPARISON_NUMBERS),
        "issued_plan_cost_eur": None,
        "saving_vs_baseline_eur": None,
        "realised_end_soc_kwh": None,
        "baseline_end_soc_kwh": None,
        "labels": {},
        "reason": None,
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
    labels["issued_plan_cost_eur"] = issued_label
    soc = stored_record.get("end_soc_kwh")
    for name in ("realised", "baseline"):
        value, label, _ = _stored_figure(soc, name)
        out[f"{name}_end_soc_kwh"] = value
        labels[f"{name}_end_soc_kwh"] = label
    realised, baseline = out["realised_cost_eur"], out["baseline_cost_eur"]
    if realised is not None and baseline is not None:
        out["saving_vs_baseline_eur"] = round(baseline - realised, 6)
        labels["saving_vs_baseline_eur"] = (
            "derived"
            if labels["realised_cost_eur"] == labels["baseline_cost_eur"] == "derived"
            else "model"
        )
    out["labels"] = labels
    out["reason"] = reasons[0] if reasons else None
    return out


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
) -> dict[str, Any]:
    """Return the JSON-serialisable insight block."""

    def snap(name: str) -> Any:
        return getattr(snapshot, name, None)

    calibrated = getattr(quality, "calibrated", None)
    n = getattr(quality, "n", None)
    return {
        "active_strategy": _enum(snap("active_strategy"), STRATEGIES),
        "fallback_reason": _enum(snap("fallback_reason"), FALLBACK_REASONS),
        "solve_time_ms": _num(snap("solve_time_ms")),
        "plan_horizon_h": _num(snap("plan_horizon_h")),
        "plan_net_cost_eur": _num(snap("plan_net_cost_eur")),
        "plan_terminal_value_eur": _num(snap("plan_terminal_value_eur")),
        "plan_terminal_slope_eur_kwh": _num(snap("plan_terminal_slope_eur_kwh")),
        "plan_terminal_basis": _enum(snap("plan_terminal_basis"), TERMINAL_BASES),
        "net_today_eur": _num(snap("net_today_eur")),
        "net_month_eur": _num(snap("net_month_eur")),
        "comparison": _comparison(stored_day, stored_record, stored_regret),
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
