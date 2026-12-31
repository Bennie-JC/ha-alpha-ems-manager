"""H6 and H8 of the year-boundary e2e proof: day reports, saving, regime table.

H6 reads the day reports the real integration seals at 31-12 / 1-1 (harness run)
and checks the saving through the production accounting over the same 192
quarters. H8 computes the euro difference between the same day under the 2026
regime (``netting_2026``) and under the 2027 regime (``post_netting_2027``) and
writes it as a markdown table for the release note.

Scope notes (kept honest, see the PR text):

* In the harness the realised-saving sensors stay ``unknown`` with reason
  ``sealing_pending`` (the measured ledger does not seal there), so the saving
  continuity is proven on the production accounting (``net_return``), not on a
  sensor value.
* H8 makes two independent harness runs in one test: the harness clock starts on
  30-12-2026 for the first and on 1-1-2027 for the second (``start``), each on a
  fresh config entry. Both get the same public prices (P-2225 ``relabel``) and the
  same synthetic profile, placed by quarter index on the run's date. The regime is
  read from the real integration's tariff gate every round.

Inputs are public prices and the seeded synthetic profile: the table holds no
home data. Nothing in ``custom_components/`` is patched.
"""

from __future__ import annotations

import datetime as dt
import math
import re
from itertools import pairwise
from pathlib import Path

import pytest

from custom_components.alpha_ems_manager.diagnostics import _tariff_gate_block
from custom_components.alpha_ems_manager.ems.comparison.netting import netting_credit
from custom_components.alpha_ems_manager.ems.insight.accounting import (
    StepFlow,
    net_return,
)
from custom_components.alpha_ems_manager.ems.insight.day_history import (
    aggregate,
    decode_row,
)
from custom_components.alpha_ems_manager.ems.tariffs.gate import (
    REGIME_NETTING,
    REGIME_POST_NETTING,
)

from . import harness as h
from . import inputs

AMS = inputs.AMS
UTC = inputs.UTC
NYE = dt.date(2026, 12, 31)
NEW_YEAR = dt.date(2027, 1, 1)
WEAR = 0.02  # EUR per DC kWh discharged
RATE = 0.20  # stored-value rate, EUR per kWh
SURCHARGE = 0.20  # EUR/kWh on top of the market price for import (taxes, margin)
ROUND_TRIP = 0.95
OUTPUT_ENV = "EMS_E2E_H8_OUTPUT_DIR"
TABLE_NAME = "h8_regime_difference.md"
RUN_2026 = dt.date(2026, 12, 30)
#: Public source days of the run day and of its next day (tomorrow's prices).
SOURCE_DAYS = (dt.date(2026, 12, 25), dt.date(2026, 12, 26))
#: First day of the synthetic profile both H8 runs use, placed by day index.
PROFILE_START = NEW_YEAR


# ------------------------------------------------------------------ shared inputs
def _prices(day: dt.date, source: dt.date) -> list[tuple[float, float]]:
    """(import, export) EUR/kWh per quarter: public market price + a fixed surcharge."""
    market = inputs.relabel(source, day)
    return [
        (market[slot] + SURCHARGE, market[slot]) for slot in inputs.day_quarters(day)
    ]


def _profile_day(profile, day: dt.date, offset: int):
    """Load and PV of ``day`` from the profile day ``offset`` days after 31-12."""
    src = inputs.day_quarters(NYE + dt.timedelta(days=offset))
    dst = inputs.day_quarters(day)
    return (
        [profile["load_kwh"][s] for s in src],
        [profile["pv_kwh"][s] for s in src],
        dst,
    )


def _flows(day, load, pv, starts, soc0):
    """Quarter flows with a small night charge and evening discharge battery."""
    out: list[StepFlow] = []
    soc = soc0
    for i, (kwh_load, kwh_pv, start) in enumerate(zip(load, pv, starts, strict=True)):
        charge = 0.5 if 8 <= i < 12 else 0.0
        discharge = 0.4 if 72 <= i < 80 and soc >= 0.4 else 0.0
        soc += charge - discharge
        grid = kwh_load - kwh_pv + charge / ROUND_TRIP - discharge * ROUND_TRIP
        out.append(
            StepFlow(
                start=start,
                dt_h=0.25,
                load_kwh=kwh_load,
                pv_kwh=kwh_pv,
                grid_import_kwh=max(0.0, grid),
                grid_export_kwh=max(0.0, -grid),
                throughput_dc_kwh=charge + discharge,
                soc_end_kwh=soc,
                discharge_dc_kwh=discharge,
            )
        )
    return out, soc


