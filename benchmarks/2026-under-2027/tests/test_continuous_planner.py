"""Tests for the continuous planner runs.

Part 1: the version-parametrised run (S3 / S4 + equivalence,
``run_continuous_planner.py``). Part 2: the split hand-over of the continuous
planner replay (``continuous_planner.py``, split proof).

Synthetic fixture, stub planners and the example calibration only: no household
data, no private path. The end-to-end tests drive the real CLI (worktrees,
spawned workers, scoring, comparison, privacy check)."""

from __future__ import annotations

import csv
import itertools
import json
import subprocess
import sys
import textwrap
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest

_BASE = Path(__file__).resolve().parent.parent
for _p in (_BASE / "scripts", _BASE / "fixtures", _BASE / "runners"):
    sys.path.insert(0, str(_p))

import build_bundle as bb  # noqa: E402
import continuous_planner as cp  # noqa: E402
import make_synthetic as ms  # noqa: E402
import run_continuous_planner as rcp  # noqa: E402
import strategies as st  # noqa: E402

from tools.simulation import privacy  # noqa: E402

REPO = _BASE.parents[1]
SCRIPT = _BASE / "runners" / "run_continuous_planner.py"
EXAMPLE = _BASE / "config" / "calibration.example.json"
TZ = st.load_calibration(EXAMPLE).tz

# A stub planner with a fixed plan: 0.5 kWh charge / 0.25 kWh discharge per step.
STUB = {
    "custom_components/alpha_ems_manager/ems/optimizer/model.py": """
        from dataclasses import dataclass

        class SolveError(RuntimeError):
            pass

        @dataclass(frozen=True)
        class Problem:
            steps: int
            step_h: float
            import_price: list
            export_price: list
            load_kwh: list
            pv_kwh: list
            battery: object
            inverter: object
            soc0_kwh: float
            terminal: object = None
            emergency_floor_frac: tuple = None

        @dataclass
        class Raw:
            charge_ac_kwh: list
            discharge_ac_kwh: list

        CHARGE = 0.5

        def clamp_exports(imp, exp):
            return [min(i, e) for i, e in zip(imp, exp)], 0

        def build_and_solve(problem, time_limit_s=None):
            n = problem.steps
            return Raw([CHARGE] * n, [0.25] * n)
    """,
    "custom_components/alpha_ems_manager/ems/optimizer/terminal.py": """
        from dataclasses import dataclass

        @dataclass(frozen=True)
        class TerminalValue:
            usable_kwh: float
            slope: float

            @classmethod
            def constant(cls, usable_kwh, slope):
                return cls(usable_kwh, slope)
    """,
    "custom_components/alpha_ems_manager/ems/assets/battery.py": """
        from dataclasses import dataclass

        @dataclass(frozen=True)
        class EfficiencyBand:
            upper_kw: float
            eta_charge: float
            eta_discharge: float

        @dataclass(frozen=True)
        class BatterySpec:
            capacity_kwh: float
            min_soc_frac: float = 0.1
            max_soc_frac: float = 0.95
            max_charge_kw: float = 5.0
            max_discharge_kw: float = 5.0
            bands: tuple = ()
            wear_eur_per_dc_kwh: float = 0.0
    """,
    "custom_components/alpha_ems_manager/ems/assets/pv.py": """
        from dataclasses import dataclass

        @dataclass(frozen=True)
        class InverterSpec:
            max_ac_kw: float
            curtail_supported: bool
    """,
}
MODEL = "custom_components/alpha_ems_manager/ems/optimizer/model.py"


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args], check=True, capture_output=True, text=True
    ).stdout.strip()


