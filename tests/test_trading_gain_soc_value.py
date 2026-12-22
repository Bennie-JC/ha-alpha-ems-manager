"""Trading gain and the missed-value evaluation value the end SoC at one price."""

from __future__ import annotations

import asyncio
import dataclasses
from datetime import date
from types import SimpleNamespace
from unittest.mock import patch

import pytest

pytest.importorskip("highspy")

from custom_components.alpha_ems_manager.ems.insight.accounting import (
    stored_value_eur_kwh,
)
from custom_components.alpha_ems_manager.ems.insight.self_consumption_compare import (
    lp_result,
    simulate_self_consumption,
)
from custom_components.alpha_ems_manager.ems.insight.trading_gain import (
    trading_gain_vs_self_consumption_eur,
)
from custom_components.alpha_ems_manager.ems.optimizer import (
    TerminalValue,
    build_and_solve,
)
from custom_components.alpha_ems_manager.ems_runner import ShadowRunner
from custom_components.alpha_ems_manager.ems_runtime import missed as missed_mod
from custom_components.alpha_ems_manager.net_return import NetReturnAccumulator
from tests.ems.insight.test_trading_gain_figure import _outcome, _problem
from tests.test_insight_missed_wiring import DAY, TZ, _coord, _record


def _solved():
    """A plan that ends above self-consumption, and its problem without terminal.

    Without a terminal value both sides fall back to the passed price.
    """
    problem = _problem(0.3, 0.0)
    high = TerminalValue.constant(problem.battery.usable_kwh, 0.9)
    sol = build_and_solve(dataclasses.replace(problem, terminal=high))
    return dataclasses.replace(problem, terminal=None), sol


def test_stored_value_now_matches_the_helper_and_is_zero_before_a_price():
    acc = NetReturnAccumulator()
    assert acc.stored_value_now() == 0.0
    acc._last_price = (0.50, 0.30)
    acc._round_trip_pct = 90.0
    acc._terminal_slope = 0.25
    assert acc.stored_value_now() == stored_value_eur_kwh(0.30, 90.0, 0.25)
    assert acc.stored_value_now() == pytest.approx(0.25)


def test_gain_includes_the_end_soc_value_difference_of_both_sides():
    problem, sol = _solved()
    delta = (
        lp_result(problem, sol, 0.0).end_soc_kwh
        - simulate_self_consumption(problem, 0.0, [0.0] * problem.steps).end_soc_kwh
    )
    assert abs(delta) > 1.0, "the plan must end away from self-consumption"
    plain = trading_gain_vs_self_consumption_eur(problem, sol)
    valued = trading_gain_vs_self_consumption_eur(problem, sol, 0.30)
    assert valued - plain == pytest.approx(0.30 * delta, abs=1e-6)
    assert trading_gain_vs_self_consumption_eur(problem, sol, 0.0) == plain


def _runner_gain(price: float | None) -> float | None:
    problem, sol = _solved()
    coordinator = SimpleNamespace(insight_reports={})
    runner = ShadowRunner()
    if price is not None:
        runner.net_return._last_price = (price, price)
    runner._set_trading_gain(
        coordinator,
        SimpleNamespace(problem=problem),
        _outcome(SimpleNamespace(raw=sol)),
    )
    return coordinator.insight_reports.get("trading_gain")


def test_the_runner_values_the_end_soc_at_the_accumulator_price():
    none, low, high = _runner_gain(None), _runner_gain(0.10), _runner_gain(0.30)
    assert none is not None and low != none and high != low and high != none
    assert none == _runner_gain(0.0)  # no price seen: the old figure


def test_a_non_optimal_plan_still_gives_none_with_a_price():
    problem, sol = _solved()
    sol = dataclasses.replace(sol, status="Infeasible")
    assert trading_gain_vs_self_consumption_eur(problem, sol, 0.3) is None


def test_the_day_evaluation_passes_one_price_to_every_figure():
    coord = _coord(_record())
    coord.ems_shadow = SimpleNamespace(
        net_return=SimpleNamespace(stored_value_now=lambda: 0.25)
    )
    calls: dict[str, list] = {"missed": [], "ladder": [], "base": []}
    real_missed = missed_mod.missed_value
    real_ladder = missed_mod.ladder_from_flows
    real_base = missed_mod.self_consumption_net_return

    def missed(*args):
        calls["missed"].append(args[4])
        return real_missed(*args)

    def ladder(*args, **kw):
        calls["ladder"].append(args[4])
        return real_ladder(*args, **kw)

    def base(*args, **kw):
        calls["base"].append(kw.get("stored_value_eur_kwh"))
        return real_base(*args, **kw)

    with (
        patch.object(missed_mod, "missed_value", missed),
        patch.object(missed_mod, "ladder_from_flows", ladder),
        patch.object(missed_mod, "self_consumption_net_return", base),
    ):
        # A raised reserve forces the constrained re-solve (a second missed call).
        coord._reserve_percent_now = lambda: 50.0
        asyncio.run(missed_mod.async_close_day(coord, DAY, TZ))
    assert calls["missed"] and set(calls["missed"]) == {0.25}
    assert len(calls["missed"]) >= 2  # realised/perfect plus constrained
    assert calls["ladder"] == [0.25]
    assert calls["base"] == [0.25]


