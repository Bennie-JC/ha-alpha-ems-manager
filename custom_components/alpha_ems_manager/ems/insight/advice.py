"""Advice from learned behaviour: reserve and derating (pure, advice only).

Two kinds of advice, shown in diagnostics and nothing else: they write no
setting, change no limit and steer nothing. A reserve advice compares the
modelled threshold losses of the regret split with the reserve-related day
findings; a derating note quotes the learned power limit per band. Profit
thresholds and margins are out of scope and never advised here.

The reserve advice reads ``write_floor_percent`` as the current floor (never the
policy field ``effective_min_soc_percent``) and never suggests a floor below the
read-back inverter cutoff, the protection floor or a raised emergency reserve.
Each entry is ``{topic, value, evidence_days, confidence, reason, expires}``.
Fewer days than ``MIN_DAYS`` give ``not computed (insufficient_evidence)``.
``AdviceState`` holds the hysteresis (a candidate must repeat on
``CONFIRMATIONS`` different days before it is shown) and the expiry.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Final

from ..emergency_reserve.runtime import emergency_enabled
from .regret_ladder import COMPONENT_MODEL, SPLIT_COMPUTED
from .value_labels import LABEL_NOT_COMPUTED

TOPIC_RESERVE: Final = "reserve"
TOPIC_DERATING_PREFIX: Final = "derating:"

#: Days of computed regret split needed before any reserve advice.
MIN_DAYS: Final = 14
#: Mean modelled threshold loss per day (EUR) from which a lower floor is advised.
MODEL_LOSS_MIN_EUR_PER_DAY: Final = 0.10
#: Listed day findings needed, and the share of them dominated by the model.
MIN_FINDING_DAYS: Final = 3
MODEL_SHARE_MIN: Final = 0.5
#: One advice step in SoC percent points.
FLOOR_STEP_PERCENT: Final = 1.0
#: Different days a candidate must repeat before it is shown (hysteresis).
CONFIRMATIONS: Final = 3
#: A shown advice expires this long after its last confirmation.
TTL: Final = timedelta(days=7)

ACTION_LOWER: Final = "consider_lower_floor"
ACTION_HOLD: Final = "hold_floor"

REASON_INSUFFICIENT: Final = "insufficient_evidence"
REASON_NO_CUTOFF: Final = "cutoff_unreadable"
REASON_NO_FLOOR: Final = "write_floor_unknown"
REASON_NO_CONFIRMED: Final = "not_yet_confirmed"
REASON_EXPIRED: Final = "expired"
NOTE: Final = "Advice only: nothing is written or changed automatically."

EMERGENCY_OFF: Final = "off"
EMERGENCY_ON_NOT_RAISED: Final = "on_not_raised"
EMERGENCY_ON_RAISED: Final = "on_raised"

_DOMINANT_MODEL: Final = f"dominant_{COMPONENT_MODEL}"


def _num(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return float(value) if math.isfinite(value) else None


def not_computed_value(reason: str) -> str:
    """The value text of an advice that could not be computed."""
    return f"{LABEL_NOT_COMPUTED} ({reason})"


def _entry(
    topic: str,
    value: Any,
    evidence_days: int | None,
    confidence: str,
    reason: str,
    expires: str | None = None,
) -> dict[str, Any]:
    return {
        "topic": topic,
        "value": value,
        "evidence_days": evidence_days,
        "confidence": confidence,
        "reason": reason,
        "expires": expires,
    }


def _missing(topic: str, reason: str, days: int | None = None) -> dict[str, Any]:
    return _entry(topic, not_computed_value(reason), days, LABEL_NOT_COMPUTED, reason)


def _is_missing(candidate: Mapping[str, Any]) -> bool:
    return str(candidate["value"]).startswith(LABEL_NOT_COMPUTED)


@dataclass(frozen=True)
class FloorInputs:
    """What the reserve advice reads; all read-only."""

    #: ``plan.reserve.write_floor_percent`` (the floor that is written).
    write_floor_percent: float | None
    #: Read-back inverter discharge cutoff (``None`` when unreadable).
    cutoff_percent: float | None
    #: Protection floor of the reserve model (max of minimum, cutoff, safe floor).
    protection_floor_percent: float | None
    #: ``off``, ``on_not_raised`` or ``on_raised``.
    emergency_state: str = EMERGENCY_OFF


def floor_inputs(
    reserve: Any,
    options: Mapping[str, Any] | None,
    cutoff_percent: float | None,
    protection_floor_percent: float | None,
) -> FloorInputs:
    """Build the inputs from a ``BatteryReserve`` (``write_floor_percent`` only).

    The policy field ``effective_min_soc_percent`` is never read: the current
    floor is what is written, and the emergency reserve counts as raised when
    that floor lies above the configured minimum.
    """
    floor = _num(getattr(reserve, "write_floor_percent", None))
    configured = _num(getattr(reserve, "configured_min_soc_percent", None))
    if not emergency_enabled(options):
        state = EMERGENCY_OFF
    elif floor is not None and configured is not None and floor > configured:
        state = EMERGENCY_ON_RAISED
    else:
        state = EMERGENCY_ON_NOT_RAISED
    return FloorInputs(floor, cutoff_percent, protection_floor_percent, state)


def lowest_allowed_floor(inputs: FloorInputs) -> float | None:
    """The lowest floor advice may name, or None when it cannot be known."""
    floor = _num(inputs.write_floor_percent)
    cutoff = _num(inputs.cutoff_percent)
    if floor is None or cutoff is None:
        return None
    bounds = [cutoff, _num(inputs.protection_floor_percent) or 0.0]
    if inputs.emergency_state == EMERGENCY_ON_RAISED:
        bounds.append(floor)  # a raised emergency reserve is the floor itself
    return max(bounds)


def reserve_candidate(
    regret_days: Iterable[Any],
    finding_days: Iterable[Any],
    inputs: FloorInputs,
) -> dict[str, Any]:
    """Today's reserve advice, before hysteresis."""
    losses: list[float] = []
    for sec in regret_days:
        if not isinstance(sec, Mapping) or sec.get("split") != SPLIT_COMPUTED:
            continue
        comps = sec.get("components")
        cell = comps.get(COMPONENT_MODEL) if isinstance(comps, Mapping) else None
        loss = _num(cell.get("value")) if isinstance(cell, Mapping) else None
        if loss is not None:
            losses.append(loss)
    days = len(losses)
    if days < MIN_DAYS:
        return _missing(TOPIC_RESERVE, REASON_INSUFFICIENT, days)
    floor = _num(inputs.write_floor_percent)
    if floor is None:
        return _missing(TOPIC_RESERVE, REASON_NO_FLOOR, days)
    lowest = lowest_allowed_floor(inputs)
    if lowest is None:
        return _missing(TOPIC_RESERVE, REASON_NO_CUTOFF, days)
    mean_loss = math.fsum(losses) / days
    listed = model = 0
    for sec in finding_days:
        day = sec.get("day") if isinstance(sec, Mapping) else None
        if isinstance(day, Mapping) and "regret_eur" in day:
            listed += 1
            model += day.get("reason") == _DOMINANT_MODEL
    share = model / listed if listed else 0.0
    suggested = max(floor - FLOOR_STEP_PERCENT, lowest)
    lower = (
        mean_loss >= MODEL_LOSS_MIN_EUR_PER_DAY
        and listed >= MIN_FINDING_DAYS
        and share >= MODEL_SHARE_MIN
        and suggested < floor
    )
    value = {
        "action": ACTION_LOWER if lower else ACTION_HOLD,
        "current_floor_percent": floor,
        "suggested_floor_percent": suggested if lower else floor,
        "lowest_allowed_percent": lowest,
        "mean_model_loss_eur_per_day": round(mean_loss, 4),
        "note": NOTE,
    }
    reason = (
        f"model_threshold_loss_dominant:{model}/{listed}_findings"
        if lower
        else "no_floor_related_loss"
        if suggested < floor
        else "floor_at_lowest_allowed"
    )
    confidence = "medium" if days >= 2 * MIN_DAYS else "low"
    return _entry(TOPIC_RESERVE, value, days, confidence, reason)