def _figures(row) -> dict[str, float]:
    """Six-figures values of one day row, from its raw fields.

    The harness ledger does not seal the cash-saving based figures, and the
    ``ems_extra_eur`` inputs are back-filled one round after the seal, so only
    the figures with stable inputs at the seal round are compared.
    """
    return {
        "solar_benefit_eur": row.cost_no_solar_no_battery_eur
        - row.cost_without_battery_eur,
        "feed_in_revenue_eur": row.export_revenue_eur,
    }


# ---------------------------------------------------------------- H6: day reports
async def test_h6_day_reports_exist_once_and_aggregate_once(harness):
    c = harness.coordinator
    store = c.finance_day_store
    seen: dict[str, list[str]] = {}
    sensor: dict[str, dict] = {}
    # Quarter-by-quarter: the 31-12 report must not exist before it is sealed
    # (23:45 round), appears at the 00:00 round and is never rewritten or doubled.
    for _ in range(h.ROUNDS + 2):
        record = (await harness.run_rounds(1))[0]
        seen[record.local.strftime("%d-%m %H:%M")] = list(store.days())
        if record.local.strftime("%d-%m %H:%M") == "02-01 00:00":
            sensor = harness.six_figures()["attributes"]
    assert seen["31-12 23:45"] == []
    assert seen["01-01 00:00"] == [NYE.isoformat()]
    assert seen["01-01 00:15"] == [NYE.isoformat()]
    assert seen["01-01 23:45"] == [NYE.isoformat()]
    assert seen["02-01 00:00"] == [NYE.isoformat(), NEW_YEAR.isoformat()]
    for days in seen.values():
        assert len(days) == len(set(days))

    # AC-1: each report exists exactly once, with 96 quarters.
    raw = store.rows()
    assert [r["date"] for r in raw] == [NYE.isoformat(), NEW_YEAR.isoformat()]
    rows = [decode_row(r) for r in raw]
    assert all(r is not None for r in rows)
    for row in rows:
        assert row.priced_quarters == row.expected_quarters == 96
        assert row.actual_net_cost_eur is not None
        assert row.cost_without_battery_eur is not None

    # AC-2: no day is counted twice in a monthly, weekly or yearly aggregate, and
    # the aggregate equals the sum of the two day totals.
    for field in ("actual_net_cost_eur", "cost_without_battery_eur"):
        total = math.fsum(getattr(r, field) for r in rows)
        by_year = aggregate(rows, "year")
        assert {k: v["days"] for k, v in by_year.items()} == {"2026": 1, "2027": 1}
        by_month = aggregate(rows, "month")
        assert {k: v["days"] for k, v in by_month.items()} == {
            "2026-12": 1,
            "2027-01": 1,
        }
        by_week = aggregate(rows, "week")
        assert sum(v["days"] for v in by_week.values()) == 2
        assert set(by_week) == {"2026-W53:netting_2026", "2026-W53:post_netting_2027"}
        assert math.fsum(v[field] for v in by_week.values()) == pytest.approx(total)
        assert math.fsum(v[field] for v in by_year.values()) == pytest.approx(total)
        assert math.fsum(v[field] for v in by_month.values()) == pytest.approx(total)
    # Sensor level (AC-4): what the dashboard shows at 2-1 00:00 holds the year
    # as 2027 only (the 1-1 row) and last year as 2026 only (the 31-12 row).
    by_year = aggregate(rows, "year")
    for scope, year, row in (
        ("year", "2027", rows[1]),
        (f"last_year_{REGIME_NETTING}", "2026", rows[0]),
    ):
        assert by_year[year]["days"] == 1
        assert sensor[f"{scope}_feed_in_revenue_eur"] == pytest.approx(
            by_year[year]["export_revenue_eur"]
        ), scope
        assert sensor[f"{scope}_solar_benefit_eur"] == pytest.approx(
            _figures(row)["solar_benefit_eur"]
        ), scope
    assert sensor["year_regimes"] == [REGIME_POST_NETTING]
    assert sensor["last_year_regimes"] == [REGIME_NETTING]
    # The same two rows fed twice would double the aggregate: the guard is real.
    assert aggregate(rows + rows, "year")["2026"]["days"] == 2

    # The daily saving series (cost without battery minus actual cost) steps by
    # exactly one day's value across the boundary.
    daily = [r.cost_without_battery_eur - r.actual_net_cost_eur for r in rows]
    cumulative = [math.fsum(daily[: i + 1]) for i in range(2)]
    assert cumulative[1] - cumulative[0] == pytest.approx(daily[1])


