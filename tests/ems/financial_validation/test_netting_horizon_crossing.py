"""Plans that cross the end of net metering (synthetic data only).

A 48 h window from the last netting day into the first day after
``DUTCH_RULES.netting_ends`` must not be priced or planned as if netting went on:

1. no grid -> battery -> grid export arbitrage in the netting quarters, and the
   admission of ``assess_tariffs`` does not depend on the window length;
2. quarters on or after the end date use the post-netting terms (export is the
   market price with the feed-in terms, below the import price), the netting
   quarters keep export == import;
3. the LP costs no more than plain self-consumption plus a tolerance.

The window goes through the real price pipeline (``priced_intervals_checked``),
``assess_tariffs`` and the bridge, as ``ems_runner`` builds the snapshot.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from datetime import date, datetime, timedelta
from typing import Any

import numpy as np
import pytest

from custom_components.alpha_ems_manager import ems_bridge as b
from custom_components.alpha_ems_manager.ems.forecast.types import ForecastSeries
from custom_components.alpha_ems_manager.ems.optimizer import build_and_solve
from custom_components.alpha_ems_manager.ems.tariffs import (
    DUTCH_RULES,
    TariffOptions,
    netting_active_at,
)
from custom_components.alpha_ems_manager.ems.tariffs import from_options as fo
from custom_components.alpha_ems_manager.ems.tariffs.from_options import (
    priced_intervals_checked,
)
from custom_components.alpha_ems_manager.ems.tariffs.model import (
    TariffRules,
    quarter_prices,
)
from custom_components.alpha_ems_manager.ems.tariffs.year_totals import YearTotals
from tests.ems.lp_scenario_helpers import net_return, no_battery
from tests.ems.test_netting_transition import AMS, OPTS, _assess, _quarters

END = DUTCH_RULES.netting_ends  # fixtures may use this date (2027-01-01)
LAST_NETTING_DAY = END - timedelta(days=1)
STEPS_PER_DAY = 96

# Synthetic supplier terms (EUR/kWh, excl. VAT) for the post-netting side.
MARGIN = 0.02
ADJUSTMENT = 0.03  # feed-in compensation: adds to the export price
FEE = 0.012  # per-kWh feed-in fee: subtracts from the export price
TAX = 0.12
VAT = 0.21
TERMS = TariffOptions(
    rules_from=END,
    energy_tax_eur_kwh=TAX,
    purchase_margin_eur_kwh=MARGIN,
    export_adjustment_eur_kwh=ADJUSTMENT,
    feed_in_fee_eur_kwh=FEE,
)

# Tolerance of the LP cost bound (EUR). The 2-day synthetic window has an
# energy bill of several EUR; the LP may beat self-consumption but must never
# cost more than it. 1 cent absorbs solver tolerances and the terminal-free
# end-of-window state of charge, so a real regression stays visible.
LP_COST_TOLERANCE_EUR = 0.01
FEED_IN_FIXED = 0.05  # EUR/kWh, below the cheapest netted import price
# Export or charge below this is solver noise, not a planned flow (kWh).
FLOW_TOL_KWH = 1e-3

# The defect these tests expose on this branch is tracked by this issue until
# its own issue exists: strict xfail turns the test red once it is fixed.
OPEN_DEFECT = "#1487"


def _starts(first: date = LAST_NETTING_DAY, days: int = 2) -> list[datetime]:
    nxt = first + timedelta(days=days)
    return _quarters(
        datetime(first.year, first.month, first.day, tzinfo=AMS),
        datetime(nxt.year, nxt.month, nxt.day, tzinfo=AMS),
    )


def _market(n: int) -> list[float]:
    """Spread curve: cheap and expensive 4 h blocks (EUR/kWh)."""
    return [0.05 if (k // 16) % 2 == 0 else 0.30 for k in range(n)]


def _is_netting(t: datetime) -> bool:
    return netting_active_at(t.astimezone(AMS).date(), DUTCH_RULES)


def _priced(starts: list[datetime], options: TariffOptions = TERMS):
    mkt = _market(len(starts))
    res = priced_intervals_checked(mkt, starts, options, AMS, mkt, mkt)
    assert not any(res.unconfirmed)
    return mkt, res.imports, res.exports


def _fc(starts: list[datetime], v: float) -> ForecastSeries:
    p = (v,) * len(starts)
    return ForecastSeries(starts[0], starts[0], 15, p, p, p)


def _snapshot(starts: list[datetime], **kw: Any) -> b.BridgeSnapshot:
    base: dict[str, Any] = {
        "now": starts[0] + timedelta(minutes=7),
        "soc_kwh": 5.0,
        "battery_capacity_kwh": 10.0,
        "battery_min_soc_percent": 10.0,
        "battery_max_charge_kw": 5.0,
        "battery_max_discharge_kw": 5.0,
        "battery_round_trip_efficiency_percent": 90.0,
        "prices_start": starts[0],
        "load_forecast": _fc(starts, 0.2),
        "pv_forecast": _fc(starts, 0.0),
        "horizon_steps": len(starts),
    }
    base.update(kw)
    return b.BridgeSnapshot(**base)


def _runner_snapshot(
    starts: list[datetime],
    remaining_kwh: float = 0.0,
    **kw: Any,
) -> b.BridgeSnapshot:
    """The snapshot as ``ems_runner`` builds it: final prices and assessment.

    ``remaining_kwh`` is the year's remaining netting volume (import minus
    export year to date); the default is an exhausted volume.
    """
    _, imp, exp = _priced(starts)
    out, _ = _assess(starts, imp, exp, options=TERMS)
    base: dict[str, Any] = {
        "import_prices": tuple(imp),
        "export_prices": tuple(exp),
        "tariffs_confirmed": out.confirmed,
        "tariff_reasons": out.reasons,
        "netting_quarters": tuple(_is_netting(t) for t in starts),
        # A fixed feed-in rate below the cheap import price in the netting
        # quarters (a market-linked rate above it is a real spread, not netting
        # arbitrage); after the end date it is the final export price.
        "feed_in_prices": tuple(
            FEED_IN_FIXED if _is_netting(t) else e
            for t, e in zip(starts, exp, strict=True)
        ),
        "year_totals": YearTotals(remaining_kwh, 0.0, "statistics", False),
    }
    base.update(kw)
    return _snapshot(starts, **base)


def _problem(snap: b.BridgeSnapshot):
    res = b.build_problem_inputs(snap)
    assert res.reason == "ok" and res.inputs is not None
    return res.inputs.problem


def _captured_rules(
    monkeypatch: pytest.MonkeyPatch, starts: list[datetime]
) -> list[TariffRules]:
    """The ``TariffRules`` of every price segment, in order, from the pipeline."""
    seen: list[TariffRules] = []
    real: Callable = fo.quarter_prices

    def spy(market, rules):
        seen.append(rules)
        return real(market, rules)

    monkeypatch.setattr(fo, "quarter_prices", spy)
    _priced(starts)
    return seen


def _netting_arbitrage_kwh(starts: list[datetime], sol) -> tuple[float, float]:
    """(grid charge, export) summed over the netting quarters of the plan."""
    idx = [k for k, t in enumerate(starts) if _is_netting(t)]
    assert idx and len(idx) < len(starts)
    return (
        float(np.sum(np.asarray(sol.charge_ac_kwh)[idx])),
        float(np.sum(np.asarray(sol.export_kwh)[idx])),
    )


# ---- Group 1: no arbitrage in the netting quarters, same admission ----------


def test_window_crosses_the_end_date_at_the_local_midnight() -> None:
    starts = _starts()
    assert len(starts) == 2 * STEPS_PER_DAY
    assert [_is_netting(t) for t in starts] == [True] * STEPS_PER_DAY + [
        False
    ] * STEPS_PER_DAY


@pytest.mark.parametrize("hours", [4, 24, 48])
def test_admission_is_the_same_for_short_and_long_windows(hours: int) -> None:
    # Every window crosses the end date: it starts at 22:00 of the last day.
    first = datetime(2026, 12, 31, 22, tzinfo=AMS)
    starts = _quarters(first, first + timedelta(hours=hours))
    _, imp, exp = _priced(starts, OPTS)
    out, block = _assess(starts, imp, exp)
    assert out.confirmed and out.reasons == () and block is False
    # A flat series after the end date is a guess in a short and a long window.
    out, block = _assess(starts, imp, list(imp))
    assert out.reasons == ("import_equals_export",) and block is True


def test_admission_depends_on_the_post_netting_quarters_only() -> None:
    first = datetime(2026, 12, 31, 12, tzinfo=AMS)
    short = _quarters(first, first + timedelta(hours=4))  # netting quarters only
    long_ = _quarters(first, first + timedelta(hours=48))
    assert all(_is_netting(t) for t in short)
    _, s_imp, _s_exp = _priced(short, OPTS)
    out_short, block_short = _assess(short, s_imp, list(s_imp))
    assert out_short.confirmed and block_short is False
    _, l_imp, _l_exp = _priced(long_, OPTS)
    out_long, block_long = _assess(long_, l_imp, list(l_imp))
    assert out_long.reasons == ("import_equals_export",) and block_long is True


def test_runner_snapshot_is_confirmed_for_the_priced_48h_window() -> None:
    snap = _runner_snapshot(_starts())
    assert snap.tariffs_confirmed is True and snap.tariff_reasons == ()
    assert _problem(snap).block_arbitrage is False


def test_final_price_path_plans_no_arbitrage_in_the_netting_quarters() -> None:
    starts = _starts()
    sol = build_and_solve(_problem(_runner_snapshot(starts)))
    assert sol.status == "Optimal"
    charge, export = _netting_arbitrage_kwh(starts, sol)
    assert export <= FLOW_TOL_KWH, (charge, export)


def test_final_path_prices_exhausted_volume_export_at_feed_in() -> None:
    starts = _starts()
    snap = _runner_snapshot(starts)
    p = _problem(snap)
    for k in range(STEPS_PER_DAY):
        assert p.export_price[k] == pytest.approx(FEED_IN_FIXED)
        assert p.export_price[k] < p.import_price[k]


def test_final_path_keeps_in_volume_export_at_import_price() -> None:
    starts = _starts()
    snap = _runner_snapshot(starts, remaining_kwh=1000.0)
    p = _problem(snap)
    for k in range(STEPS_PER_DAY):
        # Only the tie-break separates export from import inside the volume.
        assert 0 < p.import_price[k] - p.export_price[k] < 1e-3
    sol = build_and_solve(p)
    assert sol.status == "Optimal"
    charge, _ = _netting_arbitrage_kwh(starts, sol)
    assert charge > 1.0  # cheap charging is not blocked
    assert p.block_arbitrage is False


def test_final_path_charges_to_the_reserve_in_a_netting_quarter() -> None:
    starts = _starts()
    snap = _runner_snapshot(starts, soc_kwh=0.2)  # floor is 1.0 kWh
    p = _problem(snap)
    sol = build_and_solve(p)
    assert sol.status == "Optimal"
    # The bridge lifts the start state to the floor; the plan keeps it there.
    assert float(np.min(np.asarray(sol.soc_kwh))) >= 1.0 - 1e-6


def test_final_path_without_flagged_quarters_is_unchanged() -> None:
    starts = _starts()
    _, imp, exp = _priced(starts)
    snap = _runner_snapshot(starts, netting_quarters=(), feed_in_prices=())
    p = _problem(snap)
    exp_c, _ = b.clamp_exports(list(imp), list(exp))
    assert list(p.export_price) == pytest.approx(exp_c)


def test_control_post_netting_quarters_may_use_the_spread() -> None:
    # The same plan is allowed to trade after the end date: a window that is
    # empty in the netting quarters would make the test above pass for free.
    starts = _starts()
    sol = build_and_solve(_problem(_runner_snapshot(starts)))
    post = [k for k, t in enumerate(starts) if not _is_netting(t)]
    assert float(np.sum(np.asarray(sol.charge_ac_kwh)[post])) > 1.0


def test_first_segment_rules_carry_netting_for_a_window_in_the_netting_year(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rules = _captured_rules(monkeypatch, _starts())
    assert [r.netting for r in rules] == [True, False]


def _legacy_snapshot(
    monkeypatch: pytest.MonkeyPatch,
    starts: list[datetime],
    market: list[float],
    block: bool = False,
) -> b.BridgeSnapshot:
    """A legacy snapshot; ``block`` adds the netting block's year totals and feed-in."""
    rules = _captured_rules(monkeypatch, starts)[0]
    assert rules.netting is True  # what a snapshot of this window carries
    extra: dict[str, Any] = {}
    if block:
        # A fixed feed-in rate and an exhausted netting volume.
        extra = {
            "feed_in_prices": tuple(FEED_IN_FIXED for _ in starts),
            "year_totals": YearTotals(0.0, 0.0, "statistics", False),
        }
    return _snapshot(
        starts,
        market_prices=tuple(market),
        tariff=rules,
        netting_quarters=tuple(_is_netting(t) for t in starts),
        **extra,
    )


