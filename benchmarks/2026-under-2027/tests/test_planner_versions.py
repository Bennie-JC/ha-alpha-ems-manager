"""Tests for the planner versions (S3-S5). Synthetic data, stub planners and the
example calibration only: no household data, no private path."""

from __future__ import annotations

import json
import subprocess
import sys
import textwrap
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest

_BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_BASE / "scripts"))
sys.path.insert(0, str(_BASE / "fixtures"))

import build_bundle as bb  # noqa: E402
import make_synthetic as ms  # noqa: E402
import planner_versions as pv  # noqa: E402
import private_results  # noqa: E402
import run_benchmark as rb  # noqa: E402
import run_planners as rp  # noqa: E402
import strategies as st  # noqa: E402

REPO = _BASE.parents[1]
EXAMPLE = _BASE / "config" / "calibration.example.json"
CAL = st.load_calibration(EXAMPLE)
TZ = CAL.tz
FIX_START = date(2026, 4, 10)
SCRIPTS = _BASE / "scripts"

# A stub planner: just enough of the integration API for the adapter. ``MARK``
# tells which tree the module was imported from.
STUB_FILES = {
    "custom_components/alpha_ems_manager/ems/optimizer/model.py": """
        from dataclasses import dataclass, field

        MARK = "stub-ref"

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

        FAIL = []

        def clamp_exports(imp, exp):
            return [min(i, e) for i, e in zip(imp, exp)], 0

        def build_and_solve(problem, time_limit_s=None):
            if FAIL:
                raise SolveError("solver status: Infeasible")
            n = problem.steps
            return Raw([0.5] * n, [0.25] * n)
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


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args], check=True, capture_output=True, text=True
    ).stdout.strip()


@pytest.fixture(scope="module")
def stub_repo(tmp_path_factory):
    """A tiny git repo whose ``v1`` tag holds a stub planner; the working tree
    then moves on to a different (poisoned) stub so the two can be told apart."""
    repo = tmp_path_factory.mktemp("stubrepo")
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "config", "user.email", "t@example.invalid")
    _git(repo, "config", "user.name", "t")
    for rel, body in STUB_FILES.items():
        f = repo / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(textwrap.dedent(body))
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "stub planner v1")
    _git(repo, "tag", "v1")
    sha = _git(repo, "rev-parse", "HEAD")
    model = repo / "custom_components/alpha_ems_manager/ems/optimizer/model.py"
    model.write_text(model.read_text().replace("stub-ref", "WORKING-TREE"))
    _git(repo, "commit", "-q", "-am", "stub planner v2")
    _git(repo, "tag", "v2")
    model.write_text(model.read_text().replace("WORKING-TREE", "DIRTY-WORKING-TREE"))
    return {"repo": repo, "sha": sha}


def _run_py(code: str, *args: str) -> str:
    """Run ``code`` in a clean interpreter (the planner package is per process)."""
    out = subprocess.run(
        [sys.executable, "-I", "-c", textwrap.dedent(code), *args],
        capture_output=True,
        text=True,
        check=False,
    )
    assert out.returncode == 0, out.stderr[-2000:]
    return out.stdout


LOAD_STUB = """
    import json, sys
    from pathlib import Path
    sys.path.insert(0, sys.argv[1])
    import planner_versions as pv
    repo, ref, real = Path(sys.argv[2]), sys.argv[3], Path(sys.argv[4])
    with pv.worktree(repo, ref) as (root, sha):
        planner = pv.load_planner(root, sha)
        gone = str(root)
        files = {}
        for name, mod in list(sys.modules.items()):
            f = getattr(mod, "__file__", None)
            if f and name.startswith("custom_components"):
                files[name] = f
        print(json.dumps({
            "mark": planner.model.MARK, "sha": planner.sha, "root": gone,
            "model_file": planner.model.__file__,
            "files": files,
            "from_real_tree": [f for f in files.values() if str(real) in f
                               and gone not in f],
        }))
"""


# AC-1 -------------------------------------------------------------------
def test_planner_is_imported_from_the_ref_worktree_and_sha_recorded(stub_repo):
    repo = stub_repo["repo"]
    out = json.loads(_run_py(LOAD_STUB, str(SCRIPTS), str(repo), "v1", str(REPO)))
    assert out["mark"] == "stub-ref"  # not WORKING-TREE / DIRTY-WORKING-TREE
    assert out["sha"] == stub_repo["sha"]
    assert out["model_file"].startswith(out["root"])
    assert out["model_file"] != str(
        repo / "custom_components/alpha_ems_manager/ems/optimizer/model.py"
    )
    assert out["files"], "the planner modules were imported"
    assert all(f.startswith(out["root"]) for f in out["files"].values())


def test_the_working_tree_package_is_not_imported(stub_repo):
    repo = stub_repo["repo"]
    # The dirty file in the repo's own working tree must never be read.
    out = json.loads(_run_py(LOAD_STUB, str(SCRIPTS), str(repo), "v1", str(repo)))
    assert out["from_real_tree"] == []
    assert out["mark"] == "stub-ref"
    # Another ref gives another mark: the ref decides, not the checkout.
    out2 = json.loads(_run_py(LOAD_STUB, str(SCRIPTS), str(repo), "v2", str(repo)))
    assert out2["mark"] == "WORKING-TREE"
    assert out2["sha"] != out["sha"]


def test_the_real_integration_package_is_not_imported_with_the_planner():
    code = """
        import sys
        sys.path.insert(0, sys.argv[1])
        import planner_versions, strategies  # noqa: F401
        bad = [n for n in sys.modules if n.startswith("custom_components")]
        print(bad)
    """
    assert _run_py(code, str(SCRIPTS)).strip() == "[]"


def test_worktree_is_removed_and_unknown_ref_fails(stub_repo, tmp_path):
    repo = stub_repo["repo"]
    with pv.worktree(repo, "v1", tmp_path) as (path, sha):
        assert path.is_dir() and sha == stub_repo["sha"]
        assert str(path) in _git(repo, "worktree", "list")
    assert not path.exists()
    assert str(path) not in _git(repo, "worktree", "list")
    with pytest.raises(pv.PlannerLoadError):
        pv.resolve_sha(repo, "no-such-ref")


def test_a_second_version_in_one_process_is_refused(stub_repo):
    code = """
        import sys
        from pathlib import Path
        sys.path.insert(0, sys.argv[1])
        import planner_versions as pv
        repo = Path(sys.argv[2])
        with pv.worktree(repo, "v1") as (a, sa), pv.worktree(repo, "v2") as (b, sb):
            pv.load_planner(a, sa)
            assert pv.load_planner(a, sa)  # same tree again is fine
            try:
                pv.load_planner(b, sb)
            except pv.PlannerLoadError as e:
                print("refused")
    """
    assert "refused" in _run_py(code, str(SCRIPTS), str(stub_repo["repo"]))


def test_a_tree_without_a_planner_is_refused(tmp_path):
    code = """
        import sys
        from pathlib import Path
        sys.path.insert(0, sys.argv[1])
        import planner_versions as pv
        try:
            pv.load_planner(Path(sys.argv[2]), "x" * 40)
        except pv.PlannerLoadError:
            print("refused")
    """
    assert "refused" in _run_py(code, str(SCRIPTS), str(tmp_path))


ADAPTER_CODE = """
    import json, sys
    from pathlib import Path
    sys.path.insert(0, sys.argv[1])
    import planner_versions as pv
    with pv.worktree(Path(sys.argv[2]), "v1") as (root, sha):
        ad = pv.PlannerAdapter(pv.load_planner(root, sha))
        n = 4
        p = pv.PlanInputs(0.25, [0.3]*n, [0.1]*n, [0.2]*n, [0.0]*n, 5.0, 10.0, 0.1,
                          0.2, 5.0, 5.0, 0.96, 0.96, 0.04, 8.0, 17.0, 0.2, 0.05)
        problem = ad.problem(p)
        import dataclasses
        hard = ad.problem(dataclasses.replace(p, end_soc_kwh=6.0))
        c, d = ad.plan(p)
        ad.planner.model.FAIL.append(1)
        c2, d2 = ad.plan(p)
        print(json.dumps({
            "dropped": sorted(ad.dropped_fields), "c": c, "d": d, "c2": c2,
            "failures": ad.solve_failures, "kinds": ad.failure_kinds,
            "wear": problem.battery.wear_eur_per_dc_kwh,
            "floor": problem.emergency_floor_frac, "terminal": problem.terminal.slope,
            "hard_floor": hard.emergency_floor_frac,
            "hard_terminal": hard.terminal,
        }))
"""


def test_adapter_passes_known_fields_records_dropped_and_survives_a_failure(stub_repo):
    out = json.loads(_run_py(ADAPTER_CODE, str(SCRIPTS), str(stub_repo["repo"])))
    # The stub Problem knows no max_import_kw and no hurdle: dropped, recorded.
    assert out["dropped"] == ["hurdle_eur_kwh", "max_import_kw"]
    assert out["c"] == [0.5] * 4 and out["d"] == [0.25] * 4
    assert out["c2"] == [0.0] * 4  # infeasible LP: idle, counted
    assert out["failures"] == 1
    assert out["kinds"] == {"SolveError: solver status: Infeasible": 1}
    # The LP gets the calibration rate per DC kWh discharged (0.04 in), as the
    # production LP (ems/optimizer/model.py) and the scoring; never rate / 2.
    assert out["wear"] == pytest.approx(0.04)
    assert out["floor"] == [0.2] * 4
    assert out["terminal"] == pytest.approx(0.2)
    # Hard end SoC (6 kWh of 10): the last step's floor, and no terminal value.
    assert out["hard_floor"] == pytest.approx([0.2, 0.2, 0.2, 0.6])
    assert out["hard_terminal"] is None


# Fixture and fake adapter ---------------------------------------------------
@pytest.fixture(scope="module")
def fx(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("planners")
    ms.make(tmp / "data", seed=7, start=FIX_START, days=5)
    out = tmp / "bundle"
    bb.build(tmp / "data", tmp / "data" / "ids.json", out)
    starts, market = rb.read_prices(rb.DEFAULT_PRICES)
    bundle = rb.read_bundle(out / "bundle_15min.csv")
    (job,) = rb.build_jobs(bundle, starts, market, CAL, None, 13)
    load, pv_ = rp.build_series(bundle, starts, CAL)
    return {"job": job, "load": load, "pv": pv_, "bundle": bundle, "starts": starts}


class _Fake:
    """Adapter stand-in: records every ``PlanInputs`` and plans from the prices."""

    sha = "f" * 40

    def __init__(self):
        self.calls: list = []

    def plan(self, p):
        self.calls.append(p)
        cheap = min(p.import_price)
        rich = max(p.import_price)
        c = [2.0 if x <= cheap else 0.0 for x in p.import_price]
        d = [2.0 if x >= rich else 0.0 for x in p.import_price]
        return c, d


def _view(job, imp=None, exp=None):
    return st.PriceView(job["starts"], imp or job["imp"], exp or job["exp"], TZ, 13)


def _local_idx(job, day: date, hour: int, minute: int = 0) -> int:
    target = datetime(day.year, day.month, day.day, hour, minute, tzinfo=TZ)
    return job["starts"].index(target.astimezone(UTC))


def _window(job, end_idx: int):
    keep = [k for k, i in enumerate(job["idx"]) if i < end_idx]
    return (
        [job["idx"][k] for k in keep],
        [job["load"][k] for k in keep],
        [job["pv"][k] for k in keep],
    )


def _strategy(fx, adapter, **kw):
    return st.PlannerStrategy(
        "T", adapter, fx["load"], fx["pv"], st.PlannerSettings(**kw)
    )


# AC-2 -------------------------------------------------------------------
@pytest.mark.parametrize("forecast", ["noisy", "profile"])
def test_poisoned_future_price_never_reaches_the_planner(fx, forecast):
    job = fx["job"]
    day = FIX_START + timedelta(days=2)
    end = _local_idx(job, day, 13, 0)  # decisions up to 12:45: D+1 unpublished
    idx, load, pv_ = _window(job, end)
    first_poison = _local_idx(job, day + timedelta(days=1), 0)
    seen = []
    for poison in (-1000.0, 5000.0):
        imp, exp = list(job["imp"]), list(job["exp"])
        for k in range(first_poison, len(imp)):
            imp[k] = exp[k] = poison
        fake = _Fake()
        tr = st.simulate_month(
            _strategy(fx, fake, forecast=forecast),
            idx,
            load,
            pv_,
            _view(job, imp, exp),
            CAL,
        )
        assert fake.calls
        seen.append((fake.calls, tr.soc))
        for call in fake.calls:  # no poisoned value in any planning input
            assert all(abs(v) < 100 for v in (*call.import_price, *call.export_price))
    a, b = seen
    assert [c.import_price for c in a[0]] == [c.import_price for c in b[0]]
    assert a[1] == b[1]


def test_planner_strategy_cannot_read_a_published_late_price(fx):
    """Right at 13:00 the next day IS used: the guard is not simply off."""
    job = fx["job"]
    day = FIX_START + timedelta(days=2)
    t = _local_idx(job, day, 13, 0)
    first_next_day = _local_idx(job, day + timedelta(days=1), 0)
    imp = list(job["imp"])
    imp[first_next_day] = 7.0
    fake = _Fake()
    s = _strategy(fx, fake)
    ctx = st.Context(t, CAL.start_soc_kwh, 0.1, 0.0, _view(job, imp).bind(t), CAL)
    s.act(ctx)
    assert 7.0 in fake.calls[0].import_price  # published at 13:00
    before = st.Context(
        t - 1, CAL.start_soc_kwh, 0.1, 0.0, _view(job, imp).bind(t - 1), CAL
    )
    fake2 = _Fake()
    _strategy(fx, fake2).act(before)
    assert 7.0 not in fake2.calls[0].import_price  # not yet at 12:45


def test_unpublished_quarters_get_the_price_of_an_earlier_day(fx):
    job = fx["job"]
    day = FIX_START + timedelta(days=2)
    t = _local_idx(job, day, 9, 0)
    view = _view(job)
    bound = view.bind(t)
    s = _strategy(fx, _Fake())
    k = bound.visible + 5
    assert s._price(bound, k) == (
        view._imp[k - 96 * ((k - bound.visible) // 96 + 1)],
        view._exp[k - 96 * ((k - bound.visible) // 96 + 1)],
    )
    with pytest.raises(st.LookaheadError):
        bound.import_price(k)


def test_profile_forecast_reads_only_the_past(fx):
    job = fx["job"]
    t = _local_idx(job, FIX_START + timedelta(days=3), 12, 0)
    base = _strategy(fx, _Fake(), forecast="profile")
    want = [base.forecast("load", k, t) for k in range(t, t + 192)]
    poisoned = _strategy(fx, _Fake(), forecast="profile")
    poisoned._load = [v if i < t else 1e9 for i, v in enumerate(fx["load"])]
    poisoned._pv = [v if i < t else 1e9 for i, v in enumerate(fx["pv"])]
    assert [poisoned.forecast("load", k, t) for k in range(t, t + 192)] == want
    assert [poisoned.forecast("pv", k, t) for k in range(t, t + 192)] == [
        base.forecast("pv", k, t) for k in range(t, t + 192)
    ]
    expect = sum(fx["load"][t - 96 * d] for d in (1, 2, 3, 4, 5, 6, 7)) / 7
    assert base.forecast("load", t, t) == pytest.approx(expect)


def test_noisy_forecast_is_seeded_and_depends_on_the_seed_only(fx):
    a = _strategy(fx, _Fake(), sigma=0.3, seed=1)
    b = _strategy(fx, _Fake(), sigma=0.3, seed=1)
    c = _strategy(fx, _Fake(), sigma=0.3, seed=2)
    k = fx["job"]["idx"][200]
    assert a.forecast("load", k, k - 100) == b.forecast("load", k, k - 100)
    assert a.forecast("load", k, k - 100) == a.forecast(
        "load", k, k - 300
    )  # not the decision time
    assert a.forecast("load", k, k - 100) != c.forecast("load", k, k - 100)
    zero = _strategy(fx, _Fake(), sigma=0.0)
    assert zero.forecast("load", k, k - 100) == fx["load"][k]


def test_load_forecast_is_capped_to_what_the_grid_can_serve(fx):
    fake = _Fake()
    s = _strategy(fx, fake)
    s._load = [50.0] * len(fx["load"])
    t = fx["job"]["idx"][100]
    s.act(st.Context(t, CAL.start_soc_kwh, 0.1, 0.0, _view(fx["job"]).bind(t), CAL))
    cap = CAL.grid_limit_kw * st.DT_H
    pv_fc = fake.calls[0].pv_kwh
    assert all(
        ld <= cap + p + 1e-9
        for ld, p in zip(fake.calls[0].load_kwh, pv_fc, strict=True)
    )


# Cadence, horizon, settings -----------------------------------------------
@pytest.mark.parametrize("cadence", [1, 4, 8])
def test_replan_cadence_and_horizon(fx, cadence):
    job = fx["job"]
    idx, load, pv_ = job["idx"][:200], job["load"][:200], job["pv"][:200]
    fake = _Fake()
    s = _strategy(fx, fake, cadence_q=cadence, horizon_h=24)
    st.simulate_month(s, idx, load, pv_, _view(job), CAL)
    assert s.replans == len(fake.calls) == -(-200 // cadence)
    assert all(len(c.import_price) == 96 for c in fake.calls)  # 24 h of quarters
    assert all(c.step_h == st.DT_H for c in fake.calls)


def test_horizon_is_clipped_at_the_end_of_the_series(fx):
    job = fx["job"]
    fake = _Fake()
    last = len(fx["load"]) - 3
    s = _strategy(fx, fake)
    ctx = st.Context(last, CAL.start_soc_kwh, 0.1, 0.0, _view(job).bind(last), CAL)
    s.act(ctx)
    assert len(fake.calls[0].import_price) == 3


def test_margin_and_reserve_reach_the_planner(fx):
    job = fx["job"]
    fake = _Fake()
    s = _strategy(fx, fake, hurdle_eur_kwh=0.05)
    t = job["idx"][10]
    s.act(st.Context(t, CAL.start_soc_kwh, 0.1, 0.0, _view(job).bind(t), CAL))
    call = fake.calls[0]
    assert call.hurdle_eur_kwh == 0.05
    assert call.reserve_frac == CAL.reserve_frac and call.floor_frac == CAL.floor_frac
    assert call.inverter_ac_max_kw == CAL.inverter_ac_max_kw
    assert call.terminal_slope_eur_kwh > 0


# Hard end SoC option ------------------------------------------------------
def test_end_soc_option_off_leaves_the_plan_inputs_unchanged(fx):
    job = fx["job"]
    idx, load, pv_ = job["idx"][:200], job["load"][:200], job["pv"][:200]
    old, new = _Fake(), _Fake()
    st.simulate_month(_strategy(fx, old), idx, load, pv_, _view(job), CAL)
    s = st.PlannerStrategy(
        "T", new, fx["load"], fx["pv"], st.PlannerSettings(), end_index=idx[-1] + 1
    )
    st.simulate_month(s, idx, load, pv_, _view(job), CAL)
    assert new.calls == old.calls
    assert all(c.end_soc_kwh is None for c in new.calls)
    assert all(len(c.import_price) == 192 for c in new.calls)  # not clipped


def test_end_soc_option_clips_at_the_trace_end_and_sets_the_end_soc(fx):
    job = fx["job"]
    idx, load, pv_ = job["idx"][:300], job["load"][:300], job["pv"][:300]
    end = idx[-1] + 1
    fake = _Fake()
    s = st.PlannerStrategy(
        "T",
        fake,
        fx["load"],
        fx["pv"],
        st.PlannerSettings(end_soc_frac=0.5),
        end_index=end,
    )
    st.simulate_month(s, idx, load, pv_, _view(job), CAL)
    starts = [idx[0] + 4 * k for k in range(len(fake.calls))]
    for t, c in zip(starts, fake.calls, strict=True):
        n = len(c.import_price)
        if t + 192 >= end:  # the 48 h horizon reaches the trace end
            assert t + n == end
            assert c.end_soc_kwh == pytest.approx(0.5 * CAL.capacity_kwh)
            assert c.terminal_slope_eur_kwh >= 0  # the adapter drops it
        else:
            assert n == 192 and c.end_soc_kwh is None
    assert any(c.end_soc_kwh is None for c in fake.calls)
    assert any(c.end_soc_kwh is not None for c in fake.calls)


def test_end_soc_option_is_validated(fx):
    with pytest.raises(ValueError, match="end_soc_frac"):
        st.PlannerSettings(end_soc_frac=1.5)
    with pytest.raises(ValueError, match="end_index"):
        st.PlannerStrategy(
            "T", _Fake(), fx["load"], fx["pv"], st.PlannerSettings(end_soc_frac=0.5)
        )


def test_settings_are_validated():
    with pytest.raises(ValueError, match="forecast"):
        st.PlannerSettings(forecast="oracle")
    with pytest.raises(ValueError, match="horizon_h"):
        st.PlannerSettings(cadence_q=0)
    with pytest.raises(ValueError, match="negative"):
        st.PlannerSettings(sigma=-1.0)


def test_variants_cover_s3_s4_and_the_s5_axes():
    v = rp.variants(4)
    assert v["S3"][0] == "s3" and v["S4"][0] == "s4"
    assert v["S3"][1] == v["S4"][1]  # same settings, only the code differs
    assert v["S5-h24"][1].horizon_h == 24 and v["S4"][1].horizon_h == 48
    assert {v["S5-m0.02"][1].hurdle_eur_kwh, v["S5-m0.05"][1].hurdle_eur_kwh} == {
        0.02,
        0.05,
    }
    assert all(cfg.cadence_q == 4 for _, cfg in v.values())


# AC-3 -------------------------------------------------------------------
def _row(fx, trace, cal=CAL):
    job = fx["job"]
    mc = rb.month_context(job)
    return rb.strategy_row(
        trace,
        mc["cal"],
        mc["t27"],
        mc["prices"],
        mc["fixed_eur"],
        mc["avg_import"],
        mc["tax_rate_incl_vat"],
        mc["tax_reduction_eur"],
    )


@pytest.mark.parametrize("cadence", [1, 4])
def test_planner_strategy_starts_at_the_start_soc_and_values_the_residual(fx, cadence):
    job = fx["job"]
    s = _strategy(fx, _Fake(), cadence_q=cadence)
    tr = st.simulate_month(s, job["idx"], job["load"], job["pv"], _view(job), CAL)
    row = _row(fx, tr)
    assert row["start_soc_kwh"] == CAL.start_soc_kwh
    assert row["residual_kwh"] == pytest.approx(row["end_soc_kwh"] - CAL.start_soc_kwh)
    assert row["end_soc_equal"] == (abs(row["residual_kwh"]) <= 0.1)
    assert row["adjusted_cost_eur"] == pytest.approx(
        row["total_cost_eur"]
        - row["residual_kwh"] * rb.month_context(job)["avg_import"]
    )
    assert (
        row["min_soc_kwh"] >= CAL.reserve_kwh - 1e-6
    )  # physics hold for the planner too
    assert row["residual_kwh"] != 0  # the fake does move the battery


@pytest.mark.parametrize("name", ["S3", "S4", "S5-h24", "S5-m0.02", "S5-m0.05"])
def test_planner_rows_carry_the_tax_fields_computed_as_for_s0_r(fx, name):
    """S3-S5 rows report energy tax owed and reduction exactly as S0-R do."""
    assert name in rp.variants(4)
    job = fx["job"]
    mc = rb.month_context(job)
    s = _strategy(fx, _Fake())
    tr = st.simulate_month(s, job["idx"], job["load"], job["pv"], _view(job), CAL)
    row = _row(fx, tr)
    owed = sum(tr.imp) * mc["tax_rate_incl_vat"]
    assert owed > 0
    assert row["energy_tax_owed_eur"] == pytest.approx(owed)
    assert row["tax_reduction_eur"] == pytest.approx(mc["tax_reduction_eur"])
    assert row["reduction_exceeds_tax_owed"] == (mc["tax_reduction_eur"] > owed)
    # Same rate and the same pro-rata reduction as the S0-R rows of the month.
    base = rb.run_month(job)["strategies"]
    for ref in ("S0", "R"):
        assert row["tax_reduction_eur"] == pytest.approx(base[ref]["tax_reduction_eur"])
        assert row["energy_tax_owed_eur"] / sum(tr.imp) == pytest.approx(
            base[ref]["energy_tax_owed_eur"] / base[ref]["import_kwh"]
        )
    t27 = mc["t27"]
    days = len(job["idx"]) / 96.0
    fixed = t27.fixed_items(t27.load_regime(), job["fixed_monthly"])
    assert row["tax_reduction_eur"] == pytest.approx(
        fixed.tax_reduction_eur_year * days / 365.0
    )


def test_reduction_flag_flips_for_a_planner_row(fx):
    job = fx["job"]
    mc = rb.month_context(job)
    tr = st.simulate_month(
        _strategy(fx, _Fake()), job["idx"], job["load"], job["pv"], _view(job), CAL
    )
    args = (mc["cal"], mc["t27"], mc["prices"], mc["fixed_eur"], mc["avg_import"])
    owed = sum(tr.imp) * mc["tax_rate_incl_vat"]
    lo = rb.strategy_row(tr, *args, mc["tax_rate_incl_vat"], owed * 2)
    hi = rb.strategy_row(tr, *args, mc["tax_rate_incl_vat"], owed / 2)
    assert lo["reduction_exceeds_tax_owed"] and not hi["reduction_exceeds_tax_owed"]


def test_lp_wear_equals_the_scoring_wear_per_discharged_kwh(fx):
    """One full cycle: scoring wear / DC kWh discharged == the rate the LP gets."""
    job = fx["job"]
    n = len(job["idx"])
    dc = 2.0  # kWh DC into and out of the battery: end SoC = start SoC
    charge = [0.0] * n
    discharge = [0.0] * n
    charge[0] = dc / CAL.eff_charge
    discharge[1] = dc * CAL.eff_discharge
    tr = st.MonthTrace(
        imp=[0.0] * n,
        exp=[0.0] * n,
        charge=charge,
        discharge=discharge,
        soc=[CAL.start_soc_kwh] * n,
        curtail=[0.0] * n,
        start_soc=CAL.start_soc_kwh,
    )
    row = _row(fx, tr)
    assert row["wear_eur"] / dc == pytest.approx(CAL.wear_eur_per_dc_kwh)
    # The reference LP R (strategies.perfect_foresight) charges rate / 2 per DC
    # kWh on each leg, i.e. the same rate per DC kWh discharged over a cycle.
    per_cycle = (CAL.wear_eur_per_dc_kwh / 2.0) * (
        CAL.eff_charge * charge[0] + discharge[1] / CAL.eff_discharge
    )
    assert per_cycle / dc == pytest.approx(CAL.wear_eur_per_dc_kwh)


def test_a_planner_that_never_acts_ends_at_the_start_soc(fx):
    class Idle(_Fake):
        def plan(self, p):
            n = len(p.import_price)
            return [0.0] * n, [0.0] * n

    job = fx["job"]
    s = _strategy(fx, Idle())
    tr = st.simulate_month(s, job["idx"], job["load"], job["pv"], _view(job), CAL)
    row = _row(fx, tr)
    assert row["end_soc_equal"] and row["residual_kwh"] == 0
    s0 = st.simulate_month(st.S0(), job["idx"], job["load"], job["pv"], _view(job), CAL)
    assert row["variable_cost_eur"] == pytest.approx(_row(fx, s0)["variable_cost_eur"])


def test_a_planned_move_is_clamped_by_the_physics(fx):
    class Greedy(_Fake):
        def plan(self, p):
            n = len(p.import_price)
            return [99.0] * n, [0.0] * n

    job = fx["job"]
    tr = st.simulate_month(
        _strategy(fx, Greedy()), job["idx"], job["load"], job["pv"], _view(job), CAL
    )
    assert max(tr.soc) <= CAL.capacity_kwh + 1e-6
    assert max(tr.charge) <= CAL.max_charge_kw * st.DT_H + 1e-9


def test_seasonal_reserve():
    assert rp.month_reserve("2026-01", CAL) == CAL.reserve_frac
    assert rp.month_reserve("2026-11", CAL) == CAL.reserve_frac
    assert rp.month_reserve("2026-07", CAL) == CAL.floor_frac


def test_series_drops_a_counter_glitch_quarter(fx):
    starts = fx["starts"][:3]
    t0 = starts[0]
    bundle = {
        t0: {"house_load_kwh": 0.2, "pv_kwh": 0.1},
        starts[1]: {"house_load_kwh": 5000.0, "pv_kwh": 0.0},
    }
    load, pv_ = rp.build_series(bundle, starts, CAL)
    assert load == [0.2, 0.0, 0.0] and pv_[0] == 0.1


def test_summary_table_has_totals_gaps_and_the_end_soc_rows():
    def row(cost, resid=0.0):
        return {
            "adjusted_cost_eur": cost,
            "end_soc_equal": resid == 0,
            "residual_kwh": resid,
        }

    def month(name, complete, costs):
        return {
            "month": name,
            "quarters": 10,
            "complete": complete,
            "strategies": {n: row(c) for n, c in costs.items()},
        }

    months = [
        month("2026-05", True, {"S0": 10.0, "S3": 6.0, "R": 2.0}),
        month("2026-06", False, {"S0": 100.0, "S3": 50.0, "R": 20.0}),
    ]
    md = rp.render_markdown({"strategy_order": ["S0", "S3", "R"], "monthly": months})
    assert "| 2026-06 (partial) | 100.00 | 50.00 | 20.00 |" in md
    assert "| **total complete months** | **10.00** | **6.00** | **2.00** |" in md
    assert "| **total all available** | **110.00** | **56.00** | **22.00** |" in md
    complete = months[:1]
    (line,) = rp.gap_lines(complete, [("S3 vs R", "S3", "R")])
    # gap 4.00 EUR = 66.7 % of |S3| and 50 % of the saving S0 - R (8.00)
    assert "+4.00" in line and "+66.7 %" in line and "+50.0 %" in line


def test_month_entry_flags_a_partial_month(fx):
    job = fx["job"]
    entry = rp.month_entry({"month": job["month"]}, job, CAL)
    assert entry["complete"] is False and entry["quarters_missing"] > 0
    assert entry["quarters"] == len(job["idx"])


# Real planner, real call site ---------------------------------------------
REAL_CODE = """
    import json, sys
    from datetime import UTC, datetime, timedelta
    from pathlib import Path
    sys.path.insert(0, sys.argv[1])
    import planner_versions as pv
    import strategies as st
    cal = st.load_calibration(Path(sys.argv[3]))
    ref = sys.argv[2]
    n_days = 3
    t0 = datetime(2026, 4, 10, 0, 0, tzinfo=cal.tz).astimezone(UTC)
    starts = [t0 + timedelta(minutes=15 * i) for i in range(96 * n_days)]
    # The price swings each day, so the planner has something to trade.
    base = [0.10 + 0.20 * (0.5 + 0.5 * ((i % 96) > 60)) for i in range(len(starts))]
    load = [0.15] * len(starts)
    pv_ = [max(0.0, 0.5 - abs(i % 96 - 48) * 0.02) for i in range(len(starts))]
    end = 96 * 2 - 44  # decisions up to 13:00 on day 2 (local, 12:45 is the last)
    with pv.worktree(Path(sys.argv[4]), ref) as (root, sha):
        ad = pv.PlannerAdapter(pv.load_planner(root, sha))
        res = []
        for poison in (-40.0, 90.0):
            imp = list(base)
            for k in range(96 * 2, len(imp)):  # day 3: unpublished
                imp[k] = poison
            view = st.PriceView(starts, imp, [p * 0.5 for p in imp], cal.tz, 13)
            s = st.PlannerStrategy("T", ad, load, pv_, st.PlannerSettings(cadence_q=4))
            idx = list(range(0, end))
            tr = st.simulate_month(s, idx, load[:end], pv_[:end], view, cal)
            res.append({"soc": tr.soc, "imp": tr.imp})
        print(json.dumps({"same": res[0] == res[1], "fail": ad.solve_failures,
                          "moved": max(res[0]["soc"]) - min(res[0]["soc"]),
                          "sha": sha}))
"""


HARD_END_CODE = """
    import json, sys
    from datetime import UTC, datetime, timedelta
    from pathlib import Path
    sys.path.insert(0, sys.argv[1])
    import planner_versions as pv
    import strategies as st
    cal = st.load_calibration(Path(sys.argv[3]))
    t0 = datetime(2026, 12, 20, 0, 0, tzinfo=cal.tz).astimezone(UTC)
    n = 96 * 2
    starts = [t0 + timedelta(minutes=15 * i) for i in range(n + 96)]
    imp = [0.10 + 0.20 * ((i % 96) > 60) for i in range(len(starts))]
    exp = [p * 0.5 for p in imp]
    load = [0.30] * len(starts)
    pv_ = [max(0.0, 0.4 - abs(i % 96 - 48) * 0.02) for i in range(len(starts))]
    view = st.PriceView(starts, imp, exp, cal.tz, 13)
    idx = list(range(n))
    out = {}
    with pv.worktree(Path(sys.argv[4]), sys.argv[2]) as (root, sha):
        ad = pv.PlannerAdapter(pv.load_planner(root, sha))
        for key, frac, end in (("off", None, None), ("off_end", None, n),
                               ("h50", 0.5, n), ("h80", 0.8, n)):
            s = st.PlannerStrategy("T", ad, load, pv_,
                                   st.PlannerSettings(end_soc_frac=frac), end_index=end)
            tr = st.simulate_month(s, idx, load[:n], pv_[:n], view, cal)
            out[key] = {"soc": tr.soc, "end": tr.soc[-1]}
        out["fail"] = ad.solve_failures
    print(json.dumps(out))
"""


def test_real_planner_meets_the_hard_end_soc_and_is_unchanged_without_it():
    pytest.importorskip("highspy")
    pytest.importorskip("numpy")
    cal_file = EXAMPLE  # fictional values; the canonical file is outside git
    cal = st.load_calibration(cal_file)
    out = json.loads(
        _run_py(HARD_END_CODE, str(SCRIPTS), "79cf2ef", str(cal_file), str(REPO))
    )
    assert out["fail"] == 0
    assert abs(out["h50"]["end"] - 0.5 * cal.capacity_kwh) <= 1e-6
    assert abs(out["h80"]["end"] - 0.8 * cal.capacity_kwh) <= 1e-6
    # Without the option the trace is the old one, with or without end_index,
    # and it does not happen to end on the target (the check can fail).
    assert out["off_end"]["soc"] == out["off"]["soc"]
    assert abs(out["off"]["end"] - 0.5 * cal.capacity_kwh) > 1e-3


@pytest.mark.parametrize("ref", ["HEAD"])
def test_real_planner_uses_no_price_before_its_publication(ref):
    pytest.importorskip("highspy")
    pytest.importorskip("numpy")
    out = json.loads(_run_py(REAL_CODE, str(SCRIPTS), ref, str(EXAMPLE), str(REPO)))
    assert out["same"] is True
    assert out["fail"] == 0
    assert out["moved"] > 0.5  # the planner did trade: the test can fail
    assert out["sha"] == _git(REPO, "rev-parse", ref)


# AC-4 -------------------------------------------------------------------
def test_nothing_under_custom_components_changed_by_this_work():
    """No commit of this benchmark changes the integration (custom_components)."""
    assert private_results.benchmark_commits_touching("custom_components") == []
