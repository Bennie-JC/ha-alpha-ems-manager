"""One full day settled under ``post_netting_2027``: no netting, with ``sum_check``.

Synthetic quarter flows go through the real accounting (``net_return``), the
grid/PV inventory buckets and ``build_day_row``. The date is in 2027, so the
regime comes from the real rule set (``netting_ends`` 2027-01-01); nothing in
the tariff registry is touched or downgraded.
"""

from __future__ import annotations

import math
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from custom_components.alpha_ems_manager.ems.comparison.netting import netting_credit
from custom_components.alpha_ems_manager.ems.insight import (
    battery_inventory_buckets as buckets,
)
from custom_components.alpha_ems_manager.ems.insight.accounting import (
    StepFlow,
    net_return,
    stored_value_eur_kwh,
)
from custom_components.alpha_ems_manager.ems.insight.day_history import (
    build_day_row,
)
from custom_components.alpha_ems_manager.ems.insight.value_labels import not_computed
from custom_components.alpha_ems_manager.ems.tariffs.gate import (
    REGIME_NETTING,
    REGIME_POST_NETTING,
    build_tariff_gate,
)
from custom_components.alpha_ems_manager.ems.tariffs.rules import (
    DUTCH_RULES,
    netting_active_at,
)

AMS = ZoneInfo("Europe/Amsterdam")
DAY_2027 = date(2027, 3, 15)
DAY_2026 = date(2026, 3, 15)
WEAR = 0.02  # EUR per DC kWh discharged
ROUND_TRIP = 90.0

# (import price, export price) per phase, EUR/kWh, all-in import.
NIGHT, MIDDAY, EVENING, IDLE = (0.22, 0.10), (0.30, 0.08), (0.40, 0.12), (0.28, 0.09)


def _quarter_starts(day: date) -> list[datetime]:
    first = datetime(day.year, day.month, day.day, tzinfo=AMS)
    return [first + timedelta(minutes=15 * i) for i in range(96)]


def _phase(index: int) -> str:
    if 8 <= index < 12:  # 02:00-03:00 grid charge
        return "night"
    if 48 <= index < 52:  # 12:00-13:00 PV charge and export
        return "midday"
    if 72 <= index < 80:  # 18:00-20:00 discharge, plus a small import
        return "evening"
    return "idle"


def _settle_inputs(
    day: date, soc0: float = 0.0, state0: buckets.BucketState | None = None
):
    """Flows, prices and the bucket state of one synthetic day.

    ``soc0`` and ``state0`` carry the stock in from the previous day.
    """
    starts = _quarter_starts(day)
    flows: list[StepFlow] = []
    prices: list[tuple[float, float]] = []
    state = state0 if state0 is not None else buckets.BucketState()
    soc = soc0
    grid_charged = pv_charged = discharged = 0.0
    for i, start in enumerate(starts):
        phase = _phase(i)
        load, pv, imp, exp, charge, discharge = 0.1, 0.0, 0.1, 0.0, 0.0, 0.0
        price = IDLE
        if phase == "night":
            price = NIGHT
            imp, charge = 1.3, 1.2  # grid charge 1.2 kWh DC per quarter
            state = buckets.add_grid(state, charge, price[0])
            grid_charged += charge
        elif phase == "midday":
            price = MIDDAY
            pv, load, charge, exp, imp = 1.5, 0.1, 0.8, 0.6, 0.0
            state = buckets.add_pv(state, charge, price[1])
            pv_charged += charge
        elif phase == "evening":
            price = EVENING
            load, pv, discharge, exp = 0.9, 0.0, 0.7, 0.0
            imp = 0.2  # import and export both occur on this day
            state = buckets.draw(state, discharge).state
            discharged += discharge
        soc += charge - discharge
        flows.append(
            StepFlow(
                start=start.astimezone(UTC),
                dt_h=0.25,
                load_kwh=load,
                pv_kwh=pv,
                grid_import_kwh=imp,
                grid_export_kwh=exp,
                throughput_dc_kwh=charge + discharge,
                soc_end_kwh=soc,
                discharge_dc_kwh=discharge,
            )
        )
        prices.append(price)
    return starts, flows, prices, state, soc, (grid_charged, pv_charged, discharged)


