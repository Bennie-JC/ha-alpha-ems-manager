"""Tests for the run subcommand of scripts/benchmark_fixed.py (fake runner only)."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location(
    "benchmark_fixed_run", ROOT / "scripts/benchmark_fixed.py"
)
bf = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bf)

HEAD = "h" * 40
PLANNER = "p" * 40
PATCH = b"synthetic patch bytes"
CAL = b"synthetic calibration"
CAL_SHA = hashlib.sha256(CAL).hexdigest()
MOD = "benchmarks/2026-under-2027/results/MANIFEST.md"
CALSRC = "benchmarks/2026-under-2027/scripts/calibration_source.py"
GOOD_STATUS = f" M {MOD}\n M {CALSRC}\n".encode()
FILES = {
    "modelled_bundle": ("model.csv", b"m"),
    "joint_bundle": ("joint.csv", b"j"),
    "calibration": ("cal.json", CAL),
}


def _sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


@pytest.fixture
def env(tmp_path):
    inputs = tmp_path / "inputs"
    inputs.mkdir()
    for name, data in FILES.values():
        (inputs / name).write_bytes(data)
    manifest = {
        "manifest_version": "t-v1",
        "inputs": [
            {"role": r, "file_name": n, "sha256": _sha(d)}
            for r, (n, d) in FILES.items()
        ],
        "tariff_set": {"source": "harness_profile", "versions": {}},
        "harness": {"commit": HEAD, "pin_patch_sha256": _sha(PATCH)},
        "baselines": {
            "beta.117": [{"id": "planner", "net_eur_per_year": 100.0}],
        },
    }
    mpath = tmp_path / "manifest.json"
    mpath.write_text(json.dumps(manifest))
    harness = tmp_path / "harness"
    harness.mkdir()
    return SimpleNamespace(
        tmp=tmp_path,
        inputs=inputs,
        mpath=mpath,
        harness=harness,
        history=tmp_path / "h.jsonl",
    )


class Fake:
    def __init__(
        self, work, head=HEAD, status=GOOD_STATUS, patch=PATCH, cal=CAL_SHA, names=None
    ):
        self.calls = []
        self.work = work
        self.head, self.status, self.patch, self.cal = head, status, patch, cal
        self.names = names or {
            "ref": ["S0", "S1", "S2", "R"],
            "planner": ["S3"],
            "variants": ["S5a", "S5b"],
            "joint": ["J1"],
        }

    def __call__(self, argv, cwd=None, env=None):
        self.calls.append((list(argv), cwd, env))
        if argv[0] == "git":
            sub = argv[3]
            if sub == "rev-parse" and argv[4] == "HEAD":
                return SimpleNamespace(returncode=0, stdout=self.head.encode() + b"\n")
            if sub == "rev-parse":
                return SimpleNamespace(returncode=0, stdout=PLANNER.encode() + b"\n")
            if sub == "status":
                return SimpleNamespace(returncode=0, stdout=self.status)
            if sub == "diff":
                return SimpleNamespace(returncode=0, stdout=self.patch)
        script = Path(argv[1]).name
        key = {
            "run_continuous.py": "ref",
            "run_continuous_planner.py": "planner",
            "run_variants.py": "variants",
            "run_joint.py": "joint",
        }[script]
        out = Path(argv[argv.index("--out") + 1])
        out.mkdir(parents=True)
        totals = {
            n: {"total_cost_eur": 101.5, "cycles": 2.0, "wear_eur": 3.0}
            for n in self.names[key]
        }
        (out / "results.json").write_text(
            json.dumps({"calibration_sha256": self.cal, "annual": {"totals": totals}})
        )
        return SimpleNamespace(returncode=0, stdout=b"")

    def runner_calls(self):
        return [c for c in self.calls if c[0][0] != "git"]


def go(env, fake, out=None, run=None, **kw):
    return (run or bf.run_benchmark)(
        manifest_path=env.mpath,
        inputs_dir=env.inputs,
        harness_dir=env.harness,
        planner_ref="beta.999",
        planner_repo=env.tmp / "repo",
        work_dir=env.tmp / "work",
        history_path=env.history,
        run_command=fake,
        out=(out.append if out is not None else (lambda _m: None)),
        **kw,
    )


def test_hash_mismatch_refuses_before_any_command(env):
    (env.inputs / "model.csv").write_bytes(b"changed")
    fake = Fake(env.tmp / "work")
    with pytest.raises(bf.BenchmarkError, match="verify failed"):
        go(env, fake)
    assert fake.calls == []
    assert not env.history.exists()


def test_counter_proof_without_verify_the_runner_is_called(env):
    (env.inputs / "model.csv").write_bytes(b"changed")
    fake = Fake(env.tmp / "work")
    go(env, fake, run=lambda **kw: bf._run_after_verify(clock=bf.time.monotonic, **kw))
    assert fake.calls  # the verify call is what stops the run in the test above


def test_main_exits_nonzero_on_differing_input(env, capsys):
    (env.inputs / "model.csv").write_bytes(b"changed")
    code = bf.main(
        [
            "run",
            "--manifest",
            str(env.mpath),
            "--inputs-dir",
            str(env.inputs),
            "--harness-dir",
            str(env.harness),
            "--planner-ref",
            "x",
            "--planner-repo",
            str(env.tmp),
            "--work-dir",
            str(env.tmp / "w"),
            "--history",
            str(env.history),
        ]
    )
    assert code == 1
    assert "verify failed" in capsys.readouterr().out


def test_wrong_harness_head_names_expected_commit(env):
    fake = Fake(env.tmp / "work", head="x" * 40)
    with pytest.raises(bf.BenchmarkError, match=HEAD):
        go(env, fake)
    assert fake.runner_calls() == []


def test_patch_hash_mismatch(env):
    fake = Fake(env.tmp / "work", patch=PATCH + b"x")
    with pytest.raises(bf.BenchmarkError, match="pin_patch_sha256"):
        go(env, fake)
    assert fake.runner_calls() == []


def test_extra_modified_file(env):
    fake = Fake(env.tmp / "work", status=GOOD_STATUS + b" M other.py\n")
    with pytest.raises(bf.BenchmarkError, match=r"other\.py"):
        go(env, fake)
    assert fake.runner_calls() == []


def test_missing_pinned_file_and_untracked(env):
    fake = Fake(env.tmp / "work", status=f" M {MOD}\n".encode())
    with pytest.raises(bf.BenchmarkError, match="pinned"):
        go(env, fake)
    fake = Fake(env.tmp / "work", status=GOOD_STATUS + b"?? new.py\n")
    with pytest.raises(bf.BenchmarkError, match=r"new\.py"):
        go(env, fake)


def test_missing_harness_names_git_init_route(env):
    env.harness.rmdir()
    with pytest.raises(bf.BenchmarkError, match="git init"):
        go(env, Fake(env.tmp / "work"))


def test_argv_env_and_order(env):
    fake = Fake(env.tmp / "work")
    go(env, fake)
    runs = fake.runner_calls()
    assert [Path(c[0][1]).name for c in runs] == [
        "run_continuous.py",
        "run_continuous_planner.py",
        "run_variants.py",
        "run_joint.py",
    ]
    work = (env.tmp / "work").resolve()
    r = "benchmarks/2026-under-2027/runners"
    b = str(env.inputs / "model.csv")
    py = sys.executable
    assert [c[0] for c in runs] == [
        [py, f"{r}/run_continuous.py", "--bundle", b, "--out", str(work / "ref")],
        [
            py,
            f"{r}/run_continuous_planner.py",
            "--bundle",
            b,
            "--out",
            str(work / "planner"),
            "--name",
            "S3",
            "--planner-ref",
            PLANNER,
            "--repo",
            str(env.tmp / "repo"),
            "--end-soc-frac",
            "0.5",
            "--worktree-parent",
            str(work / "wt" / "planner"),
        ],
        [
            py,
            f"{r}/run_variants.py",
            "--bundle",
            b,
            "--out",
            str(work / "variants"),
            "--planner-ref",
            PLANNER,
        ],
        [
            py,
            f"{r}/run_joint.py",
            "--bundle",
            str(env.inputs / "joint.csv"),
            "--out",
            str(work / "joint"),
        ],
    ]
    for argv, cwd, e in runs:
        assert "--compare" not in argv and "--compare-ref" not in argv
        assert cwd == str(env.harness)
        assert e["BENCH_CALIBRATION"] == str(env.inputs / "cal.json")
    git = [c[0] for c in fake.calls if c[0][0] == "git"]
    assert git[-1] == [
        "git",
        "-C",
        str(env.tmp / "repo"),
        "rev-parse",
        "beta.999^{commit}",
    ]


def test_calibration_mismatch(env):
    fake = Fake(env.tmp / "work", cal="0" * 64)
    with pytest.raises(bf.BenchmarkError, match="calibration_sha256"):
        go(env, fake)
    assert not env.history.exists()


def test_duplicate_name_across_files(env):
    fake = Fake(
        env.tmp / "work",
        names={"ref": ["S0"], "planner": ["S3"], "variants": ["S3"], "joint": ["J1"]},
    )
    with pytest.raises(bf.BenchmarkError, match="two result files"):
        go(env, fake)
    assert not env.history.exists()


def test_missing_totals(env, tmp_path):
    p = tmp_path / "results.json"
    p.write_text(json.dumps({"calibration_sha256": CAL_SHA, "annual": {}}))
    with pytest.raises(bf.BenchmarkError, match=r"annual\.totals"):
        bf.read_results(p, CAL_SHA)


def test_row_contents_one_row_and_printed_difference(env):
    fake = Fake(env.tmp / "work")
    out = []
    clock = iter([10.0, 70.0]).__next__
    row = go(env, fake, out=out, clock=clock)
    lines = env.history.read_text().splitlines()
    assert len(lines) == 1
    stored = json.loads(lines[0])
    assert stored == row
    assert stored["version"] == "beta.999" and stored["commit"] == PLANNER
    assert stored["manifest_hash"] == bf.manifest_hash(env.mpath)
    assert set(stored["eur_per_year"]) == {
        "S0",
        "S1",
        "S2",
        "R",
        "S3",
        "S5a",
        "S5b",
        "J1",
    }
    assert stored["eur_per_year"]["S3"] == 101.5
    assert stored["cycles"]["S3"] == 2.0 and stored["wear_eur"]["S3"] == 3.0
    assert stored["runtime_s"] == 60.0
    text = "\n".join(out)
    assert "S3: 101.5000 EUR/yr" in text and "difference +1.5000" in text
    assert "tariff_set.source: harness_profile" in text
    assert CAL.decode() not in text + lines[0]


def test_relative_inputs_dir_and_planner_repo_are_resolved(env, monkeypatch):
    repo = env.tmp / "repo"
    repo.mkdir()
    monkeypatch.chdir(env.tmp)
    fake = Fake(env.tmp / "work")
    bf.run_benchmark(
        manifest_path=env.mpath,
        inputs_dir=Path("inputs"),
        harness_dir=env.harness,
        planner_ref="beta.999",
        planner_repo=Path("repo"),
        work_dir=env.tmp / "work",
        history_path=env.history,
        run_command=fake,
        out=lambda _m: None,
    )
    runs = fake.runner_calls()
    inputs = (env.tmp / "inputs").resolve()
    assert runs[0][0][runs[0][0].index("--bundle") + 1] == str(inputs / "model.csv")
    planner = runs[1][0]
    assert planner[planner.index("--repo") + 1] == str(repo.resolve())
    assert runs[3][0][runs[3][0].index("--bundle") + 1] == str(inputs / "joint.csv")
    for _argv, _cwd, e in runs:
        assert e["BENCH_CALIBRATION"] == str(inputs / "cal.json")


# --- per-strategy extra row fields -------------------------------------------


def _write_results(path, totals):
    path.write_text(
        json.dumps({"calibration_sha256": CAL_SHA, "annual": {"totals": totals}})
    )
    return path


S3 = {
    "total_cost_eur": 837.2302,
    "cycles": 300.0,
    "wear_eur": 154.27,
    "dc_kwh_charged": 1000.0,
    "dc_kwh_discharged": 900.0,
    "net_eur_by_month": {"2026-01": 70.0, "2026-02": 60.0},
}
S0 = {"total_cost_eur": 1215.14, "cycles": 0.0, "wear_eur": 0.0}


def _row_from(env, tmp_path, totals):
    p = _write_results(tmp_path / "r.json", totals)
    res = bf.read_results(p, CAL_SHA)
    opt = bf.read_optional(p, CAL_SHA)
    return bf.build_row(
        version="b",
        commit="c",
        manifest_path=env.mpath,
        eur_per_year={k: v[0] for k, v in res.items()},
        cycles={k: v[1] for k, v in res.items()},
        wear_eur={k: v[2] for k, v in res.items()},
        runtime_s=1.0,
        **{key: {k: opt[k][key] for k in res} for key in bf.OPTIONAL_KEYS},
    )


def test_net_before_wear_subtraction_and_sign(env, tmp_path):
    row = _row_from(env, tmp_path, {"S3": S3, "S0": S0})
    nbw = row["net_before_wear_eur_per_year"]
    assert nbw["S3"] == pytest.approx(682.9602)
    assert nbw["S0"] == pytest.approx(1215.14)
    for s in nbw:
        assert nbw[s] == row["eur_per_year"][s] - row["wear_eur"][s]
    # sign: the no-battery cost is the highest, the planner is lower
    assert row["eur_per_year"]["S0"] > row["eur_per_year"]["S3"]
    assert set(row["dc_kwh_charged"]) == set(row["eur_per_year"])
    assert row["net_eur_by_month"]["S3"] == S3["net_eur_by_month"]
    assert row["dc_kwh_charged"]["S0"] is None  # emitted for S3 only
    assert row["dc_kwh_charged"]["S3"] == 1000.0
    assert row["dc_kwh_discharged"]["S3"] == 900.0


def test_fields_null_as_a_whole_when_not_emitted(env, tmp_path):
    row = _row_from(env, tmp_path, {"S3": dict(S0), "S0": S0})
    for key in bf.OPTIONAL_KEYS:
        assert row[key] is None
    assert row["net_before_wear_eur_per_year"] is not None


def test_regime_and_input_hashes_from_manifest(env, tmp_path):
    manifest = json.loads(env.mpath.read_text())
    manifest["regime"] = "regime one"
    env.mpath.write_text(json.dumps(manifest))
    row = _row_from(env, tmp_path, {"S3": S3})
    assert row["regime"] == "regime one"
    assert row["input_hashes"] == {r: _sha(d) for r, (_n, d) in FILES.items()}
    manifest["regime"] = "regime two"
    env.mpath.write_text(json.dumps(manifest))
    assert _row_from(env, tmp_path, {"S3": S3})["regime"] == "regime two"


def test_old_row_loads_and_stale_hash_refused(env):
    old = {"version": "x", "manifest_hash": bf.manifest_hash(env.mpath)}
    bf.append_row(old, env.history, env.mpath)
    assert json.loads(env.history.read_text())["version"] == "x"
    with pytest.raises(ValueError, match="manifest_hash"):
        bf.append_row(dict(old, manifest_hash="0" * 64), env.history, env.mpath)


def test_run_appends_null_optional_fields(env):
    row = go(env, Fake(env.tmp / "work"))
    for key in bf.OPTIONAL_KEYS:
        assert row[key] is None
    assert row["regime"] is None  # test manifest has no regime
    assert row["net_before_wear_eur_per_year"]["S3"] == 101.5 - 3.0
    assert set(row["input_hashes"]) == set(FILES)


def test_run_marks_row_corrected_with_overlay_file(env):
    overlay = env.tmp / "overlay.json"
    overlay.write_text(json.dumps({"entries": [{"day": "2026-12-15"}]}))
    row = go(env, Fake(env.tmp / "work"), overlay_path=overlay)
    assert row["corrected"] is True
    assert json.loads(env.history.read_text().splitlines()[-1])["corrected"] is True


def test_run_without_overlay_leaves_row_unmarked(env):
    row = go(env, Fake(env.tmp / "work"))
    assert row["corrected"] is None
