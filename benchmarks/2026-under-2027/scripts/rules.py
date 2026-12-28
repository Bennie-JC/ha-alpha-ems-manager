"""Rule-based battery strategies a household could set by hand (S6, S7, S8).

Three fixed rules, compared under exactly the runner's accounting with S0 (no
battery), S3 (planner beta.113) and J_causal:

- ``S6-night``  night charging: charge from the grid in the cheapest quarters of
  a fixed night window up to a target SoC, never discharge inside that window,
  and cover own use (PV surplus in, deficit out) the rest of the day.
- ``S7-hold``   hold until the evening peak: PV surplus always charges, but the
  battery never discharges outside a fixed evening/night window; inside it, it
  covers own use. No grid charging.
- ``S8-export`` active export: own use as S2, plus discharge at full power to
  the grid whenever the export price of the current quarter reaches a fixed
  threshold. No grid charging.

Fairness (same rules as every other strategy):

- Physics, reserve and floor: ``runners/run_continuous.simulate_timevar`` (the
  wrapper used for the official S0-S2), with the reserve per quarter by date
  from the calibration (``reserve_array``: winter reserve in Nov-Mar, the
  calibration's ``reserve_frac`` otherwise). It raises ``ConstraintViolation``
  on any discharge below the reserve and on any SoC outside floor/capacity; the
  run re-checks every quarter and records the outcome.
- Accounting: ``run_benchmark.strategy_row`` (2027 tariffs incl. markups, wear
  per DC kWh discharged, fixed items, the tax reduction x (1 + VAT) as in
  ``ems/comparison/simulator.py``) on one continuous timeline, months only a
  reporting split.
- Hard end SoC: as the official planner runs (``--end-soc-frac``; default the
  calibration's ``end_soc_frac``), the SoC at the trace end equals the start
  (``EndSoC``: in the last ``window_q`` quarters own-use discharge stops at the
  target and the move needed to land exactly on it is forced, at the latest
  possible quarters). The real run
  asserts the end difference is below 1e-6 kWh.
- Causal: prices only through ``BoundPrices`` (D+1 visible from 13:00 local);
  the rules use the measured load and PV of the current quarter only.

    python benchmarks/2026-under-2027/scripts/rules.py \\
        --bundle /scratch/gap/model/bundle_model_15min.csv \\
        --out /scratch/private/run_rules \\
        [--calibration PATH (default $BENCH_CALIBRATION)] \\
        [--input LABEL=PATH ...]

Writes ``rules.json`` and ``rules.md`` (euro figures and ratios only, checked
with ``check_sim_output`` and ``check_euro_only``) to ``--out`` outside git.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import sys
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path

_BASE = Path(__file__).resolve().parents[1]
_REPO = _BASE.parents[1]
for _p in (_BASE / "scripts", _BASE / "runners", _REPO):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import calibration_source as cs  # noqa: E402
import run_benchmark as rb  # noqa: E402
import run_continuous as rc  # noqa: E402
import strategies as st  # noqa: E402

from tools.simulation.privacy import check_out_path, check_sim_output  # noqa: E402

RESULTS = _BASE / "results"
COMPARE = {
    # comparison strategy -> committed group file (official hard-end figures)
    "S0": "reference.json",
    "S3": "s3.json",
    "J_causal": "joint.json",
}
EURO_KEYS = (
    "total_cost_eur",
    "adjusted_cost_eur",
    "variable_cost_eur",
    "import_cost_eur",
    "export_revenue_eur",
    "wear_eur",
    "fixed_eur",
    "energy_tax_owed_eur",
    "tax_reduction_eur",
    "residual_value_eur",
)


# --------------------------------------------------------------------------
# Parameters (explicit, chosen before the run, not fitted on the 2026 data)
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class NightParams:
    """S6-night: grid charging in the cheapest quarters of a night window."""

    night_start_hour: int = 0  # local, inclusive
    night_end_hour: int = 6  # local, exclusive
    target_soc_frac: float = 1.0  # charge up to this share of capacity
    months: tuple[int, ...] = (10, 11, 12, 1, 2, 3)  # local months with night charging


@dataclass(frozen=True)
class HoldParams:
    """S7-hold: discharge only in a fixed evening window (wraps midnight)."""

    discharge_start_hour: int = 17  # local, inclusive
    discharge_end_hour: int = 7  # local, exclusive (next morning)


@dataclass(frozen=True)
class ExportParams:
    """S8-export: discharge to the grid at full power above a price threshold."""

    export_threshold_eur_kwh: float = 0.30  # all-in 2027 export price


@dataclass(frozen=True)
class EndParams:
    """Hard end SoC steering, shared by all three rules (``end_soc_frac`` None:
    the calibration's ``end_soc_frac``, else its ``start_soc_frac``)."""

    end_soc_frac: float | None = None
    window_q: int = 96  # last 24 h


HEADLINE = {
    "S6-night": NightParams(),
    "S7-hold": HoldParams(),
    "S8-export": ExportParams(),
}
# Parameter variants: sensitivity only, never a headline figure.
SENSITIVITY = {
    "S6-night-allyear": NightParams(months=tuple(range(1, 13))),
    "S6-night-t60": NightParams(target_soc_frac=0.6),
    "S7-hold-evening": HoldParams(discharge_end_hour=0),
    "S8-export-t25": ExportParams(export_threshold_eur_kwh=0.25),
    "S8-export-t40": ExportParams(export_threshold_eur_kwh=0.40),
}


def _in_window(hour: int, start: int, end: int) -> bool:
    """``start <= hour < end`` on a 24 h clock; ``end <= start`` wraps midnight."""
    if start < end:
        return start <= hour < end
    return hour >= start or hour < end


def _own_use(ctx: st.Context) -> tuple[float, float]:
    """S2 self-consumption request: PV surplus in, deficit out, at battery power."""
    cal = ctx.cal
    net = ctx.pv_kwh - ctx.load_kwh
    cap_c = cal.max_charge_kw * st.DT_H
    cap_d = cal.max_discharge_kw * st.DT_H
    return min(max(net, 0.0), cap_c), min(max(-net, 0.0), cap_d)


# --------------------------------------------------------------------------
# Strategies
# --------------------------------------------------------------------------


@dataclass
class NightCharge(st.Strategy):
    params: NightParams
    local: list  # local datetime per price index (public timestamps)
    name: str = "S6-night"

    def _active(self, t: int) -> bool:
        lt = self.local[t]
        p = self.params
        return lt.month in p.months and _in_window(
            lt.hour, p.night_start_hour, p.night_end_hour
        )

    def act(self, ctx):
        if not self._active(ctx.t):
            return _own_use(ctx)
        cal, p = ctx.cal, self.params
        need_ac = max(p.target_soc_frac * cal.capacity_kwh - ctx.soc_kwh, 0.0)
        need_ac /= cal.eff_charge
        per_q = cal.max_charge_kw * st.DT_H
        # Grid import limit: house load + charge - PV must stay below it.
        per_q = min(
            per_q, max(cal.grid_limit_kw * st.DT_H - ctx.load_kwh + ctx.pv_kwh, 0)
        )
        if need_ac <= st.EPS or per_q <= st.EPS:
            return 0.0, 0.0
        # Remaining quarters of this night window whose price is published.
        window = []
        k = ctx.t
        while k < len(self.local) and k < ctx.prices.visible and self._active(k):
            window.append((ctx.prices.import_price(k), k))
            k += 1
        n = math.ceil(need_ac / (cal.max_charge_kw * st.DT_H) - 1e-9)
        cheapest = {k for _, k in sorted(window)[:n]}
        if ctx.t in cheapest:
            return min(need_ac, per_q), 0.0
        return 0.0, 0.0  # hold inside the night window


@dataclass
class EveningHold(st.Strategy):
    params: HoldParams
    local: list
    name: str = "S7-hold"

    def act(self, ctx):
        c, d = _own_use(ctx)
        p = self.params
        if not _in_window(
            self.local[ctx.t].hour, p.discharge_start_hour, p.discharge_end_hour
        ):
            d = 0.0
        return c, d


@dataclass
class ActiveExport(st.Strategy):
    params: ExportParams
    local: list
    name: str = "S8-export"

    def act(self, ctx):
        if ctx.prices.export_price(ctx.t) >= self.params.export_threshold_eur_kwh:
            return 0.0, ctx.cal.max_discharge_kw * st.DT_H
        return _own_use(ctx)


@dataclass
class EndSoC(st.Strategy):
    """Hard end SoC around any rule: SoC at the trace end equals ``target_kwh``.

    In the last ``window_q`` quarters own-use discharge stops at the target, and
    the SoC after each quarter is clamped into the band from which the target
    is still reachable at full power: ``[T - (r-1) up, T + (r-1) down]`` with
    ``r`` quarters left. The last quarter therefore lands exactly on ``T``.
    """

    inner: st.Strategy
    pos: dict  # price index -> position in the simulated timeline
    n: int  # simulated quarters
    target_kwh: float
    window_q: int
    name: str = field(default="")

    def act(self, ctx):
        c, d = self.inner.act(ctx)
        r = self.n - self.pos[ctx.t]  # quarters left, this one included
        if r > self.window_q:
            return c, d
        cal, soc, tgt = ctx.cal, ctx.soc_kwh, self.target_kwh
        up = cal.max_charge_kw * st.DT_H * cal.eff_charge
        down = cal.max_discharge_kw * st.DT_H / cal.eff_discharge
        post = soc + c * cal.eff_charge - d / cal.eff_discharge
        lo = max(tgt - (r - 1) * up, min(tgt, soc))
        hi = max(tgt + (r - 1) * down, lo)
        post = min(max(post, lo), hi)
        if post >= soc:
            return (post - soc) / cal.eff_charge, 0.0
        return 0.0, (soc - post) * cal.eff_discharge


def make_strategy(name: str, params, local: list) -> st.Strategy:
    kind = {
        NightParams: NightCharge,
        HoldParams: EveningHold,
        ExportParams: ActiveExport,
    }
    s = kind[type(params)](params=params, local=local)
    s.name = name
    return s


# --------------------------------------------------------------------------
# Run
# --------------------------------------------------------------------------


def whole_job(bundle_path: Path, cal: st.Calibration, prices: Path, known_hour: int):
    bundle = rb.read_bundle(bundle_path)
    p_starts, p_market = rb.read_prices(prices)
    month_jobs = rb.build_jobs(bundle, p_starts, p_market, cal, None, known_hour)
    whole = dict(month_jobs[0])
    whole["idx"] = [i for j in month_jobs for i in j["idx"]]
    whole["load"] = [x for j in month_jobs for x in j["load"]]
    whole["pv"] = [x for j in month_jobs for x in j["pv"]]
    if whole["idx"] != sorted(whole["idx"]):
        raise ValueError("bundle quarters are not in time order")
    return whole, month_jobs


def check_reserve_and_floor(tr, reserve, cal) -> int:
    """Count quarters breaking the floor, capacity or (when discharging) the reserve."""
    bad, prev = 0, tr.start_soc
    for soc, d, lo in zip(tr.soc, tr.discharge, reserve, strict=True):
        outside = soc < cal.floor_kwh - 1e-6 or soc > cal.capacity_kwh + 1e-6
        below_reserve = d > 0 and soc < min(lo, prev) - 1e-6
        bad += outside or below_reserve
        prev = soc
    return bad


def simulate(name, params, whole, cal, end: EndParams, winter):
    mc = rb.month_context(whole)
    local = [s.astimezone(cal.tz) for s in whole["starts"]]
    pos = {t: k for k, t in enumerate(whole["idx"])}
    reserve = rc.reserve_array(cal, whole["starts"], whole["idx"], *winter)
    strat = EndSoC(
        inner=make_strategy(name, params, local),
        pos=pos,
        n=len(whole["idx"]),
        target_kwh=end.end_soc_frac * cal.capacity_kwh,
        window_q=end.window_q,
        name=name,
    )
    tr = rc.simulate_timevar(
        strat, whole["idx"], whole["load"], whole["pv"], mc["view"], cal, reserve
    )
    return tr, reserve


def euro_row(row: dict, tr, mc) -> dict:
    """The runner's cost breakdown in EUR only (no kWh), plus the end-SoC flag."""
    imp_cost = sum(
        e * p.import_price for e, p in zip(tr.imp, mc["prices"], strict=True)
    )
    exp_rev = sum(e * p.export_price for e, p in zip(tr.exp, mc["prices"], strict=True))
    out = {k: row[k] for k in EURO_KEYS if k in row}
    out["import_cost_eur"] = imp_cost
    out["export_revenue_eur"] = exp_rev
    out["reduction_exceeds_tax_owed"] = row["reduction_exceeds_tax_owed"]
    out["end_soc_equal"] = row["end_soc_equal"]
    return out


def _slices(tr, month_jobs):
    pos, soc = 0, tr.start_soc
    for job in month_jobs:
        n_q = len(job["idx"])
        part = rc._slice(tr, pos, pos + n_q, soc)
        soc = part.soc[-1] if part.soc else soc
        pos += n_q
        yield job, part


def load_comparison(results_dir: Path | None) -> dict:
    """Official totals per comparison strategy from the committed group files."""
    if results_dir is None:
        return {}
    out = {}
    for name, fname in COMPARE.items():
        path = Path(results_dir) / fname
        doc = json.loads(path.read_text(encoding="utf-8"))
        total = doc["annual"]["totals"][name]["total_cost_eur"]
        monthly = {
            m["month"]: m["strategies"][name]["total_cost_eur"]
            for m in doc["monthly"]
            if name in m["strategies"]
        }
        out[name] = {
            "label": f"results {fname.removesuffix('.json')}",
            "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
            "total_cost_eur": total,
            "monthly": monthly,
        }
    return out


def _delta(value: float, ref: dict, month: str | None = None) -> dict:
    out = {}
    for name, c in ref.items():
        base = c["total_cost_eur"] if month is None else c["monthly"].get(month)
        if base is not None:
            out[name] = value - base
    return out


def _sha(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def run(
    bundle: Path,
    calibration: Path,
    prices: Path = rb.DEFAULT_PRICES,
    results_dir: Path | None = RESULTS,
    end: EndParams | None = None,
    known_hour: int = 13,
    extra_inputs: list[tuple[str, Path]] = (),
    strategies: dict | None = None,
    sensitivity: dict | None = None,
) -> dict:
    end = EndParams() if end is None else end
    if end.end_soc_frac is None:
        raw = json.loads(Path(calibration).read_text(encoding="utf-8"))
        frac = raw.get("end_soc_frac", raw.get("start_soc_frac"))
        end = replace(end, end_soc_frac=float(frac))
    strategies = HEADLINE if strategies is None else strategies
    sensitivity = SENSITIVITY if sensitivity is None else sensitivity
    cal = st.load_calibration(Path(calibration))
    winter = rc.winter_rule(Path(calibration))
    if not cal.floor_frac <= winter[0] < 1:
        raise ValueError("reserve_frac_winter must lie between floor_frac and 1")
    if not max(cal.reserve_frac, winter[0]) <= end.end_soc_frac <= 1:
        raise ValueError("end_soc_frac must lie between the reserve and 1")
    whole, month_jobs = whole_job(Path(bundle), cal, Path(prices), known_hour)
    ref = load_comparison(results_dir)
    mc_year = rb.month_context(whole)
    month_ctx = [rb.month_context(j) for j in month_jobs]

    def row_of(tr, mc):
        return rb.strategy_row(
            tr,
            mc["cal"],
            mc["t27"],
            mc["prices"],
            mc["fixed_eur"],
            mc["avg_import"],
            mc["tax_rate_incl_vat"],
            mc["tax_reduction_eur"],
        )

    traces, checks = {}, {}
    for name, params in {**strategies, **sensitivity}.items():
        tr, reserve = simulate(name, params, whole, cal, end, winter)
        traces[name] = tr
        end_soc = tr.soc[-1] if tr.soc else tr.start_soc
        end_diff = end_soc - end.end_soc_frac * cal.capacity_kwh
        if abs(end_diff) > 1e-6:
            raise st.ConstraintViolation(f"{name}: end SoC misses the target")
        checks[name] = {
            "start_soc_frac": tr.start_soc / cal.capacity_kwh,
            "end_soc_frac": end_soc / cal.capacity_kwh,
            "end_soc_equal": abs(end_diff) <= 1e-6,
            "quarters_differing": check_reserve_and_floor(tr, reserve, cal),
            "verdict": "reserve and floor held in every quarter",
        }
        if checks[name]["quarters_differing"]:
            raise st.ConstraintViolation(f"{name}: reserve or floor broken")

    # S0 through the same pipeline: proves the bundle equals the official one.
    s0 = rc.simulate_timevar(
        st.S0(),
        whole["idx"],
        whole["load"],
        whole["pv"],
        mc_year["view"],
        cal,
        rc.reserve_array(cal, whole["starts"], whole["idx"], *winter),
    )
    s0_total = row_of(s0, mc_year)["total_cost_eur"]

    monthly = []
    sliced = {n: list(_slices(traces[n], month_jobs)) for n in strategies}
    for k, job in enumerate(month_jobs):
        rows = {}
        for n in strategies:
            part = sliced[n][k][1]
            r = euro_row(row_of(part, month_ctx[k]), part, month_ctx[k])
            r["delta_vs_baseline"] = _delta(r["total_cost_eur"], ref, job["month"])
            rows[n] = r
        expected = st.month_quarters(job["month"], cal.tz)
        monthly.append(
            {
                "month": job["month"],
                "complete": expected == len(job["idx"]),
                "modelled": job["modelled_quarters"] > 0,
                "strategies": rows,
            }
        )

    totals = {}
    for n in strategies:
        r = euro_row(row_of(traces[n], mc_year), traces[n], mc_year)
        r["delta_vs_baseline"] = _delta(r["total_cost_eur"], ref)
        totals[n] = r
    sens = {}
    for n in sensitivity:
        r = row_of(traces[n], mc_year)
        sens[n] = {
            "label": "sensitivity, not headline (parameter variant)",
            "total_cost_eur": r["total_cost_eur"],
            "delta_vs_baseline": _delta(r["total_cost_eur"], ref),
        }

    inputs = [
        {"label": "bundle", "sha256": _sha(bundle)},
        {"label": "prices", "sha256": _sha(prices)},
        {"label": "calibration", "sha256": _sha(calibration)},
        *({"label": lab, "sha256": _sha(p)} for lab, p in extra_inputs),
        *({"label": c["label"], "sha256": c["sha256"]} for c in ref.values()),
    ]
    t27 = rb._tariffs()
    doc = {
        "schema_version": rb.SCHEMA_VERSION,
        "tariff_regime": "2027",
        **rc.calibration_identity(Path(calibration)),
        "tariff_module_sha256": _sha(Path(t27.__file__)),
        "inputs": inputs,
        "assumptions": {
            "kind": "causal rule (fixed hand setting)",
            "end_condition": "hard",
            "end_soc_frac": end.end_soc_frac,
            "window": end.window_q,
            "price_known_until_hour": known_hour,
            "reserve_rule": (
                "reserve by local date: reserve_frac_winter in reserve_winter_months, "
                "reserve_frac otherwise (calibration); floor_frac hard floor"
            ),
            "wear_convention": "runner: wear rate x (DC charged + DC discharged) / 2",
            "parameters": {n: _params(p) for n, p in strategies.items()},
        },
        "end_soc_check": checks,
        "runner_comparison": {
            "S0": {
                "total_cost_eur": s0_total,
                "runner_total_cost_eur": ref["S0"]["total_cost_eur"] if ref else None,
                "total_cost_diff_eur": (
                    s0_total - ref["S0"]["total_cost_eur"] if ref else None
                ),
            }
        },
        "comparison": {
            n: {"label": c["label"], "total_cost_eur": c["total_cost_eur"]}
            for n, c in ref.items()
        },
        "monthly": monthly,
        "annual": {"totals": totals},
        "sensitivity": {
            "parameters": {n: _params(p) for n, p in sensitivity.items()},
            "totals": sens,
        },
    }
    check_sim_output(doc)
    check_euro_only(doc)
    return doc


def _params(p) -> list:
    """Parameters as ``[name, value]`` pairs (names are not output keys)."""
    return [[k, list(v) if isinstance(v, tuple) else v] for k, v in asdict(p).items()]


def check_euro_only(node, key: str = "") -> None:
    """Refuse any output key that carries an energy amount (``*_kwh`` without EUR)."""
    if isinstance(node, dict):
        for k, v in node.items():
            if isinstance(k, str) and k.endswith("_kwh") and "eur" not in k:
                raise ValueError(f"energy amount in a committed output: {k}")
            check_euro_only(v, k)
    elif isinstance(node, list):
        for item in node:
            check_euro_only(item, key)


# --------------------------------------------------------------------------
# Report
# --------------------------------------------------------------------------


def _f(x) -> str:
    return "n/a" if x is None else f"{x:.2f}"


def _sd(x) -> str:
    return "n/a" if x is None else f"{x:+.2f}"


def render_md(doc: dict) -> str:
    cmp_ = doc["comparison"]
    tot = doc["annual"]["totals"]
    names = list(tot)
    lines = [
        "# Rule-based strategies (S6-S8), 2026 under the 2027 rules",
        "",
        "Generated by `scripts/rules.py` (see `README.md` in this folder). Net cost "
        "in EUR, wear included, whole single trace, hard end SoC "
        f"(end = start, `end_soc_frac` {doc['assumptions']['end_soc_frac']}).",
        "Comparison figures are the official hard-end results from the committed "
        "group files (`results/reference.json`, `results/s3.json`, "
        "`results/joint.json`).",
        "",
        "## Year totals",
        "",
        "| Strategy | Kind | Total | vs S0 | vs S3 | vs J_causal |",
        "|---|---|---:|---:|---:|---:|",
    ]
    for n, c in cmp_.items():
        d = {k: c["total_cost_eur"] - v["total_cost_eur"] for k, v in cmp_.items()}
        lines.append(
            f"| {n} (official) | comparison | {_f(c['total_cost_eur'])} | "
            f"{_sd(d.get('S0'))} | {_sd(d.get('S3'))} | {_sd(d.get('J_causal'))} |"
        )
    for n in names:
        r = tot[n]
        d = r["delta_vs_baseline"]
        lines.append(
            f"| {n} | causal rule | {_f(r['total_cost_eur'])} | {_sd(d.get('S0'))} | "
            f"{_sd(d.get('S3'))} | {_sd(d.get('J_causal'))} |"
        )
    lines += [
        "",
        "## Cost breakdown (whole trace, EUR)",
        "",
        "| Strategy | Import cost | Export revenue | Variable | Wear | Fixed "
        "(incl. tax reduction) | Tax reduction | Energy tax owed | Total |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for n in names:
        r = tot[n]
        lines.append(
            f"| {n} | {_f(r['import_cost_eur'])} | {_f(r['export_revenue_eur'])} | "
            f"{_f(r['variable_cost_eur'])} | {_f(r['wear_eur'])} | "
            f"{_f(r['fixed_eur'])} | {_f(r['tax_reduction_eur'])} | "
            f"{_f(r['energy_tax_owed_eur'])} | {_f(r['total_cost_eur'])} |"
        )
    lines += [
        "",
        "## Per month (total cost EUR; difference to S0 / S3 / J_causal)",
        "",
        "| Month | " + " | ".join(names) + " | flags |",
        "|---|" + "---:|" * len(names) + "---|",
    ]
    for m in doc["monthly"]:
        cells = []
        for n in names:
            r = m["strategies"][n]
            d = r["delta_vs_baseline"]
            cells.append(
                f"{_f(r['total_cost_eur'])} ({_sd(d.get('S0'))} / "
                f"{_sd(d.get('S3'))} / {_sd(d.get('J_causal'))})"
            )
        flags = ", ".join(
            f
            for f, on in (
                ("modelled", m["modelled"]),
                ("partial month", not m["complete"]),
            )
            if on
        )
        lines.append(f"| {m['month']} | " + " | ".join(cells) + f" | {flags} |")
    lines += ["", "## Parameters (fixed before the run, not fitted)", ""]
    for n, pairs in doc["assumptions"]["parameters"].items():
        lines.append(f"- `{n}`: " + ", ".join(f"{k} = {v}" for k, v in pairs))
    lines += [
        f"- End steering (all three): the last {doc['assumptions']['window']} "
        "quarters (24 h) before the trace end.",
        "",
        "## Sensitivity (parameter variants, NOT headline figures)",
        "",
        "| Variant | Total | vs S0 | vs S3 | vs J_causal | Parameters |",
        "|---|---:|---:|---:|---:|---|",
    ]
    for n, r in doc["sensitivity"]["totals"].items():
        d = r["delta_vs_baseline"]
        pars = ", ".join(f"{k} = {v}" for k, v in doc["sensitivity"]["parameters"][n])
        lines.append(
            f"| {n} (sensitivity, not headline) | {_f(r['total_cost_eur'])} | "
            f"{_sd(d.get('S0'))} | {_sd(d.get('S3'))} | {_sd(d.get('J_causal'))} "
            f"| {pars} |"
        )
    lines += ["", "## Checks", ""]
    for n, c in doc["end_soc_check"].items():
        lines.append(
            f"- `{n}`: end SoC = start ({c['end_soc_equal']}), quarters breaking "
            f"reserve/floor {c['quarters_differing']} ({c['verdict']})."
        )
    rcmp = doc["runner_comparison"]["S0"]
    lines += [
        f"- S0 recomputed by this script: {_f(rcmp['total_cost_eur'])} EUR vs the "
        f"official {_f(rcmp['runner_total_cost_eur'])} (difference "
        f"{_sd(rcmp['total_cost_diff_eur'])}): same bundle, tariffs and fixed items.",
        "",
        "## Inputs (sha256)",
        "",
        f"- calibration file `{doc['calibration_file']}`: "
        f"`{doc['calibration_sha256']}`",
        f"- tariff module: `{doc['tariff_module_sha256']}`",
    ]
    lines += [f"- {i['label']}: `{i['sha256']}`" for i in doc["inputs"]]
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--bundle", required=True)
    ap.add_argument("--calibration", default=None, help=f"default ${cs.ENV_VAR}")
    ap.add_argument("--out", required=True)
    ap.add_argument("--prices", default=str(rb.DEFAULT_PRICES))
    ap.add_argument("--results-dir", default=str(RESULTS))
    ap.add_argument(
        "--end-soc-frac",
        type=float,
        default=None,
        help="hard end SoC fraction (default: the calibration's end_soc_frac)",
    )
    ap.add_argument("--price-known-hour", type=int, default=13)
    ap.add_argument(
        "--input",
        action="append",
        default=[],
        metavar="LABEL=PATH",
        help="extra input whose sha256 is recorded under LABEL (the path is not)",
    )
    args = ap.parse_args(argv)
    out = Path(args.out)
    check_out_path(out)
    extra = []
    for item in args.input:
        label, _, path = item.partition("=")
        if not label or not path:
            ap.error("--input needs LABEL=PATH")
        extra.append((label, Path(path)))
    doc = run(
        Path(args.bundle),
        cs.given(args.calibration),
        Path(args.prices),
        Path(args.results_dir),
        EndParams(end_soc_frac=args.end_soc_frac),
        args.price_known_hour,
        extra,
    )
    out.mkdir(parents=True, exist_ok=True)
    (out / "rules.json").write_text(json.dumps(doc, indent=2) + "\n")
    (out / "rules.md").write_text(render_md(doc))
    print(
        json.dumps(
            {
                n: round(r["total_cost_eur"], 2)
                for n, r in {
                    **doc["annual"]["totals"],
                    **doc["sensitivity"]["totals"],
                }.items()
            }
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
