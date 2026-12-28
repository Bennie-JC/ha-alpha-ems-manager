"""Thin wrapper around ``run_continuous_planner.py`` (the S3 runner): resumable parts.

Used by ``run_split_proof.py`` and ``run_sensitivity.py``. Nothing of the planner
path is re-implemented: the strategy is the runner's own ``SeasonalReserve``
(planner ref 79cf2ef = beta.113, causal ``profile`` forecast, hourly re-plan, 48 h
horizon, seasonal reserve by local date), the physics is
``run_continuous.simulate_timevar``, the calibration is the canonical
``config/calibration.2026.json``, read from outside git (``--calibration`` or
``BENCH_CALIBRATION``, sha256 checked by ``calibration_source``). The runner's
``_worker`` is mirrored line by line in ``part_task`` with two additions only: the
start SoC and the strategy state of the previous part.

A part starts only from a handed-over end state (``export_state`` -> JSON file ->
``restore_state``), never from objects of the previous part. State of S3 here:

* battery SoC (kWh);
* the open-loop plan in force (planned charge and discharge per quarter of the
  last re-plan), the quarter it was made at, the re-plan and solve counters.

Everything else is an input of the timeline, not state: prices (``PriceView``),
the measured load and PV series (the ``profile`` forecast reads measured quarters
before the decision quarter), the terminal value of stored energy (recomputed at
every re-plan from the price view) and the planner LP (no module state).
"""

from __future__ import annotations

import csv
import itertools
import json
import multiprocessing
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

