"""Energy-balance combination choice (synthetic data only)."""

from __future__ import annotations

import math
import random

from custom_components.alpha_ems_manager.ems.discovery.balance import (
    CONFIRMED,
    UNCONFIRMED,
    choose_combination,
)
from custom_components.alpha_ems_manager.ems.discovery.own import build_own_context
from custom_components.alpha_ems_manager.ems.discovery.scoring import (
    BALANCE_MIN_COVERAGE,
    BALANCE_RESIDUAL_MAX_FRAC,
    BALANCE_SIGN_MARGIN,
)
from custom_components.alpha_ems_manager.ems.discovery.signs import (
    DISCHARGE_POSITIVE,
    IMPORT_POSITIVE,
    sign_candidates,
)

N = 96
STEP = 300.0
TS = [i * STEP for i in range(N)]


def _data(seed: int = 1, noise: float = 20.0):
    rnd = random.Random(seed)
    pv = [max(0.0, 3000 * math.sin(math.pi * i / N)) for i in range(N)]
    bat = [1500 * math.sin(4 * math.pi * i / N) for i in range(N)]  # discharge +
    house = [500 + 400 * (1 + math.sin(7 * i / N * math.pi)) for i in range(N)]
    grid = [
        h - p - b + rnd.uniform(-noise, noise)
        for h, p, b in zip(house, pv, bat, strict=True)
    ]

    def s(v):
        return list(zip(TS, v, strict=True))

    return {
        "sensor.acme_house": s(house),
        "sensor.acme_grid": s(grid),
        "sensor.acme_pv": s(pv),
        "sensor.acme_bat": s(bat),
    }


CANDS = {
    "house": ["sensor.acme_house"],
    "grid": ["sensor.acme_grid"],
    "pv": ["sensor.acme_pv"],
    "battery": ["sensor.acme_bat"],
}


def _flip(series, key):
    series = dict(series)
    series[key] = [(t, -v) for t, v in series[key]]
    return series


def test_correct_signs_confirmed():
    r = choose_combination(_data(), CANDS)
    assert r.status == CONFIRMED
    assert r.residual_fraction <= BALANCE_RESIDUAL_MAX_FRAC
    assert r.coverage == 1.0
    assert (r.grid_sign, r.battery_sign) == (IMPORT_POSITIVE, DISCHARGE_POSITIVE)
    assert (r.house, r.grid, r.pv, r.battery) == (
        "sensor.acme_house",
        "sensor.acme_grid",
        "sensor.acme_pv",
        "sensor.acme_bat",
    )


def test_flipped_signs_are_derived_and_raise_residual():
    base = _data()
    ok = choose_combination(base, CANDS)
    for key in ("sensor.acme_grid", "sensor.acme_bat"):
        r = choose_combination(_flip(base, key), CANDS)
        assert r.status == CONFIRMED
        assert r.grid_sign != ok.grid_sign or r.battery_sign != ok.battery_sign


def test_unproven_sign_is_unconfirmed():
    base = _data()
    base["sensor.acme_bat"] = [(t, 0.0) for t in TS]
    r = choose_combination(base, {**CANDS, "battery": ["sensor.acme_bat"]})
    assert r.status == UNCONFIRMED
    assert r.house is None


def test_flat_data_unconfirmed():
    flat = {k: [(t, 500.0) for t in TS] for k in _data()}
    r = choose_combination(flat, CANDS)
    assert r.status == UNCONFIRMED
    assert r.house is None and r.grid is None


def test_low_coverage_unconfirmed():
    data = _data()
    keep = int(N * (BALANCE_MIN_COVERAGE - 0.1))
    data["sensor.acme_grid"] = data["sensor.acme_grid"][:keep]
    r = choose_combination(data, CANDS)
    assert r.status == UNCONFIRMED
    assert r.coverage is not None and r.coverage < BALANCE_MIN_COVERAGE


def test_small_gap_still_confirmed_and_coverage_reported():
    data = _data()
    data["sensor.acme_grid"] = (
        data["sensor.acme_grid"][:5] + data["sensor.acme_grid"][10:]
    )
    r = choose_combination(data, CANDS)
    assert r.status == CONFIRMED
    assert math.isclose(r.coverage, (N - 5) / N)


def test_derived_copy_by_correlation_not_selected():
    data = _data()
    own = {"x": [(t, v) for t, v in data["sensor.acme_grid"]]}
    # a scaled copy of an own series, plus the true grid under another name
    data["sensor.copy_grid"] = [(t, v * 0.5 + 3) for t, v in own["x"]]
    data["sensor.acme_grid"] = [
        (t, v + (50 if i % 2 else -50)) for i, (t, v) in enumerate(own["x"])
    ]
    cands = {**CANDS, "grid": ["sensor.copy_grid", "sensor.acme_grid"]}
    r = choose_combination(data, cands, own_series=own)
    assert "sensor.copy_grid" in r.flagged_copies
    assert r.grid != "sensor.copy_grid"


def test_derived_copy_by_own_template_not_selected():
    data = _data()
    data["sensor.alpha_ems_grid_power"] = list(data["sensor.acme_grid"])
    cands = {**CANDS, "grid": ["sensor.alpha_ems_grid_power"]}
    r = choose_combination(data, cands, own=build_own_context(["abc"]))
    assert r.flagged_copies == ("sensor.alpha_ems_grid_power",)
    assert r.status == UNCONFIRMED
    assert r.grid is None


def test_missing_roles_unconfirmed():
    assert (
        choose_combination(_data(), {"house": ["sensor.acme_house"]}).status
        == UNCONFIRMED
    )


def test_sign_candidates_helper():
    d = _data()
    det = sign_candidates(
        grid=d["sensor.acme_grid"], pv=d["sensor.acme_pv"], load=d["sensor.acme_house"]
    )
    assert det.grid is not None and det.battery is None


def _fit_for(data):
    from custom_components.alpha_ems_manager.ems.discovery.balance import _fit

    return _fit(
        data,
        "sensor.acme_house",
        "sensor.acme_grid",
        "sensor.acme_pv",
        "sensor.acme_bat",
    )


def test_flipped_grid_and_battery_sign_raise_residual_by_margin():
    fit = _fit_for(_data())
    assert fit.residual <= BALANCE_RESIDUAL_MAX_FRAC
    assert fit.grid_flip >= BALANCE_SIGN_MARGIN * fit.residual
    assert fit.battery_flip >= BALANCE_SIGN_MARGIN * fit.residual
    assert fit.rejected


def test_weak_battery_fails_only_on_the_sign_margin():
    data = _data()
    # Small battery flow: the balance fits well, but a flipped battery sign
    # barely changes the residual, so the sign is not proven.
    weak = [(t, 8 * math.sin(4 * math.pi * i / N)) for i, t in enumerate(TS)]
    house = dict(data["sensor.acme_house"])
    pv = dict(data["sensor.acme_pv"])
    rnd = random.Random(3)
    data["sensor.acme_bat"] = weak
    data["sensor.acme_grid"] = [
        (t, house[t] - pv[t] - b + rnd.uniform(-20, 20)) for t, b in weak
    ]
    fit = _fit_for(data)
    assert fit.residual <= BALANCE_RESIDUAL_MAX_FRAC
    assert fit.coverage >= BALANCE_MIN_COVERAGE
    assert fit.battery_flip < BALANCE_SIGN_MARGIN * fit.residual
    r = choose_combination(data, CANDS)
    assert r.status == UNCONFIRMED
    assert r.reason == "sign not proven by the balance"
    assert r.house is None and r.battery_sign is None
