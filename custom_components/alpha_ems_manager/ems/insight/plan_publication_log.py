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
from datetime import UTC, datetime
from typing import Any

SCHEMA = 1
PUBLICATION_LIMIT = 8
PLAN_ROWS_LIMIT = 96
MAX_SERIALISED_CHARS = 60000
WINDOW_PLAN_LIMIT = 12
WINDOW_HOURS = 4
WINDOW_QUARTERS = 16
# ``battery_kw`` of ``lp_series_rows`` is battery AC power (positive = charging),
# so the per-quarter energy is AC as well (same basis as ``planned_battery_kwh``).
WINDOW_BASIS = "ac"
_QUARTER_H = 0.25
_STR_LIMIT = 64

_TARGET_STR_KEYS = ("campaign_id", "intent", "window_start")
_TARGET_NUM_KEYS = ("battery_target_kwh", "grid_target_kwh")
_QUARTER_NUM_KEYS = (
    "battery_kwh",
    "grid_authorised_kwh",
    "grid_export_target_kwh",
)
_PLAN_ROW_STR_KEYS = ("start", "action", "clamp_reason")
_PLAN_ROW_NUM_KEYS = (
    "battery_kw",
    "import_price",
    "export_price",
    "battery_kwh_unclamped",
)
# Evidence only (#5536): kept out of the digest, so a plan that did not change
# is not recorded as a new publication.
_DIGEST_EXCLUDED_ROW_KEYS = frozenset({"clamp_reason", "battery_kwh_unclamped"})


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


def _sum_flows(values: Any) -> dict[str, float]:
    """Charge and discharge kWh (positive/negative entries) of numeric values."""
    charge = discharge = 0.0
    for value in values:
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            if value > 0:
                charge += value
            else:
                discharge -= value
    return {"charge_kwh": round(charge, 3), "discharge_kwh": round(discharge, 3)}


def _targets_totals(targets: list[dict[str, Any]]) -> dict[str, float]:
    return _sum_flows(
        q.get("battery_kwh") for t in targets for q in t.get("quarters", ())
    )


def _rows_totals(rows: list[dict[str, Any]]) -> dict[str, float]:
    return _sum_flows(
        kw * _QUARTER_H
        for kw in (r.get("battery_kw") for r in rows)
        if isinstance(kw, (int, float)) and not isinstance(kw, bool)
    )


def _digest(targets: list[dict[str, Any]], rows: list[dict[str, Any]]) -> str:
    rows = [
        {k: v for k, v in row.items() if k not in _DIGEST_EXCLUDED_ROW_KEYS}
        for row in rows
    ]
    blob = json.dumps([targets, rows], sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(blob.encode()).hexdigest()[:16]


def _window_start(now: Any) -> str | None:
    """UTC start (ISO) of the 4-hour window ``now`` falls in, else None."""
    if isinstance(now, str):
        try:
            now = datetime.fromisoformat(now)
        except ValueError:
            return None
    if not isinstance(now, datetime):
        return None
    if now.tzinfo is None:
        now = now.replace(tzinfo=UTC)
    utc = now.astimezone(UTC)
    start = utc.replace(
        hour=utc.hour - utc.hour % WINDOW_HOURS, minute=0, second=0, microsecond=0
    )
    return start.isoformat()


def _window_quarters(rows: list[dict[str, Any]]) -> list[float | None]:
    """Battery kWh of the first 16 rows (None where a row has no battery_kw)."""
    out: list[float | None] = []
    for row in rows[:WINDOW_QUARTERS]:
        kw = row.get("battery_kw")
        out.append(round(kw * _QUARTER_H, 3) if isinstance(kw, float) else None)
    out.extend([None] * (WINDOW_QUARTERS - len(out)))
    return out


class PlanPublicationLog:
    """Ring of the newest distinct plan publications. In memory only."""

    def __init__(self) -> None:
        self._entries: deque[dict[str, Any]] = deque(maxlen=PUBLICATION_LIMIT)
        self._plan_rows: list[dict[str, Any]] = []
        self._plan_rows_digest: str | None = None
        self._window_plans: deque[dict[str, Any]] = deque(maxlen=WINDOW_PLAN_LIMIT)

    def record(self, now: Any, targets: Any, plan_rows: Any) -> bool:
        """Append a publication unless it equals the last one. Never raises."""
        try:
            raw = targets if isinstance(targets, (list, tuple)) else ()
            cleaned = [_target(t) for t in raw]
            rows = _plan_rows(plan_rows)
            digest = _digest(cleaned, rows)
            self._record_window_plan(now, digest, rows)
            if self._entries and self._entries[-1]["digest"] == digest:
                return False
            self._entries.append(
                {
                    "at": _clean(now) if isinstance(now, (str, datetime)) else None,
                    "digest": digest,
                    "targets": cleaned,
                    "totals": _targets_totals(cleaned),
                }
            )
            self._plan_rows = rows
            self._plan_rows_digest = digest
            return True
        except Exception:
            return False

    def _record_window_plan(self, now: Any, digest: str, rows: list) -> None:
        """Keep the first publication seen in each 4-hour window. Never raises."""
        try:
            start = _window_start(now)
            if start is None or not rows:
                return
            if any(w["window_start"] == start for w in self._window_plans):
                return
            quarters = _window_quarters(rows)
            self._window_plans.append(
                {
                    "window_start": start,
                    "at": _clean(now) if isinstance(now, (str, datetime)) else None,
                    "digest": digest,
                    "basis": WINDOW_BASIS,
                    "quarters_kwh": quarters,
                    "sum_kwh": round(sum(q for q in quarters if q is not None), 3),
                }
            )
        except Exception:
            return

    def _totals(self) -> dict[str, Any] | None:
        """Charge/discharge kWh of the newest targets and of plan_rows (AC)."""
        if not self._entries:
            return None
        targets = self._entries[-1]["totals"]
        rows = _rows_totals(self._plan_rows)
        return {
            "targets": dict(targets),
            "plan_rows": rows,
            "difference_kwh": {
                "charge": round(targets["charge_kwh"] - rows["charge_kwh"], 3),
                "discharge": round(targets["discharge_kwh"] - rows["discharge_kwh"], 3),
            },
        }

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
            "totals": self._totals(),
            "window_plans": [
                {**w, "quarters_kwh": list(w["quarters_kwh"])}
                for w in self._window_plans
            ],
            "window_plans_limit": WINDOW_PLAN_LIMIT,
            "persisted": False,
        }
        # Over budget: drop quarter detail of the oldest publications first, so
        # the newest keep theirs and the publication count stays intact.
        for entry in publications:
            if len(json.dumps(result)) <= MAX_SERIALISED_CHARS:
                break
            for target in entry["targets"]:
                target["quarters"] = []
                target["truncated"] = True
        # Then the per-row evidence (clamp_reason, battery_kwh_unclamped), which
        # is additive; the rows and the totals stay.
        if len(json.dumps(result)) > MAX_SERIALISED_CHARS:
            result["plan_rows"] = [
                {k: v for k, v in r.items() if k not in _DIGEST_EXCLUDED_ROW_KEYS}
                for r in result["plan_rows"]
            ]
        # Window plans are small and the only record of earlier windows: they
        # go last, oldest first, and only if quarter detail did not suffice.
        while result["window_plans"] and len(json.dumps(result)) > MAX_SERIALISED_CHARS:
            result["window_plans"].pop(0)
        return result
