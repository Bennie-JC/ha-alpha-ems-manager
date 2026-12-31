"""Achievable battery power per SoC band (pure, no HA imports).

A band learns a lowering-only limit from closed quarters where the plan asked
for power and the battery delivered clearly less. Quarters without a requested
power never count: low use would otherwise look like low capability. The limit
is a high percentile of the achieved power over those underdelivered quarters,
never above the configured limit, and it moves at most ``MAX_STEP_KW`` a day.
An entry is confirmed by new evidence, goes to ``retest`` (limit lifted so a
quarter can show the real capability) and expires when no evidence arrives.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from itertools import pairwise
from typing import Any

#: Fixed SoC band edges in percent (lower edge inclusive).
BAND_EDGES = (0.0, 50.0, 70.0, 80.0, 90.0, 95.0, 100.0)
#: Charge bands are finer above 90 %: a taper starts near 94 % (discharge keeps
#: ``BAND_EDGES``).
CHARGE_BAND_EDGES = (0.0, 50.0, 70.0, 80.0, 90.0, 94.0, 97.0, 100.0)
#: Charge bands whose lower edge is at or above this SoC learn deeper and faster.
HIGH_SOC_CHARGE_FROM = 90.0
DIRECTIONS = ("charge", "discharge")
SAMPLE_SIZE = 48
#: Quarters with less requested power than this say nothing about capability.
MIN_REQUEST_KW = 0.3
#: A quarter underdelivers when the achieved power is below this share of it.
UNDERDELIVER_RATIO = 0.85
MIN_QUARTERS = 6
PERCENTILE = 0.9
#: A candidate must differ this share of the configured limit to move the limit.
HYSTERESIS = 0.05
MAX_STEP_KW = 0.5
#: Per-day step for the high-SoC charge bands (a taper is steep).
HIGH_SOC_MAX_STEP_KW = 3.0
#: The limit is lifted for retest after this long without confirming evidence.
RETEST_AFTER = timedelta(days=7)
#: The entry is dropped after this long without confirming evidence.
LIFETIME = timedelta(days=14)

ACTIVE = "active"
RETEST = "retest"
EXPIRED = "expired"
NOT_COMPUTED = "not computed"


def _edges(direction: str) -> tuple[float, ...]:
    return CHARGE_BAND_EDGES if direction == "charge" else BAND_EDGES


def band_key(direction: str, soc_percent: float) -> str | None:
    """Key of the band holding ``soc_percent`` (``charge_90_94``), or None."""
    if direction not in DIRECTIONS or not 0.0 <= soc_percent <= 100.0:
        return None
    edges = _edges(direction)
    for lo, hi in pairwise(edges):
        if soc_percent < hi or hi == edges[-1]:
            return f"{direction}_{int(lo)}_{int(hi)}"
    return None


def all_band_keys() -> list[str]:
    """Every band key, in fixed order."""
    return [
        f"{d}_{int(lo)}_{int(hi)}" for d in DIRECTIONS for lo, hi in pairwise(_edges(d))
    ]


def charge_band_starts() -> list[float]:
    """Lower SoC edge (percent) of every charge band, ascending."""
    return [lo for lo, _ in pairwise(CHARGE_BAND_EDGES)]


def band_starts() -> list[float]:
    """Lower SoC edge (percent) of every discharge band, ascending."""
    return [lo for lo, _ in pairwise(BAND_EDGES)]


def is_high_soc_charge_key(key: str | None) -> bool:
    """Whether ``key`` is a charge band starting at or above 90 %."""
    if not key or not key.startswith("charge_"):
        return False
    try:
        return float(key.split("_")[1]) >= HIGH_SOC_CHARGE_FROM
    except (IndexError, ValueError):
        return False


def migrate_band_key(key: Any) -> str | None:
    """Key of a stored band in the current layout, or None.

    A key that still exists stays. A stale key (band edges moved) maps to the
    band that contains its lower edge.
    """
    if not isinstance(key, str):
        return None
    if key in all_band_keys():
        return key
    parts = key.split("_")
    if len(parts) != 3:
        return None
    try:
        return band_key(parts[0], float(parts[1]))
    except ValueError:
        return None


@dataclass
class BandEntry:
    """Learned state of one band."""

    limit_kw: float | None = None
    confirmations: int = 0
    last_evidence: datetime | None = None
    last_step_day: str | None = None
    #: Underdelivered requested quarters as ``(requested_kw, achieved_kw)``.
    samples: deque[tuple[float, float]] = field(
        default_factory=lambda: deque(maxlen=SAMPLE_SIZE)
    )
    expired: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "limit_kw": self.limit_kw,
            "confirmations": self.confirmations,
            "last_evidence": self.last_evidence.isoformat()
            if self.last_evidence
            else None,
            "last_step_day": self.last_step_day,
            "samples": [[r, a] for r, a in self.samples],
            "expired": self.expired,
        }

    @classmethod
    def from_dict(cls, raw: Any) -> BandEntry | None:
        """Parse one entry; a malformed one gives None (the band resets)."""
        try:
            limit = raw.get("limit_kw")
            evidence = raw.get("last_evidence")
            last = datetime.fromisoformat(evidence) if evidence else None
            if last is not None and last.tzinfo is None:
                return None
            samples: deque[tuple[float, float]] = deque(maxlen=SAMPLE_SIZE)
            for req, ach in raw.get("samples", []):
                samples.append((float(req), float(ach)))
            step_day = raw.get("last_step_day")
            return cls(
                limit_kw=None if limit is None else float(limit),
                confirmations=int(raw.get("confirmations", 0)),
                last_evidence=last,
                last_step_day=step_day if isinstance(step_day, str) else None,
                samples=samples,
                expired=bool(raw.get("expired", False)),
            )
        except Exception:
            return None


def status(entry: BandEntry, now: datetime) -> str:
    """``active``, ``retest``, ``expired`` or ``not computed``."""
    if entry.limit_kw is None:
        return EXPIRED if entry.expired else NOT_COMPUTED
    if entry.last_evidence is None:
        return NOT_COMPUTED
    age = now - entry.last_evidence
    if age >= LIFETIME:
        return EXPIRED
    return RETEST if age >= RETEST_AFTER else ACTIVE


def effective_limit(entry: BandEntry, now: datetime) -> float | None:
    """The limit to apply: only while the entry is ``active``."""
    return entry.limit_kw if status(entry, now) == ACTIVE else None


def _percentile(values: list[float], q: float) -> float:
    ordered = sorted(values)
    pos = q * (len(ordered) - 1)
    lo = int(pos)
    hi = min(lo + 1, len(ordered) - 1)
    return ordered[lo] + (ordered[hi] - ordered[lo]) * (pos - lo)


def observe(
    entry: BandEntry,
    requested_kw: float,
    achieved_kw: float,
    configured_kw: float,
    now: datetime,
    max_step_kw: float = MAX_STEP_KW,
) -> bool:
    """Feed one closed quarter (magnitudes, kW); return whether state changed."""
    now = now.astimezone(UTC)
    changed = False
    if status(entry, now) == EXPIRED and entry.limit_kw is not None:
        entry.limit_kw, entry.samples, entry.confirmations = (
            None,
            deque(maxlen=SAMPLE_SIZE),
            0,
        )
        entry.expired, changed = True, True
    if configured_kw <= 0 or requested_kw < MIN_REQUEST_KW:
        return changed  # nothing was asked: no evidence either way
    achieved_kw = max(achieved_kw, 0.0)
    if achieved_kw >= requested_kw * UNDERDELIVER_RATIO:
        return changed  # delivered: not evidence of a limit
    entry.samples.append((requested_kw, achieved_kw))
    entry.last_evidence = now
    if len(entry.samples) < MIN_QUARTERS:
        return True
    candidate = min(
        _percentile([a for _, a in entry.samples], PERCENTILE), configured_kw
    )
    current = entry.limit_kw if entry.limit_kw is not None else configured_kw
    if abs(candidate - current) >= HYSTERESIS * configured_kw:
        today = now.date().isoformat()
        if entry.last_step_day != today:
            step = max(-max_step_kw, min(max_step_kw, candidate - current))
            new = min(max(current + step, 0.0), configured_kw)
            if entry.limit_kw is not None or new < configured_kw:
                entry.limit_kw = round(new, 3)
                entry.last_step_day = today
    if entry.limit_kw is not None:
        entry.confirmations += 1
        entry.expired = False
    return True
