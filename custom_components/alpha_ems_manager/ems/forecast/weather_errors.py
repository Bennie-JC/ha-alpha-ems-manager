"""Raw weather forecast issues kept for error learning (pure, stdlib only).

``weather["issues"]`` holds the newest 48 issues, sorted ascending by
``issued_at``. An issue is ``{issued_at, start, step_minutes, t_c}`` with the
raw, uncorrected quarter temperatures, so forecast errors are scored honestly.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from datetime import datetime
from typing import Any

from .types import ForecastSeries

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
