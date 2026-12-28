"""Value of flexible EV charging and airco use on top of the battery (EUR/yr).

The official runs (S3, J_causal) take the EV, boiler and airco loads as measured.
This script moves the EV and airco energy in time and lets the same planners run
on the changed house load, with the same end SoC, calibration and 2027 tariffs.

Sub-commands (all private paths are arguments; ``--work`` and the bundle stay
outside git):

    prepare  --bundle B --work W      write 9 shifted bundles (EV, airco, both x
                                      low/central/high) plus the J baseline bundle
    run      --work W [--jobs N]      run S3 and J_causal on every variant, in
                                      parallel, one short job per variant
    collect  --work W --out DIR       aggregate to euros per year only

``prepare``, ``run`` and ``collect`` read the canonical calibration from
``--calibration`` or ``BENCH_CALIBRATION`` (outside git, sha256 checked by
``calibration_source``).

Model (a transport problem per EV session / per airco quarter, solved greedily
on the 2027 import price of the quarter; the price is the real day-ahead price,
so the shift is price-perfect: an upper bound on what a causal shifter earns,
stated next to every figure):

* EV: a session is a run of charging quarters (gaps up to ``GAP_Q`` merged). Its
  energy is re-spread over the cheapest quarters of the window [start - pre,
  end + post), at most ``cap`` per quarter (cap = the highest measured quarter,
  read from the data at run time, never written out). Energy per session is
  conserved exactly; nothing is placed outside the window.
* Airco: each quarter's energy may be pre-shifted to an earlier quarter, at most
  ``window`` quarters (comfort bandwidth), never later. Moved energy costs
  ``(1 + loss)`` (thermal storage loss). Delivered energy is conserved; a move
  only happens when it saves money. The greedy pass in time order is a heuristic,
  so the figure is a lower bound on the optimum of this model.

The bandwidth (low / central / high) is the assumption set ``BOUNDS``; the plug-in
time of the car and the comfort tolerance are NOT measured (hourly statistics
only), so they are assumptions, not results.
"""

from __future__ import annotations

import argparse
import csv
import json
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

