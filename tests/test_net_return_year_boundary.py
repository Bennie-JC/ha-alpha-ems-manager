"""A sealed day is valued at its own last known price (#4605)."""

from datetime import UTC, datetime, timedelta

from custom_components.alpha_ems_manager.ems.insight.accounting import StepFlow
from custom_components.alpha_ems_manager.net_return import (
    NetReturnAccumulator,
    SealedDay,
)
from custom_components.alpha_ems_manager.normalization import PowerFlows

TZ = UTC
WEAR = 0.1
FLOWS = PowerFlows(
    house_load_w=1000.0,
    pv_w=0.0,
    grid_import_w=500.0,
    grid_export_w=0.0,
    battery_charge_w=0.0,
    battery_discharge_w=500.0,
)
PRICE_A = (0.30, 0.20)  # last price of the sealed day
PRICE_B = (0.30, 0.10)  # price at the sealing refresh
PRICE_C = (0.30, 0.15)  # a second sealed day


def _add(acc, now, soc, price, quarter_prices=None):
    return acc.add(now, FLOWS, soc, price, TZ, WEAR, quarter_prices)


def _quarters(start, count, price):
    return {start + timedelta(minutes=15 * i): price for i in range(count)}


def _seal_one_day(day_price, refresh_price, *, known=True):
    """Quarters of 31-12 (soc 5.0 -> 4.0), then the first 1-1 refresh."""
    acc = NetReturnAccumulator()
    t0 = datetime(2026, 12, 31, 22, 45, tzinfo=TZ)
    known_prices = _quarters(t0, 4, day_price) if known else None
    soc = 5.0
    _add(acc, t0, soc, day_price, known_prices)
    for i in range(1, 4):
        soc -= 0.25
        _add(acc, t0 + timedelta(minutes=15 * i), soc, day_price, known_prices)
    _add(acc, datetime(2027, 1, 1, 0, 0, tzinfo=TZ), 4.0, refresh_price)
    return acc


def _sealed(acc) -> dict[str, SealedDay]:
    return {d.date: d for d in acc.sealed_days()}


def test_year_boundary_day_uses_its_own_last_price() -> None:
    day = _sealed(_seal_one_day(PRICE_A, PRICE_B))["2026-12-31"]
    ref = NetReturnAccumulator()
    own = ref._stored_value(PRICE_A)
    assert own != ref._stored_value(PRICE_B)
    assert day.stored_value_rate_eur_kwh == own
    assert day.soc_adjust_eur == (day.soc_end_kwh - day.soc_start_kwh) * own


def test_same_last_price_and_refresh_price_is_unchanged() -> None:
    day = _sealed(_seal_one_day(PRICE_A, PRICE_A))["2026-12-31"]
    rate = NetReturnAccumulator()._stored_value(PRICE_A)
    assert day.stored_value_rate_eur_kwh == rate
    assert day.soc_adjust_eur == (day.soc_end_kwh - day.soc_start_kwh) * rate
    assert day.total_eur == day.realized_eur + day.soc_adjust_eur


def _multi_day_acc(known: dict[datetime, tuple[float, float]]):
    """Flows of 30-12 and 31-12 (not sealed yet), sealed together on 1-1."""
    acc = NetReturnAccumulator()
    soc = 5.0
    for day in (30, 31):
        start = datetime(2026, 12, day, 23, 0, tzinfo=TZ)
        for i in range(4):
            acc._flows.append(
                StepFlow(
                    start + timedelta(minutes=15 * i),
                    0.25,
                    0.25,
                    0.0,
                    0.125,
                    0.0,
                    0.0,
                    soc - 0.25,
                    0.125,
                )
            )
            acc._prices.append(PRICE_B)
            soc -= 0.25
    acc._soc_start = 5.0
    acc._known_prices.update(known)
    acc._seal_finished_days(datetime(2027, 1, 1, 0, 0, tzinfo=TZ), TZ, WEAR, PRICE_B)
    return _sealed(acc)


def _q(day, price):
    return {datetime(2026, 12, day, 23, 45, tzinfo=TZ): price}


def test_two_days_sealed_in_one_round_each_carry_their_own_rate() -> None:
    sealed = _multi_day_acc({**_q(30, PRICE_A), **_q(31, PRICE_C)})
    rate = NetReturnAccumulator()._stored_value
    assert sealed["2026-12-30"].stored_value_rate_eur_kwh == rate(PRICE_A)
    assert sealed["2026-12-31"].stored_value_rate_eur_kwh == rate(PRICE_C)
    for d in sealed.values():
        assert d.soc_adjust_eur == (d.soc_end_kwh - d.soc_start_kwh) * (
            d.stored_value_rate_eur_kwh
        )


