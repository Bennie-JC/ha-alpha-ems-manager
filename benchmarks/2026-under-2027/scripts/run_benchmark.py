"""Benchmark 2026 under the 2027 rules: strategy runner (S0, S1, S2, perfect foresight).

Usage (private bundle and calibration outside git; ``--out`` outside git too)::

    python benchmarks/2026-under-2027/scripts/run_benchmark.py \
        --bundle OUT_DIR/bundle_15min.csv --calibration PRIVATE_CAL.json \
        --out RUN_DIR [--prices PATH] [--jobs 4] [--sensor-start ev=2026-06-21]

Writes ``results.json``, ``monthly.csv`` and ``annual.csv`` (aggregates only).
Every month is simulated on its own from the calibration's start SoC, so each
strategy starts every month at the same SoC and its end SoC is compared with it.
"""

from __future__ import annotations

import argparse
import csv
import importlib.util
import itertools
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

import strategies as st  # noqa: E402

from tools.simulation.privacy import (  # noqa: E402
    PrivacyError,
    check_out_path,
    check_sim_output,
    inside_git_tree,
)

SCHEMA_VERSION = 1
DEFAULT_PRICES = _HERE.parent / "prices" / "prices_nl_2026_q.csv"
OPTIONAL_LOADS = ("ev", "boiler", "airco")
STRATEGY_NAMES = ("S0", "S1", "S2", "R")
STRATEGY_CLASSES = {"S0": st.S0, "S1": st.S1, "S2": st.S2}


def _tariffs():
    spec = importlib.util.spec_from_file_location(
        "tariffs_2027", _HERE / "tariffs_2027.py"
    )
    mod = importlib.util.module_from_spec(spec)
    sys.modules["tariffs_2027"] = mod
    spec.loader.exec_module(mod)
    return mod


def _utc(text: str) -> datetime:
    return datetime.fromisoformat(text.replace("Z", "+00:00")).astimezone(UTC)


def read_prices(path: Path) -> tuple[list[datetime], list[float]]:
    starts, market = [], []
    with path.open(encoding="utf-8", newline="") as fh:
        for row in csv.DictReader(fh):
            starts.append(_utc(row["utc_start"]))
            market.append(float(row["price_eur_per_kwh_excl_vat"]))
    if any(b <= a for a, b in itertools.pairwise(starts)):
        raise ValueError("prices must be strictly increasing in time")
    return starts, market


def read_bundle(path: Path) -> dict[datetime, dict[str, float]]:
    out: dict[datetime, dict[str, float]] = {}
    with path.open(encoding="utf-8", newline="") as fh:
        for row in csv.DictReader(fh):
            out[_utc(row["timestamp"])] = {
                k: float(v) for k, v in row.items() if k != "timestamp" and v != ""
            }
    return out


def sensor_starts(
    bundle: dict, overrides: dict[str, datetime]
) -> dict[str, datetime | None]:
    """First quarter with a non-zero value per optional load role.

    A role whose column is zero everywhere has no data at all (``None``). An
    explicit ``--sensor-start`` wins over the detection.
    """
    first: dict[str, datetime | None] = {}
    for role in OPTIONAL_LOADS:
        key = f"{role}_kwh"
        hits = [ts for ts, r in bundle.items() if r.get(key, 0.0) > 0.0]
        first[role] = min(hits) if hits else None
    first.update(overrides)
    return first


def month_flags(month: str, tz, starts: dict[str, datetime | None]) -> list[str]:
    """Roles whose sensor started after the month began (zero-filled before)."""
    y, m = int(month[:4]), int(month[5:])
    month_start = datetime(y, m, 1, tzinfo=tz).astimezone(UTC)
    return [r for r, s in starts.items() if s is not None and s > month_start]