# ------------------------------------------------------ H11: dashboard sensors
async def test_h11_dashboard_sensors_across_the_year_change(harness):
    store = harness.coordinator.finance_day_store
    shots: dict[str, dict] = {}
    for _ in range(h.ROUNDS + 2):
        record = (await harness.run_rounds(1))[0]
        stamp = record.local.strftime("%d-%m %H:%M")
        if stamp in ("31-12 23:45", "01-01 00:00", "01-01 00:15", "02-01 00:00"):
            shots[stamp] = harness.six_figures()["attributes"]
    assert list(shots) == ["31-12 23:45", "01-01 00:00", "01-01 00:15", "02-01 00:00"]
    rows = [decode_row(r) for r in store.rows()]
    nye, new_year = rows
    want_nye = _figures(nye)

    # Before the seal nothing is published for yesterday either.
    before = shots["31-12 23:45"]
    assert before["yesterday_solar_benefit_eur"] is None
    assert before["yesterday_solar_benefit_eur_reason"]

    # After the seal, 1-1: yesterday is the 31-12 row, today's scopes are empty.
    for stamp in ("01-01 00:00", "01-01 00:15"):
        attrs = shots[stamp]
        assert attrs["six_figures_regime"] == REGIME_NETTING
        for fig, value in want_nye.items():
            assert attrs[f"yesterday_{fig}"] == pytest.approx(value), (stamp, fig)
        for scope in ("day", "month", "year"):
            for fig in want_nye:
                assert attrs[f"{scope}_{fig}"] is None, (stamp, scope, fig)
                assert attrs[f"{scope}_{fig}_reason"], (stamp, scope, fig)

    # 2-1 00:00: year is 2027 (the 1-1 row only), last year is 2026 (31-12 only).
    attrs = shots["02-01 00:00"]
    assert attrs["six_figures_regime"] == REGIME_POST_NETTING
    want_ny = _figures(new_year)
    for fig, value in want_ny.items():
        assert attrs[f"year_{fig}"] == pytest.approx(value), fig
        assert attrs[f"yesterday_{fig}"] == pytest.approx(value), fig
        assert attrs[f"last_year_{REGIME_NETTING}_{fig}"] == pytest.approx(
            want_nye[fig]
        ), fig
        # Each scope fills its unprefixed keys from its own regime (the scope
        # regime fix of 1 January): last year is 2026 only, so its unprefixed
        # value is the 2026 value and ``last_year_regime`` names that regime. It
        # is never a sum over both regimes.
        assert attrs[f"last_year_{fig}"] == pytest.approx(want_nye[fig]), fig
    assert attrs["last_year_regime"] == REGIME_NETTING
    assert attrs["year_regime"] == REGIME_POST_NETTING
    assert attrs["year_regimes"] == [REGIME_POST_NETTING]
    assert attrs["last_year_regimes"] == [REGIME_NETTING]


