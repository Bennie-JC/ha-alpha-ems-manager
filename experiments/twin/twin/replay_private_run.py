"""Shielded replay of an installation snapshot: EmsLP plus financial accounting.

    python -m twin.replay_private_run --data /data --out /out

Runs on PRIVATE data. ``--data`` (or ``TWIN_PRIVATE_DATA``) is a directory with
a ``snapshot.json`` (schema: ``tests/fixtures/replay/snapshot.example.json``).
It is read only after ``--out`` passed ``ems_private_run.refuse_out``: outside
any git work tree (symlinks resolved) and outside the data directory. Only the
allow-listed aggregate ``replay_summary.json`` is written, after
``private_run.check_output`` accepted it; nothing is created otherwise. No
dates, entity ids, file names or per-quarter values reach the output (lessons
fd8e09e5, 705447b7).

Each check reports ``pass``, ``fail`` or ``not_checked`` plus aggregates. The
EmsLP objective is the cost of its FIRST plan over the plan's own length
(``diagnostics["objective_steps"]``: the quarters with known prices, not a fixed
horizon); the terminal value uses the median price of that same window. It is
compared with the realised cost of that same
window, corrected for the SoC at its end, and is ``not_checked`` when the LP
never solved. The realised round trip is compared with the span the efficiency
bands allow (low-power quarters convert worse than the top band).
"""

from __future__ import annotations

import argparse
import json
import math
import os
import sys
from pathlib import Path

import numpy as np
import pandas as pd

from .accounting import quarter_table
from .battery import BatteryParams
from .ems_private_run import _is_hex64, refuse_out
from .frame import DT_H
from .private_data import sha256_file
from .private_run import check_output
from .simulator import simulate
from .strategies import EmsLP
from .tariff import TariffParams

SCHEMA_VERSION = 1
OUT_NAME = "replay_summary.json"
SNAPSHOT_NAME = "snapshot.json"
SCENARIOS = ("auto", "2026", "2027")
SCENARIO = "auto"  # default: netting rules before the local switch date, none after
SWITCH_LOCAL = pd.Timestamp("2027-01-01")  # first local quarter without netting
MIN_DAYS = 3  # a snapshot with fewer days is refused: too small to report aggregates
TOL_EUR = 1e-6  # accounting identities (same numbers computed twice)
# Objective vs realised cost over the first plan's own window. The realised run
# re-plans every quarter (the first plan is only its first decision) and the
# end-SoC correction uses the realised window's median price, so the two differ
# by a re-planning gap that grows with the money moved in the window. Tolerance =
# an absolute floor plus a fraction of the window's gross cash flow
# (import cost + export revenue, absolute). On the synthetic fixture the gap is
# about 0.06 EUR on a gross flow of about 0.37 EUR (96 quarters), so floor 0.05 +
# 0.25 x gross = 0.14 EUR leaves headroom, while a perturbed objective of the
# size of the cost itself still fails (see the mutation test).
TOL_OBJECTIVE_FLOOR_EUR = 0.05
TOL_OBJECTIVE_FRACTION = 0.25
TOL_RTE = 0.01  # realised round trip may leave the configured band span by this much
RTE_MIN_KWH = 1.0  # below this charged volume the efficiency is not checked
BATTERY_KEYS = (
    "capacity_kwh",
    "max_charge_kw",
    "max_discharge_kw",
    "soc_min_frac",
    "soc_max_frac",
    "initial_soc_frac",
    "degradation_eur_kwh",
    "standby_w",
)
SERIES = ("load_kwh", "pv_kwh", "spot_eur_kwh")
STATUS = ("pass", "fail", "not_checked")
CHECKS = ("net_cost", "lp_objective", "wear_cost", "round_trip", "residual_value")
COUNT_KEYS = ("charge", "discharge", "buy", "sell")
# Allow-list of the output: every dict has exactly these keys.
ALLOWED_KEYS = {
    "schema_version": None,
    "scenario": None,
    "input_sha256": {"snapshot": None},
    "days": None,
    "end_soc_kwh": None,
    "volumes": {
        "quarters": dict.fromkeys(COUNT_KEYS),
        "kwh": dict.fromkeys(COUNT_KEYS),
    },
    "checks": {
        "net_cost": {"status": None, "accounting_eur": None, "summary_eur": None},
        "lp_objective": {
            "status": None,
            "objective_eur": None,
            "realised_soc_corrected_eur": None,
        },
        "wear_cost": {
            "status": None,
            "throughput_kwh": None,
            "rate_eur_kwh": None,
            "wear_eur": None,
        },
        "round_trip": {
            "status": None,
            "realised": None,
            "configured": None,
            "configured_low": None,
        },
        "residual_value": {
            "status": None,
            "soc_adjustment_eur": None,
            "expected_eur": None,
        },
    },
}


