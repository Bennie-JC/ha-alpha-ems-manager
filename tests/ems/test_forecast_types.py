"""Tests for ems/forecast/types.py."""

from __future__ import annotations

import ast
import importlib.util
import subprocess
import sys
import textwrap
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
TYPES_PATH = ROOT / "custom_components/alpha_ems_manager/ems/forecast/types.py"


def _load():
    spec = importlib.util.spec_from_file_location("ems_forecast_types", TYPES_PATH)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod  # dataclasses needs the module registered
    spec.loader.exec_module(mod)
    return mod


# Loaded by path: the package __init__ of the integration needs homeassistant.
_types = _load()
ForecastSeries = _types.ForecastSeries
assert_causal = _types.assert_causal

T0 = datetime(2030, 1, 1, 12, 0, tzinfo=UTC)
Q = timedelta(minutes=15)


def make(**kw):
    args = {
        "issued_at": T0,
        "start": T0,
        "step_minutes": 15,
        "p10": (0.0, 1.0),
        "p50": (1.0, 2.0),
        "p90": (2.0, 3.0),
    }
    args.update(kw)
    return ForecastSeries(**args)


def test_valid_series() -> None:
    assert make().p50 == (1.0, 2.0)


@pytest.mark.parametrize(
    "kw",
    [
        {"p10": (2.0, 1.0)},  # p10 > p50
        {"p90": (0.5, 3.0)},  # p90 < p50
        {"p10": (0.0,)},  # unequal length
        {"p90": (2.0,)},
        {"issued_at": datetime(2030, 1, 1, 12, 0)},
        {"start": datetime(2030, 1, 1, 12, 0)},
        {"step_minutes": 30},
    ],
)
def test_invalid_series_raises(kw) -> None:
    with pytest.raises(
        ValueError, match=r"percentiles|equal length|aware|step_minutes"
    ):
        make(**kw)


def history(n_past: int = 8, n_future: int = 0):
    return [(T0 + (i - n_past) * Q, float(i)) for i in range(n_past + n_future)]


class Causal:
    def forecast(self, history, issued_at, horizon_steps):
        vals = [v for t, v in history if t < issued_at]
        base = vals[-1] if vals else 0.0
        return ForecastSeries(
            issued_at,
            issued_at,
            15,
            (base,) * horizon_steps,
            (base,) * horizon_steps,
            (base + 1,) * horizon_steps,
        )


class Leaky:
    def forecast(self, history, issued_at, horizon_steps):
        base = history[-1][1] if history else 0.0  # last sample, even future
        return ForecastSeries(
            issued_at,
            issued_at,
            15,
            (base,) * horizon_steps,
            (base,) * horizon_steps,
            (base,) * horizon_steps,
        )


@pytest.mark.parametrize("n_future", [0, 4])
def test_assert_causal_passes_for_causal(n_future) -> None:
    assert_causal(Causal(), history(8, n_future), T0, 4)


@pytest.mark.parametrize("n_future", [0, 4])
def test_assert_causal_fails_for_leaky(n_future) -> None:
    with pytest.raises(AssertionError):
        assert_causal(Leaky(), history(8, n_future), T0, 4)


def test_types_module_is_pure_and_imports_without_homeassistant() -> None:
    tree = ast.parse(TYPES_PATH.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            assert all(a.name.split(".")[0] != "homeassistant" for a in node.names)
        elif isinstance(node, ast.ImportFrom) and node.level == 0:
            assert (node.module or "").split(".")[0] not in (
                "homeassistant",
                "custom_components",
            )
    code = textwrap.dedent(
        f"""
        import sys, importlib.util
        sys.modules["homeassistant"] = None
        spec = importlib.util.spec_from_file_location("t", {str(TYPES_PATH)!r})
        m = importlib.util.module_from_spec(spec)
        sys.modules["t"] = m
        spec.loader.exec_module(m)
        assert not [k for k in sys.modules if k.startswith("homeassistant.")]
        """
    )
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
