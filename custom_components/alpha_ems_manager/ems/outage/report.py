"""Bounded, anonymous report of one outage shadow decision.

Turns a shadow decision into a small plain dict: the mode, per-action counts
and short reason codes. Entity ids, names and target ids never enter it, so it
is safe to publish as sensor attributes. The decision is read by attribute
only (duck typing), which keeps this module free of Home Assistant imports.
"""

from __future__ import annotations

import re
from collections import Counter
from typing import Any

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