def derating_candidates(bands: Mapping[str, Any] | None) -> dict[str, dict[str, Any]]:
    """One note per band quoting the learned limit (``achievable_power`` bands)."""
    out: dict[str, dict[str, Any]] = {}
    for key, row in sorted((bands or {}).items()):
        topic = f"{TOPIC_DERATING_PREFIX}{key}"
        limit = _num(row.get("limit_kw")) if isinstance(row, Mapping) else None
        if limit is None:
            out[topic] = _missing(topic, REASON_INSUFFICIENT)
            continue
        out[topic] = _entry(
            topic,
            {"limit_kw": limit, "note": NOTE},
            None,
            str(row.get("status") or LABEL_NOT_COMPUTED),
            f"learned_limit:{int(row.get('confirmations') or 0)}_confirmations",
        )
    return out


@dataclass
class AdviceState:
    """Hysteresis and expiry per topic; round-trips through the runtime section."""

    topics: dict[str, dict[str, Any]] = field(default_factory=dict)

    def resolve(
        self, topic: str, candidate: Mapping[str, Any], day: str, now: datetime
    ):
        """Feed one day's candidate; return whether the state changed."""
        row = self.topics.setdefault(
            topic, {"pending": None, "streak": 0, "last_day": None, "shown": None}
        )
        if row.get("last_day") == day:
            return False
        before = repr(row)
        row["last_day"] = day
        if _is_missing(candidate):
            row.update(pending=None, streak=0, shown=None)
            return repr(row) != before
        if row.get("pending") == candidate["value"]:
            row["streak"] = int(row.get("streak") or 0) + 1
        else:
            row["pending"], row["streak"] = candidate["value"], 1
        if row["streak"] >= CONFIRMATIONS:
            row["shown"] = {
                **candidate,
                "expires": (now + TTL).isoformat(),
            }
        return True

    def entry(self, topic: str, now: datetime) -> dict[str, Any]:
        """The advice to show: confirmed and not expired, else ``not computed``."""
        row = self.topics.get(topic) or {}
        shown = row.get("shown")
        if not isinstance(shown, Mapping):
            return _missing(topic, REASON_NO_CONFIRMED)
        try:
            expired = now >= datetime.fromisoformat(str(shown.get("expires")))
        except (TypeError, ValueError):
            expired = True
        if expired:
            return _missing(topic, REASON_EXPIRED)
        return dict(shown)

    def to_dict(self) -> dict[str, Any]:
        return {"topics": {k: dict(v) for k, v in self.topics.items()}}

    @classmethod
    def from_dict(cls, raw: Any) -> AdviceState:
        topics = raw.get("topics") if isinstance(raw, Mapping) else None
        if not isinstance(topics, Mapping):
            return cls()
        return cls(
            {str(k): dict(v) for k, v in topics.items() if isinstance(v, Mapping)}
        )

    def diagnostics(self, now: datetime) -> dict[str, Any]:
        """The ``advice`` block of the diagnostics."""
        topics = [TOPIC_RESERVE, *sorted(t for t in self.topics if t != TOPIC_RESERVE)]
        return {
            "note": NOTE,
            "min_days": MIN_DAYS,
            "entries": {t: self.entry(t, now) for t in topics},
        }


def update_advice(
    state: AdviceState,
    *,
    regret_days: Iterable[Any],
    finding_days: Iterable[Any],
    inputs: FloorInputs,
    bands: Mapping[str, Any] | None,
    day: str,
    now: datetime,
) -> bool:
    """Feed one day into the state; True when the state changed (save it)."""
    changed = state.resolve(
        TOPIC_RESERVE, reserve_candidate(regret_days, finding_days, inputs), day, now
    )
    for topic, candidate in derating_candidates(bands).items():
        changed = state.resolve(topic, candidate, day, now) or changed
    return changed
