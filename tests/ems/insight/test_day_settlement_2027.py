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
from custom_components.alpha_ems_manager.ems.tariffs.rules import netting_active_at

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


def _settle_inputs(day: date):
    """Flows, prices and the bucket state of one synthetic day."""
    starts = _quarter_starts(day)
    flows: list[StepFlow] = []
    prices: list[tuple[float, float]] = []
    state = buckets.BucketState()
    soc = 0.0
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
    starts: list[datetime], flows: list[StepFlow], prices: list[tuple[float, float]]
) -> float:
    """Production netting credit of the day, masked like the simulator does.

    Only quarters before ``netting_ends`` are netted (``netting_active_at`` on
    the local date); ``netting_credit`` then offsets export against import.
    """
    keep = [netting_active_at(s.astimezone(AMS).date()) for s in starts]

    def masked(values):
        return [v for v, k in zip(values, keep, strict=True) if k]

    return netting_credit(
        masked([s.astimezone(AMS).year for s in starts]),
        masked([f.grid_import_kwh for f in flows]),
        masked([f.grid_export_kwh for f in flows]),
        masked([p[0] for p in prices]),
        masked([p[1] for p in prices]),
    )


def _settle(day: date):
    starts, flows, prices, state, soc, kwh = _settle_inputs(day)
    rate = stored_value_eur_kwh(EVENING[1], ROUND_TRIP, None)
    result = net_return(flows, prices, WEAR, 0.0, rate)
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
        soc_start_kwh=0.0,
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
