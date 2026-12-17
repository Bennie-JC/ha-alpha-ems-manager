"""Insight block for the diagnostics download (pure Python, aggregates only).

Every unknown value is ``None``. Strings are checked against closed sets, so a
stray entity id or free text can never leave through a shared download.
"""

from __future__ import annotations

import re
from typing import Any

from .decision_text import TRADING_GAIN_TEXT_EN, TRADING_GAIN_TEXT_NL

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


def _comparison(comparison: Any) -> dict[str, float | None]:
    """``comparison`` is the a=DP, b=LP record; its net values are SoC-adjusted."""
    if comparison is None:
        return {
            "delta_eur": None,
            "soc_adjusted_delta_eur": None,
            "dp_end_soc_kwh": None,
            "lp_end_soc_kwh": None,
        }
    adjusted = _num(getattr(comparison, "delta_eur", None))
    dp_end = _num(getattr(comparison, "a_end_soc_kwh", None))
    lp_end = _num(getattr(comparison, "b_end_soc_kwh", None))
    price = _num(getattr(comparison, "soc_price_eur_kwh", None))
    raw = None
    if adjusted is not None and dp_end is not None and lp_end is not None:
        raw = adjusted - (dp_end - lp_end) * (price or 0.0)
    return {
        "delta_eur": raw,
        "soc_adjusted_delta_eur": adjusted,
        "dp_end_soc_kwh": dp_end,
        "lp_end_soc_kwh": lp_end,
    }


def _count(value: Any) -> int | None:
    ok = isinstance(value, int) and not isinstance(value, bool) and value >= 0
    return value if ok else None


def _price_fill(fill: Any) -> dict[str, Any]:
    """Counts and a closed enum only: no entity ids, no free text."""
    get = fill.get if isinstance(fill, dict) else (lambda _key: None)
    return {
        "filled_quarters": _count(get("filled_quarters")),
        "total_quarters": _count(get("total_quarters")),
        "source": _enum(get("source"), PRICE_SOURCES),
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
    comparison: Any,
    quality: Any,
    missed: Any,
    price_fill: Any = None,
    curtail: Any = None,
    weather_quality: Any = None,
    trading_gain: Any = None,
    stored_day: Any = None,
    stored_record: Any = None,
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
        "comparison": _comparison(comparison),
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