# ---------------------------------------------------------------- loading
def load_snapshot(data: Path) -> tuple[pd.DataFrame, BatteryParams, str]:
    """Read ``snapshot.json``; errors name a rule, never a value."""
    path = data / SNAPSHOT_NAME
    if not path.is_file():
        raise SystemExit(f"{SNAPSHOT_NAME} not found in --data")
    doc = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(doc, dict) or doc.get("version") != 1:
        raise SystemExit("snapshot: unsupported version")
    n = len(doc.get(SERIES[0], []))
    if n < MIN_DAYS * 96 or any(len(doc.get(k, [])) != n for k in SERIES):
        raise SystemExit(
            f"snapshot: need equal-length series of at least {MIN_DAYS} days"
        )
    try:
        idx = pd.date_range(
            pd.Timestamp(doc["start"]).tz_localize(
                doc.get("tz", "Europe/Amsterdam"), ambiguous=True
            ),
            periods=n,
            freq="15min",
        )
        cols = {k: np.asarray(doc[k], float) for k in SERIES}
    except (KeyError, TypeError, ValueError):
        raise SystemExit("snapshot: invalid start, tz or series") from None
    if (
        any(not np.isfinite(v).all() for v in cols.values())
        or (cols["load_kwh"] < 0).any()
        or (cols["pv_kwh"] < 0).any()
    ):
        raise SystemExit("snapshot: series must be finite, load and pv non-negative")
    # the LP gets the realised load and PV as forecast: plan vs accounting
    frame = pd.DataFrame(
        {
            "load_kw": cols["load_kwh"] / DT_H,
            "pv_kw": cols["pv_kwh"] / DT_H,
            "spot_eur_kwh": cols["spot_eur_kwh"],
            "load_forecast_kw": cols["load_kwh"] / DT_H,
            "pv_forecast_kw": cols["pv_kwh"] / DT_H,
        },
        index=idx,
    )
    over = doc.get("battery", {})
    if not isinstance(over, dict) or set(over) - set(BATTERY_KEYS):
        raise SystemExit("snapshot: invalid battery block")
    try:
        battery = BatteryParams(**{k: float(v) for k, v in over.items()})
    except (TypeError, ValueError):
        raise SystemExit("snapshot: invalid battery values") from None
    return frame, battery, sha256_file(path)


# ---------------------------------------------------------------- checks
def _status(ok: bool) -> str:
    return "pass" if ok else "fail"


def _r(x: float) -> float:
    return round(float(x), 4)


def scenario_tariff(frame: pd.DataFrame, scenario: str) -> TariffParams:
    """Tariff for ``scenario``; ``auto`` switches per quarter at local midnight."""
    if scenario not in SCENARIOS:
        raise ValueError(f"unknown scenario {scenario!r}")
    if scenario != "auto":
        return TariffParams.scenario(scenario)
    before = frame.index.tz_localize(None) < SWITCH_LOCAL
    return TariffParams.scenario("2027").with_early(
        TariffParams.scenario("2026"), before
    )


