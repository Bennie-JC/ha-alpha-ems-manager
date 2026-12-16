"""Tests for the pure COP learner (invented synthetic data only)."""

from __future__ import annotations

import ast
import random
from datetime import date, timedelta
from pathlib import Path

import pytest

from custom_components.alpha_ems_manager.ems.assets.airco import AircoLoad
from custom_components.alpha_ems_manager.ems.forecast import cop_learn
from custom_components.alpha_ems_manager.ems.forecast.cop_learn import (
    COOL_BASE_C,
    COP_LAST_TRUSTED_MAX_AGE_DAYS,
    HEAT_BASE_C,
    MIN_ELECTRICITY_KWH,
    SHRINK_K,
    CopSample,
    fit_cop,
    gate_cop,
)
from custom_components.alpha_ems_manager.ems.forecast.cop_learn import (
    THERMAL_FACTOR_KWH_PER_DEGREE_DAY as FACTOR,
)
from custom_components.alpha_ems_manager.ems.forecast.thermal import (
    COP_MAX,
    COP_MIN,
    DEFAULT_COP_COOLING,
    DEFAULT_COP_HEATING,
    CopParams,
    cop_cooling,
    cop_heating,
)

D0 = date(2026, 1, 1)


def _day(i: int) -> date:
    return D0 + timedelta(days=i)


def _synthetic(lo, hi, base, c0, c1, *, heating, n=200, seed=42, offset=0):
    rng = random.Random(seed)
    rows = []
    for i in range(n):
        t = rng.uniform(lo, hi)
        dd = (base - t) if heating else (t - base)
        cop = c0 + c1 * t
        kwh = FACTOR * dd / cop * (1 + rng.gauss(0, 0.05))
        rows.append(CopSample(_day(offset + i), t, kwh))
    return rows


def _rows(temps, kwh_of, offset=0):
    return [CopSample(_day(offset + i), t, kwh_of(t)) for i, t in enumerate(temps)]


def test_recovers_synthetic_slope():
    heat = _synthetic(-5, 14, HEAT_BASE_C, 3.0, 0.10, heating=True)
    h, _ = fit_cop(heat)
    assert h.c1 == pytest.approx(0.10, rel=0.15)
    assert h.c0 == pytest.approx(3.0, rel=0.15)
    cool = _synthetic(26, 36, COOL_BASE_C, 6.5, -0.10, heating=False, offset=1000)
    _, c = fit_cop(cool)
    assert c.c1 == pytest.approx(-0.10, rel=0.15)
    assert c.c0 == pytest.approx(6.5, rel=0.15)


def test_empty_returns_priors():
    assert fit_cop([]) == (DEFAULT_COP_HEATING, DEFAULT_COP_COOLING)
    ignored = _rows([20.0] * 10, lambda t: 5.0) + _rows(
        [5.0] * 10, lambda t: MIN_ELECTRICITY_KWH / 2, offset=50
    )
    assert fit_cop(ignored) == (DEFAULT_COP_HEATING, DEFAULT_COP_COOLING)


def test_too_few_bins_keeps_prior():
    # Two bins of heating days only; cooling has enough bins.
    heat = _rows([1.0] * 5 + [5.0] * 5, lambda t: 5.0)
    cool = _synthetic(26, 36, COOL_BASE_C, 6.5, -0.10, heating=False, offset=100)
    h, c = fit_cop(heat + cool)
    assert h == DEFAULT_COP_HEATING
    assert c != DEFAULT_COP_COOLING
    # Bins below MIN_BIN_DAYS do not count either.
    sparse = _rows([0.0, 4.0, 8.0, 12.0], lambda t: 5.0)
    assert fit_cop(sparse)[0] == DEFAULT_COP_HEATING


def test_sign_rules():
    # Heating: electricity per degree-day rises with T -> COP falls with T.
    heat = _rows(
        [float(t) for t in range(-4, 14, 2) for _ in range(4)],
        lambda t: (HEAT_BASE_C - t) * (0.2 + 0.05 * (t + 5)),
    )
    # Cooling: electricity per degree-day falls with T -> COP rises with T.
    cool = _rows(
        [float(t) for t in range(26, 36, 2) for _ in range(4)],
        lambda t: (t - COOL_BASE_C) * (2.0 - 0.15 * (t - 26)),
        offset=500,
    )
    h, c = fit_cop(heat + cool, CopParams(2.5, 0.0), CopParams(6.0, 0.0))
    assert h.c1 >= 0
    assert c.c1 <= 0
    cop_heating(0.0, h)
    cop_cooling(30.0, c)


