"""Last-good-plan marker and first-action gate (pure, no Home Assistant).

The marker holds no owner data: when the LP last steered, the
release version, a hash of the config-entry options and the supplier profile
version. After a restart it is honoured only while it is younger than one plan
cycle and all three keys match. It is never proof of safety: the first-action
gate evaluates four guards live before the first target is published.

A compact plan snapshot (per-quarter battery and grid kWh for the remaining
horizon, no owner data, no entity ids) can be stored next to the marker keys.
``plan_snapshot_valid`` decides, purely, whether such a snapshot may be used.
"""

from __future__ import annotations

import hashlib
import json
import math
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from .fallback import RECOVERY_CYCLES


def options_hash(options: Mapping[str, Any] | None) -> str:
    """Stable hash over the options mapping; never raises."""
    try:
        text = json.dumps(dict(options or {}), sort_keys=True, default=str)
    except Exception:
        text = "unhashable"
    return hashlib.sha256(text.encode()).hexdigest()


def build_marker(
    now: datetime, release_version: str, options: str, profile_version: int | None
) -> dict[str, Any]:
    return {
        "last_ok_at": now.isoformat(),
        "release_version": release_version,
        "options_hash": options,
        "profile_version": profile_version,
    }


def marker_valid(
    raw: Any,
    now: datetime,
    release_version: str,
    options: str,
    profile_version: int | None,
    max_age: timedelta,
    ignore_options_hash: bool = False,
) -> bool:
    """Whether a stored marker may be honoured; missing or malformed is False.

    ``ignore_options_hash`` is for an in-process reload of the config entry
    (an options update): the hash differs by construction there. Profile
    version and age still apply.

    The release version is deliberately not compared: the marker only decides
    how fast steering resumes (the first-action gate still checks live inputs),
    so it survives an upgrade. ``plan_snapshot_valid`` keeps its release check,
    so a plan produced by older code is never reused. ``release_version`` stays
    in the signature for call-site compatibility.
    """
    try:
        if not isinstance(raw, Mapping):
            return False
        if not ignore_options_hash and raw.get("options_hash") != options:
            return False
        if raw.get("profile_version") != profile_version:
            return False
        stamp = datetime.fromisoformat(raw["last_ok_at"])
        if stamp.tzinfo is None or now.tzinfo is None:
            return False
        age = now - stamp
        return timedelta(0) <= age <= max_age
    except Exception:
        return False


PLAN_SCHEMA_VERSION = 1
PLAN_SLOT = timedelta(minutes=15)


def build_plan_snapshot(
    now: datetime,
    release_version: str,
    options: str,
    profile_version: int | None,
    anchor: datetime,
    solved_at: datetime,
    battery_kwh: list[float],
    grid_kwh: list[float],
) -> dict[str, Any]:
    """Compact snapshot of the remaining plan quarters plus the marker keys.

    ``battery_kwh[i]`` and ``grid_kwh[i]`` belong to the quarter starting at
    ``anchor + i * 15 min``. Quarters that ended before ``now`` are dropped and
    the anchor moves forward accordingly.
    """
    battery = [float(v) for v in battery_kwh]
    grid = [float(v) for v in grid_kwh]
    count = min(len(battery), len(grid))
    skip = 0
    if now > anchor:
        skip = min(count, int((now - anchor) / PLAN_SLOT))
    snapshot = build_marker(solved_at, release_version, options, profile_version)
    snapshot.update(
        {
            "plan_schema_version": PLAN_SCHEMA_VERSION,
            "plan_anchor": (anchor + skip * PLAN_SLOT).isoformat(),
            "solved_at": solved_at.isoformat(),
            "battery_kwh": battery[skip:count],
            "grid_kwh": grid[skip:count],
        }
    )
    return snapshot


def _finite_list(value: Any) -> list[float] | None:
    if not isinstance(value, list):
        return None
    out: list[float] = []
    for item in value:
        if isinstance(item, bool) or not isinstance(item, int | float):
            return None
        if not math.isfinite(item):
            return None
        out.append(float(item))
    return out