def build_result(data: Path, scenario: str = SCENARIO) -> dict:
    frame, battery, digest = load_snapshot(data)
    tariff = scenario_tariff(frame, scenario)
    strat = EmsLP(battery, tariff)
    res = simulate(frame, tariff, battery, strat)
    s = res.summary
    t = quarter_table(res.steps, battery)
    eta_c, eta_d = battery.lp_efficiency("top")

    chg, dis = t["ac_charged_kwh"], t["ac_discharged_kwh"]
    volumes = {
        "quarters": {
            "charge": int((chg > 1e-9).sum()),
            "discharge": int((dis > 1e-9).sum()),
            "buy": int((t["import_kwh"] > 1e-9).sum()),
            "sell": int((t["export_kwh"] > 1e-9).sum()),
        },
        "kwh": {
            "charge": _r(chg.sum()),
            "discharge": _r(dis.sum()),
            "buy": _r(t["import_kwh"].sum()),
            "sell": _r(t["export_kwh"].sum()),
        },
    }

    # 1. net cost: the accounting table against the simulator summary
    # The credit and the fixed costs are recomputed from the quarter table (kWh per
    # quarter / DT_H back to kW) and the tariff, not read from the summary.
    local_years = res.steps.index.tz_localize(None).year.to_numpy()
    credit = tariff.net_metering_credit(
        local_years,
        t["import_kwh"].to_numpy() / DT_H,
        t["export_kwh"].to_numpy() / DT_H,
        res.steps["import_price"].to_numpy(),
        res.steps["export_price"].to_numpy(),
    )
    fixed = tariff.fixed_costs(len(t) * DT_H / 24.0)
    acc = float(
        t["import_cost_eur"].sum()
        - t["export_revenue_eur"].sum()
        - credit
        + fixed
        + t["degradation_eur"].sum()
    )
    net = {
        "status": _status(abs(acc - s["total_cost_eur"]) <= TOL_EUR),
        "accounting_eur": _r(acc),
        "summary_eur": _r(s["total_cost_eur"]),
    }

    # 2. LP objective of the first plan vs the realised cost of the same window,
    # corrected the way the LP values its end SoC (terminal value of the usable energy)
    objective = strat.diagnostics.get("objective_eur")
    if objective is None or strat.diagnostics["failures"]:
        lp = {
            "status": "not_checked",
            "objective_eur": None,
            "realised_soc_corrected_eur": None,
        }
    else:
        w = res.steps.iloc[: int(strat.diagnostics["objective_steps"])]
        # the LP values only the energy above the minimum SoC at the window end
        slope = strat.terminal_frac * float(np.median(w["import_price"])) * eta_d
        cost = float(
            t["import_cost_eur"].iloc[: len(w)].sum()
            - t["export_revenue_eur"].iloc[: len(w)].sum()
        )
        cost += float(w["degradation_eur"].sum())
        end_usable = float(w["soc_kwh"].iloc[-1]) - battery.soc_min_kwh
        realised = cost - slope * end_usable
        gross = float(
            t["import_cost_eur"].iloc[: len(w)].abs().sum()
            + t["export_revenue_eur"].iloc[: len(w)].abs().sum()
        )
        tol = TOL_OBJECTIVE_FLOOR_EUR + TOL_OBJECTIVE_FRACTION * gross
        lp = {
            "status": _status(abs(realised - objective) <= tol),
            "objective_eur": _r(objective),
            "realised_soc_corrected_eur": _r(realised),
        }

    # 3. wear cost = throughput x configured rate
    wear = float(t["degradation_eur"].sum())
    thr = float(t["dc_discharged_kwh"].sum())
    wear_c = {
        "status": _status(abs(wear - thr * battery.degradation_eur_kwh) <= TOL_EUR),
        "throughput_kwh": _r(thr),
        "rate_eur_kwh": _r(battery.degradation_eur_kwh),
        "wear_eur": _r(wear),
    }

    # 4. realised round trip: AC out (plus the stored-energy change, as AC) over AC in
    d_soc = s["end_soc_kwh"] - battery.initial_soc_kwh
    top = eta_c * eta_d
    low = min(e for _, e in battery.charge_eff_bands) * min(
        e for _, e in battery.discharge_eff_bands
    )
    if chg.sum() < RTE_MIN_KWH:
        rt = {
            "status": "not_checked",
            "realised": None,
            "configured": _r(top),
            "configured_low": _r(low),
        }
    else:
        real = float((dis.sum() + d_soc * eta_d) / chg.sum())
        rt = {
            "status": _status(low - TOL_RTE <= real <= top + TOL_RTE),
            "realised": _r(real),
            "configured": _r(top),
            "configured_low": _r(low),
        }

    # 5. residual value of the end SoC, as the simulator and the accounting value it
    expected = -d_soc * float(res.steps["import_price"].mean()) * eta_d
    got = s["soc_adjusted_total_eur"] - s["total_cost_eur"]
    resid = {
        "status": _status(abs(got - expected) <= TOL_EUR),
        "soc_adjustment_eur": _r(got),
        "expected_eur": _r(expected),
    }

    return {
        "schema_version": SCHEMA_VERSION,
        "scenario": scenario,
        "input_sha256": {"snapshot": digest},
        "days": math.ceil(len(frame) / 96),
        "end_soc_kwh": _r(s["end_soc_kwh"]),
        "volumes": volumes,
        "checks": {
            "net_cost": net,
            "lp_objective": lp,
            "wear_cost": wear_c,
            "round_trip": rt,
            "residual_value": resid,
        },
    }