def test_cop_clip():
    high = _rows(
        [float(t) for t in range(-4, 14, 2) for _ in range(4)],
        lambda t: MIN_ELECTRICITY_KWH,
    )
    low = _rows(
        [float(t) for t in range(26, 36, 2) for _ in range(4)],
        lambda t: 1000.0,
        offset=500,
    )
    h, c = fit_cop(high + low)
    for t in range(-20, 46):
        assert COP_MIN <= cop_heating(float(t), h) <= COP_MAX
        assert COP_MIN <= cop_cooling(float(t), c) <= COP_MAX


def test_heating_cooling_separate():
    heat = _synthetic(-5, 14, HEAT_BASE_C, 3.0, 0.10, heating=True)
    cool_a = _synthetic(26, 36, COOL_BASE_C, 6.5, -0.10, heating=False, offset=1000)
    cool_b = _synthetic(
        26, 36, COOL_BASE_C, 4.0, -0.05, heating=False, offset=1000, seed=7
    )
    h_a, c_a = fit_cop(heat + cool_a)
    h_b, c_b = fit_cop(heat + cool_b)
    assert h_a == h_b
    assert c_a != c_b


def test_shrinkage_weight():
    # 3 bins of 3 days each (n = 9), exactly linear COP: 2.0 + 0.2 * T.
    temps = [t for t in (0.5, 4.5, 8.5) for _ in range(3)]
    rows = _rows(temps, lambda t: FACTOR * (HEAT_BASE_C - t) / (2.0 + 0.2 * t))
    prior = CopParams(2.5, 0.08)
    h, _ = fit_cop(rows, prior_heat=prior)
    # Raw fit from bin means (same data in each bin) is exact enough to
    # recompute: all days in a bin share a temperature.
    xs = [0.5, 4.5, 8.5]
    ys = [2.0 + 0.2 * x for x in xs]
    xm, ym = sum(xs) / 3, sum(ys) / 3
    raw_c1 = sum((x - xm) * (y - ym) for x, y in zip(xs, ys, strict=True)) / sum(
        (x - xm) ** 2 for x in xs
    )
    raw_c0 = ym - raw_c1 * xm
    w = 9 / (9 + SHRINK_K)
    assert h.c0 == pytest.approx(w * raw_c0 + (1 - w) * prior.c0)
    assert h.c1 == pytest.approx(w * raw_c1 + (1 - w) * prior.c1)
    lo, hi = sorted((raw_c1, prior.c1))
    assert lo < h.c1 < hi


def test_fitted_params_accepted_by_airco_load():
    heat = _synthetic(-5, 14, HEAT_BASE_C, 3.0, 0.10, heating=True)
    cool = _synthetic(26, 36, COOL_BASE_C, 6.5, -0.10, heating=False, offset=1000)
    h, c = fit_cop(heat + cool)
    load = AircoLoad(
        4,
        (1.0, 5.0, 30.0, 40.0),
        22.0,
        0.9,
        0.5,
        0.1,
        3.0,
        cop_heating_params=h,
        cop_cooling_params=c,
    )
    assert all(COP_MIN <= v <= COP_MAX for v in load.cop_heat + load.cop_cool)


def test_no_homeassistant_import():
    tree = ast.parse(Path(cop_learn.__file__).read_text())
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            assert not any(a.name.split(".")[0] == "homeassistant" for a in node.names)
        elif isinstance(node, ast.ImportFrom):
            assert (node.module or "").split(".")[0] != "homeassistant"


def _gate_rows(temps, days_per_temp):
    return [
        CopSample(_day(i * 100 + d), t, 5.0)
        for i, t in enumerate(temps)
        for d in range(days_per_temp)
    ]


HEAT_TEMPS = [-3.0, -1.0, 1.0, 3.0, 5.0]  # five adjacent 2 K bins
PRIOR = (DEFAULT_COP_HEATING, DEFAULT_COP_COOLING)
FITTED = (CopParams(3.0, 0.1), CopParams(5.0, -0.1))


def test_small_range_keeps_prior():
    res = gate_cop(_gate_rows(HEAT_TEMPS[:3], 12), FITTED, PRIOR)
    assert res["heating"] == {
        "status": "default",
        "c0": DEFAULT_COP_HEATING.c0,
        "c1": DEFAULT_COP_HEATING.c1,
    }
    assert res["status"] == "default"


def test_few_days_keeps_prior():
    # The middle bin has 9 days: the run is broken into 2 + 2 bins.
    rows = _gate_rows(HEAT_TEMPS, 12)
    rows = [r for r in rows if r.mean_temp_c != 1.0] + _gate_rows([1.0], 9)[:9]
    res = gate_cop(rows, FITTED, PRIOR)
    assert res["heating"]["status"] == "default"
    assert res["status"] == "default"


