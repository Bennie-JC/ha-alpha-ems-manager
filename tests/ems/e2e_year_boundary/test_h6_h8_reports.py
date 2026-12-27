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
* H8 runs the production gate and accounting twice on two local dates with the
  same public prices (P-2225 ``relabel``) and the same synthetic profile. The
  harness is bound to 31-12..3-1 and one run per test, so the clock is not moved
  there; the regime is decided by the local date alone (``build_tariff_gate``).

Inputs are public prices and the seeded synthetic profile: the table holds no
home data. Nothing in ``custom_components/`` is patched.
"""

from __future__ import annotations

import datetime as dt
import math
import os
import re
from itertools import pairwise
from pathlib import Path

import pytest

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
    build_tariff_gate,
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


# ---------------------------------------------------------------- H6: day reports
async def test_h6_day_reports_exist_once_and_aggregate_once(harness):
    c = harness.coordinator
    store = c.finance_day_store
    seen: dict[str, list[str]] = {}
    # Quarter-by-quarter: the 31-12 report must not exist before it is sealed
    # (23:45 round), appears at the 00:00 round and is never rewritten or doubled.
    for _ in range(h.ROUNDS + 2):
        record = (await harness.run_rounds(1))[0]
        seen[record.local.strftime("%d-%m %H:%M")] = list(store.days())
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
        assert sum(v["days"] for v in aggregate(rows, "week").values()) == 2
        assert math.fsum(v[field] for v in by_year.values()) == pytest.approx(total)
        assert math.fsum(v[field] for v in by_month.values()) == pytest.approx(total)
    # The same two rows fed twice would double the aggregate: the guard is real.
    assert aggregate(rows + rows, "year")["2026"]["days"] == 2

    # The daily saving series (cost without battery minus actual cost) steps by
    # exactly one day's value across the boundary.
    daily = [r.cost_without_battery_eur - r.actual_net_cost_eur for r in rows]
    cumulative = [math.fsum(daily[: i + 1]) for i in range(2)]
    assert cumulative[1] - cumulative[0] == pytest.approx(daily[1])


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
def _regime(day: dt.date) -> str:
    starts = inputs.day_quarters(day)
    gate = build_tariff_gate(starts, AMS, {}, [], [False] * 96, False, None, True)
    assert gate is not None
    assert gate.regime_start == gate.regime_end
    return gate.regime_start


def _settle_day(day: dt.date, expected_regime: str, profile) -> dict:
    """The same source prices and profile placed on ``day``; production accounting."""
    regime = _regime(day)
    assert regime == expected_regime
    load, pv, starts = _profile_day(profile, day, 1)  # profile day 1-1 for both runs
    flows, _ = _flows(day, load, pv, starts, 1.0)
    prices = _prices(day, inputs.DAY_MAP[NEW_YEAR])
    imp = math.fsum(f.grid_import_kwh for f in flows)
    exp = math.fsum(f.grid_export_kwh for f in flows)
    cost = math.fsum(
        p[0] * f.grid_import_kwh for f, p in zip(flows, prices, strict=True)
    )
    revenue = math.fsum(
        p[1] * f.grid_export_kwh for f, p in zip(flows, prices, strict=True)
    )
    credit = 0.0
    if regime == REGIME_NETTING:
        credit = netting_credit(
            [day.year] * 96,
            [f.grid_import_kwh for f in flows],
            [f.grid_export_kwh for f in flows],
            [p[0] for p in prices],
            [p[1] for p in prices],
        )
    return {
        "day": day,
        "regime": regime,
        "import_kwh": imp,
        "export_kwh": exp,
        "cost_eur": cost,
        "revenue_eur": revenue,
        "netting_eur": credit,
        "net_eur": cost - revenue - credit,
    }


def _h8_runs():
    profile = inputs.synthetic_profile(seed=1)  # synthetic only, never the env
    run26 = _settle_day(dt.date(2026, 12, 30), REGIME_NETTING, profile)
    run27 = _settle_day(NEW_YEAR, REGIME_POST_NETTING, profile)
    return run26, run27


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


def _write_table(env, default: Path) -> tuple[Path, str]:
    run26, run27 = _h8_runs()
    folder = _output_dir(env, default)
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / TABLE_NAME
    text = _table(run26, run27)
    path.write_text(text, encoding="utf-8")
    return path, text


def test_h8_regime_difference_table(tmp_path):
    run26, run27 = _h8_runs()
    # Same inputs, different regime: identical flows, so only the regime differs.
    assert run26["import_kwh"] == pytest.approx(run27["import_kwh"])
    assert run26["export_kwh"] == pytest.approx(run27["export_kwh"])
    assert run26["regime"] == REGIME_NETTING
    assert run27["regime"] == REGIME_POST_NETTING
    assert run26["netting_eur"] > 0.0 and run27["netting_eur"] == 0.0

    path, text = _write_table(os.environ | {OUTPUT_ENV: ""}, tmp_path)
    assert path.parent == tmp_path and path.read_text(encoding="utf-8") == text

    # Well-formed: header, separator, two data rows with 9 cells each.
    rows = text.strip().splitlines()
    assert len(rows) == 4
    cells = [[c.strip() for c in r.strip("|").split("|")] for r in rows]
    assert all(len(c) == 9 for c in cells)
    assert set(rows[1].replace("|", "")) == {"-"}
    assert cells[0][-1] == "Difference EUR" and cells[0][2] == "Import kWh"
    for row in cells[2:]:
        for cell in row[2:8]:
            float(cell)

    # AC-4: the difference is net(2027) minus net(2026) within 1e-6.
    shown = float(cells[3][-1])
    assert cells[2][-1] == ""
    assert shown == pytest.approx(run27["net_eur"] - run26["net_eur"], abs=1e-6)
    assert float(cells[3][7]) - float(cells[2][7]) == pytest.approx(shown, abs=1e-5)
    assert shown > 0.0  # losing the netting credit costs money


def test_h8_output_is_refused_inside_the_git_tree(tmp_path):
    root = Path(__file__).resolve().parents[3]
    with pytest.raises(PermissionError):
        _write_table({OUTPUT_ENV: str(root / "tests")}, tmp_path)
    assert not (root / "tests" / TABLE_NAME).exists()
    # An explicit path outside the tree is honoured.
    path, _ = _write_table({OUTPUT_ENV: str(tmp_path / "out")}, tmp_path)
    assert path == tmp_path / "out" / TABLE_NAME


def test_h8_table_holds_no_private_input(tmp_path):
    private = tmp_path / "private"
    private.mkdir()
    (private / inputs.PRIVATE_FILE).write_text(
        "timestamp_utc,load_kwh,pv_kwh\n"
        "2026-12-31T00:00:00Z,7.771234,5.551234\n"
        "2027-01-01T00:00:00Z,7.771234,5.551234\n",
        encoding="utf-8",
    )
    env = {inputs.PRIVATE_ENV: str(private), OUTPUT_ENV: str(tmp_path / "out")}
    _path, text = _write_table(env, tmp_path)
    assert "7.771234" not in text and "5.551234" not in text
    # Every number comes from public prices and the committed synthetic profile.
    reference = _table(*_h8_runs())
    assert text == reference
    assert re.search(r"private|history", text, re.I) is None
