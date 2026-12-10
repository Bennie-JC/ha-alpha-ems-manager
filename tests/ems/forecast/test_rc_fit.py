"""RC fit from free-cooling windows (invented synthetic house)."""

from __future__ import annotations

import math
import random

from custom_components.alpha_ems_manager.ems.forecast.rc_fit import fit_rc

DT = 0.25
A_TRUE = 0.93


def house(days=4, noise=0.0, seed=1, a=A_TRUE, airco_on=lambda i: i % 96 < 4):
    rng = random.Random(seed)
    n = int(days * 24 / DT)
    out = [
        15.0 + 8.0 * math.sin(2 * math.pi * i * DT / 24.0) + rng.gauss(0, 0.3)
        for i in range(n)
    ]
    ind = [22.0]
    for i in range(n - 1):
        ind.append(a * ind[i] + (1 - a) * out[i])
    ind = [v + rng.gauss(0, noise) for v in ind]
    return ind, out, [1.0 if airco_on(i) else 0.0 for i in range(n)]


def test_recovers_known_a() -> None:
    ind, out, kw = house()
    fit = fit_rc(ind, out, kw, DT)
    assert fit is not None
    assert abs(fit.a - A_TRUE) < 0.02
    assert abs(fit.c - (1 - fit.a)) < 1e-12


def test_noise_within_bounds() -> None:
    for seed in range(10):
        ind, out, kw = house(noise=0.2, seed=seed)
        fit = fit_rc(ind, out, kw, DT)
        assert fit is None or 0.5 < fit.a < 0.999


def test_insufficient_windows_none() -> None:
    ind, out, kw = house(days=4, airco_on=lambda i: False)
    # a single window is not enough
    assert fit_rc(ind, out, kw, DT) is None
    # one window only (airco on for most of the span)
    assert fit_rc(ind, out, [1.0] * 8 + [0.0] * (len(kw) - 8), DT) is None
    # many windows but under 24 h in total: 4 windows of 4 h
    kw2 = [0.0 if i < 16 else 1.0 for i in range(len(kw))]
    assert fit_rc(ind, out, kw2, DT) is None
    short = [0.0 if (i % 24) < 16 and i < 96 else 1.0 for i in range(len(kw))]
    assert fit_rc(ind, out, short, DT) is None


def test_gap_windows_skipped() -> None:
    ind, out, kw = house(days=4)
    # A fully clean fit exists; breaking the series into <3 h pieces with
    # gaps leaves no usable window.
    gappy = list(ind)
    for i in range(5, len(gappy), 8):
        gappy[i] = None
    assert fit_rc(gappy, out, kw, DT) is None
    # A single gap splits a window but the rest still fits.
    one = list(ind)
    one[200] = None
    fit = fit_rc(one, out, kw, DT)
    assert fit is not None and abs(fit.a - A_TRUE) < 0.02
