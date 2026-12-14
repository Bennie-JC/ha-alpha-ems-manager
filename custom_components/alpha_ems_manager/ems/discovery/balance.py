"""Energy-balance check: choose grid, PV, battery and house-load entities.

Pure function over aligned series. It looks for the combination with the
smallest residual of ``house = pv + grid + battery`` and derives the grid and
battery sign conventions from the sign choice that fits (conventions reuse
``signs.py``). Derived copies of own sensors are flagged and never selected.
Flat data, too little coverage or an unproven sign give ``unconfirmed``; the
function never guesses. Thresholds live in ``scoring.py`` (provisional).
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from itertools import product
from types import SimpleNamespace

from .own import OwnContext, is_own_entity
from .scoring import (
    BALANCE_MIN_COVERAGE,
    BALANCE_MIN_VARIATION,
    BALANCE_RESIDUAL_MAX_FRAC,
    BALANCE_SIGN_MARGIN,
    DERIVED_COPY_CORR_MIN,
)
from .signs import (
    CHARGE_POSITIVE,
    DISCHARGE_POSITIVE,
    EXPORT_POSITIVE,
    IMPORT_POSITIVE,
    MIN_SAMPLES_LIKELY,
    Sample,
    _pearson,
    _ts,
)

CONFIRMED = "confirmed"
UNCONFIRMED = "unconfirmed"


@dataclass(frozen=True)
class BalanceResult:
    """Outcome of :func:`choose_combination`.

    Entity fields and sign conventions are ``None`` unless ``status`` is
    ``confirmed``. ``residual_fraction`` and ``coverage`` describe the best
    combination looked at (``None`` when nothing could be evaluated).
    """

    status: str
    house: str | None = None
    grid: str | None = None
    pv: str | None = None
    battery: str | None = None
    grid_sign: str | None = None
    battery_sign: str | None = None
    residual_fraction: float | None = None
    coverage: float | None = None
    flagged_copies: tuple[str, ...] = ()
    reason: str = ""


@dataclass(frozen=True)
class _Fit:
    residual: float
    coverage: float
    grid_sign: int
    battery_sign: int
    grid_flip: float
    battery_flip: float | None
    rejected: bool


def choose_combination(
    series: Mapping[str, Sequence[Sample]],
    candidates: Mapping[str, Sequence[str]],
    own: OwnContext | None = None,
    own_series: Mapping[str, Sequence[Sample]] | None = None,
) -> BalanceResult:
    """Pick the entities of ``house = pv + grid + battery`` that balance best.

    ``series`` maps entity id to aligned samples (all in W). ``candidates`` maps
    the roles ``house``, ``grid``, ``pv`` and ``battery`` to entity ids; ``house``
    and ``grid`` are required, ``pv`` and ``battery`` may be empty. ``own``
    identifies this integration's entities and ``own_series`` holds their series,
    to detect derived copies.
    """
    flagged: list[str] = []
    usable: dict[str, list[str]] = {}
    for role in ("house", "grid", "pv", "battery"):
        keep = []
        for eid in dict.fromkeys(candidates.get(role, ())):
            if _is_derived_copy(eid, series, own, own_series):
                if eid not in flagged:
                    flagged.append(eid)
            elif series.get(eid):
                keep.append(eid)
        usable[role] = keep
    copies = tuple(flagged)

    if not usable["house"] or not usable["grid"]:
        return BalanceResult(
            UNCONFIRMED, flagged_copies=copies, reason="missing house or grid"
        )

    evaluated: list[tuple[tuple, _Fit]] = []
    for house, grid, pv, bat in product(
        usable["house"],
        usable["grid"],
        usable["pv"] or [None],
        usable["battery"] or [None],
    ):
        if len({x for x in (house, grid, pv, bat) if x}) < sum(
            1 for x in (house, grid, pv, bat) if x
        ):
            continue
        if _variation(series[house]) < BALANCE_MIN_VARIATION:
            continue
        fit = _fit(series, house, grid, pv, bat)
        if fit is not None:
            evaluated.append(((house, grid, pv, bat), fit))

    if not evaluated:
        return BalanceResult(
            UNCONFIRMED,
            flagged_copies=copies,
            reason="flat house load or no overlapping data",
        )
    best_key, best = min(
        evaluated, key=lambda e: (e[1].coverage < BALANCE_MIN_COVERAGE, e[1].residual)
    )
    house, grid, pv, bat = best_key

    def unconfirmed(reason: str) -> BalanceResult:
        return BalanceResult(
            UNCONFIRMED,
            residual_fraction=best.residual,
            coverage=best.coverage,
            flagged_copies=copies,
            reason=reason,
        )

    if best.coverage < BALANCE_MIN_COVERAGE:
        return unconfirmed("coverage below minimum")
    if best.residual > BALANCE_RESIDUAL_MAX_FRAC:
        return unconfirmed("residual above maximum")
    if not best.rejected:
        return unconfirmed("sign not proven by the balance")
    return BalanceResult(
        CONFIRMED,
        house=house,
        grid=grid,
        pv=pv,
        battery=bat,
        grid_sign=IMPORT_POSITIVE if best.grid_sign > 0 else EXPORT_POSITIVE,
        battery_sign=(
            None
            if bat is None
            else DISCHARGE_POSITIVE
            if best.battery_sign > 0
            else CHARGE_POSITIVE
        ),
        residual_fraction=best.residual,
        coverage=best.coverage,
        flagged_copies=copies,
    )


def _is_derived_copy(eid, series, own, own_series) -> bool:
    if is_own_entity(SimpleNamespace(entity_id=eid), own):
        return True
    mine = series.get(eid)
    if not mine or not own_series:
        return False
    a = {_ts(t): v for t, v in mine}
    for other in own_series.values():
        pairs = [(a[_ts(t)], v) for t, v in other if _ts(t) in a]
        if len(pairs) < MIN_SAMPLES_LIKELY:
            continue
        r = _pearson([x for x, _ in pairs], [y for _, y in pairs])
        if r is not None and abs(r) >= DERIVED_COPY_CORR_MIN:
            return True
    return False


def _variation(samples: Sequence[Sample]) -> float:
    values = [v for _, v in samples]
    if len(values) < 2:
        return 0.0
    mean_abs = sum(abs(v) for v in values) / len(values)
    if mean_abs == 0:
        return 0.0
    mean = sum(values) / len(values)
    std = math.sqrt(sum((v - mean) ** 2 for v in values) / len(values))
    return std / mean_abs


def _fit(series, house, grid, pv, bat) -> _Fit | None:
    maps = {
        name: {_ts(t): v for t, v in series[eid]}
        for name, eid in (("h", house), ("g", grid), ("p", pv), ("b", bat))
        if eid
    }
    union = set().union(*(m.keys() for m in maps.values()))
    rows = sorted(set.intersection(*(set(m) for m in maps.values())))
    if not rows or not union:
        return None
    coverage = len(rows) / len(union)
    mean_house = sum(abs(maps["h"][t]) for t in rows) / len(rows)
    if mean_house == 0:
        return None

    def residual(sg: int, sb: int) -> float:
        total = 0.0
        for t in rows:
            est = sg * maps["g"][t]
            if "p" in maps:
                est += maps["p"][t]
            if "b" in maps:
                est += sb * maps["b"][t]
            total += abs(maps["h"][t] - est)
        return total / len(rows) / mean_house

    options = product((1, -1), (1, -1) if bat else (1,))
    sg, sb = min(options, key=lambda o: (residual(*o), -o[0], -o[1]))
    best = residual(sg, sb)
    grid_flip = residual(-sg, sb)
    battery_flip = residual(sg, -sb) if bat else None
    flips = [grid_flip] + ([battery_flip] if battery_flip is not None else [])
    rejected = all(f > best and f >= BALANCE_SIGN_MARGIN * best for f in flips)
    return _Fit(best, coverage, sg, sb, grid_flip, battery_flip, rejected)
