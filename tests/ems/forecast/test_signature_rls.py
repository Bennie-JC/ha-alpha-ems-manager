"""Tests for the pure online energy signature (RLS)."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from custom_components.alpha_ems_manager.ems.forecast import signature
from custom_components.alpha_ems_manager.ems.forecast.signature import SignatureRls

TEMPS = [-5.0, 0.0, 4.0, 8.0, 12.0, 16.0, 20.0, 24.0, 28.0, 32.0]


def _truth(t: float, a: float, b: float, c: float) -> float:
    return a + b * max(15.0 - t, 0.0) + c * max(t - 22.0, 0.0)


def test_recovers_coefficients():
    model = SignatureRls()
    for i in range(200):
        t = TEMPS[i % len(TEMPS)]
        assert model.update(t, _truth(t, 3.0, 0.7, 0.4)) is True
    a, b, c = model.coefficients
    assert a == pytest.approx(3.0, abs=1e-3)
    assert b == pytest.approx(0.7, abs=1e-3)
    assert c == pytest.approx(0.4, abs=1e-3)
    assert model.predict(0.0) == pytest.approx(_truth(0.0, 3.0, 0.7, 0.4), abs=1e-2)


def test_none_rows_skipped():
    model = SignatureRls()
    assert model.update(None, 1.0) is False
    assert model.update(5.0, None) is False
    assert model.update(None, None) is False
    assert model.coefficients == (0.0, 0.0, 0.0)


def test_coefficients_clamped():
    model = SignatureRls()
    for i in range(100):
        t = TEMPS[i % len(TEMPS)]
        # Energy falls when it gets colder and warmer: wrong-signed trend.
        model.update(t, 10.0 - 0.5 * max(15.0 - t, 0.0) - 0.5 * max(t - 22.0, 0.0))
        _, b, c = model.coefficients
        assert b >= 0.0 and c >= 0.0


def test_forgetting_adapts():
    model = SignatureRls()
    for i in range(100):
        t = TEMPS[i % len(TEMPS)]
        model.update(t, _truth(t, 3.0, 0.7, 0.4))
    for i in range(30):
        t = TEMPS[i % len(TEMPS)]
        model.update(t, _truth(t, 5.0, 0.7, 0.4))
    assert model.predict(10.0) == pytest.approx(_truth(10.0, 5.0, 0.7, 0.4), abs=0.1)


def test_noisy_steady_data_stays_close():
    # Deterministic pseudo-noise: the shift detector must not destabilise a fit.
    model = SignatureRls()
    for i in range(300):
        t = TEMPS[i % len(TEMPS)]
        noise = 0.2 * (((i * 37) % 11) - 5) / 5.0
        model.update(t, _truth(t, 3.0, 0.7, 0.4) + noise)
    a, b, c = model.coefficients
    assert a == pytest.approx(3.0, abs=0.5)
    assert b == pytest.approx(0.7, abs=0.1)
    assert c == pytest.approx(0.4, abs=0.1)


def test_signature_module_is_pure():
    tree = ast.parse(Path(signature.__file__).read_text())
    names: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names += [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom):
            names.append(node.module or "")
    assert names
    for name in names:
        assert not name.startswith(("homeassistant", "custom_components")), name