def test_day_without_known_price_among_several_has_none_figures() -> None:
    sealed = _multi_day_acc(_q(31, PRICE_C))
    day = sealed["2026-12-30"]
    assert day.stored_value_rate_eur_kwh is None
    assert day.soc_adjust_eur is None and day.total_eur is None
    assert sealed["2026-12-31"].stored_value_rate_eur_kwh is not None
    # None survives a persistence round trip.
    again = SealedDay.from_dict(day.to_dict())
    assert again.soc_adjust_eur is None and again.total_eur is None


def test_only_day_without_known_price_uses_the_refresh_price() -> None:
    day = _sealed(_seal_one_day(PRICE_A, PRICE_B, known=False))["2026-12-31"]
    # No quarter prices were fed: the flows fall back to the refresh price too.
    rate = NetReturnAccumulator()._stored_value(PRICE_B)
    assert day.stored_value_rate_eur_kwh == rate
    assert day.soc_adjust_eur is not None


def test_battery_plan_is_unchanged_by_the_per_day_rate() -> None:
    """The financial layer never feeds the plan: same rows and reserve."""
    from custom_components.alpha_ems_manager import ems_bridge
    from custom_components.alpha_ems_manager.ems_runner import solve_joint
    from tests.test_ems_bridge import _snap

    def solve():
        problem = ems_bridge.build_problem_inputs(_snap()).inputs.problem
        plan = solve_joint(problem, time_limit_s=10.0)
        return [
            (s.charge_ac_kwh, s.discharge_ac_kwh, getattr(s, "soc_kwh", None))
            for s in plan.steps
        ], plan.intents

    before = solve()
    _seal_one_day(PRICE_A, PRICE_B)  # sealing runs between the two solves
    assert solve() == before


def _restored_before_midnight():
    """Accumulator restored after a restart: ledger kept, price cache empty."""
    acc = NetReturnAccumulator()
    t0 = datetime(2026, 12, 31, 22, 40, tzinfo=TZ)
    prices = _quarters(t0.replace(minute=30), 2, PRICE_A)
    _add(acc, t0, 5.0, PRICE_A, prices)
    _add(acc, t0 + timedelta(minutes=5), 4.9, PRICE_A, prices)
    at = t0 + timedelta(minutes=5)
    doc = acc.to_dict(at, TZ)
    fresh = NetReturnAccumulator()
    assert fresh.restore(doc, at, TZ) is True
    return fresh, at


def test_unpriced_quarter_after_restart_is_incomplete_not_borrowed() -> None:
    fresh, at = _restored_before_midnight()
    key = datetime(2026, 12, 31, 22, 45, tzinfo=TZ)
    assert key not in fresh._known_prices
    flows_before = len(fresh._flows)
    before = fresh.incomplete_minutes(at, TZ)[0]
    # The refresh only carries 2027 prices (PRICE_B of 1-1).
    jan = {datetime(2027, 1, 1, 0, 0, tzinfo=TZ): PRICE_B}
    now = at + timedelta(minutes=10)  # 22:55: the quarter 22:45 is unpriced
    _add(fresh, now, 4.8, PRICE_B, jan)
    assert len(fresh._flows) == flows_before
    assert "2026-12-31" in fresh._ledger_incomplete_days
    assert fresh._incomplete_minutes["2026-12-31"] > 0
    assert fresh.incomplete_minutes(now, TZ)[0] >= before + 10.0 - 1e-9


def test_refresh_with_every_quarter_price_keeps_the_day_complete() -> None:
    fresh, at = _restored_before_midnight()
    day = _quarters(datetime(2026, 12, 31, 22, 45, tzinfo=TZ), 4, PRICE_A)
    before = dict(fresh._incomplete_minutes)
    _add(fresh, at + timedelta(minutes=10), 4.8, PRICE_A, day)
    assert "2026-12-31" not in fresh._ledger_incomplete_days
    assert fresh._incomplete_minutes == before
    assert fresh._prices[-1] == PRICE_A


def test_runner_style_refresh_never_values_with_the_refresh_price() -> None:
    acc = NetReturnAccumulator()
    t0 = datetime(2026, 12, 31, 22, 45, tzinfo=TZ)
    _add(acc, t0, 5.0, PRICE_B, {})
    _add(acc, t0 + timedelta(minutes=5), 4.9, PRICE_B, {})
    assert acc._flows == []
    assert acc._incomplete_minutes["2026-12-31"] == 5.0


