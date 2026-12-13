"""Bounded, anonymous report of one outage shadow decision.

Turns a shadow decision into a small plain dict: the mode, per-action counts
and short reason codes. Entity ids, names and target ids never enter it, so it
is safe to publish as sensor attributes. The decision is read by attribute
only (duck typing), which keeps this module free of Home Assistant imports.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Mapping
from datetime import datetime
from typing import Any

from .const import (
    OUTAGE_STATUS_MAX_AREAS,
    OUTAGE_STATUS_MAX_DEVICES,
    OUTAGE_STATUS_MAX_LABEL_LEN,
)

#: Longest reason code kept; longer or odd text collapses to ``REASON_OTHER``.
MAX_CODE_LEN = 64
#: Most distinct actions listed (the vocabulary is far smaller; this is a cap).
MAX_ACTIONS = 8
REASON_OTHER = "other"
REASON_NONE = "none"

_SAFE_CODE = re.compile(r"^[a-z0-9][a-z0-9 _:,()-]*$")
# Anything shaped like ``domain.object`` is dropped as a possible entity id.
_ENTITY_LIKE = re.compile(r"[a-z0-9_]+\.[a-z0-9_]+", re.IGNORECASE)


def reason_code(value: Any) -> str:
    """Return ``value`` as a short safe code, else ``REASON_OTHER``."""
    if value is None or value == "":
        return REASON_NONE
    if not isinstance(value, str):
        return REASON_OTHER
    text = value.strip().lower()
    if (
        not text
        or len(text) > MAX_CODE_LEN
        or _ENTITY_LIKE.search(text)
        or not _SAFE_CODE.match(text)
    ):
        return REASON_OTHER
    return text


def build_report(decision: Any) -> dict[str, Any]:
    """Return the mode, action counts and reason codes of ``decision``."""
    plan = getattr(decision, "plan", None)
    counts: Counter[str] = Counter()
    for planned in getattr(plan, "actions", None) or ():
        action = reason_code(getattr(planned, "action", None))
        counts[action] += 1
    actions = dict(sorted(counts.items())[:MAX_ACTIONS])
    return {
        "mode": reason_code(getattr(decision, "mode", None)),
        "state": reason_code(getattr(decision, "state", None)),
        "shadow": bool(getattr(decision, "shadow", True)),
        "applied": False,
        "action_counts": actions,
        "action_total": sum(counts.values()),
        "reasons": {
            "state": reason_code(getattr(decision, "state_reason", None)),
            "mode": reason_code(getattr(decision, "mode_reason", None)),
        },
    }


#: Longest gap (s) between two observations counted as time spent in a mode.
MAX_STEP_S = 3600.0
#: Most distinct modes kept in the summary (the vocabulary is far smaller).
MAX_MODES = 16
#: Closed categories of safety-rule hits; the wording of a rule reason is
#: reduced to one of these so no free text or device label can leak.
HIT_PHASE = "phase_limit"
HIT_FROST = "frost_protection"
HIT_MAX_OFF = "max_off_time"
HIT_OTHER = "other"
_SAFETY_PREFIX = "safety:"


def safety_hit_category(reason: Any) -> str | None:
    """Return the safety-hit category of an action reason, else ``None``."""
    if not isinstance(reason, str):
        return None
    text = reason.strip().lower()
    if not text.startswith(_SAFETY_PREFIX):
        return None
    if "phase" in text:
        return HIT_PHASE
    if "frost" in text:
        return HIT_FROST
    if "maximum" in text:
        return HIT_MAX_OFF
    return HIT_OTHER


class ShadowSummary:
    """Running totals of the shadow decisions, for the validation gate.

    In memory only (the per-day evidence is kept separately in the approval
    store). Holds counts, durations, modes and safety-rule hit categories,
    never entity names or ids.
    """

    def __init__(self) -> None:
        self.cycles = 0
        self.mode_seconds: dict[str, float] = {}
        self.mode_cycles: Counter[str] = Counter()
        self.safety_hits: Counter[str] = Counter()
        self._last_at: datetime | None = None
        self._last_mode: str | None = None

    def observe(self, decision: Any) -> None:
        """Fold one shadow decision into the totals."""
        mode = reason_code(getattr(decision, "mode", None))
        at = getattr(decision, "at", None)
        if (
            isinstance(at, datetime)
            and isinstance(self._last_at, datetime)
            and self._last_mode is not None
        ):
            step = (at - self._last_at).total_seconds()
            if 0 < step <= MAX_STEP_S:
                self.mode_seconds[self._last_mode] = (
                    self.mode_seconds.get(self._last_mode, 0.0) + step
                )
        self._last_at = at if isinstance(at, datetime) else None
        self._last_mode = mode
        self.cycles += 1
        self.mode_cycles[mode] += 1
        plan = getattr(decision, "plan", None)
        for planned in getattr(plan, "actions", None) or ():
            category = safety_hit_category(getattr(planned, "reason", None))
            if category is not None:
                self.safety_hits[category] += 1


def export_summary(summary: ShadowSummary | None) -> dict[str, Any]:
    """Return the bounded, anonymous export of ``summary`` (counts only)."""
    if summary is None or summary.cycles == 0:
        return {
            "cycles": 0,
            "modes_visited": [],
            "mode_cycles": {},
            "mode_seconds": {},
            "safety_hits": {},
            "safety_hit_total": 0,
        }
    modes = sorted(summary.mode_cycles)[:MAX_MODES]
    return {
        "cycles": summary.cycles,
        "modes_visited": modes,
        "mode_cycles": {m: summary.mode_cycles[m] for m in modes},
        "mode_seconds": {m: round(summary.mode_seconds.get(m, 0.0)) for m in modes},
        "safety_hits": dict(sorted(summary.safety_hits.items())),
        "safety_hit_total": sum(summary.safety_hits.values()),
    }


def safe_label(value: Any, fallback: str) -> str:
    """Return a user-chosen ``value`` cut to the label cap, else ``fallback``.

    A label that is empty, not text or shaped like an entity id is replaced
    by the neutral ``fallback``.
    """
    if not isinstance(value, str):
        return fallback
    text = " ".join(value.split())[:OUTAGE_STATUS_MAX_LABEL_LEN].strip()
    if not text or _ENTITY_LIKE.search(text):
        return fallback
    return text


def build_status(
    decision: Any,
    areas: Mapping[str, tuple[str | None, str | None]],
    devices: Mapping[str, tuple[str | None, str | None]],
) -> dict[str, Any]:
    """Return bounded per-area and per-device status of ``decision``.

    ``areas`` maps each *selected* area id to ``(label, None)`` and
    ``devices`` each *selected* device id to ``(label, area id)``; only
    these are listed, so an unselected device can never appear. Ids are used
    for lookups only and never published. Lists are capped (see
    ``OUTAGE_STATUS_MAX_*``) while the totals stay exact.
    """
    mode = reason_code(getattr(decision, "mode", None))
    plan = getattr(decision, "plan", None)
    planned = {
        getattr(p, "target_id", None): p for p in getattr(plan, "actions", None) or ()
    }
    area_stats: dict[str, dict[str, int]] = {
        a: {"devices": 0, "actions": 0} for a in areas
    }
    device_rows: list[dict[str, str]] = []
    for index, device_id in enumerate(sorted(devices), start=1):
        label, area_id = devices[device_id]
        item = planned.get(device_id)
        has_action = item is not None
        if area_id in area_stats:
            area_stats[area_id]["devices"] += 1
            area_stats[area_id]["actions"] += int(has_action)
        device_rows.append(
            {
                "label": safe_label(label, f"device {index}"),
                "mode": mode,
                "action": reason_code(getattr(item, "action", None)),
                "reason": reason_code(getattr(item, "reason", None)),
            }
        )
    area_rows = [
        {
            "label": safe_label(areas[a][0], f"area {i}"),
            "mode": mode,
            "devices": area_stats[a]["devices"],
            "actions": area_stats[a]["actions"],
        }
        for i, a in enumerate(sorted(areas), start=1)
    ]
    return {
        "mode": mode,
        "areas_total": len(area_rows),
        "devices_total": len(device_rows),
        "truncated": len(area_rows) > OUTAGE_STATUS_MAX_AREAS
        or len(device_rows) > OUTAGE_STATUS_MAX_DEVICES,
        "areas": area_rows[:OUTAGE_STATUS_MAX_AREAS],
        "devices": device_rows[:OUTAGE_STATUS_MAX_DEVICES],
    }