def _regime_of_day(starts: list[datetime]) -> tuple[str, str]:
    gate = build_tariff_gate(
        starts, AMS, {}, [], [False] * len(starts), False, None, True
    )
    assert gate is not None
    return gate.regime_start, gate.regime_end


def _netting_credit_eur(
    starts: list[datetime],
    flows: list[StepFlow],
    prices: list[tuple[float, float]],
    rules=DUTCH_RULES,
) -> float:
    """Production netting credit of the day, masked like the simulator does.

    Only quarters before ``netting_ends`` are netted (``netting_active_at`` on
    the local date); ``netting_credit`` then offsets export against import.
    """
    keep = [netting_active_at(s.astimezone(AMS).date(), rules) for s in starts]

    def masked(values):
        return [v for v, k in zip(values, keep, strict=True) if k]

    return netting_credit(
        masked([s.astimezone(AMS).year for s in starts]),
        masked([f.grid_import_kwh for f in flows]),
        masked([f.grid_export_kwh for f in flows]),
        masked([p[0] for p in prices]),
        masked([p[1] for p in prices]),
    )


def _settle(day: date, soc0: float = 0.0, state0: buckets.BucketState | None = None):
    starts, flows, prices, state, soc, kwh = _settle_inputs(day, soc0, state0)
    rate = stored_value_eur_kwh(EVENING[1], ROUND_TRIP, None)
    result = net_return(flows, prices, WEAR, soc0, rate)
    cost_without = math.fsum(
        p[0] * max(0.0, f.load_kwh - f.pv_kwh) - p[1] * max(0.0, f.pv_kwh - f.load_kwh)
        for f, p in zip(flows, prices, strict=True)
    )
    actual = math.fsum(
        p[0] * f.grid_import_kwh - p[1] * f.grid_export_kwh
        for f, p in zip(flows, prices, strict=True)
    )
    cash = result.import_saving_eur + result.export_gain_eur
    figure = {"value": actual, "label": "derived"}
    row = build_day_row(
        day,
        "1",
        {
            "realised_cost_eur": figure,
            "baseline_cost_eur": {"value": cost_without, "label": "derived"},
            "regret_eur": not_computed("no_hindsight"),
            "hindsight_cost_eur": not_computed("no_hindsight"),
        },
        cost_without,
        "",
        None,
        -result.wear_eur,
        result.throughput_dc_kwh / 2.4,
        soc_start_kwh=soc0,
        soc_end_kwh=soc,
        stored_value_rate_eur_kwh=rate,
        conversion_loss_eur=0.0,
        cash_saving_eur=cash,
        stored_value_eur=result.soc_adjust_eur,
        net_result_eur=result.total_eur,
    )
    return starts, flows, prices, state, soc, kwh, rate, result, row, actual


def test_2027_day_is_settled_without_netting_and_sum_check_is_ok() -> None:
    starts, flows, prices, _s, _soc, kwh, _rate, result, row, actual = _settle(DAY_2027)

    # AC-1: the day sits in the post-netting regime.
    assert _regime_of_day(starts) == (REGIME_POST_NETTING, REGIME_POST_NETTING)

    # The day has all legs: grid charge, PV charge, discharge, wear, stock.
    grid_kwh, pv_kwh, discharged = kwh
    assert grid_kwh > 0 and pv_kwh > 0 and discharged > 0
    assert row.wear_eur == pytest.approx(WEAR * discharged)
    assert row.stored_value_eur > 0

    # AC-2: the identity and the check.
    assert row.net_result_eur == pytest.approx(
        row.cash_saving_eur - row.wear_eur + row.stored_value_eur
    )
    assert row.sum_check == "ok"
    assert abs(row.sum_check_diff_eur) <= 0.01
    assert "sum_check" not in row.reasons

    # AC-3: import at the import price, export at the export price, no offset.
    import_cost = math.fsum(
        p[0] * f.grid_import_kwh for f, p in zip(flows, prices, strict=True)
    )
    export_revenue = math.fsum(
        p[1] * f.grid_export_kwh for f, p in zip(flows, prices, strict=True)
    )
    assert import_cost > 0 and export_revenue > 0
    assert row.actual_net_cost_eur == pytest.approx(import_cost - export_revenue)
    assert actual == pytest.approx(import_cost - export_revenue)
    # Hand-computed: midday exports 0.6 kWh per quarter against a no-battery
    # surplus of 1.4 kWh, at 0.08 EUR/kWh, over 4 quarters.
    assert result.export_gain_eur == pytest.approx(-0.256)
    # AC-3: production netting gives no credit on this 2027 day.
    assert _netting_credit_eur(starts, flows, prices) == 0.0