def test_h6_saving_is_continuous_across_midnight():
    profile = inputs.synthetic_profile(seed=1)
    flows: list[StepFlow] = []
    prices: list[tuple[float, float]] = []
    soc = 0.0
    for offset, day in enumerate((NYE, NEW_YEAR)):
        load, pv, starts = _profile_day(profile, day, offset)
        day_flows, soc = _flows(day, load, pv, starts, soc)
        flows += day_flows
        prices += _prices(day, inputs.DAY_MAP[day])
    assert len(flows) == len(prices) == 192
    assert flows[0].soc_end_kwh >= 0 and soc > 0  # stock carried across midnight

    def value(i: int) -> float:
        before = flows[i - 1].soc_end_kwh if i else 0.0
        return net_return([flows[i]], [prices[i]], WEAR, before, RATE).total_eur

    quarter = [value(i) for i in range(192)]
    cumulative = list(_running(quarter))

    # The production aggregation over the whole span equals the running sum at
    # 23:45, 00:00, 00:15 and at the end: nothing is reset or re-added at midnight.
    for i in (94, 95, 96, 97, 191):
        whole = net_return(flows[: i + 1], prices[: i + 1], WEAR, 0.0, RATE)
        assert whole.total_eur == pytest.approx(cumulative[i], abs=1e-9)

    # AC-2: every step is the quarter's own value; across 00:00 no jump exists
    # beyond one quarter's own value.
    steps = [cumulative[0]] + [b - a for a, b in pairwise(cumulative)]
    assert steps == pytest.approx(quarter, abs=1e-9)
    biggest = max(abs(q) for q in quarter)
    assert abs(cumulative[96] - cumulative[95]) == pytest.approx(abs(quarter[96]))
    assert abs(cumulative[96] - cumulative[95]) <= biggest + 1e-12

    # AC-1: 96 quarters per local day and day totals equal the sum of quarters.
    for day, lo in ((NYE, 0), (NEW_YEAR, 96)):
        local = {f.start.astimezone(AMS).date() for f in flows[lo : lo + 96]}
        assert local == {day}
        soc0 = flows[lo - 1].soc_end_kwh if lo else 0.0
        total = net_return(flows[lo : lo + 96], prices[lo : lo + 96], WEAR, soc0, RATE)
        assert total.total_eur == pytest.approx(math.fsum(quarter[lo : lo + 96]))


def _running(values):
    total = 0.0
    for v in values:
        total += v
        yield total


# ------------------------------------------------------------ H8: regime difference
def _run_profile(day: dt.date) -> dict[str, dict[dt.datetime, float]]:
    """The same synthetic profile (4 days from 1-1) placed from ``day`` on."""
    base = inputs.synthetic_profile(seed=1, start=PROFILE_START, days=4)
    out: dict[str, dict[dt.datetime, float]] = {"load_kwh": {}, "pv_kwh": {}}
    for k in range(4):
        src = inputs.day_quarters(PROFILE_START + dt.timedelta(days=k))
        dst = inputs.day_quarters(day + dt.timedelta(days=k))
        for s, d in zip(src, dst, strict=True):
            for series, values in out.items():
                values[d] = base[series][s]
    return out


def _run_price_days(day: dt.date) -> dict[dt.date, dt.date]:
    """The same public prices: the run day and its next day from ``SOURCE_DAYS``."""
    return {day: SOURCE_DAYS[0], day + dt.timedelta(days=1): SOURCE_DAYS[1]}


async def _harness_run(build_harness, day: dt.date, env) -> tuple:
    """One harness run of local ``day`` (96 rounds) with the clock started on it."""
    rig = await build_harness(
        env,
        start=dt.datetime.combine(day, dt.time(), tzinfo=AMS),
        profile=_run_profile(day),
        price_days=_run_price_days(day),
    )
    rounds = []
    for _ in range(96):
        record = (await rig.run_rounds(1))[0]
        gate = rig.coordinator.ems_shadow.tariff_gate
        block = _tariff_gate_block(rig.coordinator, record.local.date())
        rounds.append(
            (record, None if gate is None else gate.regime_start, block["regime_today"])
        )
    return rig, rounds


def _settle_run(rig, rounds, day: dt.date) -> dict:
    """Grid flows of the run (energy balance of the fake inverter) and their euros.

    Import is valued at the published market price plus ``SURCHARGE``, export at
    the published market price; under ``netting_2026`` the production
    ``netting_credit`` is subtracted. The regime is the one the integration's gate
    reported in every round of the run.
    """
    regimes = {gate for _r, gate, _today in rounds}
    assert len(regimes) == 1
    regime = regimes.pop()
    market = inputs.relabel(rig.price_days[day], day)
    cap = rig.inverter.battery_capacity_kwh
    imports, exports, buy, sell = [], [], [], []
    for record, _gate, _today in rounds:
        load = rig.profile["load_kwh"][record.utc]
        pv = rig.profile["pv_kwh"][record.utc]
        dc_out = (record.soc_before - record.soc_after) / 100.0 * cap
        ac_out = dc_out * rig.efficiency if dc_out > 0 else dc_out / rig.efficiency
        grid = load - pv - ac_out
        imports.append(max(0.0, grid))
        exports.append(max(0.0, -grid))
        price = market[record.utc] * rig.price_scale
        buy.append(price + SURCHARGE)
        sell.append(price)
    cost = math.fsum(p * q for p, q in zip(buy, imports, strict=True))
    revenue = math.fsum(p * q for p, q in zip(sell, exports, strict=True))
    credit = 0.0
    if regime == REGIME_NETTING:
        credit = netting_credit([day.year] * 96, imports, exports, buy, sell)
    return {
        "day": day,
        "regime": regime,
        "import_kwh": math.fsum(imports),
        "export_kwh": math.fsum(exports),
        "cost_eur": cost,
        "revenue_eur": revenue,
        "netting_eur": credit,
        "net_eur": cost - revenue - credit,
    }


