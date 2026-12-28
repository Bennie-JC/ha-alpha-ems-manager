"""One continuous-timeline run of the reference strategies (S0, S1, S2, R).

Unlike ``run_benchmark.py`` (every month from the calibration start SoC) this
simulates each strategy ONCE over the whole bundle, so the SoC carries across
month boundaries; the months are only a reporting split of that one trace.
Parallelism is across strategies only (one process per strategy).

    python benchmarks/2026-under-2027/runners/run_continuous.py \
        --bundle /scratch/gap/model/bundle_model_15min.csv \
        --calibration "$BENCH_CALIBRATION" \
        --out /scratch/bm/run [--only S0,S1,S2,R]

Writes ``results.json`` (same schema and allow-list as the runner) and
``losses.json`` (battery conversion losses, whole year) to ``--out`` outside git.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

_SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
_REPO = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(_SCRIPTS))

import calibration_source as cs  # noqa: E402
import run_benchmark as rb  # noqa: E402
import strategies as st  # noqa: E402

from tools.simulation.privacy import check_out_path, check_sim_output  # noqa: E402

# Defaults only; the calibration file's ``reserve_frac_winter`` and
# ``reserve_winter_months`` win (the canonical calibration holds its own rule).
# The calibration's ``reserve_frac`` is the Apr-Oct reserve.
WINTER_RESERVE_FRAC = 0.40
WINTER_MONTHS = (11, 12, 1, 2, 3)


def calibration_identity(path: Path) -> dict:
    """Label and sha256 of the file bytes: the canonical label for the canonical
    calibration (kept outside git), the repo-relative path inside the repo, else
    the file name."""
    data = Path(path).read_bytes()
    resolved = Path(path).resolve()
    shown = cs.label(resolved, _REPO) or resolved.name
    return {
        "calibration_file": shown,
        "calibration_sha256": hashlib.sha256(data).hexdigest(),
    }


def winter_rule(path: Path) -> tuple[float, tuple[int, ...]]:
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    frac = float(raw.get("reserve_frac_winter", WINTER_RESERVE_FRAC))
    months = tuple(int(m) for m in raw.get("reserve_winter_months", WINTER_MONTHS))
    return frac, months


def reserve_array(cal, starts, idx, winter=WINTER_RESERVE_FRAC, months=WINTER_MONTHS):
    """Reserve (kWh) per simulated quarter, by local date, inside one timeline."""
    out = []
    for i in idx:
        frac = (
            winter if starts[i].astimezone(cal.tz).month in months else cal.reserve_frac
        )
        out.append(frac * cal.capacity_kwh)
    return out


def simulate_timevar(strategy, idx, load, pv, view, cal, reserve, soc0=None):
    """``strategies.simulate_month`` with a time-varying reserve bound.

    Same physics and order of operations. The reserve only limits discharge
    (a reserve that rises on 1 Nov never forces a grid charge); the hard floor
    and capacity are asserted every quarter, and a discharge never ends below
    min(reserve, SoC before the quarter). ``soc0`` is the SoC handed over from a
    previous part (default: the calibration start SoC).
    """
    soc = cal.start_soc_kwh if soc0 is None else soc0
    st.check_soc(soc, cal)
    tr = st.MonthTrace(start_soc=soc)
    hi = cal.capacity_kwh
    limit = cal.inverter_ac_max_kw * st.DT_H
    for t, ld, p, lo in zip(idx, load, pv, reserve, strict=True):
        want_c, want_d = strategy.act(st.Context(t, soc, ld, p, view.bind(t), cal))
        c = min(
            max(want_c, 0.0), cal.max_charge_kw * st.DT_H, (hi - soc) / cal.eff_charge
        )
        d = min(
            max(want_d, 0.0),
            cal.max_discharge_kw * st.DT_H,
            max(soc - lo, 0.0) * cal.eff_discharge,
        )
        if c > 0 and d > 0:
            c, d = (c, 0.0) if want_c >= want_d else (0.0, d)
        net = p - c + d
        if net > limit:
            d = max(0.0, d - (net - limit))
            net = p - c + d
        cur = max(0.0, net - limit)
        if -net > limit:
            c = max(0.0, c - (-net - limit))
        prev = soc
        soc += cal.eff_charge * c - d / cal.eff_discharge
        grid = ld - p + cur + c - d
        tr.curtail.append(cur)
        tr.imp.append(max(grid, 0.0))
        tr.exp.append(max(-grid, 0.0))
        tr.charge.append(c)
        tr.discharge.append(d)
        tr.soc.append(soc)
        if d > 0 and soc < min(lo, prev) - 1e-6:
            raise st.ConstraintViolation("discharge below the reserve")
        st.check_soc(soc, cal)  # reserve_frac of the calibration is the lowest bound
    st.check_ac_port(pv, tr, cal)
    return tr


def perfect_foresight_timevar(load, pv, imp_p, exp_p, cal, reserve):
    """``strategies.perfect_foresight`` with the reserve as a per-quarter lower bound.

    The seed function is re-executed from its own source with its one reserve
    line replaced, so the LP stays identical otherwise.
    """
    import inspect

    src = inspect.getsource(st.perfect_foresight)
    line = "lower[S:U] = cal.reserve_kwh"
    assert src.count(line) == 1
    ns = dict(vars(st))
    ns["RESERVE_ARR"] = reserve
    exec(src.replace(line, "lower[S:U] = RESERVE_ARR"), ns)
    return ns["perfect_foresight"](load, pv, imp_p, exp_p, cal)


def _run_strategy(args):
    name, job = args
    t0 = time.time()
    mc = rb.month_context(job)
    cal, view = mc["cal"], mc["view"]
    reserve = reserve_array(
        cal, job["starts"], job["idx"], job["winter_frac"], job["winter_months"]
    )
    if name == "R":
        tr = perfect_foresight_timevar(
            job["load"], job["pv"], mc["imp_p"], mc["exp_p"], cal, reserve
        )
    else:
        tr = simulate_timevar(
            rb.STRATEGY_CLASSES[name](),
            job["idx"],
            job["load"],
            job["pv"],
            view,
            cal,
            reserve,
        )
    return name, tr, time.time() - t0


def _slice(tr, a, b, start_soc):
    return st.MonthTrace(
        imp=tr.imp[a:b],
        exp=tr.exp[a:b],
        charge=tr.charge[a:b],
        discharge=tr.discharge[a:b],
        soc=tr.soc[a:b],
        curtail=tr.curtail[a:b],
        start_soc=start_soc,
    )


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--bundle", required=True)
    ap.add_argument("--calibration", default=None, help="default $BENCH_CALIBRATION")
    ap.add_argument("--out", required=True)
    ap.add_argument("--prices", default=str(rb.DEFAULT_PRICES))
    ap.add_argument("--only", default=",".join(rb.STRATEGY_NAMES))
    ap.add_argument("--price-known-hour", type=int, default=13)
    args = ap.parse_args(argv)
    out = Path(args.out)
    check_out_path(out)
    args.calibration = str(cs.given(args.calibration))
    cal = st.load_calibration(Path(args.calibration))
    bundle = rb.read_bundle(Path(args.bundle))
    p_starts, p_market = rb.read_prices(Path(args.prices))
    month_jobs = rb.build_jobs(
        bundle, p_starts, p_market, cal, None, args.price_known_hour
    )
    # One timeline: the months' quarters in time order (idx is ascending per month).
    whole = dict(month_jobs[0])
    whole["idx"] = [i for j in month_jobs for i in j["idx"]]
    whole["load"] = [x for j in month_jobs for x in j["load"]]
    whole["pv"] = [x for j in month_jobs for x in j["pv"]]
    assert whole["idx"] == sorted(whole["idx"])
    whole["winter_frac"], whole["winter_months"] = winter_rule(args.calibration)
    if not cal.floor_frac <= whole["winter_frac"] < 1:
        raise ValueError("reserve_frac_winter must lie between floor_frac and 1")
    names = args.only.split(",")
    with ProcessPoolExecutor(max_workers=len(names)) as pool:
        done = list(pool.map(_run_strategy, [(n, whole) for n in names]))
    traces = {n: t for n, t, _ in done}
    runtimes = {n: round(s, 1) for n, _, s in done}

    months, pos = [], 0
    soc_in = {n: traces[n].start_soc for n in names}
    for job in month_jobs:
        n_q = len(job["idx"])
        mc = rb.month_context(job)
        rows = {}
        for n in names:
            tr = _slice(traces[n], pos, pos + n_q, soc_in[n])
            rows[n] = rb.strategy_row(
                tr,
                mc["cal"],
                mc["t27"],
                mc["prices"],
                mc["fixed_eur"],
                mc["avg_import"],
                mc["tax_rate_incl_vat"],
                mc["tax_reduction_eur"],
            )
            soc_in[n] = tr.soc[-1] if tr.soc else soc_in[n]
        pos += n_q
        expected = st.month_quarters(job["month"], cal.tz)
        m = {
            "month": job["month"],
            "avg_import_price_eur_kwh": mc["avg_import"],
            "strategies": rows,
            "quarters_simulated": n_q,
            "quarters_implausible": job["implausible"],
            "quarters_negative_load": job["negative_load"],
            "quarters_missing": expected - n_q,
            "complete": expected == n_q,
            "sensor_gap_roles": [],
            "house_kwh": sum(job["load"]),
            "pv_kwh": sum(job["pv"]),
            "modelled_quarters": job["modelled_quarters"],
            "modelled": job["modelled_quarters"] > 0,
        }
        m["headline"] = m["complete"] and not m["modelled"]
        months.append(m)
    assert pos == len(whole["idx"])

    # Whole-year, same single trace: start SoC, end SoC, residual valued at the
    # year's average import price.
    mc = rb.month_context(whole)
    year = {}
    for n in names:
        r = rb.strategy_row(
            traces[n],
            mc["cal"],
            mc["t27"],
            mc["prices"],
            mc["fixed_eur"],
            mc["avg_import"],
            mc["tax_rate_incl_vat"],
            mc["tax_reduction_eur"],
        )
        year[n] = r
    results = {
        "schema_version": rb.SCHEMA_VERSION,
        "tariff_regime": "2027",
        **calibration_identity(Path(args.calibration)),
        "assumptions": {
            # fractions only: absolute battery and grid values, efficiency and wear
            # are installation data (D-0488); calibration_sha256 identifies them
            "reserve_frac": cal.reserve_frac,
            "floor_frac": cal.floor_frac,
            "start_soc_frac": cal.start_soc_frac,
            "price_known_until_hour": args.price_known_hour,
        },
        "monthly": months,
        "annual": {
            "measured_only": _agg(
                months, lambda m: m["complete"] and not m["modelled"], names
            ),
            "modelled": _agg(months, lambda m: m["complete"] and m["modelled"], names),
            "full_year": _agg(months, lambda m: m["complete"], names),
            "totals": year,
        },
    }
    check_sim_output(results)
    out.mkdir(parents=True, exist_ok=True)
    (out / "results.json").write_text(json.dumps(results, indent=2) + "\n")
    losses = {
        n: {
            "battery_loss_kwh": sum(traces[n].charge) * (1 - cal.eff_charge)
            + sum(traces[n].discharge) * (1 / cal.eff_discharge - 1),
            "min_soc_kwh": min(traces[n].soc) if traces[n].soc else None,
            "runtime_s": runtimes[n],
        }
        for n in names
    }
    (out / "losses.json").write_text(json.dumps(losses, indent=2) + "\n")
    print(json.dumps(losses))
    return 0


def _agg(months, pick, names):
    chosen = [m for m in months if pick(m)]
    out = {}
    for n in names:
        a = {k: sum(m["strategies"][n][k] for m in chosen) for k in rb.SUM_KEYS}
        a["end_soc_equal_all_months"] = all(
            m["strategies"][n]["end_soc_equal"] for m in chosen
        )
        a["reduction_exceeds_tax_owed"] = (
            a["tax_reduction_eur"] > a["energy_tax_owed_eur"]
        )
        a["months"] = len(chosen)
        out[n] = a
    return out


if __name__ == "__main__":
    sys.exit(main())