@pytest.fixture(scope="module")
def stub_repo(tmp_path_factory):
    """``old`` = the stub; ``new_default`` = a new default-off Problem field (same
    behaviour, like line 116); ``changed`` = a different plan (charge 0.6);
    ``end_aware`` = stops charging only when the last per-step floor differs from the
    first, i.e. when the run passes a hard end SoC to the planner."""
    repo = tmp_path_factory.mktemp("stubrepo")
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "config", "user.email", "t@example.invalid")
    _git(repo, "config", "user.name", "t")
    for rel, body in STUB.items():
        f = repo / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(textwrap.dedent(body))
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "old")
    _git(repo, "tag", "old")
    model = repo / MODEL
    model.write_text(
        model.read_text().replace(
            "emergency_floor_frac: tuple = None",
            "emergency_floor_frac: tuple = None\n    new_option: bool = False",
        )
    )
    _git(repo, "commit", "-q", "-am", "new default-off option")
    _git(repo, "tag", "new_default")
    model.write_text(model.read_text().replace("CHARGE = 0.5", "CHARGE = 0.6"))
    _git(repo, "commit", "-q", "-am", "changed plan")
    _git(repo, "tag", "changed")
    model.write_text(
        model.read_text().replace(
            "    n = problem.steps\n",
            "    n = problem.steps\n"
            "    f = problem.emergency_floor_frac or (0.0,)\n"
            "    if f[-1] != f[0]:\n"
            "        return Raw([0.0] * n, [0.25] * n)\n",
        )
    )
    _git(repo, "commit", "-q", "-am", "end-soc aware plan")
    _git(repo, "tag", "end_aware")
    return repo


@pytest.fixture(scope="module")
def bundle(tmp_path_factory):
    """Five synthetic days from 27 March: the run crosses the Mar/Apr reserve change."""
    tmp = tmp_path_factory.mktemp("cp")
    ms.make(tmp / "data", seed=7, start=date(2026, 3, 27), days=5)
    bb.build(tmp / "data", tmp / "data" / "ids.json", tmp / "bundle")
    return tmp / "bundle" / "bundle_15min.csv"


