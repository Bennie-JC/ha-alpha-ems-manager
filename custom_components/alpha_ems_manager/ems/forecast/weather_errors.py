"""Raw weather forecast issues kept for error learning (pure, stdlib only).

``weather["issues"]`` holds the newest 48 issues, sorted ascending by
``issued_at``. An issue is ``{issued_at, start, step_minutes, t_c}`` with the
raw, uncorrected quarter temperatures, so forecast errors are scored honestly.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any

from .types import ForecastSeries
from .weather_sigma import sigma_k

ISSUES_KEY = "issues"
ISSUE_CAP = 48
MAX_POINTS = 400


def push_issue(
    section: Mapping[str, Any], issue: Mapping[str, Any], cap: int = ISSUE_CAP
) -> dict[str, Any]:
    """Return a new weather section with ``issue`` added; never mutates input.

    Non-finite temperatures are dropped and the series is cut to its first
    ``MAX_POINTS``. An issue with a stored ``issued_at`` replaces that one; the
    list stays sorted by ``issued_at`` and the oldest are evicted beyond ``cap``.
    """
    clean = {
        "issued_at": issue["issued_at"],
        "start": issue["start"],
        "step_minutes": issue.get("step_minutes", 15),
        "t_c": [
            float(v)
            for v in issue.get("t_c", ())
            if isinstance(v, (int, float))
            and not isinstance(v, bool)
            and math.isfinite(v)
        ][:MAX_POINTS],
    }
    stored = section.get(ISSUES_KEY)
    kept = [
        i
        for i in (stored if isinstance(stored, list) else [])
        if isinstance(i, Mapping) and i.get("issued_at") != clean["issued_at"]
    ]
    kept.append(clean)
    kept.sort(key=lambda i: datetime.fromisoformat(i["issued_at"]))
    return {**section, ISSUES_KEY: [dict(i) for i in kept[-cap:]]}


def to_series(issue: Mapping[str, Any]) -> ForecastSeries:
    """One series per issue with degenerate bands (p10 = p50 = p90)."""
    values = tuple(float(v) for v in issue["t_c"])
    return ForecastSeries(
        issued_at=datetime.fromisoformat(issue["issued_at"]),
        start=datetime.fromisoformat(issue["start"]),
        step_minutes=int(issue["step_minutes"]),
        p10=values,
        p50=values,
        p90=values,
    )


# ---------------------------------------------------------------- learning
# Half-open lead buckets in hours: (lower bound, default-sigma lead).
BUCKETS: tuple[tuple[float, float], ...] = (
    (0.0, 3.0),
    (6.0, 9.0),
    (12.0, 18.0),
    (24.0, 36.0),
    (48.0, 72.0),
    (96.0, 120.0),
)
MIN_PAIRS = 48
SHRINK_K = 20
BIAS_CLAMP_K = 3.0
_HOUR_S = 3600


def bucket_index(lead_h: float) -> int:
    """Index of the half-open bucket holding ``lead_h`` (>= 0)."""
    index = 0
    for i, (lower, _) in enumerate(BUCKETS):
        if lead_h >= lower:
            index = i
    return index


def _hour_floor(ts: float) -> int:
    return int(ts // _HOUR_S) * _HOUR_S


def _forecast_hours(issue: Mapping[str, Any]) -> dict[int, float]:
    """Mean of the quarter values per UTC hour start (epoch seconds)."""
    start = datetime.fromisoformat(issue["start"]).timestamp()
    step = int(issue["step_minutes"]) * 60
    sums: dict[int, list[float]] = {}
    for i, value in enumerate(issue["t_c"]):
        sums.setdefault(_hour_floor(start + i * step), []).append(float(value))
    return {hour: sum(v) / len(v) for hour, v in sums.items()}


def residuals_by_bucket(
    issues: list[Any], obs: Mapping[int, float], now_ts: float
) -> list[list[float]]:
    """Causal ``forecast - observed`` residuals per lead bucket.

    ``obs`` maps a UTC hour start (epoch seconds) to its observed mean. A pair
    needs lead >= 0 and an observation hour that is complete at ``now_ts``.
    """
    out: list[list[float]] = [[] for _ in BUCKETS]
    for issue in issues:
        try:
            issue_ts = _hour_floor(
                datetime.fromisoformat(issue["issued_at"]).timestamp()
            )
            hours = _forecast_hours(issue)
        except (KeyError, TypeError, ValueError):
            continue
        for valid_ts, forecast in hours.items():
            observed = obs.get(valid_ts)
            if observed is None or valid_ts < issue_ts or valid_ts + _HOUR_S > now_ts:
                continue
            out[bucket_index((valid_ts - issue_ts) / _HOUR_S)].append(
                forecast - observed
            )
    return out


def _previous_entry(previous: Any, key: str) -> Mapping[str, Any] | None:
    """The stored bucket entry when it holds a finite bias and sigma."""
    entry = previous.get(key) if isinstance(previous, Mapping) else None
    if not isinstance(entry, Mapping):
        return None
    for name in ("bias_k", "sigma_k"):
        value = entry.get(name)
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return None
        if not math.isfinite(value):
            return None
    return entry


def learn_error_table(
    issues: list[Any],
    obs: Mapping[int, float],
    now_ts: float,
    previous: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Learn ``{lower_bound_h: {n, bias_k, sigma_k}}`` per lead bucket.

    Bias is the mean residual shrunk by ``n / (n + 20)`` and clamped to
    +-3 K; sigma is the population std about the raw mean. A bucket with
    fewer than 48 pairs keeps the bias and sigma of ``previous`` (marked
    ``kept: true``, carrying its ``last_trusted_day``); without a usable
    previous entry it gets bias 0 and the default sigma at its mid lead.
    A recomputed bucket records today's UTC date as ``last_trusted_day``.
    """
    today = datetime.fromtimestamp(now_ts, tz=UTC).date().isoformat()
    table: dict[str, Any] = {}
    for (lower, mid), residuals in zip(
        BUCKETS, residuals_by_bucket(issues, obs, now_ts), strict=True
    ):
        n = len(residuals)
        key = str(int(lower))
        if n >= MIN_PAIRS:
            raw = sum(residuals) / n
            bias = max(-BIAS_CLAMP_K, min(BIAS_CLAMP_K, raw * n / (n + SHRINK_K)))
            sigma = math.sqrt(sum((r - raw) ** 2 for r in residuals) / n)
            table[key] = {
                "n": n,
                "bias_k": bias,
                "sigma_k": sigma,
                "last_trusted_day": today,
            }
            continue
        old = _previous_entry(previous, key)
        if old is None:
            table[key] = {"n": n, "bias_k": 0.0, "sigma_k": sigma_k(mid)}
        else:
            table[key] = {
                "n": n,
                "bias_k": float(old["bias_k"]),
                "sigma_k": float(old["sigma_k"]),
                "kept": True,
                "last_trusted_day": old.get("last_trusted_day"),
            }
    return table
