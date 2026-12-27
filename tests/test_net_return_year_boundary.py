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
