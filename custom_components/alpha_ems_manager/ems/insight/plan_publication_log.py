"""Bounded, in-memory log of published plan targets (record-only, pure).

Each distinct publication (execution targets plus the LP plan rows) is kept in
a small ring so a reader can see what was announced and when. Nothing here
reads or writes a device, a store or the clock: the caller passes ``now``, and
the module is not wired into any live path.

Inputs are shaped like ``coordinator.execution_targets`` (targets with a
``quarter_schedule``) and the rows of ``ems_plan_view.lp_series_rows``. Only
whitelisted keys are copied, floats are rounded to 3 decimals and strings are
cut to 64 characters. Malformed input never raises.
"""

from __future__ import annotations

import hashlib
import json
from collections import deque
from datetime import datetime
from typing import Any

SCHEMA = 1
PUBLICATION_LIMIT = 8
PLAN_ROWS_LIMIT = 96
MAX_SERIALISED_CHARS = 60000
_STR_LIMIT = 64

_TARGET_STR_KEYS = ("campaign_id", "intent", "window_start")
_TARGET_NUM_KEYS = ("battery_target_kwh", "grid_target_kwh")
_QUARTER_NUM_KEYS = (
    "battery_kwh",
    "grid_authorised_kwh",
    "grid_export_target_kwh",
)
_PLAN_ROW_STR_KEYS = ("start", "action")
_PLAN_ROW_NUM_KEYS = ("battery_kw", "import_price", "export_price")


def _clean(value: Any) -> Any:
    """Return a JSON-safe scalar: rounded float, truncated string, else None."""
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        number = float(value)
        if number != number or number in (float("inf"), float("-inf")):
            return None
        return round(number, 3)
    if isinstance(value, datetime):
        return value.isoformat()[:_STR_LIMIT]
    if isinstance(value, str):
        return value[:_STR_LIMIT]
    return None


def _pick(source: Any, str_keys: tuple[str, ...], num_keys: tuple[str, ...]) -> dict:
    """Copy exactly the whitelisted keys; absent or malformed values are None."""
    if not isinstance(source, dict):
        source = {}
    row: dict[str, Any] = {}
    for key in str_keys:
        value = source.get(key)
        row[key] = _clean(value) if isinstance(value, (str, datetime)) else None
    for key in num_keys:
        value = source.get(key)
        row[key] = (
            _clean(value)
            if isinstance(value, (int, float)) and not isinstance(value, bool)
            else None
        )
    return row


def _quarter(row: Any) -> dict[str, Any]:
    out = _pick(row, ("start",), _QUARTER_NUM_KEYS)
    source = row if isinstance(row, dict) else {}
    executable = source.get("executable")
    out["executable"] = executable if isinstance(executable, bool) else None
    reason = source.get("not_executable")
    out["not_executable"] = reason[:_STR_LIMIT] if isinstance(reason, str) else None
    return out


def _target(target: Any) -> dict[str, Any]:
    out = _pick(target, _TARGET_STR_KEYS, _TARGET_NUM_KEYS)
    schedule = target.get("quarter_schedule") if isinstance(target, dict) else None
    rows = schedule if isinstance(schedule, (list, tuple)) else ()
    out["quarters"] = [_quarter(row) for row in rows[:PLAN_ROWS_LIMIT]]
    return out


def _plan_rows(plan_rows: Any) -> list[dict[str, Any]]:
    rows = plan_rows if isinstance(plan_rows, (list, tuple)) else ()
    return [
        _pick(row, _PLAN_ROW_STR_KEYS, _PLAN_ROW_NUM_KEYS)
        for row in rows[:PLAN_ROWS_LIMIT]
    ]


def _digest(targets: list[dict[str, Any]], rows: list[dict[str, Any]]) -> str:
    blob = json.dumps([targets, rows], sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(blob.encode()).hexdigest()[:16]


class PlanPublicationLog:
    """Ring of the newest distinct plan publications. In memory only."""

    def __init__(self) -> None:
        self._entries: deque[dict[str, Any]] = deque(maxlen=PUBLICATION_LIMIT)
        self._plan_rows: list[dict[str, Any]] = []
        self._plan_rows_digest: str | None = None

    def record(self, now: Any, targets: Any, plan_rows: Any) -> bool:
        """Append a publication unless it equals the last one. Never raises."""
        try:
            raw = targets if isinstance(targets, (list, tuple)) else ()
            cleaned = [_target(t) for t in raw]
            rows = _plan_rows(plan_rows)
            digest = _digest(cleaned, rows)
            if self._entries and self._entries[-1]["digest"] == digest:
                return False
            self._entries.append(
                {
                    "at": _clean(now) if isinstance(now, (str, datetime)) else None,
                    "digest": digest,
                    "targets": cleaned,
                }
            )
            self._plan_rows = rows
            self._plan_rows_digest = digest
            return True
        except Exception:
            return False

    def as_dict(self) -> dict[str, Any]:
        """Return the JSON-safe log, trimmed to MAX_SERIALISED_CHARS."""
        publications = [
            {**entry, "targets": [dict(t) for t in entry["targets"]]}
            for entry in self._entries
        ]
        result = {
            "schema": SCHEMA,
            "limit": PUBLICATION_LIMIT,
            "rows_limit": PLAN_ROWS_LIMIT,
            "plan_rows": list(self._plan_rows),
            "publications": publications,
            # plan_rows always belong to the newest publication; the ring is
            # listed oldest first. Index points into "publications".
            "order": "oldest_first",
            "plan_rows_publication_index": (
                len(publications) - 1 if publications else None
            ),
            "plan_rows_digest": self._plan_rows_digest,
        }
        # Over budget: drop quarter detail of the oldest publications first, so
        # the newest keep theirs and the publication count stays intact.
        for entry in publications:
            if len(json.dumps(result)) <= MAX_SERIALISED_CHARS:
                break
            for target in entry["targets"]:
                target["quarters"] = []
                target["truncated"] = True
        return result
