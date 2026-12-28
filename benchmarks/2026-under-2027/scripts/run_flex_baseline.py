"""Measured EV and boiler baseline per month under the 2027 tariffs.

    python benchmarks/2026-under-2027/scripts/run_flex_baseline.py \
        --bundle OUT_DIR/bundle_15min.csv --calibration PRIVATE_CAL.json \
        --out RUN_DIR [--jobs 4]

Per local month, for the EV and the boiler:

* measured: the metered kWh at the metered times (hourly statistics spread flat over
  the quarters of the hour) times the 2027 all-in import price of each quarter;
* flexible (simulated): the same energy need scheduled by ``flex_loads.solve`` at
  minimal cost within the plug-in window, comfort band and grid limit.

The cost is the gross cost of the load at the import price of its quarter: PV that
happens to cover the load and the home battery are not netted (that is the job of
the joint strategy). Months before a sensor existed have no measurement (``null``).
``--out`` and a private ``--calibration`` inside a git tree are refused; the output
holds aggregates only and is checked with ``check_sim_output``.
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from concurrent.futures import ProcessPoolExecutor
from datetime import UTC, datetime
from pathlib import Path

_HERE = Path(__file__).resolve().parent
_REPO = _HERE.parents[2]
for _p in (str(_HERE), str(_REPO)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import flex_loads as fl  # noqa: E402
import run_benchmark as rb  # noqa: E402
import strategies as st  # noqa: E402

from tools.simulation.privacy import (  # noqa: E402
    PrivacyError,
    check_out_path,
    check_sim_output,
    inside_git_tree,
)

SCHEMA_VERSION = 1
MONTH_KEYS = (
    "ev_measured_kwh",
    "ev_measured_eur",
    "ev_flex_kwh",
    "ev_flex_eur",
    "ev_sessions",
    "ev_shortfall_kwh",
    "ev_clipped_kwh",
    "ev_outside_window_kwh",
    "boiler_measured_kwh",
    "boiler_measured_eur",
    "boiler_flex_kwh",
    "boiler_flex_eur",
    "boiler_shortfall_kwh_th",
    "legionella_kwh",
    "legionella_weeks",
    "legionella_shortfall_kwh",
    "quarters_without_measurement",
    "flex_shortfall_total_kwh",
)


def month_job(job: dict) -> dict:
    """Measured and simulated EV/boiler for one local month (picklable job)."""
    spec = job["spec"]
    starts = job["starts"]
    price = job["price"]
    prob = fl.build_problem(spec, starts, job["ev"], job["boiler"], job["base"])
    sched = fl.solve(prob, price)
    measured = fl.measured_cost_eur(prob, price)
    leg_eur = fl.cost_eur(sched.legionella_kwh, price)
    out = {
        "month": job["month"],
        "ev_measured_kwh": sum(prob.measured_ev_kwh),
        "ev_measured_eur": measured["ev_eur"],
        "ev_flex_kwh": sum(sched.ev_kwh),
        "ev_flex_eur": fl.cost_eur(sched.ev_kwh, price),
        "ev_sessions": len(prob.ev_need_kwh),
        "ev_shortfall_kwh": sum(sched.ev_shortfall_kwh.values()),
        "ev_clipped_kwh": prob.ev_clipped_kwh,
        "ev_outside_window_kwh": prob.ev_outside_window_kwh,
        "boiler_measured_kwh": sum(prob.measured_boiler_kwh),
        "boiler_measured_eur": measured["boiler_eur"],
        "boiler_flex_kwh": sum(sched.boiler_kwh) + sum(sched.legionella_kwh),
        "boiler_flex_eur": fl.cost_eur(sched.boiler_kwh, price) + leg_eur,
        "boiler_shortfall_kwh_th": sched.boiler_shortfall_kwh_th,
        "legionella_kwh": sum(sched.legionella_kwh),
        "legionella_weeks": len(sched.legionella_by_week),
        "legionella_shortfall_kwh": sum(sched.legionella_shortfall_kwh.values()),
        "quarters_without_measurement": job["missing"],
        "flex_shortfall_total_kwh": sched.total_shortfall_kwh,
    }
    return out


def build_jobs(bundle, p_starts, p_market, spec: fl.FlexSpec, fixed_monthly=None):
    t27 = rb._tariffs()
    regime = t27.load_regime()
    qp = t27.price_quarters(p_market, [s.astimezone(spec.tz) for s in p_starts], regime)
    imp = [q.import_price for q in qp]
    months: dict[str, list[int]] = {}
    for i, ts in enumerate(p_starts):
        months.setdefault(st.local_month(ts, spec.tz), []).append(i)
    jobs = []
    for month, idx in sorted(months.items()):
        rows = [bundle.get(p_starts[i]) for i in idx]
        if not any(r for r in rows):
            continue  # no measurement at all in this month
        missing = sum(1 for r in rows if r is None)
        get = lambda r, k: (r or {}).get(k, 0.0)  # noqa: E731
        jobs.append(
            {
                "month": month,
                "spec": spec,
                "starts": [p_starts[i] for i in idx],
                "price": [imp[i] for i in idx],
                "ev": [get(r, "ev_kwh") for r in rows],
                "boiler": [get(r, "boiler_kwh") for r in rows],
                "base": [get(r, "base_load_kwh") for r in rows],
                "missing": missing,
            }
        )
    return jobs


def first_nonzero(bundle, key: str, tz) -> str | None:
    hits = [ts for ts, r in bundle.items() if r.get(key, 0.0) > 0.0]
    return min(hits).astimezone(tz).date().isoformat() if hits else None


def run(args) -> dict:
    cal_path = Path(args.calibration)
    if inside_git_tree(cal_path) and not str(cal_path).endswith(".example.json"):
        raise PrivacyError("--calibration must not be inside a git tree")
    check_out_path(Path(args.out))
    spec = fl.load_flex_spec(cal_path)
    bundle = rb.read_bundle(Path(args.bundle))
    p_starts, p_market = rb.read_prices(Path(args.prices))
    jobs = build_jobs(bundle, p_starts, p_market, spec)
    if not jobs:
        raise ValueError("no month has measurements inside the price period")
    if args.jobs > 1:
        with ProcessPoolExecutor(max_workers=args.jobs) as pool:
            rows = list(pool.map(month_job, jobs))
    else:
        rows = [month_job(j) for j in jobs]
    ev_from = first_nonzero(bundle, "ev_kwh", spec.tz)
    bo_from = first_nonzero(bundle, "boiler_kwh", spec.tz)
    months = {}
    for r in rows:
        m = r.pop("month")
        months[m] = r
    for m, r in months.items():
        first = datetime(int(m[:4]), int(m[5:]), 1, tzinfo=spec.tz).date().isoformat()
        for role, since in (("ev", ev_from), ("boiler", bo_from)):
            if since is None or since > _month_end(m):
                for k in [k for k in r if k.startswith(role)] + (
                    ["legionella_kwh", "legionella_weeks", "legionella_shortfall_kwh"]
                    if role == "boiler"
                    else []
                ):
                    r[k] = None
            r[f"{role}_measured_from"] = since if since and since > first else None
    results = {
        "schema_version": SCHEMA_VERSION,
        "months": months,
        "ev_measured_from": ev_from,
        "boiler_measured_from": bo_from,
    }
    check_sim_output(results)
    return results


def _month_end(month: str) -> str:
    y, m = int(month[:4]), int(month[5:])
    nxt = datetime(y + (m == 12), m % 12 + 1, 1, tzinfo=UTC)
    return (nxt.date().replace(day=1)).isoformat()


def write_outputs(results: dict, out: Path) -> None:
    out.mkdir(parents=True, exist_ok=True)
    (out / "flex_baseline.json").write_text(json.dumps(results, indent=2) + "\n")
    cols = [*MONTH_KEYS, "ev_measured_from", "boiler_measured_from"]
    with (out / "flex_baseline.csv").open("w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh, lineterminator="\n")
        w.writerow(["month", *cols])
        for m, r in results["months"].items():
            w.writerow([m, *[_fmt(r.get(c)) for c in cols]])
    (out / "flex_baseline.md").write_text(markdown_table(results))


def _cell(v, digits=1):
    return "n/a" if v is None else f"{v:.{digits}f}"


def markdown_table(results: dict) -> str:
    """Per month: measured and simulated kWh and EUR for the EV and the boiler."""
    head = (
        "| Month | EV measured kWh | EV measured EUR | EV flex kWh | EV flex EUR "
        "| EV short kWh | Boiler measured kWh | Boiler measured EUR "
        "| Boiler flex kWh | Boiler flex EUR | Boiler short kWh | Notes |\n"
        "|---|---|---|---|---|---|---|---|---|---|---|---|\n"
    )
    rows = []
    for m, r in results["months"].items():
        notes = []
        for role in ("ev", "boiler"):
            if r.get(f"{role}_measured_from"):
                notes.append(f"{role} sensor from {r[f'{role}_measured_from']}")
        if r["quarters_without_measurement"]:
            notes.append(f"{r['quarters_without_measurement']} quarters unmeasured")
        short_bo = r["boiler_shortfall_kwh_th"]
        if short_bo is not None:
            short_bo += r["legionella_shortfall_kwh"]
        rows.append(
            f"| {m} | {_cell(r['ev_measured_kwh'])} | {_cell(r['ev_measured_eur'], 2)} "
            f"| {_cell(r['ev_flex_kwh'])} | {_cell(r['ev_flex_eur'], 2)} "
            f"| {_cell(r['ev_shortfall_kwh'], 2)} "
            f"| {_cell(r['boiler_measured_kwh'])} "
            f"| {_cell(r['boiler_measured_eur'], 2)} "
            f"| {_cell(r['boiler_flex_kwh'])} | {_cell(r['boiler_flex_eur'], 2)} "
            f"| {_cell(short_bo, 2)} | {'; '.join(notes) or '-'} |"
        )
    return head + "\n".join(rows) + "\n"


def _fmt(v):
    if v is None:
        return ""
    return f"{v:.4f}" if isinstance(v, float) else v


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--bundle", required=True)
    ap.add_argument("--calibration", required=True, help="calibration JSON with flex")
    ap.add_argument("--out", required=True, help="output directory outside git")
    ap.add_argument("--prices", default=str(rb.DEFAULT_PRICES))
    ap.add_argument("--jobs", type=int, default=1, help="months in parallel")
    args = ap.parse_args(argv)
    try:
        results = run(args)
    except (PrivacyError, ValueError, RuntimeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    write_outputs(results, Path(args.out))
    for m, r in results["months"].items():
        print(
            f"{m} ev {r['ev_measured_kwh']} kWh {r['ev_measured_eur']} EUR; "
            f"boiler {r['boiler_measured_kwh']} kWh {r['boiler_measured_eur']} EUR"
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
