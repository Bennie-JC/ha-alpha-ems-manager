"""Tests for the base-load signature and the load model selector."""

from __future__ import annotations

import random
from datetime import date, timedelta

from custom_components.alpha_ems_manager.ems.forecast.signature_features import (
    DailyRow,
)
from custom_components.alpha_ems_manager.ems.forecast.signature_roles import (
    BASE_MAX_SLOPE_KWH_PER_K,
    VARIANT_AIRCO_BASE,
    VARIANT_TOTAL,
    BaseDay,
    LoadDay,
    fit_base_signature,
    learn_load_models,
    select_load_models,
)

LEARNED = {"status": "learned", "k0": 1.0}
BASE = {"status": "learned", "k0": 8.0}
TOTAL = {"count": [3]}


def _row(i: int, temp: float, kwh: float) -> DailyRow:
    hdd, cdd = max(15.0 - temp, 0.0), max(temp - 22.0, 0.0)
    return DailyRow(date(2026, 1, 1) + timedelta(days=i), kwh, temp, hdd, cdd)


def _base_days(n: int, slope: float = 0.0, gaps=frozenset(), seed: int = 3):
    rng = random.Random(seed)
    out = []
    for i in range(n):
        temp = rng.uniform(-3.0, 32.0)
        kwh = 8.0 + slope * max(15.0 - temp, 0.0)
        out.append(BaseDay(_row(i, temp, kwh), None if i in gaps else kwh))
    return out


def test_no_double_counting_with_modelled_roles() -> None:
    choice = select_load_models({"airco"}, LEARNED, BASE, TOTAL)
    assert choice.variant == VARIANT_AIRCO_BASE
    assert choice.load_model is BASE
    assert choice.airco_model is LEARNED
    # Exactly one variant: the total model is not part of the airco choice.
    assert choice.load_model is not TOTAL


def test_single_model_without_role() -> None:
    for modelled in (frozenset(), frozenset({"boiler"})):
        choice = select_load_models(modelled, LEARNED, BASE, TOTAL)
        assert choice.variant == VARIANT_TOTAL
        assert choice.load_model is TOTAL
        assert choice.airco_model is None
    # A default airco model or a missing base model keeps today's behaviour.
    default = {"status": "default"}
    assert select_load_models({"airco"}, default, BASE, TOTAL).load_model is TOTAL
    assert select_load_models({"airco"}, LEARNED, None, TOTAL).load_model is TOTAL
    assert select_load_models({"airco"}, None, BASE, TOTAL).load_model is TOTAL


def test_base_gap_days_excluded() -> None:
    gaps = frozenset({0, 5, 9})
    full = fit_base_signature(_base_days(40, 0.2), {"airco"})
    gapped = fit_base_signature(_base_days(40, 0.2, gaps), {"airco"})
    assert full is not None and gapped is not None
    assert gapped["days"] == full["days"] - len(gaps)
    # A gap is never zero-filled: the level stays that of the real days.
    assert abs(gapped["k0"] - 8.0) < 0.5
    assert fit_base_signature([BaseDay(_row(0, 5.0, 1.0), None)], {"airco"}) is None


def test_base_fit_weak_temperature_term() -> None:
    strong = fit_base_signature(_base_days(60, slope=5.0), {"airco"})
    assert strong is not None and strong["status"] == "learned"
    for key in ("k_h", "k_c"):
        assert abs(strong[key]) <= BASE_MAX_SLOPE_KWH_PER_K
    # No temperature spread: the term is shrunk to zero, the level is the mean.
    flat = [BaseDay(_row(i, 10.0, 7.0), 7.0) for i in range(30)]
    fitted = fit_base_signature(flat)
    assert fitted is not None
    assert fitted["k_h"] == 0.0 and fitted["k_c"] == 0.0
    assert abs(fitted["k0"] - 7.0) < 1e-6
    # Little data: slopes are zero.
    few = fit_base_signature(_base_days(3, slope=1.0))
    assert few is not None and few["k_h"] == 0.0 and few["k_c"] == 0.0


def test_learn_load_models_keeps_existing_keys() -> None:
    days = [
        LoadDay(b.row, b.base_kwh, 1.0 + 0.1 * b.row.hdd) for b in _base_days(40, 0.2)
    ]
    previous = {"other": {"x": 1}, "airco": {"k0": 0.0, "status": "default"}}
    out = learn_load_models(days, {"airco"}, previous)
    assert out["other"] == {"x": 1}
    assert out["base"]["days"] == 40 and out["airco"]["days"] == 40
    assert previous["airco"]["status"] == "default"  # input not mutated
    # No airco role: no airco model is written, the old one is kept.
    out = learn_load_models(days, set(), previous)
    assert out["airco"] == previous["airco"] and "base" in out
    assert learn_load_models([], {"airco"}, previous) == previous


def test_learn_load_models_stores_heating_and_leaves_base_unchanged() -> None:
    days = [LoadDay(b.row, b.base_kwh, None) for b in _base_days(40, 0.2)]
    previous = {"heating": {"status": "stale"}}
    out = learn_load_models(days, set(), previous)
    assert out["heating"]["status"] == "ok" and out["heating"]["days"] == 40
    assert abs(out["heating"]["slope_kwh_per_k"] - 0.2) < 0.02
    assert out["base"] == fit_base_signature([BaseDay(d.row, d.base_kwh) for d in days])
    assert previous["heating"] == {"status": "stale"}