_HERE = Path(__file__).resolve().parent
_BM = _HERE.parent
_REPO = _HERE.parents[2]
for _p in (str(_HERE), str(_REPO)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import calibration_source as cs  # noqa: E402
import run_benchmark as rb  # noqa: E402
import strategies as st  # noqa: E402

from tools.simulation.privacy import check_out_path  # noqa: E402

EPS = 1e-9
GAP_Q = 4  # charging gaps up to one hour belong to the same session
DT_H = 0.25

# Assumption sets per bound. EV: plug-in window around the measured charging span
# (quarters before the first / after the last measured charging quarter).
# Airco: how far a quarter's energy may be pre-shifted, and the thermal loss.
BOUNDS = {
    "low": {
        "ev_pre_q": 0,
        "ev_post_q": 0,
        "airco_window_q": 4,
        "airco_loss": 0.10,
        "note": "EV only reshuffled inside the measured charging span; airco 1 h "
        "pre-shift with 10 % extra energy",
    },
    "central": {
        "ev_pre_q": 8,
        "ev_post_q": 8,
        "airco_window_q": 8,
        "airco_loss": 0.05,
        "note": "EV plugged in 2 h before and 2 h after the measured span; airco "
        "2 h pre-shift with 5 % extra energy",
    },
    "high": {
        "ev_pre_q": 24,
        "ev_post_q": 24,
        "airco_window_q": 8,
        "airco_loss": 0.0,
        "note": "EV plugged in 6 h before and 6 h after the measured span; airco "
        "2 h pre-shift without storage loss",
    },
}
MEASURES = ("ev", "airco", "both")


# ------------------------------------------------------------------ model


def find_sessions(ev: list[float], gap_q: int = GAP_Q) -> list[tuple[int, int]]:
    """Half-open quarter ranges [a, b) of charging, gaps up to gap_q merged."""
    runs: list[list[int]] = []
    for i, v in enumerate(ev):
        if v > EPS:
            if runs and i - runs[-1][1] <= gap_q:
                runs[-1][1] = i + 1
            else:
                runs.append([i, i + 1])
    return [(a, b) for a, b in runs]


def shift_ev(
    ev: list[float],
    price: list[float],
    pre_q: int,
    post_q: int,
    cap: list[float],
) -> list[float]:
    """Re-spread each session's energy over the cheapest quarters of its window.

    Energy per session is conserved; no quarter exceeds ``cap[i]``; nothing leaves
    the window. A session whose window has too little free capacity (windows of
    neighbouring sessions overlap) keeps its measured profile.
    """
    n = len(ev)
    out = [0.0] * n
    for a, b in find_sessions(ev):
        energy = sum(ev[a:b])
        lo, hi = max(0, a - pre_q), min(n, b + post_q)
        free = [(i, cap[i] - out[i]) for i in range(lo, hi) if cap[i] - out[i] > EPS]
        if sum(f for _, f in free) + EPS < energy:
            for i in range(a, b):  # keep the measured profile
                out[i] += ev[i]
            continue
        left = energy
        for i, f in sorted(free, key=lambda x: (price[x[0]], x[0])):
            put = min(f, left)
            out[i] += put
            left -= put
            if left <= EPS:
                break
    return out


def shift_airco(
    airco: list[float],
    price: list[float],
    window_q: int,
    loss: float,
    cap: list[float],
) -> tuple[list[float], list[float]]:
    """Pre-shift airco energy to cheaper earlier quarters (never later).

    Returns (new electric energy, delivered energy). Delivered = the original
    energy per quarter bucket moved; electric = delivered x (1 + loss) for the
    moved part. A move happens only if it lowers the cost.
    """
    n = len(airco)
    elec = list(airco)
    delivered = list(airco)
    for t in range(n):
        x = airco[t]
        if x <= EPS:
            continue
        lo = max(0, t - window_q)
        cands = sorted(
            (s for s in range(lo, t) if price[s] * (1 + loss) < price[t]),
            key=lambda s: (price[s], s),
        )
        left = x
        for s in cands:
            room = (cap[s] - elec[s]) / (1 + loss)
            if room <= EPS:
                continue
            mv = min(room, left)
            elec[s] += mv * (1 + loss)
            elec[t] -= mv
            delivered[t] -= mv
            delivered[s] += mv
            left -= mv
            if left <= EPS:
                break
    return elec, delivered


# ------------------------------------------------------------------ I/O


def read_rows(path: Path) -> tuple[list[str], list[dict[str, str]]]:
    with path.open(encoding="utf-8", newline="") as fh:
        rd = csv.DictReader(fh)
        return list(rd.fieldnames or []), list(rd)


def write_rows(path: Path, head: list[str], rows: list[dict[str, str]]) -> None:
    with path.open("w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=head)
        w.writeheader()
        w.writerows(rows)


def import_prices(rows: list[dict[str, str]], cal_path: Path) -> list[float]:
    """2027 import price per bundle quarter (same cost module as the runner)."""
    cal = st.load_calibration(cal_path)
    p_starts, p_market = rb.read_prices(rb.DEFAULT_PRICES)
    t27 = rb._tariffs()
    regime = t27.load_regime()
    qp = t27.price_quarters(p_market, [s.astimezone(cal.tz) for s in p_starts], regime)
    by_ts = {s: q.import_price for s, q in zip(p_starts, qp, strict=True)}
    out = []
    for r in rows:
        ts = rb._utc(r["timestamp"])
        if ts not in by_ts:
            raise ValueError("bundle quarter without a price")
        out.append(by_ts[ts])
    return out


def apply_measure(
    rows: list[dict[str, str]],
    price: list[float],
    measure: str,
    bound: dict,
    ev_cap: float,
    airco_cap: float,
    limit: list[float],
) -> list[dict[str, str]]:
    """Copy of ``rows`` with the shifted loads; house_load moves by the delta."""
    ev = [float(r["ev_kwh"] or 0) for r in rows]
    ac = [float(r["airco_kwh"] or 0) for r in rows]
    house = [float(r["house_load_kwh"]) for r in rows]
    # Only the part of a load that the house-load counter really contains can be
    # moved (counter mismatch: a quarter may show less house load than EV energy).
    ev = [min(e, max(0.0, h)) for e, h in zip(ev, house, strict=True)]
    ac = [min(a, max(0.0, h - e)) for a, h, e in zip(ac, house, ev, strict=True)]
    ev2, ac2 = ev, ac
    if measure in ("ev", "both"):
        # the runner drops a quarter whose load exceeds ``limit`` (implausible):
        # a shifted load must stay below it, so the room is limit - other load
        room = [
            min(ev_cap, max(e, lim - (h - e)))
            for h, e, lim in zip(house, ev, limit, strict=True)
        ]
        ev2 = shift_ev(ev, price, bound["ev_pre_q"], bound["ev_post_q"], room)
    if measure in ("airco", "both"):
        room = [
            min(airco_cap, max(a, lim - (h + (e1 - e0) - a)))
            for h, a, e0, e1, lim in zip(house, ac, ev, ev2, limit, strict=True)
        ]
        ac2, _ = shift_airco(
            ac, price, bound["airco_window_q"], bound["airco_loss"], room
        )
    out = []
    for r, e0, e1, a0, a1 in zip(rows, ev, ev2, ac, ac2, strict=True):
        r2 = dict(r)
        r2["ev_kwh"] = f"{e1:.6f}"
        r2["airco_kwh"] = f"{a1:.6f}"
        # A quarter whose measured house load is below the moved energy (counter
        # mismatch between the house and the charger meter) cannot lose more
        # than it has: clamp at 0 (a negative load is dropped by the runner).
        d = (e1 - e0) + (a1 - a0)
        r2["house_load_kwh"] = f"{max(0.0, float(r['house_load_kwh']) + d):.6f}"
        r2["base_load_kwh"] = f"{max(0.0, float(r['base_load_kwh']) + d):.6f}"
        out.append(r2)
    return out


def truncate(rows: list[dict[str, str]], last_ts: str) -> list[dict[str, str]]:
    return [r for r in rows if r["timestamp"] <= last_ts]


# ------------------------------------------------------------------ commands

LAST_TS = "2026-12-27T15:45:00Z"  # the official trace end (S3 = 827.42)


def cmd_prepare(args) -> int:
    work = Path(args.work)
    check_out_path(work)
    work.mkdir(parents=True, exist_ok=True)
    cal_path = cs.canonical(args.calibration)
    head, rows = read_rows(Path(args.bundle))
    rows = truncate(rows, LAST_TS)
    price = import_prices(rows, cal_path)
    ev = [float(r["ev_kwh"] or 0) for r in rows]
    ac = [float(r["airco_kwh"] or 0) for r in rows]
    ev_cap, ac_cap = max(ev), max(ac)
    cal = st.load_calibration(cal_path)
    pv = [float(r["pv_kwh"]) for r in rows]
    # same plausibility bound as run_planners.build_series, with 1 % margin
    limit = [
        0.99 * ((cal.grid_limit_kw + cal.max_discharge_kw) * st.DT_H + p) for p in pv
    ]
    # baseline bundle for J (the joint run refuses EV energy in the bundle: the
    # EV stays inside house_load there, exactly as in the official J run)
    zero_ev = [dict(r, ev_kwh="0.000000") for r in rows]
    write_rows(work / "base_s3.csv", head, rows)
    write_rows(work / "base_j.csv", head, zero_ev)
    for bname, bound in BOUNDS.items():
        for m in MEASURES:
            new = apply_measure(rows, price, m, bound, ev_cap, ac_cap, limit)
            write_rows(work / f"{m}_{bname}_s3.csv", head, new)
            write_rows(
                work / f"{m}_{bname}_j.csv",
                head,
                [dict(r, ev_kwh="0.000000") for r in new],
            )
    print("prepared", len(BOUNDS) * len(MEASURES) + 1, "variants")
    return 0


def variants() -> list[str]:
    return ["base"] + [f"{m}_{b}" for b in BOUNDS for m in MEASURES]


def _run_one(
    work: Path, name: str, kind: str, repo: Path, cal_path: Path
) -> tuple[str, str, int]:
    out = work / f"out_{name}_{kind}"
    bundle = work / f"{name}_{kind}.csv"
    if kind == "s3":
        cmd = [
            sys.executable,
            str(_BM / "runners" / "run_continuous_planner.py"),
            "--bundle",
            str(bundle),
            "--calibration",
            str(cal_path),
            "--out",
            str(out),
            "--end-soc-frac",
            "0.5",
            "--worktree-parent",
            str(work / "wt"),
        ]
    else:
        cmd = [
            sys.executable,
            str(_BM / "runners" / "run_joint.py"),
            "--bundle",
            str(bundle),
            "--calibration",
            str(cal_path),
            "--out",
            str(out),
            "--only",
            "J_causal",
        ]
    log = work / f"log_{name}_{kind}.txt"
    with log.open("w") as fh:
        rc = subprocess.run(
            cmd, stdout=fh, stderr=subprocess.STDOUT, cwd=repo
        ).returncode
    return name, kind, rc


def cmd_run(args) -> int:
    work = Path(args.work)
    cal_path = cs.canonical(args.calibration)
    (work / "wt").mkdir(exist_ok=True)
    only = args.only.split(",") if args.only else variants()
    jobs = [(n, k) for n in only for k in ("s3", "j")]
    done = work / "summary.txt"
    with ThreadPoolExecutor(args.jobs) as ex:
        futs = [ex.submit(_run_one, work, n, k, _REPO, cal_path) for n, k in jobs]
        for f in futs:
            name, kind, rc = f.result()
            with done.open("a") as fh:
                fh.write(f"{name} {kind} exit {rc}\n")
            print(name, kind, "exit", rc, flush=True)
    return 0


def _total(path: Path, key: str) -> float:
    d = json.loads(path.read_text())
    return float(d["annual"]["totals"][key]["total_cost_eur"])


def measured_scale(rows: list[dict[str, str]], col: str) -> float:
    """365 / days from the first non-zero quarter of the role to the trace end."""
    first = next((i for i, r in enumerate(rows) if float(r[col] or 0) > 0), None)
    if first is None:
        return 0.0
    return 365.0 / ((len(rows) - first) * DT_H / 24.0)


def cmd_collect(args) -> int:
    work = Path(args.work)
    out = Path(args.out)
    check_out_path(out)
    cal_path = cs.canonical(args.calibration)
    _, rows = read_rows(work / "base_s3.csv")
    scale = {
        "ev": measured_scale(rows, "ev_kwh"),
        "airco": measured_scale(rows, "airco_kwh"),
    }
    cal_sha = rb_sha(cal_path)
    base = {
        "S3": _total(work / "out_base_s3" / "results.json", "S3"),
        "J_causal": _total(work / "out_base_j" / "results.json", "J_causal"),
    }
    res: dict = {}
    for b in BOUNDS:
        res[b] = {}
        for m in MEASURES:
            s3 = _total(work / f"out_{m}_{b}_s3" / "results.json", "S3")
            jc = _total(work / f"out_{m}_{b}_j" / "results.json", "J_causal")
            res[b][m] = {"S3": s3, "J_causal": jc}
    table = {}
    for b in BOUNDS:
        table[b] = {}
        for m in MEASURES:
            row = {}
            for k in ("S3", "J_causal"):
                gain = base[k] - res[b][m][k]  # saving over the measured window
                row[k] = {"saving_window_eur": round(gain, 2)}
            table[b][m] = row
        for k in ("S3", "J_causal"):
            sv = {m: table[b][m][k]["saving_window_eur"] for m in MEASURES}
            for m in ("ev", "airco"):
                table[b][m][k]["saving_eur_per_year"] = round(sv[m] * scale[m], 2)
            inter = sv["both"] - sv["ev"] - sv["airco"]
            table[b]["both"][k]["saving_eur_per_year"] = round(
                sv["ev"] * scale["ev"]
                + sv["airco"] * scale["airco"]
                + inter * scale["airco"],
                2,
            )
    # Direct price saving: the shifted house load priced at the 2027 import price,
    # the battery ignored (no re-planning). The battery already arbitrages part of
    # this price spread, so it is an upper bound on the added value.
    price = import_prices(rows, cal_path)
    house0 = [float(r["house_load_kwh"]) for r in rows]
    direct: dict = {}
    for b in BOUNDS:
        win = {}
        for m in MEASURES:
            h1 = [
                float(r["house_load_kwh"])
                for r in read_rows(work / f"{m}_{b}_s3.csv")[1]
            ]
            win[m] = sum(p * (a - c) for p, a, c in zip(price, house0, h1, strict=True))
        direct[b] = {
            "ev": {
                "saving_window_eur": round(win["ev"], 2),
                "saving_eur_per_year": round(win["ev"] * scale["ev"], 2),
            },
            "airco": {
                "saving_window_eur": round(win["airco"], 2),
                "saving_eur_per_year": round(win["airco"] * scale["airco"], 2),
            },
            "both": {
                "saving_window_eur": round(win["both"], 2),
                "saving_eur_per_year": round(
                    win["ev"] * scale["ev"] + win["airco"] * scale["airco"], 2
                ),
            },
        }
    doc = {
        "schema_version": 1,
        "status": "NON-FINAL: model result with assumed plug-in window and comfort "
        "bandwidth; the official figures stay S3 = 827.42 and J_causal = 822.68 EUR "
        "(shifted loads are not part of them)",
        "calibration_file": cs.CANONICAL_LABEL,
        "calibration_sha256": cal_sha,
        "end_soc_frac": 0.5,
        "baseline_eur": {k: round(v, 2) for k, v in base.items()},
        "bounds": BOUNDS,
        "saving_replanned": per_year_only(table),
        "saving_direct_price_no_battery": per_year_only(direct),
        "input_sha256": json.loads(Path(args.inputs).read_text())
        if args.inputs
        else {},
    }
    out.mkdir(parents=True, exist_ok=True)
    (out / "flex_ev_airco.json").write_text(json.dumps(doc, indent=2) + "\n")
    print(json.dumps({b: {m: table[b][m] for m in MEASURES} for b in BOUNDS}, indent=1))
    return 0


def per_year_only(node):
    """Drop the window savings: next to the per-year figures (or the window totals)
    they reveal the annualisation factor and so the number of measured days."""
    if isinstance(node, dict):
        return {
            k: per_year_only(v) for k, v in node.items() if k != "saving_window_eur"
        }
    return node


def rb_sha(path: Path) -> str:
    from tools.simulation.privacy import sha256_file

    return sha256_file(path)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("prepare")
    p.add_argument("--bundle", required=True)
    p.add_argument("--work", required=True)
    p = sub.add_parser("run")
    p.add_argument("--work", required=True)
    p.add_argument("--jobs", type=int, default=6)
    p.add_argument("--only", default="")
    p = sub.add_parser("collect")
    p.add_argument("--work", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--inputs", default="", help="JSON with input sha256 values")
    for sp in sub.choices.values():
        sp.add_argument("--calibration", default=None, help=f"default ${cs.ENV_VAR}")
    a = ap.parse_args(argv)
    return {"prepare": cmd_prepare, "run": cmd_run, "collect": cmd_collect}[a.cmd](a)


if __name__ == "__main__":
    raise SystemExit(main())