_HERE = Path(__file__).resolve().parent
_SCRIPTS = _HERE.parents[0] / "scripts"
_REPO = _HERE.parents[2]
for _p in (str(_HERE), str(_SCRIPTS), str(_REPO)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import planner_versions as pv  # noqa: E402
import run_benchmark as rb  # noqa: E402
import run_continuous as rc  # noqa: E402
import run_continuous_planner as rcp  # noqa: E402
import run_planners as rp  # noqa: E402
import strategies as st  # noqa: E402

TRACE_FIELDS = ("imp", "exp", "charge", "discharge", "soc", "curtail")
S3_REF = rcp.S3_REF


class ResumableS3(rcp.SeasonalReserve):
    """The runner's strategy plus hand-over of its state."""

    def export_state(self) -> dict:
        plan = self._plan
        return {
            "plan_charge": None if plan is None else list(plan[0]),
            "plan_discharge": None if plan is None else list(plan[1]),
            "plan_t0": self._t0,
            "replans": self.replans,
            "solve_failures": self.adapter.solve_failures,
            "failure_kinds": dict(self.adapter.failure_kinds),
        }

    def restore_state(self, s: dict) -> None:
        if s["plan_charge"] is not None:
            self._plan = (list(s["plan_charge"]), list(s["plan_discharge"]))
        self._t0 = s["plan_t0"]
        self.replans = s["replans"]
        self.adapter.solve_failures = s["solve_failures"]
        self.adapter.failure_kinds = dict(s["failure_kinds"])


def part_task(task: dict) -> dict:
    """One part of the S3 run in a fresh worker (mirror of ``rcp._worker``)."""
    adapter = pv.PlannerAdapter(pv.load_planner(Path(task["root"]), task["sha"]))
    job = task["job"]
    cal = st.Calibration(**job["cal"])
    view = st.PriceView(
        job["starts"], job["imp"], job["exp"], cal.tz, job["known_hour"]
    )
    strat = ResumableS3(
        rcp.NAME,
        adapter,
        task["load_all"],
        task["pv_all"],
        st.PlannerSettings(forecast="profile", end_soc_frac=task["end_soc_frac"]),
        end_index=task["end_index"],
    )
    strat.starts = job["starts"]
    strat.winter_frac, strat.winter_months = job["winter_frac"], job["winter_months"]
    state = task["state"]
    soc0 = None
    if state is not None:
        strat.restore_state(state["strategy"])
        soc0 = state["soc_kwh"]
    reserve = rc.reserve_array(
        cal, job["starts"], job["idx"], job["winter_frac"], job["winter_months"]
    )
    tr = rc.simulate_timevar(
        strat, job["idx"], job["load"], job["pv"], view, cal, reserve, soc0=soc0
    )
    return {
        "trace": {f: getattr(tr, f) for f in TRACE_FIELDS},
        "state": {
            "next_quarter": job["idx"][-1] + 1,
            "soc_kwh": tr.soc[-1],
            "strategy": strat.export_state(),
        },
    }


def load_timeline(
    bundle: Path, calibration: Path | None, prices: Path | None = None
) -> dict:
    """Same preparation as ``rcp.main``; the calibration must be the canonical file
    (outside git, sha256 checked; ``BENCH_CALIBRATION`` when ``calibration`` is None).
    """
    cal_path = rcp.cs.canonical(calibration)
    cal = st.load_calibration(cal_path)
    data = rb.read_bundle(bundle)
    p_starts, p_market = rb.read_prices(Path(prices) if prices else rb.DEFAULT_PRICES)
    jobs = rb.build_jobs(data, p_starts, p_market, cal, None, 13)
    whole = dict(jobs[0])
    for k in ("idx", "load", "pv"):
        whole[k] = [x for j in jobs for x in j[k]]
    assert whole["idx"] == sorted(whole["idx"])
    whole["winter_frac"], whole["winter_months"] = rc.winter_rule(cal_path)
    load_all, pv_all = rp.build_series(data, p_starts, cal)
    return {
        "cal": cal,
        "whole": whole,
        "load_all": load_all,
        "pv_all": pv_all,
    }


def cut_job(whole: dict, a: int, b: int) -> dict:
    job = dict(whole)
    for k in ("idx", "load", "pv"):
        job[k] = whole[k][a:b]
    return job


def run_parts(
    tl: dict,
    cuts: list[int],
    root: str,
    sha: str,
    state_dir: Path,
    label: str,
    reset_soc: bool = False,
    drop_plan: bool = False,
    end_soc_frac: float | None = None,
) -> dict:
    """Run the timeline in parts ``cuts`` (positions in ``whole['idx']``).

    Each part runs in a fresh process and gets only the JSON state file the
    previous part wrote. ``reset_soc`` / ``drop_plan`` are negative controls
    (the hand-over is deliberately broken); they are never used for a result.
    """
    n = len(tl["whole"]["idx"])
    bounds = [0, *cuts, n]
    traces = {f: [] for f in TRACE_FIELDS}
    state_dir.mkdir(parents=True, exist_ok=True)
    state_file = None
    state = None
    for i, (a, b) in enumerate(itertools.pairwise(bounds)):
        if state_file is not None:  # the part sees only the file
            state = json.loads(state_file.read_text())
            if reset_soc:
                state["soc_kwh"] = tl["cal"].start_soc_kwh
            if drop_plan:
                state["strategy"] = {
                    **state["strategy"],
                    "plan_charge": None,
                    "plan_discharge": None,
                }
        task = {
            "job": cut_job(tl["whole"], a, b),
            "load_all": tl["load_all"],
            "pv_all": tl["pv_all"],
            "root": root,
            "sha": sha,
            "state": state,
            "end_soc_frac": end_soc_frac,  # None: free end SoC (the proof runs)
            "end_index": tl["whole"]["idx"][-1] + 1,  # of the WHOLE trace
        }
        with ProcessPoolExecutor(
            max_workers=1, mp_context=multiprocessing.get_context("spawn")
        ) as pool:
            res = pool.submit(part_task, task).result()
        for f in TRACE_FIELDS:
            traces[f].extend(res["trace"][f])
        state_file = state_dir / f"{label}.part{i}.state.json"
        state_file.write_text(json.dumps(res["state"]))
    return {"traces": traces, "end_state": json.loads(state_file.read_text())}


def to_trace(tl: dict, traces: dict) -> st.MonthTrace:
    return st.MonthTrace(start_soc=tl["cal"].start_soc_kwh, **traces)


def score(tl: dict, tr: st.MonthTrace) -> dict:
    mc = rb.month_context(tl["whole"])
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


def scale_bundle(src: Path, dst: Path, load_f: float, pv_f: float) -> None:
    """Copy a merged bundle, scaling the load and PV of the modelled rows only."""
    with src.open(newline="") as fi, dst.open("w", newline="") as fo:
        rd = csv.DictReader(fi)
        wr = csv.DictWriter(fo, fieldnames=rd.fieldnames)
        wr.writeheader()
        for row in rd:
            if row.get("simulated") == "1":
                for k in ("house_load_kwh", "base_load_kwh"):
                    row[k] = f"{float(row[k]) * load_f:.6f}"
                row["pv_kwh"] = f"{float(row['pv_kwh']) * pv_f:.6f}"
            wr.writerow(row)


def calibration_meta() -> dict:
    """Canonical calibration identity (label and pinned sha256; no file needed)."""
    return {
        "calibration_file": rcp.CALIBRATION_REL,
        "calibration_sha256": rcp.cs.CANONICAL_SHA256,
    }
