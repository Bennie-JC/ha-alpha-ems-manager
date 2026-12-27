"""Promotion status of the weather load model (pure, read-only, no I/O).

Answers one question: has the challenger earned control of the plan? It reads
the same-basis daily record window of the challenger gate
(``challenger.read_gate(state)["recent"]``) and never raises. Nothing reads it
for control yet. It is not latching: it is recomputed from the window on every
call, so a later bad stretch withdraws the promotion.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from datetime import date, timedelta
from typing import Any

from .challenger import _parse_record

PROMOTION_MIN_DAYS = 14
# The newest record may be at most this many days older than ``today``.
PROMOTION_GRACE_DAYS = 2
PROMOTION_MAX_BIAS_PCT = 10.0
# Challenger |bias| may exceed champion |bias| by at most this many points.
PROMOTION_MAX_BIAS_WORSE_PP = 2.0
PROMOTION_MIN_MAE_GAIN_PCT = 5.0
PROMOTION_MIN_DAYS_BETTER = 10


def promotion_thresholds() -> dict[str, float | int]:
    return {
        "min_days": PROMOTION_MIN_DAYS,
        "grace_days": PROMOTION_GRACE_DAYS,
        "max_bias_pct": PROMOTION_MAX_BIAS_PCT,
        "max_bias_worse_pp": PROMOTION_MAX_BIAS_WORSE_PP,
        "min_mae_gain_pct": PROMOTION_MIN_MAE_GAIN_PCT,
        "min_days_better": PROMOTION_MIN_DAYS_BETTER,
    }


def _result(reason: str, **values: Any) -> dict[str, Any]:
    out: dict[str, Any] = {
        "days": 0,
        "window_days": PROMOTION_MIN_DAYS,
        "champion_mae": None,
        "challenger_mae": None,
        "mae_gain_pct": None,
        "champion_bias": None,
        "challenger_bias": None,
        "days_better": 0,
        "criterion_met": reason == "met",
        "reason": reason,
        "thresholds": promotion_thresholds(),
    }
    out.update(values)
    return out


def _usable(records: Any) -> list[dict[str, Any]]:
    if not isinstance(records, list | tuple):
        return []
    by_day: dict[str, dict[str, Any]] = {}
    for item in records:
        rec = _parse_record(item)
        if rec is None or rec["n"] <= 0:
            continue
        if rec["champion_bias_pct"] is None or rec["challenger_bias_pct"] is None:
            continue
        by_day[rec["day"]] = rec
    return [by_day[d] for d in sorted(by_day)]


def _newest_run(recs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    run: list[dict[str, Any]] = []
    for rec in reversed(recs):
        if run and date.fromisoformat(rec["day"]) != date.fromisoformat(
            run[0]["day"]
        ) - timedelta(days=1):
            break
        run.insert(0, rec)
    return run


def promotion_status(records: Any, today: Any) -> dict[str, Any]:
    """Return the promotion status; ``criterion_met`` only when all pass."""
    try:
        return _status(records, today)
    except Exception:
        return _result("collecting_days")


def _status(records: Any, today: Any) -> dict[str, Any]:
    if isinstance(records, Mapping) or not isinstance(today, date):
        return _result("collecting_days")
    run = _newest_run(_usable(records))
    if not run:
        return _result("collecting_days")
    newest = date.fromisoformat(run[-1]["day"])
    if newest < today - timedelta(days=PROMOTION_GRACE_DAYS):
        return _result("collecting_days", days=len(run))
    if len(run) < PROMOTION_MIN_DAYS:
        return _result("collecting_days", days=len(run))
    window = run[-PROMOTION_MIN_DAYS:]
    total = sum(r["n"] for r in window)

    def pooled(key: str) -> float:
        return sum(r[key] * r["n"] for r in window) / total

    champ_mae = pooled("champion_mae_kwh")
    chal_mae = pooled("challenger_mae_kwh")
    champ_bias = pooled("champion_bias_pct")
    chal_bias = pooled("challenger_bias_pct")
    gain = (champ_mae - chal_mae) / champ_mae * 100.0 if champ_mae > 0 else None
    better = sum(1 for r in window if r["challenger_mae_kwh"] < r["champion_mae_kwh"])
    if abs(chal_bias) > PROMOTION_MAX_BIAS_PCT:
        reason = "challenger_bias_too_high"
    elif abs(chal_bias) - abs(champ_bias) > PROMOTION_MAX_BIAS_WORSE_PP:
        reason = "bias_worse_than_champion"
    elif gain is None or not math.isfinite(gain) or gain < PROMOTION_MIN_MAE_GAIN_PCT:
        reason = "mae_gain_too_small"
    elif better < PROMOTION_MIN_DAYS_BETTER:
        reason = "too_few_days_better"
    else:
        reason = "met"
    return _result(
        reason,
        days=len(window),
        champion_mae=champ_mae,
        challenger_mae=chal_mae,
        mae_gain_pct=gain,
        champion_bias=champ_bias,
        challenger_bias=chal_bias,
        days_better=better,
    )