def _table(run26: dict, run27: dict) -> str:
    diff = run27["net_eur"] - run26["net_eur"]
    head = (
        "| Run | Regime | Import kWh | Export kWh | Cost EUR | Revenue EUR "
        "| Netting credit EUR | Net EUR | Difference EUR |\n"
        "|---|---|---|---|---|---|---|---|---|\n"
    )
    lines = []
    for run, last in ((run26, ""), (run27, f"{diff:.6f}")):
        lines.append(
            f"| {run['day'].isoformat()} | {run['regime']} "
            f"| {run['import_kwh']:.6f} | {run['export_kwh']:.6f} "
            f"| {run['cost_eur']:.6f} | {run['revenue_eur']:.6f} "
            f"| {run['netting_eur']:.6f} | {run['net_eur']:.6f} | {last} |\n"
        )
    return head + "".join(lines)


def _output_dir(env, default: Path) -> Path:
    raw = env.get(OUTPUT_ENV)
    folder = Path(raw) if raw else default
    if inputs.inside_git_tree(folder):
        raise PermissionError(f"{OUTPUT_ENV} must not point inside a git tree")
    return folder


def _write_table(env, default: Path, text: str) -> Path:
    folder = _output_dir(env, default)
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / TABLE_NAME
    path.write_text(text, encoding="utf-8")
    return path


def _private_env(tmp_path: Path) -> dict[str, str]:
    """A private history dir with sentinel values that must never reach H8."""
    private = tmp_path / "private"
    private.mkdir()
    (private / inputs.PRIVATE_FILE).write_text(
        "timestamp_utc,load_kwh,pv_kwh\n"
        "2026-12-31T00:00:00Z,7.771234,5.551234\n"
        "2027-01-01T00:00:00Z,7.771234,5.551234\n",
        encoding="utf-8",
    )
    return {inputs.PRIVATE_ENV: str(private)}