def test_no_runner_means_a_zero_price():
    coord = _coord(_record())
    seen = []
    real = missed_mod.missed_value

    def missed(*args):
        seen.append(args[4])
        return real(*args)

    with patch.object(missed_mod, "missed_value", missed):
        asyncio.run(missed_mod.async_close_day(coord, DAY, TZ))
    assert seen and set(seen) == {0.0}


class _Rows:
    def __init__(self, row):
        self._row = row

    def get_row(self, iso):
        return self._row if iso == DAY.isoformat() else None


def _missed_args(coord, *, live_wear=None):
    seen: list[tuple] = []
    real = missed_mod.missed_value

    def missed(*args):
        seen.append((args[3], args[4]))
        return real(*args)

    with patch.object(missed_mod, "missed_value", missed):
        asyncio.run(missed_mod.async_close_day(coord, DAY, TZ))
    assert seen
    return seen


def _live_wear(coord):
    return _missed_args(coord)[0][0]


def test_a_sealed_row_rates_override_the_live_ones():
    coord = _coord(_record())
    coord.ems_shadow = SimpleNamespace(
        net_return=SimpleNamespace(stored_value_now=lambda: 0.25)
    )
    live_wear = _live_wear(coord)
    sealed_wear = live_wear + 0.0123
    coord.finance_day_store = _Rows(
        {
            "stored_value_rate_eur_kwh": 0.11,
            "wear_rate_eur_per_dc_kwh": sealed_wear,
        }
    )
    assert set(_missed_args(coord)) == {(sealed_wear, 0.11)}


def test_a_sealed_day_of_the_accumulator_is_used_without_a_row():
    coord = _coord(_record())
    sealed = SimpleNamespace(
        date=DAY.isoformat(),
        stored_value_rate_eur_kwh=0.07,
        wear_rate_eur_per_dc_kwh=0.0456,
    )
    coord.ems_shadow = SimpleNamespace(
        net_return=SimpleNamespace(
            stored_value_now=lambda: 0.25, sealed_days=lambda: (sealed,)
        )
    )
    coord.finance_day_store = _Rows(None)
    assert set(_missed_args(coord)) == {(0.0456, 0.07)}


def test_an_open_day_keeps_the_live_rates():
    coord = _coord(_record())
    coord.ems_shadow = SimpleNamespace(
        net_return=SimpleNamespace(
            stored_value_now=lambda: 0.25, sealed_days=lambda: ()
        )
    )
    coord.finance_day_store = _Rows(None)
    live_wear = _live_wear(_coord(_record()))
    assert set(_missed_args(coord)) == {(live_wear, 0.25)}


def test_a_non_finite_sealed_rate_counts_as_open():
    coord = _coord(_record())
    coord.ems_shadow = SimpleNamespace(
        net_return=SimpleNamespace(stored_value_now=lambda: 0.25)
    )
    coord.finance_day_store = _Rows(
        {
            "stored_value_rate_eur_kwh": float("nan"),
            "wear_rate_eur_per_dc_kwh": float("inf"),
        }
    )
    live_wear = _live_wear(_coord(_record()))
    assert set(_missed_args(coord)) == {(live_wear, 0.25)}


def _evaluation(coord):
    from tests.test_insight_missed_wiring import _Evidence

    coord.evidence_store = _Evidence()
    asyncio.run(missed_mod.async_close_day(coord, DAY, TZ))
    return coord.evidence_store.days[DAY.isoformat()]["evaluation"]


def test_the_realised_figure_of_a_sealed_day_is_computed_at_the_sealed_rate():
    # Day A: sealed at r1 while the live price is r2. Day B: open, live price r1.
    sealed = _coord(_record())
    sealed.ems_shadow = SimpleNamespace(
        net_return=SimpleNamespace(stored_value_now=lambda: 0.40)
    )
    wear = _live_wear(_coord(_record()))
    sealed.finance_day_store = _Rows(
        {"stored_value_rate_eur_kwh": 0.05, "wear_rate_eur_per_dc_kwh": wear}
    )
    reference = _coord(_record())
    reference.ems_shadow = SimpleNamespace(
        net_return=SimpleNamespace(stored_value_now=lambda: 0.05)
    )
    live_r2 = _coord(_record())
    live_r2.ems_shadow = SimpleNamespace(
        net_return=SimpleNamespace(stored_value_now=lambda: 0.40)
    )
    got = _evaluation(sealed)
    assert got == _evaluation(reference)
    assert got != _evaluation(live_r2)


def test_the_old_constant_is_gone():
    import custom_components.alpha_ems_manager.ems_insight_inputs as inputs

    assert not hasattr(inputs, "MISSED_STORED_VALUE_EUR_KWH")
    assert not hasattr(missed_mod, "MISSED_STORED_VALUE_EUR_KWH")
    assert isinstance(DAY, date)