# --- restore across a month boundary seals the unsealed last day (#5003) ----


def _unsealed_31_dec():
    """Document written at 23:45Z on 31-12: the day is open, not sealed."""
    acc = NetReturnAccumulator()
    t0 = datetime(2026, 12, 31, 22, 45, tzinfo=TZ)
    known = _quarters(t0, 4, PRICE_A)
    soc = 5.0
    _add(acc, t0, soc, PRICE_A, known)
    for i in range(1, 4):
        soc -= 0.25
        _add(acc, t0 + timedelta(minutes=15 * i), soc, PRICE_A, known)
    assert not acc.sealed_days()
    at = t0 + timedelta(minutes=45)
    return acc.to_dict(at, TZ), at


def _restart_at(doc, restart):
    fresh = NetReturnAccumulator()
    fresh.restore(doc, restart, TZ)
    return fresh


def test_restart_at_2330z_then_1_jan_seals_31_dec_in_week_and_year() -> None:
    doc, _ = _unsealed_31_dec()
    restart = datetime(2026, 12, 31, 23, 30, tzinfo=TZ)
    fresh = _restart_at(doc, restart)
    assert fresh.restore_info["reason"] is None  # same month
    _add(fresh, datetime(2027, 1, 1, 0, 10, tzinfo=TZ), 4.0, PRICE_B)
    day = _sealed(fresh)["2026-12-31"]
    jan = datetime(2027, 1, 1, 0, 10, tzinfo=TZ)
    totals = fresh.period_totals(jan, TZ, None)
    assert totals["net_week_eur"] == day.realized_eur
    assert sum(d.realized_eur for d in fresh.sealed_days() if d.date < "2027") == (
        day.realized_eur
    )


def test_restart_at_0010_local_on_1_jan_seals_31_dec_in_week_and_year() -> None:
    doc, _ = _unsealed_31_dec()
    jan = datetime(2027, 1, 1, 0, 10, tzinfo=TZ)
    fresh = _restart_at(doc, jan)
    assert fresh.restore_info["reason"] == "other_month"
    assert fresh.restore_info["unsealed_days_pending"] == ["2026-12-31"]
    _add(fresh, jan, 4.0, PRICE_B)
    day = _sealed(fresh)["2026-12-31"]
    # 23:45 -> 00:10 was not measured: the day is flagged, never silent.
    assert day.complete is False
    assert day.incomplete_minutes > 0
    assert fresh.period_totals(jan, TZ, None)["net_week_eur"] == day.realized_eur


def test_other_month_restore_matches_an_uninterrupted_seal() -> None:
    doc, _ = _unsealed_31_dec()
    jan = datetime(2027, 1, 1, 0, 0, tzinfo=TZ)
    fresh = _restart_at(doc, jan)
    _add(fresh, jan, 4.0, PRICE_B)
    ref = _seal_one_day(PRICE_A, PRICE_B)
    assert _sealed(fresh)["2026-12-31"].realized_eur == (
        _sealed(ref)["2026-12-31"].realized_eur
    )


def test_net_return_restore_plan_unchanged() -> None:
    """The restore + seal runs between two solves: same rows and reserve."""
    from custom_components.alpha_ems_manager import ems_bridge
    from custom_components.alpha_ems_manager.ems_runner import solve_joint
    from tests.test_ems_bridge import _snap

    def solve():
        problem = ems_bridge.build_problem_inputs(_snap()).inputs.problem
        plan = solve_joint(problem, time_limit_s=10.0)
        return [
            (s.charge_ac_kwh, s.discharge_ac_kwh, getattr(s, "soc_kwh", None))
            for s in plan.steps
        ], plan.intents

    before = solve()
    doc, _ = _unsealed_31_dec()
    jan = datetime(2027, 1, 1, 0, 10, tzinfo=TZ)
    fresh = _restart_at(doc, jan)
    _add(fresh, jan, 4.0, PRICE_B)
    assert "2026-12-31" in _sealed(fresh)
    assert solve() == before


def test_finance_day_row_seal_does_not_depend_on_the_accumulator() -> None:
    import inspect

    from custom_components.alpha_ems_manager.coordinator import AlphaEmsCoordinator

    source = inspect.getsource(AlphaEmsCoordinator._seal_finance_row)
    assert "net_return" not in source
    assert "NetReturnAccumulator" not in source