async def test_h8_two_harness_runs_regime_difference_table(build_harness, tmp_path):
    env = _private_env(tmp_path)
    # The sentinel is reachable: the harness's own loader would read it.
    loaded, private = h.load_profile(env)
    assert private and 7.771234 in loaded["load_kwh"].values()

    rig26, rounds26 = await _harness_run(build_harness, RUN_2026, env)
    coordinator26 = rig26.coordinator
    rig27, rounds27 = await _harness_run(build_harness, NEW_YEAR, env)

    # AC-3: two independent runs on fresh entries, the clock started on each date.
    assert rig27.entry.entry_id != rig26.entry.entry_id
    assert rig27.coordinator is not coordinator26
    assert rig26.entry.state.value == "not_loaded"  # the first run was unloaded
    for rig, rounds, day, expected in (
        (rig26, rounds26, RUN_2026, REGIME_NETTING),
        (rig27, rounds27, NEW_YEAR, REGIME_POST_NETTING),
    ):
        assert not rig.private  # the private env was never used as input
        assert rig.log[0].local == dt.datetime.combine(day, dt.time(), tzinfo=AMS)
        assert {r.local.date() for r, _g, _t in rounds} == {day}
        assert len(rounds) == 96
        # The gate of the real integration reports the regime every round.
        assert [gate for _r, gate, _t in rounds] == [expected] * 96
        assert [today for _r, _g, today in rounds] == [expected] * 96

    # AC-3: same inputs, quarter by quarter: public prices and synthetic profile.
    q26, q27 = inputs.day_quarters(RUN_2026), inputs.day_quarters(NEW_YEAR)
    for series in ("load_kwh", "pv_kwh"):
        assert [rig26.profile[series][s] for s in q26] == [
            rig27.profile[series][s] for s in q27
        ]
    prices26 = inputs.relabel(rig26.price_days[RUN_2026], RUN_2026)
    prices27 = inputs.relabel(rig27.price_days[NEW_YEAR], NEW_YEAR)
    assert [prices26[s] for s in q26] == [prices27[s] for s in q27]
    assert rig26.price_scale == rig27.price_scale

    run26 = _settle_run(rig26, rounds26, RUN_2026)
    run27 = _settle_run(rig27, rounds27, NEW_YEAR)
    assert run26["regime"] == REGIME_NETTING
    assert run27["regime"] == REGIME_POST_NETTING
    assert run26["netting_eur"] >= 0.0 and run27["netting_eur"] == 0.0
    assert run26["import_kwh"] > 0 and run27["import_kwh"] > 0

    # AC-3: the table is written to the output path (default tmp_path).
    text = _table(run26, run27)
    path = _write_table({OUTPUT_ENV: ""}, tmp_path, text)
    assert path == tmp_path / TABLE_NAME
    assert path.read_text(encoding="utf-8") == text
    print(text)  # for the release note

    # Well-formed: header, separator, two data rows with 9 cells each.
    rows = text.strip().splitlines()
    assert len(rows) == 4
    cells = [[c.strip() for c in r.strip("|").split("|")] for r in rows]
    assert all(len(c) == 9 for c in cells)
    assert set(rows[1].replace("|", "")) == {"-"}
    assert cells[0][2:6] == ["Import kWh", "Export kWh", "Cost EUR", "Revenue EUR"]
    assert cells[0][7:] == ["Net EUR", "Difference EUR"]
    for row in cells[2:]:
        for cell in row[2:8]:
            float(cell)
    assert [cells[2][1], cells[3][1]] == [REGIME_NETTING, REGIME_POST_NETTING]

    # AC-4: the difference is net(2027) minus net(2026) within 1e-6.
    shown = float(cells[3][-1])
    assert cells[2][-1] == ""
    assert shown == pytest.approx(run27["net_eur"] - run26["net_eur"], abs=1e-6)
    assert float(cells[3][7]) - float(cells[2][7]) == pytest.approx(shown, abs=1e-5)

    # AC-5: no private-input value appears in the table.
    assert "7.771234" not in text and "5.551234" not in text


def test_h8_output_is_refused_inside_the_git_tree(tmp_path):
    root = Path(__file__).resolve().parents[3]
    with pytest.raises(PermissionError):
        _write_table({OUTPUT_ENV: str(root / "tests")}, tmp_path, "| x |\n")
    assert not (root / "tests" / TABLE_NAME).exists()
    # An explicit path outside the tree is honoured.
    path = _write_table({OUTPUT_ENV: str(tmp_path / "out")}, tmp_path, "| x |\n")
    assert path == tmp_path / "out" / TABLE_NAME


def test_h8_inputs_hold_no_private_value(tmp_path, monkeypatch):
    env = _private_env(tmp_path)
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    # With the private env set, the H8 inputs are still the committed synthetic
    # profile and the public price fixture.
    for day in (RUN_2026, NEW_YEAR):
        profile = _run_profile(day)
        values = {*profile["load_kwh"].values(), *profile["pv_kwh"].values()}
        assert 7.771234 not in values and 5.551234 not in values
        assert len(profile["load_kwh"]) == 4 * 96
        public = inputs.load_source_prices()
        relabelled = inputs.relabel(_run_price_days(day)[day], day)
        assert set(relabelled.values()) <= set(public.values())
    synthetic = inputs.synthetic_profile(seed=1, start=PROFILE_START, days=4)
    assert _run_profile(PROFILE_START) == synthetic
    table = _table(
        *(
            {
                "day": day,
                "regime": regime,
                "import_kwh": 1.0,
                "export_kwh": 0.5,
                "cost_eur": 0.3,
                "revenue_eur": 0.05,
                "netting_eur": 0.0,
                "net_eur": 0.25,
            }
            for day, regime in (
                (RUN_2026, REGIME_NETTING),
                (NEW_YEAR, REGIME_POST_NETTING),
            )
        )
    )
    assert re.search(r"private|history|7\.77|5\.55", table, re.I) is None