def check_schema(obj, schema=ALLOWED_KEYS, trail: str = "") -> None:
    """Refuse ``obj`` unless its dict keys equal the allow-list; errors name a path."""
    if schema is None:
        if isinstance(obj, (dict, list, tuple)):
            raise ValueError(f"unexpected structure at {trail or '/'}")
        return
    if not isinstance(obj, dict) or set(obj) != set(schema):
        raise ValueError(f"unexpected keys at {trail or '/'}")
    for k, sub in schema.items():
        check_schema(obj[k], sub, f"{trail}/{k}")
    for name in CHECKS if trail == "/checks" else ():
        if obj[name]["status"] not in STATUS:
            raise ValueError(f"unexpected status at {trail}/{name}")
    if trail == "/input_sha256" and not _is_hex64(obj["snapshot"]):
        raise ValueError("input_sha256 values must be 64-hex digests")


def write_result(result: dict, out: Path) -> Path:
    """Guard first, then create ``out`` and write; a refusal creates nothing."""
    check_schema(result)
    check_output(result)
    text = json.dumps(result, indent=2, sort_keys=True) + "\n"
    out.mkdir(parents=True, exist_ok=True)
    path = out / OUT_NAME
    path.write_text(text)
    return path


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        prog="python -m twin.replay_private_run", description=__doc__.split("\n\n")[0]
    )
    ap.add_argument(
        "--data",
        default=os.environ.get("TWIN_PRIVATE_DATA"),
        help="private snapshot dir (default: env TWIN_PRIVATE_DATA)",
    )
    ap.add_argument(
        "--out",
        required=True,
        help="output directory outside any git work tree and outside --data",
    )
    ap.add_argument(
        "--scenario",
        choices=SCENARIOS,
        default=SCENARIO,
        help="tariff rules: auto = netting before 2027-01-01 local time, none after",
    )
    args = ap.parse_args(argv)
    if not args.data:
        raise SystemExit("--data is required (or env TWIN_PRIVATE_DATA)")
    reason = refuse_out(Path(args.out), Path(args.data))
    if reason:
        raise SystemExit(reason)
    result = build_result(Path(args.data), args.scenario)
    write_result(result, Path(args.out))
    failed = sum(c["status"] == "fail" for c in result["checks"].values())
    print(f"wrote {OUT_NAME} ({failed} failed checks)", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
