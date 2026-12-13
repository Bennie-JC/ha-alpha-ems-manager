"""Tests for the pure measurement-source selector (invented synthetic data)."""

from __future__ import annotations

import math

from custom_components.alpha_ems_manager.ems.energy.source_select import (
    Candidate,
    select_source,
)


def _cand(name, step=60.0, n=100, gaps=0, resid=10.0):
    ts = [i * step for i in range(n)]
    vals = [1.0] * n
    for i in range(gaps):
        vals[i * 2] = None if i % 2 else math.nan
    return Candidate(name, ts, vals, [resid] * n)


def test_gappy_loses_to_complete():
    r = select_source([_cand("a", gaps=40), _cand("b")], "a")
    assert r.chosen == "b" and r.confidence > 0


def test_coarse_loses_to_fine():
    r = select_source([_cand("a", step=1800), _cand("b", step=60)], "a")
    assert r.chosen == "b"


def test_balance_breaker_loses():
    r = select_source([_cand("a", resid=900), _cand("b", resid=10)], "a")
    assert r.chosen == "b"


def test_hysteresis_keeps_configured():
    a = _cand("a", resid=10)
    b = _cand("b", resid=0)
    r = select_source([a, b], "a")
    assert r.chosen == "a"
    assert any("hysteresis" in x for x in r.reasons)


def test_single_or_insufficient_returns_configured():
    r = select_source([_cand("b")], "a")
    assert (r.chosen, r.confidence) == ("a", 0.0)
    short = Candidate("c", [0.0, 1.0], [1.0, 1.0])
    r = select_source([_cand("b"), short], "a")
    assert (r.chosen, r.confidence) == ("a", 0.0)
