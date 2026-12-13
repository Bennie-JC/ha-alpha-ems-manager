"""Case model and selectors of the install-type test matrix (pure, no HA).

A case is a set of hardware flags plus an install path. Three selectors give
the minimal set, the full set (every combination, 2^6 x 2 = 128 cases) and a
pairwise cover (every pair of flag values on every path) built with a greedy
generator, so no dependency is needed. All selectors are deterministic and
return cases in a fixed order; case ids are stable and readable.
"""

from __future__ import annotations

from dataclasses import dataclass
from itertools import combinations, product

#: Hardware flags in their fixed id order. ``ev`` implies a charger.
FLAGS: tuple[str, ...] = ("battery", "pv", "ev", "boiler", "heat_pump", "ups")

#: Install paths: a fresh install, or an installation upgraded from beta.61.
PATH_FRESH = "fresh"
PATH_UPGRADE = "upgrade61"
PATHS: tuple[str, ...] = (PATH_FRESH, PATH_UPGRADE)

_ABBREVIATION = {
    "battery": "bat",
    "pv": "pv",
    "ev": "ev",
    "boiler": "boiler",
    "heat_pump": "hp",
    "ups": "ups",
}


@dataclass(frozen=True)
class Case:
    """One installation type: the flags that are on and the install path."""

    path: str
    flags: frozenset[str]

    def __post_init__(self) -> None:
        if self.path not in PATHS:
            raise ValueError(f"unknown path {self.path!r}")
        unknown = set(self.flags) - set(FLAGS)
        if unknown:
            raise ValueError(f"unknown flags {sorted(unknown)}")

    @property
    def id(self) -> str:
        """Readable, stable id such as ``fresh-bat+pv`` or ``upgrade61-none``."""
        on = "+".join(_ABBREVIATION[f] for f in FLAGS if f in self.flags)
        return f"{self.path}-{on or 'none'}"

    def has(self, flag: str) -> bool:
        return flag in self.flags

    def values(self) -> tuple[bool, ...]:
        """The flag values in ``FLAGS`` order."""
        return tuple(f in self.flags for f in FLAGS)


def _case(path: str, values: tuple[bool, ...]) -> Case:
    return Case(path, frozenset(f for f, on in zip(FLAGS, values, strict=True) if on))


def minimal_cases() -> list[Case]:
    """The smallest installation on every path: no optional hardware."""
    return [Case(path, frozenset()) for path in PATHS]


def full_cases() -> list[Case]:
    """Every flag combination on every path (128 cases), in a fixed order."""
    return [
        _case(path, values)
        for path in PATHS
        for values in product((False, True), repeat=len(FLAGS))
    ]


def _pairs(values: tuple[bool, ...]) -> set[tuple[int, bool, int, bool]]:
    return {(i, values[i], j, values[j]) for i, j in combinations(range(len(FLAGS)), 2)}


def all_pairs() -> set[tuple[int, bool, int, bool]]:
    """Every pair of flag values that a pairwise cover has to contain."""
    out: set[tuple[int, bool, int, bool]] = set()
    for values in product((False, True), repeat=len(FLAGS)):
        out |= _pairs(values)
    return out


def pairwise_cases() -> list[Case]:
    """A greedy pairwise cover, generated separately for every path.

    Each step takes the candidate that covers the most still-uncovered pairs;
    ties go to the first candidate in ``product`` order, so the result is
    deterministic.
    """
    candidates = list(product((False, True), repeat=len(FLAGS)))
    cases: list[Case] = []
    for path in PATHS:
        uncovered = all_pairs()
        while uncovered:
            best = max(candidates, key=lambda c: len(_pairs(c) & uncovered))
            uncovered -= _pairs(best)
            cases.append(_case(path, best))
    return cases


def covered_pairs(cases: list[Case], path: str) -> set[tuple[int, bool, int, bool]]:
    """The flag-value pairs covered by the cases of one path."""
    out: set[tuple[int, bool, int, bool]] = set()
    for case in cases:
        if case.path == path:
            out |= _pairs(case.values())
    return out


def select(name: str) -> list[Case]:
    """Return the named set: ``minimal``, ``pairwise`` or ``full``."""
    try:
        return {
            "minimal": minimal_cases,
            "pairwise": pairwise_cases,
            "full": full_cases,
        }[name]()
    except KeyError:
        raise ValueError(f"unknown case set {name!r}") from None
