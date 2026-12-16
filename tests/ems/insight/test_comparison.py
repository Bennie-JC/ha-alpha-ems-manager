"""Tests for the strategy comparison."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from custom_components.alpha_ems_manager.ems.insight.accounting import StepFlow
from custom_components.alpha_ems_manager.ems.insight.comparison import (
    StrategyRun,
    compare,
)

WEAR = 0.05
STORED = 0.10
N = 8
PRICES = [(0.30 + 0.01 * i, 0.05) for i in range(N)]


def _flows(shift=0.0, extra_end_soc=0.0):
    t0 = datetime(2026, 1, 1, tzinfo=UTC)
    out = []
    soc = 2.0
    for i in range(N):
        soc += 0.1 * (1 if i % 2 else -1)
        out.append(
            StepFlow(
                t0 + timedelta(minutes=15 * i),
                0.25,
                0.3,
                0.1,
                0.2 - shift,
                0.0,
                0.1,
                soc + (extra_end_soc if i == N - 1 else 0.0),
                discharge_dc_kwh=0.05,
            )
        )
    return out


def _run(name="a", source="measured", **kw):
    return StrategyRun(name, _flows(**kw), 2.0, source)


def test_identical_runs_zero_delta():
    c = compare(_run("a"), _run("b"), PRICES, WEAR, STORED)
    assert c.delta_eur == pytest.approx(0.0, abs=1e-9)


def test_end_soc_difference_valued_at_soc_price():
    # The sum-of-parts check inside net_return only tolerates equal flows here.
    c = compare(_run("a", extra_end_soc=2.0), _run("b"), PRICES, WEAR, STORED)
    assert c.delta_eur == pytest.approx(2 * STORED, abs=0.01)
    assert c.a_end_soc_kwh - c.b_end_soc_kwh == pytest.approx(2.0)
    assert c.soc_price_eur_kwh == STORED


def test_label_shadow_estimate_when_any_simulated():
    a, b = _run("a"), _run("b", source="simulated")
    assert compare(a, b, PRICES, WEAR, STORED).label == "shadow-estimate"
    assert compare(b, a, PRICES, WEAR, STORED).label == "shadow-estimate"
    assert compare(a, _run("c"), PRICES, WEAR, STORED).label == "measured"


def test_antisymmetry():
    a, b = _run("a", shift=0.05), _run("b")
    ab = compare(a, b, PRICES, WEAR, STORED)
    ba = compare(b, a, PRICES, WEAR, STORED)
    assert ab.delta_eur != 0
    assert ab.delta_eur == pytest.approx(-ba.delta_eur, abs=1e-12)


def test_different_load_or_pv_raises():
    a = _run("a")
    flows = list(a.flows)
    flows[3] = replace(flows[3], load_kwh=flows[3].load_kwh + 1e-3)
    with pytest.raises(ValueError, match="load/PV"):
        compare(a, StrategyRun("b", flows, 2.0, "measured"), PRICES, WEAR, STORED)
    flows = list(a.flows)
    flows[0] = replace(flows[0], pv_kwh=flows[0].pv_kwh + 1e-3)
    with pytest.raises(ValueError, match="load/PV"):
        compare(a, StrategyRun("b", flows, 2.0, "measured"), PRICES, WEAR, STORED)


def test_different_length_raises():
    a = _run("a")
    b = StrategyRun("b", a.flows[:-1], 2.0, "measured")
    with pytest.raises(ValueError, match="number of steps"):
        compare(a, b, PRICES, WEAR, STORED)


def test_no_homeassistant_import():
    import custom_components.alpha_ems_manager.ems.insight.comparison as m

    assert "homeassistant" not in Path(m.__file__).read_text()
