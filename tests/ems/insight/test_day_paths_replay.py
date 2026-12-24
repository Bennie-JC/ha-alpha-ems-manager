"""Replay of one synthetic day through the evaluation path and the sealed LP day.

The two day results are ``actual_net_cost_eur`` (evaluation path:
``build_day_inputs`` -> ``missed_value`` -> ``build_record`` -> ``build_day_row``;
a NEGATIVE net return) and ``net_result_eur`` (the sealed LP day:
``NetReturnAccumulator.add`` -> ``SealedDay.total_eur``; a net return). The
fixture feeds both the same grid, PV, house-load, SoC and price series, so the
only room for a difference is what each path derives itself. This test splits
``net_result_eur - (-actual_net_cost_eur)`` into named terms that sum to it.
Research only: no production code is changed here, and the terms are not fixed.

Terms (EUR, sign of a net return; see FINANCIAL_DEFINITIONS.md):

* ``cash_term``: import saving + export gain, sealed minus evaluation.
  Zero by design: both paths run ``accounting.net_return`` on the same
  load, PV, grid flows and prices.
* ``conversion_loss_term``: the modelled conversion loss. Zero by design: the loss
  is already inside the realised grid flows and is never subtracted again.
* ``wear_basis_term``: wear on the sealed path's battery-meter discharge minus wear
  on the evaluation path's SoC-step discharge, times the wear rate (``-w * (D_meter
  - D_soc)``). Zero when the meter reads DC energy, non-zero when it reads AC energy.
* ``stored_value_term``: ``(soc_end - soc_start) * (rate_sealed - rate_evaluation)``.
  Zero by design when both use the sealed rate or when the day ends at its start SoC.
* ``price_basis_term``: zero by design here, both paths take the same quarter prices.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date, timedelta
from functools import partial
from itertools import pairwise
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

pytest.importorskip("highspy")

from custom_components.alpha_ems_manager.ems.assets.battery import (
    BatterySpec,
    EfficiencyBand,
)
from custom_components.alpha_ems_manager.ems.assets.pv import InverterSpec
from custom_components.alpha_ems_manager.ems.insight.accounting import net_return
from custom_components.alpha_ems_manager.ems.insight.daily_evaluation import (
    build_record,
)
from custom_components.alpha_ems_manager.ems.insight.day_history import (
    build_day_row,
    decode_row,
    encode_row,
)
from custom_components.alpha_ems_manager.ems.insight.missed import missed_value
from custom_components.alpha_ems_manager.ems_insight_inputs import (
    build_day_inputs,
    build_missed_problem,
)
from custom_components.alpha_ems_manager.net_return import NetReturnAccumulator
from custom_components.alpha_ems_manager.storage import DayRecord, interval_start_utc

TZ = ZoneInfo("Europe/Amsterdam")
DAY = date(2026, 6, 1)
CAPACITY_KWH = 10.0
ETA = 0.95  # one-way conversion efficiency of the synthetic inverter
WEAR = 0.05  # EUR per DC kWh discharged
ROUND_TRIP_PCT = 90.0
SEAL_EXPORT_PRICE = 0.12  # the export price at the refresh that seals the day
TOL = 0.001
# The sealed ledger books the baseline on the P1 meter (pv + import - export +
# discharge - charge) while the evaluation path reads the stored house load;
# the day record rounds every energy to 3 decimals, so the two bases differ by
# rounding only on this synthetic day (a few tenths of a cent).
BASIS_TOL = 2e-3
N = 96
DT_H = 0.25

BATTERY = BatterySpec(
    capacity_kwh=CAPACITY_KWH,
    min_soc_frac=0.0,
    max_soc_frac=1.0,
    max_charge_kw=5.0,
    max_discharge_kw=5.0,
    bands=(EfficiencyBand(5.0, 0.9, 0.9),),
    wear_eur_per_dc_kwh=WEAR,
)


def _ramp(points: list[tuple[int, float]]) -> list[float]:
    """SoC percent at the END of each quarter, linear between ``(quarter, pct)``."""
    out = []
    for q in range(N):
        if q > points[-1][0]:
            out.append(points[-1][1])
            continue
        for (q0, p0), (q1, p1) in pairwise(points):
            if q0 <= q <= q1:
                out.append(p0 + (p1 - p0) * (q - q0) / max(q1 - q0, 1))
                break
    return out


SOC_START_PCT = {"idle": 50.0, "cycling": 20.0, "mixed": 30.0}
SOC_PCT = {
    "idle": [50.0] * N,
    # one full cycle: charge 20 -> 90 % overnight, discharge 90 -> 20 % in the evening
    "cycling": _ramp([(0, 20.0), (8, 20.0), (40, 90.0), (56, 90.0), (88, 20.0)])[:N],
    # a half cycle that ends higher than it starts: 30 -> 70 -> 55 %
    "mixed": _ramp([(0, 30.0), (24, 30.0), (48, 70.0), (72, 70.0), (84, 55.0)])[:N],
}


def _series(shape: str, meter: str):
    """Per-quarter flows (kWh) of the day; the battery meter reads ``meter`` energy."""
    soc_kwh = [p / 100.0 * CAPACITY_KWH for p in SOC_PCT[shape]]
    prev = SOC_START_PCT[shape] / 100.0 * CAPACITY_KWH
    rows = []
    for q in range(N):
        delta = soc_kwh[q] - prev
        prev = soc_kwh[q]
        charge_dc, discharge_dc = max(delta, 0.0), max(-delta, 0.0)
        if meter == "ac":
            charge_meter, discharge_meter = charge_dc / ETA, discharge_dc * ETA
        else:
            charge_meter, discharge_meter = charge_dc, discharge_dc
        load = 0.30 + (0.25 if 68 <= q < 84 else 0.0)
        pv = max(0.0, 0.5 * math.sin(math.pi * (q - 24) / 48)) if 24 <= q < 72 else 0
        net = load - pv - discharge_meter + charge_meter
        rows.append(
            {
                # Whole Wh: the day record stores energies to 3 decimals, so the
                # sealed path gets exactly what the evaluation path reads back.
                "load": round(load, 3),
                "pv": round(pv, 3),
                "import": round(max(net, 0.0), 3),
                "export": round(max(-net, 0.0), 3),
                "charge_dc": charge_dc,
                "discharge_dc": discharge_dc,
                "charge_meter": charge_meter,
                "discharge_meter": discharge_meter,
                "soc_pct": SOC_PCT[shape][q],
                "price": (
                    0.12 + (0.20 if 68 <= q < 84 else 0.0) - (0.08 if q < 24 else 0.0),
                    0.05 + (0.10 if 68 <= q < 84 else 0.0),
                ),
            }
        )
    return rows


def _record(rows) -> DayRecord:
    record = DayRecord(day=DAY, tz_key=str(TZ), interval_count=N)
    for i, r in enumerate(rows):
        record.record_interval(
            i,
            measured_kwh=r["load"],
            ev_kwh=None,
            ev_expected=False,
            soc_percent=r["soc_pct"],
            pv_kwh=r["pv"],
            grid_import_kwh=r["import"],
            grid_export_kwh=r["export"],
        )
    return record


@dataclass(frozen=True)
class Replay:
    sealed_total: float
    sealed_cash: float
    sealed_wear: float
    sealed_rate: float
    soc_start_kwh: float
    soc_end_kwh: float
    eval_return: float
    eval_cash: float
    eval_wear: float
    actual_net_cost_eur: float
    net_result_eur: float
    delta_basis_gap_eur: float | None
    day_path_gap_eur: float | None


def _sealed_day(rows, shape):
    """Run the sealed path through ``NetReturnAccumulator.add`` and a day rollover."""
    acc = NetReturnAccumulator()
    t0 = interval_start_utc(DAY, 0, TZ)
    cap = CAPACITY_KWH
    zero = SimpleNamespace(
        house_load_w=0.0,
        pv_w=0.0,
        grid_import_w=0.0,
        grid_export_w=0.0,
        battery_charge_w=0.0,
        battery_discharge_w=0.0,
    )
    kwargs = {
        "wear_eur_per_dc_kwh": WEAR,
        "round_trip_efficiency_percent": ROUND_TRIP_PCT,
    }
    quarter_prices = {
        interval_start_utc(DAY, i, TZ): rows[i]["price"] for i in range(N)
    }
    start_kwh = SOC_START_PCT[shape] / 100.0 * cap
    acc.add(t0, zero, start_kwh, rows[0]["price"], TZ, **kwargs)
    for i, r in enumerate(rows):
        w = 1000.0 / DT_H  # kWh per quarter to W
        flows = SimpleNamespace(
            house_load_w=r["load"] * w,
            pv_w=r["pv"] * w,
            grid_import_w=r["import"] * w,
            grid_export_w=r["export"] * w,
            battery_charge_w=r["charge_meter"] * w,
            battery_discharge_w=r["discharge_meter"] * w,
        )
        acc.add(
            t0 + timedelta(minutes=15 * (i + 1)),
            flows,
            r["soc_pct"] / 100.0 * cap,
            r["price"],
            TZ,
            quarter_prices=quarter_prices,
            **kwargs,
        )
    # The first refresh of the next day seals this one at that refresh's price.
    nxt = t0 + timedelta(minutes=15 * (N + 1))
    acc.add(
        nxt,
        zero,
        rows[-1]["soc_pct"] / 100.0 * cap,
        (0.10, SEAL_EXPORT_PRICE),
        TZ,
        **kwargs,
    )
    sealed = [d for d in acc.sealed_days() if d.date == DAY.isoformat()]
    assert len(sealed) == 1, acc.last_seal
    return sealed[0]


def replay(shape: str, meter: str, eval_rate: float | None = None) -> Replay:
    """Both paths on identical flows and prices. ``eval_rate`` None: the sealed rate."""
    rows = _series(shape, meter)
    sealed = _sealed_day(rows, shape)
    rate = sealed.stored_value_rate_eur_kwh if eval_rate is None else eval_rate

    record = _record(rows)
    prices = {interval_start_utc(DAY, i, TZ): r["price"] for i, r in enumerate(rows)}
    inputs = build_day_inputs(
        record,
        prices,
        CAPACITY_KWH,
        SOC_START_PCT[shape],
        TZ,
    )
    assert inputs is not None and len(inputs.run.flows) == N
    make_problem = partial(
        build_missed_problem,
        battery=BATTERY,
        inverter=InverterSpec(max_ac_kw=10.0, curtail_supported=False),
        max_export_kw=None,
    )
    report = missed_value(inputs.run, inputs.actuals, make_problem, WEAR, rate, False)
    evaluation = build_record(report, None, None, len(inputs.actuals))
    step_prices = [(a.import_price, a.export_price) for a in inputs.actuals]
    direct = net_return(
        inputs.run.flows, step_prices, WEAR, inputs.run.soc_start_kwh, rate
    )
    assert report.realised_eur == pytest.approx(direct.total_eur)
    row = build_day_row(
        DAY,
        "test",
        evaluation,
        None,
        "no_input",
        None,
        -sealed.wear_eur,
        None,
        cash_saving_eur=sealed.import_saving_eur + sealed.export_gain_eur,
        stored_value_eur=sealed.soc_adjust_eur,
        net_result_eur=sealed.total_eur,
    )
    return Replay(
        sealed_total=sealed.total_eur,
        sealed_cash=sealed.import_saving_eur + sealed.export_gain_eur,
        sealed_wear=sealed.wear_eur,
        sealed_rate=sealed.stored_value_rate_eur_kwh,
        soc_start_kwh=sealed.soc_start_kwh,
        soc_end_kwh=sealed.soc_end_kwh,
        eval_return=direct.total_eur,
        eval_cash=direct.import_saving_eur + direct.export_gain_eur,
        eval_wear=direct.wear_eur,
        actual_net_cost_eur=row.actual_net_cost_eur,
        net_result_eur=row.net_result_eur,
        delta_basis_gap_eur=row.delta_basis_gap_eur,
        day_path_gap_eur=row.day_path_gap_eur,
    )


def terms(shape: str, meter: str, r: Replay, eval_rate: float) -> dict[str, float]:
    """The named terms, computed from the fixture arrays, not from either path."""
    rows = _series(shape, meter)
    d_meter = sum(x["discharge_meter"] for x in rows)
    d_soc = sum(x["discharge_dc"] for x in rows)
    return {
        "cash_term": 0.0,
        "conversion_loss_term": 0.0,
        "wear_basis_term": -WEAR * (d_meter - d_soc),
        "stored_value_term": (r.soc_end_kwh - r.soc_start_kwh)
        * (r.sealed_rate - eval_rate),
        "price_basis_term": 0.0,
    }


SHAPES = ("idle", "cycling", "mixed")


@pytest.mark.parametrize("shape", SHAPES)
@pytest.mark.parametrize("meter", ["dc", "ac"])
@pytest.mark.parametrize("open_day_rate", [False, True])
def test_difference_equals_sum_of_named_terms(shape, meter, open_day_rate):
    # An open day is evaluated at the live stored-value price, not the sealed rate.
    probe = replay(shape, meter)
    eval_rate = probe.sealed_rate * 0.6 if open_day_rate else probe.sealed_rate
    r = replay(shape, meter, eval_rate if open_day_rate else None)
    diff = r.net_result_eur - (-r.actual_net_cost_eur)
    named = terms(shape, meter, r, eval_rate)
    assert diff == pytest.approx(sum(named.values()), abs=TOL), (diff, named)
    # Cash flows are identical, so the cash term is zero by design.
    assert r.sealed_cash == pytest.approx(r.eval_cash, abs=BASIS_TOL)


def test_cycling_day_with_conversion_loss_reproduces_a_nonzero_difference():
    r = replay("cycling", "ac")
    diff = r.net_result_eur - (-r.actual_net_cost_eur)
    assert abs(diff) > 0.01
    # The difference is the wear basis only; the conversion loss itself cancels.
    assert diff == pytest.approx(
        WEAR
        * sum(
            x["discharge_dc"] - x["discharge_meter"] for x in _series("cycling", "ac")
        ),
        abs=TOL,
    )
    assert r.delta_basis_gap_eur == pytest.approx(
        r.sealed_cash + r.actual_net_cost_eur, abs=1e-9
    )


def test_idle_day_has_no_difference_and_every_term_is_zero():
    r = replay("idle", "ac")
    assert r.net_result_eur == pytest.approx(-r.actual_net_cost_eur, abs=BASIS_TOL)
    assert all(v == 0.0 for v in terms("idle", "ac", r, r.sealed_rate).values())


def test_dc_meter_gives_identical_day_results():
    for shape in SHAPES:
        r = replay(shape, "dc")
        assert r.net_result_eur == pytest.approx(-r.actual_net_cost_eur, abs=BASIS_TOL)


def test_stored_value_term_only_on_a_day_that_ends_off_its_start_soc():
    for shape in ("idle", "cycling"):
        r = replay(shape, "dc", 0.01)
        assert r.net_result_eur == pytest.approx(-r.actual_net_cost_eur, abs=BASIS_TOL)
    mixed = replay("mixed", "dc", 0.01)
    assert mixed.net_result_eur != pytest.approx(-mixed.actual_net_cost_eur, abs=0.01)


@pytest.mark.parametrize("shape", SHAPES)
@pytest.mark.parametrize("meter", ["dc", "ac"])
def test_day_path_gap_field_agrees_within_a_cent_after_named_terms(shape, meter):
    r = replay(shape, meter)
    # The row field is the named difference of the two real day results.
    assert r.day_path_gap_eur == pytest.approx(
        r.net_result_eur + r.actual_net_cost_eur, abs=1e-9
    )
    named = terms(shape, meter, r, r.sealed_rate)
    assert r.day_path_gap_eur - sum(named.values()) == pytest.approx(0.0, abs=0.01)


def test_day_path_gap_none_without_a_result_and_legacy_row_decodes_none():
    row = build_day_row(
        DAY, "test", None, None, "no_input", None, None, None, net_result_eur=1.0
    )
    assert row.day_path_gap_eur is None
    legacy = encode_row(row)
    legacy.pop("day_path_gap_eur")
    assert decode_row(legacy).day_path_gap_eur is None
