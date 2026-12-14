"""The replay harness' SoC-adjusted total equals the LP objective (wear = 0).

The LP minimises import cost - export revenue - terminal value of the end SoC.
The harness recomputes the first two from the raw flows and the third through
``TerminalValue.value`` (see ``ems/optimizer/terminal.py``), so a mismatch means
the harness valuation or a price sign has drifted from the model.
"""

from __future__ import annotations

import pytest

from custom_components.alpha_ems_manager.ems.optimizer import (
    TerminalValue,
    build_and_solve,
)
from tests.ems.lp_scenario_helpers import battery
from tests.replay.harness import Scenario, prices_for, replay, synthetic_series

N = 48


@pytest.mark.parametrize("netting", [True, False])
@pytest.mark.parametrize("slope", [0.05, 0.25])
def test_adjusted_total_equals_lp_objective(netting, slope) -> None:
    market, load, pv = synthetic_series(seed=3, steps=N)
    imp, exp = prices_for(market, [netting] * N)
    bat = battery(min_soc_frac=0.1, wear=0.0)
    s = Scenario(
        tuple(imp),
        tuple(exp),
        tuple(load),
        tuple(pv),
        bat,
        3.0,
        None,
        TerminalValue.constant(bat.usable_kwh, slope),
    )
    lp = replay(s)["lp"]
    assert lp.adjusted_total_eur == pytest.approx(
        build_and_solve(s.problem()).objective, abs=1e-6
    )
