"""Bridge outcome for an announced 2027 energy tax at the year change.

Synthetic data only. The snapshot is built the way ``ems_runner`` builds it
(``assess_tariffs``, ``assess_tariffs_by_step``, confirmed prefix, gate state):

* a window from 30-12 00:00 has 192 confirmed quarters before 1-1; with an
  announced tax and no override the horizon is cut exactly at the first 2027
  quarter (the prefix is capped to the 96-step minimum by the planning window);
* a window from 31-12 12:00 has only 48 pre-2027 quarters, fewer than
  ``MIN_CONFIRMED_STEPS``: no usable prefix, arbitrage is blocked globally;
* with an energy-tax override the window is planned in full.

No 2027 quarter is priced silently: the plan is truncated, never masked.
"""

from __future__ import annotations

from datetime import date, datetime

import numpy as np

from custom_components.alpha_ems_manager import ems_bridge as b
from custom_components.alpha_ems_manager.ems.optimizer import build_and_solve
from custom_components.alpha_ems_manager.ems.tariffs import DUTCH_RULES, TariffOptions
from custom_components.alpha_ems_manager.ems.tariffs.assessment import (
    MIN_CONFIRMED_STEPS,
    assess_tariffs,
    assess_tariffs_by_step,
    confirmed_prefix_steps,
)
from custom_components.alpha_ems_manager.ems.tariffs.from_options import (
    config_rule_statuses,
    priced_intervals_checked,
)
from custom_components.alpha_ems_manager.ems.tariffs.gate import build_tariff_gate
from tests.announced_rules import ANNOUNCED_RULES
from tests.ems.financial_validation.test_netting_horizon_crossing import (
    _market,
    _problem,
    _snapshot,
)
from tests.ems.test_netting_transition import AMS, _quarters
from tests.ems.test_tariff_assessment import _comp, _resolution

END = DUTCH_RULES.netting_ends
# The bundled 2027 values are confirmed since #3390; this module keeps testing
# the announced-tax gate against a synthetic announced rule set.
FLOW_TOL_KWH = 1e-3
NO_OVERRIDE = TariffOptions(rules_from=END, purchase_margin_eur_kwh=0.02)
OVERRIDE = TariffOptions(
    rules_from=END, purchase_margin_eur_kwh=0.02, energy_tax_eur_kwh=0.12
)


_CONFIRMED = _resolution(_comp("purchase_markup", True))


def _window(day: date, hour: int, until: date) -> list[datetime]:
    return _quarters(
        datetime(day.year, day.month, day.day, hour, tzinfo=AMS),
        datetime(until.year, until.month, until.day, tzinfo=AMS),
    )


def _is_2027(t: datetime) -> bool:
    return t.astimezone(AMS).year >= 2027


class _Cfg:
    def __init__(self, override: bool) -> None:
        self.energy_tax_eur_kwh = 0.12 if override else 0.0
        self.energy_tax_table = ""
        self.tax_reduction_eur_year = ""


def _runner_like(starts: list[datetime], options: TariffOptions) -> b.BridgeSnapshot:
    mkt = _market(len(starts))
    res = priced_intervals_checked(
        mkt, starts, options, AMS, mkt, mkt, rules=ANNOUNCED_RULES
    )
    imp, exp = tuple(res.imports), tuple(res.exports)
    assessment = assess_tariffs(
        options,
        None,
        starts[0].astimezone(AMS).date(),
        ANNOUNCED_RULES,
        import_prices=imp,
        export_prices=exp,
        starts=starts,
        tz=AMS,
    )
    # A configured supplier with a confirmed profile: these tests are about the
    # announced tax only, not about the missing supplier (no_supplier_profile).
    by_step = assess_tariffs_by_step(
        options,
        [_CONFIRMED] * len(starts),
        starts,
        AMS,
        ANNOUNCED_RULES,
        import_prices=imp,
        export_prices=exp,
        supplier_configured=True,
    )
    window_wide = bool(by_step.global_reasons) or bool(
        set(assessment.reasons) - set(by_step.reasons)
    )
    prefix = confirmed_prefix_steps(by_step.blocked)
    prefix_ok = not window_wide and prefix >= MIN_CONFIRMED_STEPS
    reasons = tuple(sorted({*assessment.reasons, *by_step.reasons}))
    confirmed = (assessment.confirmed and by_step.confirmed) or prefix_ok
    global_block = not assessment.confirmed and not prefix_ok
    cfg = _Cfg(options.energy_tax_override)
    gate = build_tariff_gate(
        starts,
        AMS,
        {
            d: config_rule_statuses(cfg, d, ANNOUNCED_RULES)
            for d in {s.astimezone(AMS).date() for s in starts}
        },
        reasons,
        by_step.blocked,
        global_block,
        prefix if prefix_ok else None,
        confirmed,
    )
    return _snapshot(
        starts,
        import_prices=imp,
        export_prices=exp,
        feed_in_prices=exp,
        tariffs_confirmed=confirmed,
        tariff_reasons=reasons,
        tariff_blocked_steps=by_step.blocked,
        tariff_global_block=global_block,
        tariff_confirmed_steps=prefix if prefix_ok else None,
        tariff_gate=gate,
    )