def strategy_row(
    tr,
    cal,
    t27,
    prices,
    fixed_eur: float,
    avg_import: float,
    tax_rate_incl_vat: float,
    tax_reduction_eur: float,
) -> dict:
    """Cost and check figures of one strategy trace of a month."""
    dc = sum(tr.charge) * cal.eff_charge + sum(tr.discharge) / cal.eff_discharge
    end = tr.soc[-1] if tr.soc else tr.start_soc
    variable = t27.variable_cost_eur(tr.imp, tr.exp, prices)
    wear = cal.wear_eur_per_dc_kwh * dc / 2.0
    residual = end - tr.start_soc
    value = residual * avg_import
    cost = variable + wear + fixed_eur
    # The reduction is credited in full as a fixed item (not capped). Show
    # the energy tax actually owed next to it (VAT incl., as the credit).
    tax_owed = sum(tr.imp) * tax_rate_incl_vat
    return {
        "total_cost_eur": cost,
        "variable_cost_eur": variable,
        "wear_eur": wear,
        "fixed_eur": fixed_eur,
        "energy_tax_owed_eur": tax_owed,
        "tax_reduction_eur": tax_reduction_eur,
        "reduction_exceeds_tax_owed": tax_reduction_eur > tax_owed,
        "import_kwh": sum(tr.imp),
        "export_kwh": sum(tr.exp),
        "curtailed_kwh": sum(tr.curtail),
        "cycles": dc / (2 * cal.capacity_kwh),
        "start_soc_kwh": tr.start_soc,
        "end_soc_kwh": end,
        "residual_kwh": residual,
        "end_soc_equal": abs(residual) <= 0.1,
        "residual_value_eur": value,
        "adjusted_cost_eur": cost - value,
        "min_soc_kwh": min(tr.soc) if tr.soc else tr.start_soc,
        "grid_limit_quarters": sum(
            1
            for a, b in zip(tr.imp, tr.exp, strict=True)
            if max(a, b) > cal.grid_limit_kw * st.DT_H + 1e-9
        ),
    }


def month_context(job: dict) -> dict:
    """Calibration, price view and tariff pieces shared by every strategy of a month."""
    cal = st.Calibration(**job["cal"])
    idx = job["idx"]
    t27 = _tariffs()
    regime = t27.load_regime()
    fixed = t27.fixed_items(regime, job["fixed_monthly"])
    days = len(idx) / 96.0
    imp_p = [job["imp"][i] for i in idx]
    return {
        "cal": cal,
        "view": st.PriceView(
            job["starts"], job["imp"], job["exp"], cal.tz, job["known_hour"]
        ),
        "t27": t27,
        "imp_p": imp_p,
        "exp_p": [job["exp"][i] for i in idx],
        "prices": [
            t27.QuarterPrice(job["starts"][i], 0.0, job["imp"][i], job["exp"][i])
            for i in idx
        ],
        "fixed_eur": fixed.cost_eur(days),
        "tax_rate_incl_vat": regime.energy_tax_excl * (1.0 + regime.vat),
        "tax_reduction_eur": fixed.tax_reduction_eur_year * days / 365.0,
        "avg_import": sum(imp_p) / len(imp_p) if imp_p else 0.0,
    }


def run_month(job: dict) -> dict:
    """Simulate every strategy for one month. Top-level so a process pool can run it."""
    mc = month_context(job)
    cal, view = mc["cal"], mc["view"]
    idx, load, pv = job["idx"], job["load"], job["pv"]
    rows = {}
    for name in STRATEGY_NAMES:
        if name == "R":
            tr = st.perfect_foresight(load, pv, mc["imp_p"], mc["exp_p"], cal)
        else:
            tr = st.simulate_month(STRATEGY_CLASSES[name](), idx, load, pv, view, cal)
        rows[name] = strategy_row(
            tr,
            cal,
            mc["t27"],
            mc["prices"],
            mc["fixed_eur"],
            mc["avg_import"],
            mc["tax_rate_incl_vat"],
            mc["tax_reduction_eur"],
        )
    return {
        "month": job["month"],
        "avg_import_price_eur_kwh": mc["avg_import"],
        "strategies": rows,
    }