def test_2027_grid_and_solar_stock_are_separate_and_sum_to_stored_value() -> None:
    _st, _fl, _pr, state, soc, _kwh, rate, _res, row, _act = _settle(DAY_2027)

    # AC-4: the two buckets are kept apart and are both non-empty.
    assert state.grid.kwh_dc > 0 and state.pv_kwh_dc > 0
    assert state.total_kwh_dc == pytest.approx(soc)
    # Purchase value lives in the grid bucket only; PV costs nothing.
    assert state.grid.value_eur > 0
    assert buckets.missed_export_value_eur(state).value > 0
    # Valued at the stored-value rate they add up to the stored value.
    grid_value = state.grid.kwh_dc * rate
    solar_value = state.pv_kwh_dc * rate
    assert grid_value > 0 and solar_value > 0
    assert grid_value + solar_value == pytest.approx(row.stored_value_eur)


def test_counter_proof_netting_2026_gives_a_credit_on_the_same_flows() -> None:
    starts26, flows26, prices26, *_ = _settle_inputs(DAY_2026)
    starts27, flows27, prices27, *_ = _settle_inputs(DAY_2027)

    # AC-5: the same flows on a 2026 date are netted by production code, so the
    # zero-credit assertion of the 2027 test fails there.
    assert _regime_of_day(starts26)[0] == REGIME_NETTING
    credit = _netting_credit_eur(starts26, flows26, prices26)
    assert credit > 0.0
    with pytest.raises(AssertionError):
        assert credit == 0.0
    assert flows26 == [
        replace(f, start=g.start) for f, g in zip(flows27, flows26, strict=True)
    ]
    assert _netting_credit_eur(starts27, flows27, prices27) == 0.0


NYE = date(2026, 12, 31)
NEW_YEAR = date(2027, 1, 1)


def _two_days():
    """31-12 sealed with its end stock; 1-1 sealed from that carried stock."""
    eve = _settle(NYE)
    carried_soc, carried_state = eve[4], eve[3]
    new = _settle(NEW_YEAR, carried_soc, carried_state)
    return eve, new


def test_year_change_days_settle_under_their_own_regime_with_sum_check() -> None:
    eve, new = _two_days()

    # AC-1: 31-12 is netted, 1-1 is not.
    assert _regime_of_day(eve[0]) == (REGIME_NETTING, REGIME_NETTING)
    assert _regime_of_day(new[0]) == (REGIME_POST_NETTING, REGIME_POST_NETTING)
    assert _netting_credit_eur(eve[0], eve[1], eve[2]) > 0.0
    assert _netting_credit_eur(new[0], new[1], new[2]) == 0.0

    # AC-2: both days balance.
    for row in (eve[8], new[8]):
        assert row.sum_check == "ok"
        assert abs(row.sum_check_diff_eur) <= 0.01
        assert "sum_check" not in row.reasons


