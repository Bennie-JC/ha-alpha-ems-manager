"""Last-good-plan marker and first-action gate (pure, no Home Assistant).

The marker holds no plan and no owner data: when the LP last steered, the
release version, a hash of the config-entry options and the supplier profile
version. After a restart it is honoured only while it is younger than one plan
cycle and all three keys match. It is never proof of safety: the first-action
gate evaluates four guards live before the first target is published.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any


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
) -> bool:
    """Whether a stored marker may be honoured; missing or malformed is False."""
    try:
        if not isinstance(raw, Mapping):
            return False
        if raw.get("release_version") != release_version:
            return False
        if raw.get("options_hash") != options:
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


@dataclass(frozen=True)
class FirstActionGate:
    """Result of the four guards of the first cycle after a start."""

    reserve_floor: bool = False
    tariff_confirmed: bool = False
    inputs_fresh: bool = False
    purchase_class_ok: bool = False

    @property
    def passed(self) -> bool:
        return (
            self.reserve_floor
            and self.tariff_confirmed
            and self.inputs_fresh
            and self.purchase_class_ok
        )

    def as_dict(self) -> dict[str, bool]:
        return {
            "reserve_floor": self.reserve_floor,
            "tariff_confirmed": self.tariff_confirmed,
            "inputs_fresh": self.inputs_fresh,
            "purchase_class_ok": self.purchase_class_ok,
            "passed": self.passed,
        }