def _run(tmp_path, *args: str) -> dict:
    out = tmp_path / "out"
    proc = subprocess.run(
        [
            sys.executable,
            str(SCRIPT),
            "--calibration",
            str(EXAMPLE),
            "--out",
            str(out),
            "--worktree-parent",
            str(tmp_path),
            *args,
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr[-3000:]
    return json.loads((out / "results.json").read_text())


def test_same_behaviour_gives_zero_differences_on_the_same_input(
    stub_repo, bundle, tmp_path
):
    res = _run(
        tmp_path,
        *("--name", "S4", "--planner-ref", "new_default"),
        *("--compare", "S3", "--compare-ref", "old"),
        *("--repo", str(stub_repo), "--bundle", str(bundle)),
    )
    eq = res["equivalence"]
    assert res["planner"]["sha"] == _git(stub_repo, "rev-parse", "new_default")
    assert res["compare_planner"]["sha"] == _git(stub_repo, "rev-parse", "old")
    assert eq["versions"] == ["S4", "S3"]
    assert eq["replans_compared"] == res["planner"]["replans"] == 120
    assert res["compare_planner"]["replans"] == 120
    assert eq["replans_only_in_one"] == 0
    assert eq["replans_with_difference"] == 0
    assert eq["max_abs_diff_kw"] == 0.0
    assert eq["first_difference_replan"] is None
    assert eq["quarters_compared"] == 480
    assert eq["quarters_with_soc_difference"] == 0
    assert eq["identical"] is True
    s4 = res["annual"]["totals"]["S4"]["total_cost_eur"]
    assert eq["total_cost_eur"] == {"S4": s4, "S3": s4}
    assert set(eq["by_calendar_quarter"]) == {"Q1", "Q2"}  # March and April
    assert sum(q["replans_compared"] for q in eq["by_calendar_quarter"].values()) == 120
    # Same shape as s3.json, strategy key S4 only.
    assert set(res["annual"]) == {"measured_only", "modelled", "full_year", "totals"}
    assert {m["month"] for m in res["monthly"]} == {"2026-03", "2026-04"}
    assert all(set(m["strategies"]) == {"S4"} for m in res["monthly"])
    assert res["calibration_file"] == EXAMPLE.relative_to(REPO).as_posix()
    assert res["calibration_sha256"] == privacy.sha256_file(EXAMPLE)
    assert not list(tmp_path.glob("bench-planner-*"))  # worktrees removed


def test_a_different_plan_is_reported_per_replan_and_in_the_totals(
    stub_repo, bundle, tmp_path
):
    res = _run(
        tmp_path,
        *("--name", "S4", "--planner-ref", "changed"),
        *("--compare", "S3", "--compare-ref", "old"),
        *("--repo", str(stub_repo), "--bundle", str(bundle)),
    )
    eq = res["equivalence"]
    assert eq["identical"] is False
    assert eq["replans_compared"] == 120
    assert eq["replans_with_difference"] == 120
    assert eq["max_abs_diff_kw"] == pytest.approx(0.1 / st.DT_H)  # 0.1 kWh/quarter
    assert eq["first_difference_replan"] == 0
    assert eq["first_difference_utc"].startswith("2026-03-2")
    assert eq["quarters_with_soc_difference"] > 0
    assert eq["total_cost_diff_eur"] != 0.0
    assert eq["total_cost_eur"]["S4"] == res["annual"]["totals"]["S4"]["total_cost_eur"]


def test_s3_alone_keeps_the_s3_output_without_an_equivalence_block(
    stub_repo, bundle, tmp_path
):
    res = _run(
        tmp_path,
        *("--planner-ref", "old", "--repo", str(stub_repo), "--bundle", str(bundle)),
    )
    assert "equivalence" not in res and "compare_planner" not in res
    assert set(res["annual"]["totals"]) == {"S3"}


def test_end_soc_frac_reaches_both_planners_and_adds_the_free_run(
    stub_repo, bundle, tmp_path
):
    res = _run(
        tmp_path,
        *("--name", "S4", "--planner-ref", "end_aware"),
        *("--compare", "S3", "--compare-ref", "end_aware"),
        *("--end-soc-frac", "0.5"),
        *("--repo", str(stub_repo), "--bundle", str(bundle)),
    )
    # The end condition goes to --name AND --compare: both plan alike.
    assert res["equivalence"]["identical"] is True
    assert res["assumptions"]["end_soc_frac"] == 0.5
    assert set(res["end_soc_check"]) == {"S4", "S3", "S4-free"}
    # The free run is the same planner without the end condition: other plans.
    free = res["comparison"]["S4-free"]
    assert free["replans"] == res["planner"]["replans"] == 120
    assert free["solve_failures"] == 0
    hard = res["annual"]["totals"]["S4"]
    assert free["import_kwh"] != hard["import_kwh"]
    check = res["end_soc_check"]
    for name, row in (("S4", hard), ("S4-free", free)):
        assert check[name]["end_soc_kwh"] == row["end_soc_kwh"]
        assert check[name]["end_soc_diff_kwh"] == row["residual_kwh"]
        assert check[name]["cost_before_correction_eur"] == row["total_cost_eur"]
        assert check[name]["cost_after_correction_eur"] == row["adjusted_cost_eur"]
    # Only the --name strategy is scored in monthly/annual.
    assert set(res["annual"]["totals"]) == {"S4"}
    winter, _ = rcp.rc.winter_rule(EXAMPLE)
    assert res["assumptions"]["reserve_frac_winter_nov_mar"] == winter
    privacy.check_sim_output(res)


def test_without_end_soc_frac_there_is_no_free_run(stub_repo, bundle, tmp_path):
    res = _run(
        tmp_path,
        *("--name", "S4", "--planner-ref", "end_aware"),
        *("--repo", str(stub_repo), "--bundle", str(bundle)),
    )
    assert res["assumptions"]["end_soc_frac"] is None
    assert "comparison" not in res
    assert set(res["end_soc_check"]) == {"S4"}
    # No end floor reaches the planner: the plan is the default 0.5 charge.
    assert res["annual"]["totals"]["S4"]["import_kwh"] != pytest.approx(0.0)


def test_end_soc_frac_outside_zero_one_is_refused(stub_repo, bundle, tmp_path):
    proc = subprocess.run(
        [
            sys.executable,
            str(SCRIPT),
            *("--calibration", str(EXAMPLE), "--out", str(tmp_path / "o")),
            *("--worktree-parent", str(tmp_path), "--end-soc-frac", "1.5"),
            *("--planner-ref", "old", "--repo", str(stub_repo)),
            *("--bundle", str(bundle)),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode != 0
    assert "end_soc_frac must be within [0, 1]" in proc.stderr


@pytest.mark.parametrize(
    ("extra", "message"),
    [
        (("--name", "S4", "--compare", "S4"), "another version"),
        (("--worktree-parent", str(REPO / "benchmarks")), "inside a git tree"),
    ],
)
def test_bad_arguments_are_refused(tmp_path, extra, message):
    proc = subprocess.run(
        [
            sys.executable,
            str(SCRIPT),
            *("--bundle", "x", "--calibration", str(EXAMPLE)),
            *("--out", str(tmp_path / "o"), *extra),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 2 and message in proc.stderr


# compare() ----------------------------------------------------------------
T0 = datetime(2026, 3, 31, 20, 0, tzinfo=UTC)  # 22:00 local: 2 h of Q1, then Q2
STARTS = [T0 + timedelta(minutes=15 * i) for i in range(32)]


def _side(name, first_hour, soc, cost, monthly):
    n = len(soc)
    tr = st.MonthTrace(
        imp=[0.0] * n, exp=[0.0] * n, charge=[0.1] * n, discharge=[0.0] * n, soc=soc
    )
    return {
        "name": name,
        "first_hour": first_hour,
        "trace": tr,
        "total_cost_eur": cost,
        "monthly_cost": monthly,
    }


def _plans(delta_at=None, delta=0.0):
    return [
        (t, [1.0 + (delta if t == delta_at else 0.0)] * 4, [0.0] * 4)
        for t in range(0, 32, 4)
    ]


MONTHLY = {"2026-03": 1.0, "2026-04": 2.0}


def test_compare_counts_only_differences_above_the_tolerance():
    soc = [5.0] * 32
    a = _side("S4", _plans(8, 5e-7), soc, 3.0, MONTHLY)
    b = _side("S3", _plans(), soc, 3.0, MONTHLY)
    eq = rcp.compare(a, b, list(range(32)), STARTS, TZ)
    assert eq["replans_compared"] == 8
    assert eq["replans_with_difference"] == 0
    assert eq["max_abs_diff_kw"] == pytest.approx(5e-7)
    assert eq["identical"] is True
    a = _side("S4", _plans(20, 2e-6), soc, 3.0, MONTHLY)
    eq = rcp.compare(a, b, list(range(32)), STARTS, TZ)
    assert eq["replans_with_difference"] == 1
    assert eq["first_difference_replan"] == 5
    assert eq["first_difference_utc"] == STARTS[20].isoformat()
    assert eq["by_calendar_quarter"]["Q1"]["replans_with_difference"] == 0
    assert eq["by_calendar_quarter"]["Q2"]["replans_with_difference"] == 1
    assert eq["by_calendar_quarter"]["Q1"]["replans_compared"] == 2
    assert eq["by_calendar_quarter"]["Q2"]["total_cost_eur"] == {"S4": 2.0, "S3": 2.0}
    assert eq["identical"] is False


def test_compare_reports_missing_replans_soc_and_cost_gaps():
    soc = [5.0] * 32
    a = _side("S4", _plans()[:-1], [*soc[:-1], 5.5], 3.25, MONTHLY)
    b = _side("S3", _plans(), soc, 3.0, MONTHLY)
    eq = rcp.compare(a, b, list(range(32)), STARTS, TZ)
    assert eq["replans_only_in_one"] == 1
    assert eq["replans_compared"] == 7
    assert eq["quarters_with_soc_difference"] == 1
    assert eq["max_abs_soc_diff_kwh"] == pytest.approx(0.5)
    assert eq["total_cost_diff_eur"] == pytest.approx(0.25)
    assert eq["identical"] is False


def test_a_plan_with_fewer_steps_counts_as_a_difference():
    soc = [5.0] * 32
    short = [(t, c[:3], d[:3]) if t == 0 else (t, c, d) for t, c, d in _plans()]
    a = _side("S4", short, soc, 3.0, MONTHLY)
    b = _side("S3", _plans(), soc, 3.0, MONTHLY)
    eq = rcp.compare(a, b, list(range(32)), STARTS, TZ)
    assert eq["replans_with_difference"] == 1 and eq["identical"] is False


def test_calibration_ref_names_a_repo_file_and_hashes_a_private_one(tmp_path):
    ref = rcp.calibration_ref(EXAMPLE, REPO)
    assert ref == {
        "calibration_file": EXAMPLE.relative_to(REPO).as_posix(),
        "calibration_sha256": privacy.sha256_file(EXAMPLE),
    }
    private = tmp_path / "cal.json"
    private.write_bytes(EXAMPLE.read_bytes() + b"\n")
    ref = rcp.calibration_ref(private, REPO)
    assert ref["calibration_file"] is None
    assert ref["calibration_sha256"] == privacy.sha256_file(private)
    assert ref["calibration_sha256"] != privacy.sha256_file(EXAMPLE)


def test_the_equivalence_block_passes_the_privacy_check():
    soc = [5.0] * 32
    eq = rcp.compare(
        _side("S4", _plans(), soc, 3.0, MONTHLY),
        _side("S3", _plans(), soc, 3.0, MONTHLY),
        list(range(32)),
        STARTS,
        TZ,
    )
    doc = {"equivalence": eq, **rcp.calibration_ref(EXAMPLE, REPO)}
    privacy.check_sim_output(doc)  # allow-list is in tools/simulation/privacy.py
    with pytest.raises(privacy.PrivacyError):
        privacy.check_sim_output({**doc, "calibration_file": "sensor.example_pv"})
    with pytest.raises(privacy.PrivacyError):
        privacy.check_sim_output({**doc, "unlisted_key": 1})


# Real planners ------------------------------------------------------------
def test_real_s4_and_s3_planners_on_the_same_synthetic_input(bundle, tmp_path):
    pytest.importorskip("highspy")
    pytest.importorskip("numpy")
    for ref in (rcp.VERSIONS["S3"], rcp.VERSIONS["S4"]):
        probe = subprocess.run(
            ["git", "-C", str(REPO), "rev-parse", "--verify", "--quiet", ref],
            capture_output=True,
        )
        if probe.returncode:
            pytest.skip(f"{ref} not in this checkout (git fetch it first)")
    res = _run(tmp_path, "--name", "S4", "--compare", "S3", "--bundle", str(bundle))
    eq = res["equivalence"]
    assert res["planner"]["solve_failures"] == 0
    assert res["compare_planner"]["solve_failures"] == 0
    assert eq["replans_compared"] == 120
    assert eq["replans_only_in_one"] == 0
    assert eq["identical"] is True, eq


# Split hand-over of the continuous planner replay (split proof) ----------
CAL = st.load_calibration(_BASE / "config" / "calibration.example.json")
N = 96 * 6


class StubAdapter:
    """Deterministic stand-in for the LP: charge when cheap, discharge when dear."""

    def __init__(self):
        self.solve_failures = 0
        self.failure_kinds = {}
        self.dropped_fields = set()
        self.step_reserve = None

    def plan(self, p):
        mid = sorted(p.import_price)[len(p.import_price) // 2]
        ch = [1.0 if x < mid else 0.0 for x in p.import_price]
        dis = [0.0 if x < mid else 0.8 for x in p.import_price]
        return ch, dis


def _setup():
    starts = [
        datetime(2026, 1, 1, tzinfo=UTC) + timedelta(minutes=15 * i) for i in range(N)
    ]
    imp = [0.2 + 0.1 * ((i // 4) % 24 > 16) + 0.001 * (i % 7) for i in range(N)]
    exp = [x - 0.1 for x in imp]
    load = [0.15 + 0.05 * (i % 5) for i in range(N)]
    pv = [0.3 if 36 < i % 96 < 60 else 0.0 for i in range(N)]
    view = st.PriceView(starts, imp, exp, CAL.tz, 13)
    return view, load, pv, starts


def _run_split(cuts, view, load, pv, starts, drop_plan=False):
    traces = {f: [] for f in cp.TRACE_FIELDS}
    state = None
    bounds = [0, *cuts, N]
    for a, b in itertools.pairwise(bounds):
        s = cp.ResumableS3(
            "S3", StubAdapter(), load, pv, st.PlannerSettings(forecast="profile")
        )
        s.starts = starts
        s.winter_frac, s.winter_months = cp.rc.winter_rule(EXAMPLE)
        soc0 = None
        if state is not None:
            state = json.loads(json.dumps(state))  # only the serialised state
            if drop_plan:
                state["strategy"]["plan_charge"] = None
                state["strategy"]["plan_discharge"] = None
            s.restore_state(state["strategy"])
            soc0 = state["soc_kwh"]
        idx = list(range(a, b))
        tr = cp.rc.simulate_timevar(
            s,
            idx,
            load[a:b],
            pv[a:b],
            view,
            CAL,
            cp.rc.reserve_array(CAL, starts, idx, s.winter_frac, s.winter_months),
            soc0=soc0,
        )
        for f in cp.TRACE_FIELDS:
            traces[f].extend(getattr(tr, f))
        state = {"soc_kwh": tr.soc[-1], "strategy": s.export_state()}
    return traces, state


def test_split_with_exact_handover_is_bit_identical():
    view, load, pv, starts = _setup()
    whole, end = _run_split([], view, load, pv, starts)
    for cuts in ([200], [97, 300, 450], [102]):
        t, e = _run_split(cuts, view, load, pv, starts)
        assert t == whole
        assert e == end


def test_dropping_the_plan_at_an_off_grid_cut_changes_the_trace():
    view, load, pv, starts = _setup()
    whole, _ = _run_split([], view, load, pv, starts)
    t, _ = _run_split([202], view, load, pv, starts, drop_plan=True)  # 202 % 4 != 0
    assert t != whole


def test_scale_bundle_touches_only_modelled_rows(tmp_path):
    src, dst = tmp_path / "a.csv", tmp_path / "b.csv"
    cols = ["timestamp", "pv_kwh", "house_load_kwh", "base_load_kwh", "simulated"]
    with src.open("w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(cols)
        w.writerow(["t0", "1.0", "2.0", "2.0", "1"])
        w.writerow(["t1", "1.0", "2.0", "2.0", "0"])
    cp.scale_bundle(src, dst, 1.5, 0.5)
    rows = list(csv.DictReader(dst.open()))
    assert (rows[0]["pv_kwh"], rows[0]["house_load_kwh"]) == ("0.500000", "3.000000")
    assert (rows[1]["pv_kwh"], rows[1]["house_load_kwh"]) == ("1.0", "2.0")


def test_calibration_meta_is_the_canonical_file():
    m = cp.calibration_meta()
    assert m["calibration_file"] == "config/calibration.2026.json"
    assert m["calibration_sha256"] == (
        "1c265280e210803767d3c1f2f32da7a43cc945d39ea6d0833dc0cf3ea40638ff"
    )


def test_load_timeline_refuses_a_non_canonical_calibration(tmp_path):
    other = tmp_path / "c.json"
    other.write_bytes(b"{}")
    with pytest.raises(SystemExit):
        cp.load_timeline(tmp_path / "b.csv", other)
