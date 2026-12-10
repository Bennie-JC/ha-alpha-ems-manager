"""Optional cloud and humidity terms of SignatureModel (holdout selection)."""

from __future__ import annotations

import random
from datetime import date, timedelta

from custom_components.alpha_ems_manager.ems.forecast.signature import (
    FEATURE_MIN_GAIN,
    MIN_CLEAN_DAYS,
    SignatureModel,
    evaluate_feature,
)

D0 = date(2026, 1, 1)


def _temps(n: int) -> list[float]:
    return [2.0 + (i * 7) % 11 for i in range(n)]


def _energy(t: float) -> float:
    return 10.0 + 1.5 * max(15.0 - t, 0.0)


def _build(n, cloud, humidity=None, target=None):
    m = SignatureModel()
    for i, t in enumerate(_temps(n)):
        e = _energy(t) if target is None else target(i, t)
        feats = {"cloud": cloud(i), "humidity": humidity(i) if humidity else None}
        m.update(D0 + timedelta(days=i), t, e, features=feats)
    return m


def test_irrelevant_feature_disabled() -> None:
    rng = random.Random(7)
    noise = [rng.random() for _ in range(60)]
    m = _build(
        60,
        lambda i: noise[i],
        target=lambda i, t: _energy(t) + rng.gauss(0, 0.5),
    )
    assert m.features["cloud"]["status"] == "disabled_no_gain"


def test_useful_feature_kept() -> None:
    rng = random.Random(3)
    cloud = [rng.random() for _ in range(60)]
    m = _build(60, lambda i: cloud[i], target=lambda i, t: _energy(t) + 6 * cloud[i])
    rep = m.features["cloud"]
    assert rep["status"] == "enabled"
    assert rep["mae_with"] <= (1 - FEATURE_MIN_GAIN) * rep["mae_without"]


def test_missing_feature_tolerated() -> None:
    rng = random.Random(5)
    vals = [rng.random() for _ in range(40)]
    m = _build(
        40,
        lambda i: None if i % 4 == 0 else vals[i],
        humidity=lambda i: None if i < 5 else vals[i],
    )
    assert m.features["cloud"]["usable_days"] == 30
    assert m.features["humidity"]["usable_days"] == 35
    assert len(m.rows) == 40


def test_holdout_is_causal() -> None:
    rng = random.Random(1)
    days = [(t, rng.random(), _energy(t)) for t in _temps(30)]
    base = evaluate_feature(days, 15.0, 22.0)
    hold = base["holdout_days"]
    assert hold == 6
    # Wild feature values on holdout days cannot change the without-term fit,
    # which only sees the earlier days.
    changed = days[:-hold] + [(t, 99.0, e) for t, _, e in days[-hold:]]
    assert evaluate_feature(changed, 15.0, 22.0)["mae_without"] == base["mae_without"]
    # Changing a holdout target moves only the error, not the fitted train set:
    # a perfectly linear target stays at zero error on any later day.
    assert base["mae_without"] < 1e-6


def test_short_history_disables_terms() -> None:
    m = _build(MIN_CLEAN_DAYS - 1, lambda i: 0.5, humidity=lambda i: 0.5)
    for name in ("cloud", "humidity"):
        assert m.features[name]["status"] == "disabled_no_data"
        assert m.features[name]["usable_days"] == MIN_CLEAN_DAYS - 1


def test_features_none_reports_no_data() -> None:
    m = SignatureModel()
    for i, t in enumerate(_temps(30)):
        m.update(D0 + timedelta(days=i), t, _energy(t))
    for name in ("cloud", "humidity"):
        assert m.features[name]["status"] == "disabled_no_data"
        assert m.features[name]["usable_days"] == 0
    assert m.to_dict()["features"]["cloud"]["status"] == "disabled_no_data"


def test_no_features_identity() -> None:
    a, b = SignatureModel(), SignatureModel()
    for i, t in enumerate(_temps(30)):
        a.update(D0 + timedelta(days=i), t, _energy(t))
        b.update(
            D0 + timedelta(days=i),
            t,
            _energy(t),
            features={"cloud": 0.9, "humidity": 0.1},
        )
    assert a.rows == b.rows
    assert a.status == b.status
    assert a.predict(4.0) == b.predict(4.0)
    ra, rb = a.to_dict(), b.to_dict()
    ra.pop("features"), rb.pop("features")
    assert ra == rb


def test_features_roundtrip() -> None:
    m = _build(30, lambda i: 0.5)
    back = SignatureModel.from_dict(m.to_dict())
    assert back.features == m.features
