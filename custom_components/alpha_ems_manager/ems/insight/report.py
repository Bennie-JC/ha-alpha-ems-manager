"""Insight block for the diagnostics download (pure Python, aggregates only).

Every unknown value is ``None``. Strings are checked against closed sets, so a
stray entity id or free text can never leave through a shared download.
"""

from __future__ import annotations

from typing import Any

STRATEGIES = frozenset({"lp", "dp", "native", "off"})
FALLBACK_REASONS = frozenset(
    {
        "solver_failed",
        "solver_timeout",
        "inputs_missing",
        "not_configured",
        "stale_prices",
        "stale_pv_forecast",
        "modelled_prices_only",
    }
)
BOUND_LABELS = frozenset({"upper-bound", "near-upper-bound"})
PRICE_SOURCES = frozenset({"supplier", "local_forecast"})


def _num(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if value == value and abs(value) != float("inf") else None


def _enum(value: Any, allowed: frozenset[str]) -> str | None:
    return value if isinstance(value, str) and value in allowed else None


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


def insight_report(
    snapshot: Any,
    comparison: Any,
    quality: Any,
    missed: Any,
    price_fill: Any = None,
    curtail: Any = None,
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
        "net_today_eur": _num(snap("net_today_eur")),
        "net_month_eur": _num(snap("net_month_eur")),
        "comparison": _comparison(comparison),
        "forecast_quality": {
            "coverage": _num(getattr(quality, "coverage", None)),
            "bias": _num(getattr(quality, "bias", None)),
            "n": n if isinstance(n, int) and not isinstance(n, bool) else None,
            "calibrated": calibrated if isinstance(calibrated, bool) else None,
        },
        "missed": {
            "lost_eur": _num(getattr(missed, "lost_eur", None)),
            "bound_label": _enum(getattr(missed, "bound_label", None), BOUND_LABELS),
        },
        "price_fill": _price_fill(price_fill),
        "curtailment": _curtailment(curtail),
    }
