"""Advisory cheapest start window for one deferrable appliance (pure Python).

Advice only: nothing is switched. All indexes share one base: index 0 of
``prices`` is the first quarter of the plan (the current one in the runner
path, where ``now`` is 0).
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass


@dataclass(frozen=True)
class StartAdvice:
    """Cheapest window ``[start_step, end_step)`` and its cost in EUR."""

    start_step: int
    end_step: int
    cost_eur: float
    #: Cost of starting at ``now`` minus ``cost_eur``; ``None`` when unknown.
    saving_eur: float | None


def _cost(profile: Sequence[float], prices: Sequence[float], start: int) -> float:
    return sum(kwh * prices[start + i] for i, kwh in enumerate(profile))


def best_start_window(
    profile: Sequence[float],
    prices: Sequence[float],
    starts: Iterable[int],
    now: int,
) -> StartAdvice | None:
    """Return the cheapest valid start, ties to the earliest, or ``None``.

    A start is valid when ``now <= start`` and ``start + len(profile) <=
    len(prices)``. ``saving_eur`` needs ``now`` in ``starts`` and a full
    window at ``now``; otherwise it is ``None`` (the window is still returned).
    """
    length = len(profile)
    if length == 0:
        return None
    candidates = sorted(set(starts))
    valid = [s for s in candidates if s >= now and s + length <= len(prices)]
    if not valid:
        return None
    best = min(valid, key=lambda s: (_cost(profile, prices, s), s))
    best_cost = _cost(profile, prices, best)
    saving: float | None = None
    if now in candidates and now + length <= len(prices):
        saving = _cost(profile, prices, now) - best_cost
    return StartAdvice(best, best + length, best_cost, saving)