def build_jobs(bundle, p_starts, p_market, cal, regime_fixed_monthly, known_hour):
    t27 = _tariffs()
    regime = t27.load_regime()
    qp = t27.price_quarters(p_market, [s.astimezone(cal.tz) for s in p_starts], regime)
    imp = [q.import_price for q in qp]
    exp = [q.export_price for q in qp]
    by_month: dict[str, dict] = {}
    for i, ts in enumerate(p_starts):
        row = bundle.get(ts)
        if row is None or "pv_kwh" not in row or "house_load_kwh" not in row:
            continue
        m = by_month.setdefault(
            st.local_month(ts, cal.tz),
            {
                "idx": [],
                "load": [],
                "pv": [],
                "implausible": 0,
                "negative_load": 0,
                "modelled_quarters": 0,
            },
        )
        # A counter glitch can put thousands of kWh into one hour. The load of a
        # quarter cannot exceed grid + battery + PV; such a quarter is dropped
        # (and counted), never simulated. A negative load is just as invalid
        # (a metered counter during battery export, a reset): it is dropped and
        # counted in `negative_load` too, so the month is incomplete, not wrong.
        ceiling = (cal.grid_limit_kw + cal.max_discharge_kw) * st.DT_H + row["pv_kwh"]
        if row["house_load_kwh"] < 0:
            m["negative_load"] += 1
            continue
        if row["house_load_kwh"] > ceiling:
            m["implausible"] += 1
            continue
        m["idx"].append(i)
        # "simulated" only exists in a bundle merged by model_gap.py.
        m["modelled_quarters"] += 1 if row.get("simulated", 0.0) else 0
        m["load"].append(row["house_load_kwh"])
        m["pv"].append(row["pv_kwh"])
    cal_dict = {f: getattr(cal, f) for f in st.Calibration.__dataclass_fields__}
    return [
        {
            "month": month,
            **data,
            "starts": p_starts,
            "imp": imp,
            "exp": exp,
            "cal": cal_dict,
            "fixed_monthly": regime_fixed_monthly,
            "known_hour": known_hour,
        }
        for month, data in sorted(by_month.items())
    ]


SUM_KEYS = (
    "total_cost_eur",
    "variable_cost_eur",
    "wear_eur",
    "fixed_eur",
    "energy_tax_owed_eur",
    "tax_reduction_eur",
    "import_kwh",
    "export_kwh",
    "curtailed_kwh",
    "cycles",
    "residual_kwh",
    "residual_value_eur",
    "adjusted_cost_eur",
)


def aggregate(months: list[dict], pick) -> dict:
    out = {}
    chosen = [m for m in months if pick(m)]
    for name in STRATEGY_NAMES:
        agg = {k: sum(m["strategies"][name][k] for m in chosen) for k in SUM_KEYS}
        agg["end_soc_equal_all_months"] = all(
            m["strategies"][name]["end_soc_equal"] for m in chosen
        )
        # Over the whole period, pro rata: the summed reduction against the
        # summed tax owed.
        agg["reduction_exceeds_tax_owed"] = (
            agg["tax_reduction_eur"] > agg["energy_tax_owed_eur"]
        )
        agg["months"] = len(chosen)
        out[name] = agg
    for name in STRATEGY_NAMES:
        out[name]["gap_to_perfect_foresight_eur"] = (
            out[name]["adjusted_cost_eur"] - out["R"]["adjusted_cost_eur"]
        )
    return out


def run(args) -> dict:
    cal = st.load_calibration(Path(args.calibration))
    if inside_git_tree(Path(args.calibration)) and not str(args.calibration).endswith(
        ".example.json"
    ):
        raise PrivacyError("--calibration must not be inside a git tree")
    check_out_path(Path(args.out))
    bundle = read_bundle(Path(args.bundle))
    p_starts, p_market = read_prices(Path(args.prices))
    overrides = {}
    for item in args.sensor_start or []:
        role, _, day = item.partition("=")
        if role not in OPTIONAL_LOADS:
            raise ValueError(f"--sensor-start role must be one of {OPTIONAL_LOADS}")
        overrides[role] = (
            datetime.fromisoformat(day).replace(tzinfo=cal.tz).astimezone(UTC)
        )
    starts = sensor_starts(bundle, overrides)
    jobs = build_jobs(
        bundle, p_starts, p_market, cal, args.fixed_monthly, args.price_known_hour
    )
    if not jobs:
        raise ValueError("no bundle quarter has a price")
    if args.jobs > 1:
        with ProcessPoolExecutor(max_workers=args.jobs) as pool:
            months = list(pool.map(run_month, jobs))
    else:
        months = [run_month(j) for j in jobs]
    for job, res in zip(jobs, months, strict=True):
        expected = st.month_quarters(job["month"], cal.tz)
        res["quarters_simulated"] = len(job["idx"])
        res["quarters_implausible"] = job["implausible"]
        res["quarters_negative_load"] = job["negative_load"]
        res["quarters_missing"] = expected - len(job["idx"])
        res["complete"] = res["quarters_missing"] == 0
        res["sensor_gap_roles"] = month_flags(job["month"], cal.tz, starts)
        # A month with any modelled quarter (model_gap.py) rests on a model, not
        # on measurements: it counts in the full year, never in the headline.
        res["house_kwh"] = sum(job["load"])
        res["pv_kwh"] = sum(job["pv"])
        res["modelled_quarters"] = job["modelled_quarters"]
        res["modelled"] = job["modelled_quarters"] > 0
        res["headline"] = (
            res["complete"] and not res["sensor_gap_roles"] and not res["modelled"]
        )
    results = {
        "schema_version": SCHEMA_VERSION,
        "tariff_regime": "2027",
        "assumptions": {
            # fractions only: absolute battery and grid values, efficiency and wear
            # are installation data (D-0488); calibration_sha256 identifies them
            "reserve_frac": cal.reserve_frac,
            "floor_frac": cal.floor_frac,
            "start_soc_frac": cal.start_soc_frac,
            "price_known_until_hour": args.price_known_hour,
        },
        "sensor_roles_without_data": sorted(r for r, s in starts.items() if s is None),
        "monthly": months,
        "annual": {
            "complete_months": aggregate(months, lambda m: m["complete"]),
            "headline": aggregate(months, lambda m: m["headline"]),
            # Measured months only versus the full year incl. modelled months.
            "measured_only": aggregate(
                months, lambda m: m["complete"] and not m["modelled"]
            ),
            "full_year": aggregate(months, lambda m: m["complete"]),
            "modelled": aggregate(months, lambda m: m["complete"] and m["modelled"]),
        },
    }
    check_sim_output(results)
    return results