def _solve(snap: b.BridgeSnapshot):
    prob = _problem(snap)
    return prob, build_and_solve(prob)


def test_window_from_30_12_is_truncated_at_the_first_2027_quarter() -> None:
    starts = _window(date(2026, 12, 30), 0, date(2027, 1, 2))
    pre = sum(1 for t in starts if not _is_2027(t))
    assert pre == 2 * 96
    snap = _runner_like(starts, NO_OVERRIDE)
    assert snap.tariff_global_block is False
    assert snap.tariff_confirmed_steps == pre
    assert snap.tariff_gate is not None
    assert snap.tariff_gate.safe_behaviour == "truncate_horizon"
    assert snap.tariff_gate.tariff_status == "announced"
    prob, sol = _solve(snap)
    # The bridge never plans a quarter beyond the confirmed prefix.
    assert prob.steps == pre
    assert len(sol.charge_ac_kwh) == pre
    assert not prob.block_arbitrage


def test_window_cut_exactly_at_first_2027_quarter_when_prefix_is_the_horizon() -> None:
    # A planning horizon of 96 steps from 31-12 00:00 ends at the year change.
    starts = _window(date(2026, 12, 31), 0, date(2027, 1, 3))
    snap = _runner_like(starts, NO_OVERRIDE)
    assert snap.tariff_confirmed_steps == 96
    assert snap.tariff_gate.safe_behaviour == "truncate_horizon"
    prob = _problem(snap)
    assert prob.steps == 96
    assert not _is_2027(starts[95]) and _is_2027(starts[96])


def test_override_plans_the_window_in_full() -> None:
    starts = _window(date(2026, 12, 30), 0, date(2027, 1, 2))
    snap = _runner_like(starts, OVERRIDE)
    assert snap.tariffs_confirmed
    assert snap.tariff_confirmed_steps == len(starts)  # no cut
    assert snap.tariff_gate.safe_behaviour == "none"
    prob, sol = _solve(snap)
    assert prob.steps == len(starts)
    assert len(sol.charge_ac_kwh) == len(starts)
    assert not prob.block_arbitrage


def test_window_from_31_12_noon_has_no_usable_prefix_and_blocks_arbitrage() -> None:
    starts = _window(date(2026, 12, 31), 12, date(2027, 1, 2))
    pre = sum(1 for t in starts if not _is_2027(t))
    assert pre == 48 < MIN_CONFIRMED_STEPS
    snap = _runner_like(starts, NO_OVERRIDE)
    assert snap.tariffs_confirmed is False
    assert snap.tariff_global_block is True
    assert snap.tariff_confirmed_steps is None
    assert snap.tariff_gate.safe_behaviour == "block_arbitrage"
    prob, sol = _solve(snap)
    assert prob.block_arbitrage is True
    assert prob.steps == len(starts)
    # No charge from the grid and no export is planned in any quarter,
    # announced 2027 quarters included.
    assert float(np.sum(np.asarray(sol.charge_ac_kwh))) <= FLOW_TOL_KWH * len(starts)
    assert float(np.sum(np.asarray(sol.export_kwh))) <= FLOW_TOL_KWH * len(starts)