def test_one_mode_passes_gives_partial():
    res = gate_cop(_gate_rows(HEAT_TEMPS, 12), FITTED, PRIOR, today=date(2026, 6, 1))
    assert res["heating"] == {
        "status": "learned",
        "c0": 3.0,
        "c1": 0.1,
        "last_trusted_day": "2026-06-01",
        "age_days": 0,
    }
    assert res["cooling"]["status"] == "default"
    assert res["cooling"]["c0"] == DEFAULT_COP_COOLING.c0
    assert res["status"] == "partial"


def test_both_modes_pass_gives_learned():
    cool = [26.0, 28.0, 30.0, 32.0]
    rows = _gate_rows(HEAT_TEMPS, 12) + [
        CopSample(_day(5000 + i * 100 + d), t, 5.0)
        for i, t in enumerate(cool)
        for d in range(12)
    ]
    res = gate_cop(rows, FITTED, PRIOR)
    assert res["heating"]["status"] == res["cooling"]["status"] == "learned"
    assert res["cooling"]["c0"] == 5.0
    assert res["status"] == "learned"


# --- last trusted COP survives a failing gate (synthetic numbers) -----------

_T0 = date(2026, 6, 1)


def test_cop_pass_fail_expired_sequence():
    thin = _gate_rows(HEAT_TEMPS[:3], 12)
    # pass: learned, stamped with the day
    r1 = gate_cop(_gate_rows(HEAT_TEMPS, 12), FITTED, PRIOR, None, _T0)
    assert r1["heating"]["status"] == "learned"
    # fail 10 days later: the learned values stay, with their age
    r2 = gate_cop(
        thin, (CopParams(9.0, 0.5), FITTED[1]), PRIOR, r1, _T0 + timedelta(10)
    )
    assert r2["heating"] == {
        "status": "last_trusted",
        "c0": 3.0,
        "c1": 0.1,
        "last_trusted_day": "2026-06-01",
        "age_days": 10,
    }
    assert r2["status"] == "default"
    # fail again later: still the same day stamp, growing age
    r3 = gate_cop(
        thin, FITTED, PRIOR, r2, _T0 + timedelta(COP_LAST_TRUSTED_MAX_AGE_DAYS)
    )
    assert r3["heating"]["status"] == "last_trusted"
    assert r3["heating"]["age_days"] == COP_LAST_TRUSTED_MAX_AGE_DAYS
    # expired: back to the prior
    r4 = gate_cop(
        thin, FITTED, PRIOR, r3, _T0 + timedelta(COP_LAST_TRUSTED_MAX_AGE_DAYS + 1)
    )
    assert r4["heating"] == {
        "status": "default",
        "c0": DEFAULT_COP_HEATING.c0,
        "c1": DEFAULT_COP_HEATING.c1,
    }


def test_cop_absent_or_default_previous_gives_prior():
    thin = _gate_rows(HEAT_TEMPS[:3], 12)
    for previous in (
        None,
        {},
        "x",
        {"heating": {"status": "default", "c0": 9, "c1": 9}},
    ):
        res = gate_cop(thin, FITTED, PRIOR, previous, _T0)
        assert res["heating"]["status"] == "default"
        assert res["heating"]["c0"] == DEFAULT_COP_HEATING.c0


def test_cop_old_stored_dict_without_new_keys_is_kept_and_stamped():
    thin = _gate_rows(HEAT_TEMPS[:3], 12)
    old = {"heating": {"status": "learned", "c0": 3.5, "c1": 0.2}, "status": "partial"}
    res = gate_cop(thin, FITTED, PRIOR, old, _T0)
    assert res["heating"] == {
        "status": "last_trusted",
        "c0": 3.5,
        "c1": 0.2,
        "last_trusted_day": "2026-06-01",
        "age_days": 0,
    }


@pytest.mark.parametrize(
    "entry",
    [
        {"status": "learned", "c0": float("nan"), "c1": 0.1},
        {"status": "learned", "c0": "3", "c1": 0.1},
        {"status": "learned", "c0": 3.0, "c1": 0.1, "last_trusted_day": "garbage"},
        {"status": "learned", "c0": 3.0, "c1": 0.1, "last_trusted_day": "2027-01-01"},
    ],
)
def test_cop_malformed_previous_gives_prior(entry):
    thin = _gate_rows(HEAT_TEMPS[:3], 12)
    res = gate_cop(thin, FITTED, PRIOR, {"heating": entry}, _T0)
    assert res["heating"]["status"] == "default"