def test_legacy_haircut_stops_the_equal_price_cycle_in_netting_quarters(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    starts = _starts()
    # Flat market on the netting day: only the haircut separates export and import.
    market = [0.20] * STEPS_PER_DAY + _market(len(starts))[STEPS_PER_DAY:]
    p = _problem(_legacy_snapshot(monkeypatch, starts, market))
    n = STEPS_PER_DAY
    for i, e in zip(p.import_price[:n], p.export_price[:n], strict=True):
        assert e == pytest.approx(i - b.NETTING_EXPORT_HAIRCUT_EUR_KWH)
    sol = build_and_solve(p)
    _, export = _netting_arbitrage_kwh(starts, sol)
    assert export <= FLOW_TOL_KWH


def test_legacy_haircut_path_plans_no_spread_arbitrage_in_netting_quarters(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    starts = _starts()
    p = _problem(
        _legacy_snapshot(monkeypatch, starts, _market(len(starts)), block=True)
    )
    sol = build_and_solve(p)
    _, export = _netting_arbitrage_kwh(starts, sol)
    assert export <= FLOW_TOL_KWH


def test_legacy_path_prices_the_post_netting_quarters_with_feed_in_terms(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    starts = _starts()
    p = _problem(_legacy_snapshot(monkeypatch, starts, _market(len(starts))))
    n = STEPS_PER_DAY
    assert all(
        e < i - 0.01
        for i, e in zip(p.import_price[n:], p.export_price[n:], strict=True)
    )


# ---- Group 2: post-netting pricing -------------------------------------------


def test_post_netting_export_is_market_plus_feed_in_terms() -> None:
    starts = _starts()
    mkt, imp, exp = _priced(starts)
    for k, t in enumerate(starts):
        if _is_netting(t):
            continue
        assert exp[k] == pytest.approx(mkt[k] + ADJUSTMENT - FEE)
        assert imp[k] == pytest.approx((mkt[k] + MARGIN + TAX) * (1 + VAT))


def test_post_netting_export_is_below_import_and_never_all_in() -> None:
    starts = _starts()
    _, imp, exp = _priced(starts)
    post = [k for k, t in enumerate(starts) if not _is_netting(t)]
    assert len(post) == STEPS_PER_DAY
    assert all(exp[k] < imp[k] for k in post)
    # The beta.62 failure valued export at the all-in import price.
    assert all(exp[k] != pytest.approx(imp[k]) for k in post)


def test_netting_quarters_export_equals_import() -> None:
    starts = _starts()
    _, imp, exp = _priced(starts)
    net = [k for k, t in enumerate(starts) if _is_netting(t)]
    assert len(net) == STEPS_PER_DAY
    assert all(exp[k] == imp[k] for k in net)


def test_pricing_of_a_quarter_does_not_depend_on_the_window_start() -> None:
    long_ = _starts()
    _, imp, exp = _priced(long_)
    # Same post-netting quarters priced in a window that starts after the end.
    short = long_[STEPS_PER_DAY:]
    mkt = _market(len(long_))[STEPS_PER_DAY:]
    res = priced_intervals_checked(mkt, short, TERMS, AMS, mkt, mkt)
    assert res.imports == pytest.approx(imp[STEPS_PER_DAY:])
    assert res.exports == pytest.approx(exp[STEPS_PER_DAY:])


def test_runner_snapshot_carries_the_post_netting_export_prices() -> None:
    starts = _starts()
    snap = _runner_snapshot(starts)
    p = _problem(snap)
    n = STEPS_PER_DAY
    mkt = _market(len(starts))
    for k in range(n, 2 * n):
        assert p.export_price[k] == pytest.approx(mkt[k] + ADJUSTMENT - FEE)
        assert p.export_price[k] < p.import_price[k]


# ---- Group 3: LP cost bound ----------------------------------------------------


def test_lp_cost_stays_within_self_consumption_plus_tolerance() -> None:
    starts = _starts()
    p = _problem(_runner_snapshot(starts))
    assert p.steps == 2 * STEPS_PER_DAY
    lp = build_and_solve(p)
    ref = no_battery(p)
    assert lp.status == "Optimal" and ref.status == "Optimal"
    # Cost is the negated net return: bounded by the no-battery bill.
    assert -net_return(lp) <= -net_return(ref) + LP_COST_TOLERANCE_EUR
    # The reference is a real bill, not an empty plan.
    assert float(np.sum(ref.import_kwh)) > 10.0
    assert float(np.sum(np.asarray(ref.charge_ac_kwh))) == pytest.approx(0.0)


def test_lp_cost_bound_holds_on_the_blocked_window_too() -> None:
    starts = _starts()
    _, imp, _exp = _priced(starts)
    # A flat equal series after the end date is blocked as a guess.
    snap = _snapshot(
        starts,
        import_prices=tuple(imp),
        export_prices=tuple(imp),
        tariffs_confirmed=False,
        tariff_reasons=("import_equals_export",),
    )
    p = _problem(snap)
    assert p.block_arbitrage is True
    lp = build_and_solve(p)
    ref = no_battery(p)
    assert -net_return(lp) <= -net_return(ref) + LP_COST_TOLERANCE_EUR


def test_legacy_short_netting_flags_keep_single_tariff_pricing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    starts = _starts()
    snap = _legacy_snapshot(monkeypatch, starts, _market(len(starts)))
    short = replace(snap, netting_quarters=snap.netting_quarters[:3])
    p = _problem(short)
    assert all(e <= i for i, e in zip(p.import_price, p.export_price, strict=True))
    n = STEPS_PER_DAY
    assert p.export_price[n] == pytest.approx(p.import_price[n] - 0.0001, abs=1e-3)


def test_legacy_tariff_without_netting_is_priced_as_before(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    starts = _starts()
    snap = _legacy_snapshot(monkeypatch, starts, _market(len(starts)))
    plain = replace(snap, tariff=replace(snap.tariff, netting=False))
    imp, exp = quarter_prices(list(plain.market_prices), plain.tariff)
    p = _problem(plain)
    assert list(p.import_price) == pytest.approx(imp[: len(p.import_price)])
    assert list(p.export_price) == pytest.approx(exp[: len(p.export_price)])


# ---- Group 4: unconfirmed 2027 supplier profile, bridge mask -------------------

_SOURCE = {
    "url": "https://example.invalid/terms",
    "retrieved_at": "2026-06-01",
    "doc_date": None,
}


def _comp(kind: str, value: float | None, confirmed: bool, unit: str) -> dict:
    comp = {
        "kind": kind,
        "value": value,
        "unit": unit,
        "incl_vat": False,
        "condition": None,
        "confirmed": confirmed,
        "status": "confirmed" if confirmed else "missing",
    }
    if confirmed:
        comp["source_url"] = _SOURCE["url"]
        comp["source_date"] = _SOURCE["retrieved_at"]
    return comp


def _synthetic_registry():
    """2026 profile fully confirmed; 2027 profile with empty markup and fee."""
    from custom_components.alpha_ems_manager.ems.tariffs.registry import load_registry

    def profile(valid_from, valid_to, version, comps):
        return {
            "supplier_id": "synthetic_supplier",
            "contract_id": "synthetic_contract",
            "valid_from": valid_from,
            "valid_to": valid_to,
            "version": version,
            "source": _SOURCE,
            "resolution": "quarter",
            "battery_double_tax": "unknown",
            "components": comps,
        }

    return load_registry(
        {
            "schema_version": 1,
            "data_version": 1,
            "generated_at": "2026-06-01T00:00:00+00:00",
            "profiles": [
                profile(
                    "2026-01-01",
                    "2027-01-01",
                    1,
                    [
                        _comp("purchase_markup", 0.02, True, "eur_per_kwh"),
                        _comp("fixed_monthly", 5.0, True, "eur_per_month"),
                    ],
                ),
                profile(
                    "2027-01-01",
                    None,
                    2,
                    [
                        _comp("purchase_markup", None, False, "eur_per_kwh"),
                        _comp("fixed_monthly", None, False, "eur_per_month"),
                    ],
                ),
            ],
        }
    )


def _unconfirmed_2027_snapshot(starts: list[datetime]) -> b.BridgeSnapshot:
    """Runner-style snapshot: per-step assessment from the synthetic registry."""
    from custom_components.alpha_ems_manager.ems.tariffs.assessment import (
        assess_tariffs_by_step,
    )
    from custom_components.alpha_ems_manager.ems.tariffs.registry import profile_at
    from custom_components.alpha_ems_manager.ems.tariffs.terms import Resolution

    registry = _synthetic_registry()
    resolutions = []
    for t in starts:
        day = t.astimezone(AMS).date()
        prof = profile_at(registry, "synthetic_supplier", "synthetic_contract", day)
        resolutions.append(Resolution(prof, day >= END, ()))
    _, imp, exp = _priced(starts)
    by_step = assess_tariffs_by_step(
        TERMS,
        resolutions,
        starts,
        AMS,
        import_prices=imp,
        export_prices=exp,
        supplier_configured=True,
    )
    return _snapshot(
        starts,
        import_prices=tuple(imp),
        export_prices=tuple(exp),
        tariffs_confirmed=not any(by_step.blocked),
        tariff_reasons=by_step.reasons,
        tariff_blocked_steps=by_step.blocked,
        netting_quarters=tuple(_is_netting(t) for t in starts),
    )


def _mask_by_start(starts: list[datetime], first: int = 0) -> dict[datetime, bool]:
    snap = _unconfirmed_2027_snapshot(starts[first:])
    assert snap.tariffs_confirmed is False
    steps = starts[first:]
    p = _problem(snap)
    assert p.block_arbitrage is False and p.block_arbitrage_steps is not None
    return dict(zip(steps, p.block_arbitrage_steps, strict=True))


def test_unconfirmed_2027_masks_only_2027_quarters_in_bridge() -> None:
    starts = _starts()
    # Window from 4 quarters before local midnight 1-1-2027.
    window = starts[STEPS_PER_DAY - 4 : STEPS_PER_DAY + 8]
    snap = _unconfirmed_2027_snapshot(window)
    assert snap.tariffs_confirmed is False
    p = _problem(snap)
    assert p.block_arbitrage is False
    mask = p.block_arbitrage_steps
    assert mask is not None and len(mask) == len(window)
    for t, blocked in zip(window, mask, strict=True):
        assert blocked is (t.astimezone(AMS).year == 2027)
    assert mask[:4] == (False,) * 4 and mask[4:] == (True,) * 8

    # A 2027 quarter is blocked rather than valued as 0.5 x the supply price.
    k = 6  # 2027 quarter 2 after midnight
    supply = _market(len(starts))[STEPS_PER_DAY + 2]
    assert mask[k] is True
    assert p.export_price[k] != pytest.approx(0.5 * supply)


def test_unconfirmed_2027_block_does_not_depend_on_the_window_start() -> None:
    starts = _starts()
    base = STEPS_PER_DAY - 4
    full = _mask_by_start(starts[base : base + 12])
    for shift in (0, 1, 3):
        shifted = _mask_by_start(starts[base : base + 12], first=shift)
        assert all(shifted[t] == full[t] for t in shifted)
        assert all(full[t] is (t.astimezone(AMS).year == 2027) for t in shifted)