def test_carried_stored_value_is_valued_once_over_midnight() -> None:
    eve, new = _two_days()
    rate_eve, rate_new = eve[6], new[6]
    row_eve, row_new = eve[8], new[8]

    # The 31-12 end stock is non-zero and is the 1-1 opening stock.
    assert eve[4] > 0
    assert row_eve.soc_end_kwh == row_new.soc_start_kwh == eve[4]
    # AC-3: closing value of 31-12 == opening value of 1-1, the same number.
    closing_eve = row_eve.soc_end_kwh * rate_eve
    opening_new = row_new.soc_start_kwh * rate_new
    assert closing_eve > 0
    assert opening_new == closing_eve
    # Valued once: the two day deltas telescope to the closing value of 1-1
    # minus the empty start; the carried stock is not re-priced at midnight.
    assert row_eve.stored_value_eur + row_new.stored_value_eur == pytest.approx(
        row_new.soc_end_kwh * rate_new
    )
    assert row_new.stored_value_eur == pytest.approx(
        (row_new.soc_end_kwh - row_new.soc_start_kwh) * rate_new
    )


def test_quarters_across_midnight_are_split_by_regime_without_double_count() -> None:
    def flow(start, imp, exp):
        return StepFlow(
            start=start.astimezone(UTC),
            dt_h=0.25,
            load_kwh=imp,
            pv_kwh=exp,
            grid_import_kwh=imp,
            grid_export_kwh=exp,
            throughput_dc_kwh=0.0,
            soc_end_kwh=1.0,
            discharge_dc_kwh=0.0,
        )

    t = datetime(2026, 12, 31, 23, 30, tzinfo=AMS)
    starts = [t + timedelta(minutes=15 * i) for i in range(4)]  # 23:30 .. 00:15
    assert [s.date() for s in starts] == [NYE, NYE, NEW_YEAR, NEW_YEAR]
    # Import first, then export: only that order earns a chronological credit.
    flows = [
        flow(starts[0], 1.0, 0.0),
        flow(starts[1], 0.0, 1.0),
        flow(starts[2], 1.0, 0.0),
        flow(starts[3], 0.0, 1.0),
    ]
    prices = [(0.30, 0.10)] * 4

    # The gate sees both regimes in one window that crosses midnight.
    gate = build_tariff_gate(starts, AMS, {}, [], [False] * 4, False, None, True)
    assert gate is not None
    assert (gate.regime_start, gate.regime_end) == (REGIME_NETTING, REGIME_POST_NETTING)

    # Each quarter is netted by its own local date: 2 quarters before, 2 after.
    assert [netting_active_at(s.date()) for s in starts] == [True, True, False, False]
    window = _netting_credit_eur(starts, flows, prices)
    before = _netting_credit_eur(starts[:2], flows[:2], prices[:2])
    after = _netting_credit_eur(starts[2:], flows[2:], prices[2:])
    assert before > 0.0
    assert after == 0.0
    # No double count: the window credit is the 31-12 credit alone.
    assert window == pytest.approx(before + after)
    # Netting all four would also credit 1-1 (the 2027 quarters), which is wrong.
    frozen = replace(DUTCH_RULES, netting_ends=date(2099, 1, 1))
    assert _netting_credit_eur(starts, flows, prices, frozen) > window


def test_counter_proof_frozen_regime_fails_the_new_year_assertions() -> None:
    _eve, new = _two_days()
    frozen = replace(DUTCH_RULES, netting_ends=date(2099, 1, 1))

    # Under the production rules 1-1 gets no credit; with netting frozen at
    # netting_2026 the same production netting_credit gives one, so the 1-1
    # assertions of the tests above fail.
    assert _netting_credit_eur(new[0], new[1], new[2]) == 0.0
    frozen_credit = _netting_credit_eur(new[0], new[1], new[2], frozen)
    assert frozen_credit > 0.0
    with pytest.raises(AssertionError):
        assert frozen_credit == 0.0
    assert netting_active_at(NEW_YEAR, frozen)
    assert not netting_active_at(NEW_YEAR)


# --- regime and tax year stored when the day is closed -----------------------


class _FinanceStub:
    def __init__(self, row=None):
        self.row = row or {}

    def complete_extra_fields(self, day, fields, reasons=None):
        for name, value in fields.items():
            if self.row.get(name) is None and value is not None:
                self.row[name] = value
        return True


