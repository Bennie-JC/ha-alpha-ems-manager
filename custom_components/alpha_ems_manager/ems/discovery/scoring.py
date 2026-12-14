"""Evidence-based candidate scoring for discovery.

A ``Candidate`` carries a weighted ``Evidence`` list; its score is the sum of
the weights clamped to 0..1. ``score_to_confidence`` maps a score (and the
runner-up's score) to a ``Confidence`` using the one constant block below.

Everything here is pure and deterministic: no I/O, no clock, no randomness.
Candidates are ordered by score (descending), then by key (ascending).
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

from .confidence import Confidence

# --- Thresholds (PROVISIONAL) -------------------------------------------------
# Not yet backed by data; to be tuned later with fixtures. All scoring
# thresholds live in this one block; further discovery thresholds are added here.

# A top score at or above this is ``certain`` (when not tied).
SCORE_CERTAIN_MIN = 0.85
# A top score at or above this (and below certain) is ``likely``.
SCORE_LIKELY_MIN = 0.55
# A runner-up within this distance (inclusive) of the top score makes the
# result ``uncertain``, whatever the top score is.
SCORE_TIE_MARGIN = 0.10

# --- End of thresholds --------------------------------------------------------


@dataclass(frozen=True)
class Evidence:
    """One weighted observation for or against a candidate."""

    key: str
    weight: float
    detail: str = ""


@dataclass(frozen=True)
class Candidate:
    """A possible classification with the evidence that supports it."""

    key: str
    evidence: tuple[Evidence, ...] = ()

    @property
    def score(self) -> float:
        """Sum of the evidence weights, clamped to 0..1."""
        return clamp_score(sum(e.weight for e in self.evidence))


def clamp_score(value: float) -> float:
    """Clamp ``value`` into 0..1."""
    return max(0.0, min(1.0, value))


def rank_candidates(candidates: Iterable[Candidate]) -> list[Candidate]:
    """Order by score descending, then key ascending (stable, deterministic)."""
    return sorted(candidates, key=lambda c: (-c.score, c.key))


def score_to_confidence(score: float, runner_up: float | None = None) -> Confidence:
    """Map a top score (and optional runner-up score) to a confidence."""
    if runner_up is not None and score - runner_up <= SCORE_TIE_MARGIN:
        return Confidence.UNCERTAIN
    if score >= SCORE_CERTAIN_MIN:
        return Confidence.CERTAIN
    if score >= SCORE_LIKELY_MIN:
        return Confidence.LIKELY
    return Confidence.UNCERTAIN


def best_candidate(
    candidates: Iterable[Candidate],
) -> tuple[Candidate, Confidence] | None:
    """Return the winning candidate and its confidence, or None when empty."""
    ranked = rank_candidates(candidates)
    if not ranked:
        return None
    runner_up = ranked[1].score if len(ranked) > 1 else None
    return ranked[0], score_to_confidence(ranked[0].score, runner_up)