def write_outputs(results: dict, out: Path) -> None:
    out.mkdir(parents=True, exist_ok=True)
    (out / "results.json").write_text(json.dumps(results, indent=2) + "\n")
    keys = (
        "total_cost_eur",
        "variable_cost_eur",
        "wear_eur",
        "fixed_eur",
        "energy_tax_owed_eur",
        "tax_reduction_eur",
        "reduction_exceeds_tax_owed",
        "import_kwh",
        "export_kwh",
        "curtailed_kwh",
        "cycles",
        "start_soc_kwh",
        "end_soc_kwh",
        "residual_kwh",
        "residual_value_eur",
        "adjusted_cost_eur",
    )
    with (out / "monthly.csv").open("w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh, lineterminator="\n")
        w.writerow(
            [
                "month",
                "strategy",
                "complete",
                "headline",
                "modelled",
                "sensor_gap_roles",
                *keys,
            ]
        )
        for m in results["monthly"]:
            for name, r in m["strategies"].items():
                w.writerow(
                    [
                        m["month"],
                        name,
                        m["complete"],
                        m["headline"],
                        m["modelled"],
                        "+".join(m["sensor_gap_roles"]),
                        *(
                            r[k] if isinstance(r[k], bool) else f"{r[k]:.4f}"
                            for k in keys
                        ),
                    ]
                )
    akeys = (
        *SUM_KEYS,
        "gap_to_perfect_foresight_eur",
        "end_soc_equal_all_months",
        "reduction_exceeds_tax_owed",
        "months",
    )
    with (out / "annual.csv").open("w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh, lineterminator="\n")
        w.writerow(["scope", "strategy", *akeys])
        for scope, per in results["annual"].items():
            for name, r in per.items():
                w.writerow(
                    [
                        scope,
                        name,
                        *(
                            f"{r[k]:.4f}" if isinstance(r[k], float) else r[k]
                            for k in akeys
                        ),
                    ]
                )


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument(
        "--bundle", required=True, help="bundle_15min.csv from build_bundle.py"
    )
    ap.add_argument("--calibration", required=True, help="calibration JSON (private)")
    ap.add_argument("--out", required=True, help="output directory outside git")
    ap.add_argument("--prices", default=str(DEFAULT_PRICES))
    ap.add_argument("--jobs", type=int, default=1, help="months in parallel")
    ap.add_argument("--fixed-monthly", type=float, default=None)
    ap.add_argument("--price-known-hour", type=int, default=13)
    ap.add_argument(
        "--sensor-start",
        action="append",
        metavar="ROLE=YYYY-MM-DD",
        help="first day an optional sensor (ev, boiler, airco) existed",
    )
    args = ap.parse_args(argv)
    try:
        results = run(args)
    except (PrivacyError, ValueError, st.ConstraintViolation) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    write_outputs(results, Path(args.out))
    for scope in ("complete_months", "headline"):
        for name, r in results["annual"][scope].items():
            print(
                f"{scope} {name}: cost {r['total_cost_eur']:.2f} "
                f"adj {r['adjusted_cost_eur']:.2f} "
                f"cycles {r['cycles']:.1f} gap {r['gap_to_perfect_foresight_eur']:.2f}"
            )
    return 0


if __name__ == "__main__":
    sys.exit(main())