def _close(day: date, finance: _FinanceStub) -> dict:
    from types import SimpleNamespace

    from custom_components.alpha_ems_manager.ems_runtime import missed

    coord = SimpleNamespace(
        finance_day_store=finance, evidence_store=None, entry=None, config_entry=None
    )
    missed._store_price_coverage(coord, day, 96, 96, "capture")
    return finance.row


@pytest.mark.parametrize(
    ("day", "regime", "year"),
    [
        (date(2026, 12, 31), REGIME_NETTING, 2026),
        (date(2027, 1, 1), REGIME_POST_NETTING, 2027),
    ],
)
def test_close_stores_regime_and_tax_year(day, regime, year) -> None:
    row = _close(day, _FinanceStub())
    assert row["regime"] == regime and row["tax_year"] == year


def test_quarter_at_2300_utc_belongs_to_the_next_local_day() -> None:
    start = datetime(2026, 12, 31, 23, 0, tzinfo=UTC)
    local_day = start.astimezone(ZoneInfo("Europe/Amsterdam")).date()
    assert local_day == date(2027, 1, 1) and start.year == 2026
    row = _close(local_day, _FinanceStub())
    assert row["tax_year"] == 2027 and row["regime"] == REGIME_POST_NETTING


def test_close_never_changes_an_existing_regime() -> None:
    sealed = {"regime": REGIME_NETTING, "tax_year": 2026}
    row = _close(date(2027, 1, 1), _FinanceStub(sealed))
    assert row["regime"] == REGIME_NETTING and row["tax_year"] == 2026


def test_close_leaves_the_battery_plan_unchanged() -> None:
    from custom_components.alpha_ems_manager import ems_bridge
    from custom_components.alpha_ems_manager.ems_runner import solve_joint
    from tests.test_ems_bridge import _snap

    def solve():
        problem = ems_bridge.build_problem_inputs(_snap()).inputs.problem
        joint = ems_bridge.shadow_joint_problem(problem, None, (0,), None)
        plan = solve_joint(joint, time_limit_s=10.0)
        return [(s.charge_ac_kwh, s.discharge_ac_kwh) for s in plan.steps], plan.intents

    before = solve()
    _close(date(2026, 12, 31), _FinanceStub())
    assert solve() == before


_BOUNDARY_QUARTERS = [
    datetime(y, m, d, h, mi, tzinfo=UTC)
    for (y, m, d) in ((2026, 12, 31), (2027, 1, 1))
    for (h, mi) in ((22, 0), (22, 45), (23, 0), (23, 15), (23, 30))
]


@pytest.mark.parametrize("start", _BOUNDARY_QUARTERS, ids=lambda s: s.isoformat())
def test_lp_flag_and_booking_regime_equal_the_public_gate(start: datetime) -> None:
    """One source: LP input flag and day-booking regimes agree with ``regime_of``."""
    from custom_components.alpha_ems_manager import ems_runner
    from custom_components.alpha_ems_manager.ems.insight import (
        battery_flow_allocation,
        day_history,
    )
    from custom_components.alpha_ems_manager.ems.tariffs.gate import regime_of
    from tests.test_netting_ytd_counters import _by_start, _cfg, _view_tz

    local_day = start.astimezone(ZoneInfo("Europe/Amsterdam")).date()
    expected = regime_of(local_day)

    flags, _feed_in = ems_runner._netting_context(
        _cfg(), _view_tz(), start, _by_start(start, 1, 0.1), 1
    )
    # An empty result means no quarter is netted.
    lp_flag = bool(flags[0]) if flags else False
    assert (REGIME_NETTING if lp_flag else REGIME_POST_NETTING) == expected
    assert day_history._calendar_regime(local_day) == expected
    # The allocation module has its own labels ("netting"/"post_netting").
    alloc = battery_flow_allocation._regime(start)
    assert (alloc == battery_flow_allocation.REGIME_NETTING) == (
        expected == REGIME_NETTING
    )