def plan_snapshot_valid(
    raw: Any,
    now: datetime,
    release_version: str,
    options: str,
    profile_version: int | None,
    max_age: timedelta,
    soc_kwh: float | None = None,
) -> bool:
    """Whether a stored plan snapshot may be used; never raises.

    Valid only when schema, release, options hash and profile version match,
    ``solved_at`` is not older than ``max_age``, the anchor is not in the future
    and the plan still covers ``now``. ``soc_kwh``, when given, must be a finite
    non-negative number (a plan cannot be used without a sane live state).
    """
    try:
        if not isinstance(raw, Mapping):
            return False
        if raw.get("plan_schema_version") != PLAN_SCHEMA_VERSION:
            return False
        if raw.get("release_version") != release_version:
            return False
        if raw.get("options_hash") != options:
            return False
        if raw.get("profile_version") != profile_version:
            return False
        if soc_kwh is not None and (
            isinstance(soc_kwh, bool)
            or not isinstance(soc_kwh, int | float)
            or not math.isfinite(soc_kwh)
            or soc_kwh < 0
        ):
            return False
        solved_at = datetime.fromisoformat(raw["solved_at"])
        anchor = datetime.fromisoformat(raw["plan_anchor"])
        if solved_at.tzinfo is None or anchor.tzinfo is None or now.tzinfo is None:
            return False
        if not timedelta(0) <= now - solved_at <= max_age:
            return False
        if anchor > now:
            return False
        battery = _finite_list(raw.get("battery_kwh"))
        grid = _finite_list(raw.get("grid_kwh"))
        if not battery or grid is None or len(battery) != len(grid):
            return False
        return now < anchor + len(battery) * PLAN_SLOT
    except Exception:
        return False


@dataclass(frozen=True)
class FirstActionGate:
    """Result of the four guards of the first cycle after a start."""

    reserve_floor: bool = False
    tariff_confirmed: bool = False
    inputs_fresh: bool = False
    purchase_class_ok: bool = False
    #: First refused near-term charge row (``start``, ``kwh``, ``class``) that
    #: keeps guard 4 shut; ``None`` while it does not.
    purchase_class_block: dict[str, Any] | None = None

    @property
    def passed(self) -> bool:
        return (
            self.reserve_floor
            and self.tariff_confirmed
            and self.inputs_fresh
            and self.purchase_class_ok
        )

    def as_dict(self) -> dict[str, Any]:
        return {
            "reserve_floor": self.reserve_floor,
            "tariff_confirmed": self.tariff_confirmed,
            "inputs_fresh": self.inputs_fresh,
            "purchase_class_ok": self.purchase_class_ok,
            "purchase_class_block": self.purchase_class_block,
            "passed": self.passed,
        }


#: A stored recovery start older than this many recovery limits is stale.
RECOVERY_STALE_FACTOR = 3


def recovery_record_valid(
    raw: Any, now: datetime, max_age: timedelta
) -> tuple[datetime, int] | None:
    """The stored recovery start and reload count, or None; never raises.

    Missing, malformed, future-dated and stale records count as a cold start.
    """
    try:
        if not isinstance(raw, Mapping):
            return None
        started = datetime.fromisoformat(raw["started_at"])
        reloads = raw.get("reloads", 0)
        if isinstance(reloads, bool) or not isinstance(reloads, int) or reloads < 0:
            return None
        if started.tzinfo is None or now.tzinfo is None:
            return None
        if not timedelta(0) <= now - started <= max_age:
            return None
        return started, reloads
    except Exception:
        return None


def recovery_streak_valid(raw: Any, now: datetime, max_age: timedelta) -> int:
    """The ok streak stamped in a recovery record, or 0; never raises.

    The stamp is honoured only while it is younger than ``max_age`` and is
    capped one below ``RECOVERY_CYCLES``: a restored streak never releases
    steering by itself, the first live ok solve after the restart must still
    complete it (and the gate still evaluates its four guards live).
    """
    try:
        if not isinstance(raw, Mapping):
            return 0
        streak = raw.get("ok_streak", 0)
        if isinstance(streak, bool) or not isinstance(streak, int) or streak <= 0:
            return 0
        stamped = datetime.fromisoformat(raw["streak_at"])
        if stamped.tzinfo is None or now.tzinfo is None:
            return 0
        if not timedelta(0) <= now - stamped <= max_age:
            return 0
        return min(streak, RECOVERY_CYCLES - 1)
    except Exception:
        return 0
