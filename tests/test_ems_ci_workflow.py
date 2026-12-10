"""Structure test of .github/workflows/ems-ng-ci.yml."""

from __future__ import annotations

import json
from pathlib import Path

import yaml

WORKFLOW = (
    Path(__file__).resolve().parents[1] / ".github" / "workflows" / "ems-ng-ci.yml"
)
BASE = "agent/ems-next-generation"

NIGHTLY = "agent/ems-ng-nightly"
CANCEL = "${{ github.event_name == 'pull_request' }}"


def _load() -> dict:
    return yaml.safe_load(WORKFLOW.read_text())


def test_trigger_only_pull_request_for_dev_branch():
    wf = _load()
    on = wf.get("on", wf.get(True))
    assert set(on) == {"pull_request", "push"}
    pr = on["pull_request"]
    assert pr["types"] == ["opened", "synchronize", "reopened", "labeled"]
    assert pr["branches"] == [BASE]
    assert "main" not in pr["branches"]
    assert on["push"] == {"branches": [NIGHTLY]}


def test_permissions_read_only():
    assert _load()["permissions"] == {"contents": "read"}


def test_no_workflow_level_concurrency():
    assert "concurrency" not in _load()


def test_every_job_has_timeout_and_concurrency():
    jobs = _load()["jobs"]
    assert {"impact", "lint", "targeted", "twin", "hassfest", "hacs"} <= set(jobs)
    groups = set()
    for name, job in jobs.items():
        assert isinstance(job.get("timeout-minutes"), int), name
        conc = job["concurrency"]
        assert conc["cancel-in-progress"] == CANCEL, name
        assert "|| 'nightly'" in conc["group"], name
        if name == "heavy":
            continue
        if name == "install":
            assert conc["group"].startswith("ems-ng-heavy-"), name
            assert conc["group"].endswith("-install"), name
            continue
        assert conc["group"].startswith("ems-ng-light-"), name
        assert conc["group"].endswith(f"-{name}"), name
        groups.add(conc["group"])
    assert len(groups) == len(jobs) - 2


def test_only_heavy_is_sharded():
    for name, job in _load()["jobs"].items():
        assert ("strategy" in job) == (name == "heavy"), name


def test_job_conditions():
    jobs = _load()["jobs"]
    assert jobs["hassfest"]["if"] == "needs.impact.outputs.code == 'true'"
    assert jobs["hacs"]["if"] == "needs.impact.outputs.code == 'true'"
    assert jobs["twin"]["if"] == "needs.impact.outputs.twin == 'true'"
    assert jobs["targeted"]["if"] == "needs.impact.outputs.tests != ''"
    assert set(jobs["targeted"]["needs"]) == {"impact", "lint"}


def test_twin_job_installs_twin_requirements_and_runs_tests():
    steps = _load()["jobs"]["twin"]["steps"]
    runs = [s.get("run", "") for s in steps]
    assert "pip install -r experiments/twin/requirements.txt" in runs
    assert any(
        s.get("run") == "python -m pytest -q"
        and s.get("working-directory") == "experiments/twin"
        for s in steps
    )


def test_impact_job_fetches_full_history_and_exposes_outputs():
    job = _load()["jobs"]["impact"]
    assert job["steps"][0]["with"]["fetch-depth"] == 0
    assert set(job["outputs"]) == {"code", "twin", "tests"}


def test_lint_scope_excludes_experiments():
    runs = [s.get("run", "") for s in _load()["jobs"]["lint"]["steps"]]
    ruff = [r for r in runs if r.startswith("ruff ")]
    assert len(ruff) == 2
    for cmd in ruff:
        assert not cmd.rstrip().endswith(" .")
        assert "experiments" not in cmd
        assert "custom_components" in cmd and "tests" in cmd


CI = WORKFLOW.parent / "ci.yml"


def _heavy() -> dict:
    return _load()["jobs"]["heavy"]


def _step(job: dict, step_id_or_name: str) -> dict:
    for s in job["steps"]:
        if step_id_or_name in (s.get("id"), s.get("name")):
            return s
    raise AssertionError(step_id_or_name)


def _ci_test_job() -> dict:
    return yaml.safe_load(CI.read_text())["jobs"]["test"]


def test_heavy_condition_requires_code_and_label():
    cond = " ".join(_heavy()["if"].split())
    assert cond == (
        "(github.event_name == 'push' && "
        "github.ref == 'refs/heads/agent/ems-ng-nightly') || "
        "(needs.impact.outputs.code == 'true' && "
        "((github.event.action == 'labeled' && "
        "github.event.label.name == 'ci:heavy') || "
        "(github.event.action != 'labeled' && "
        "contains(github.event.pull_request.labels.*.name, 'ci:heavy'))))"
    )


def test_impact_short_circuits_on_push_without_calling_the_script():
    steps = _load()["jobs"]["impact"]["steps"]
    run = next(s["run"] for s in steps if s.get("id") == "impact")
    push_branch, _, rest = run.partition("exit 0")
    assert '"$GITHUB_EVENT_NAME" = "push"' in push_branch
    for line in ("code=true", "twin=true", "tests="):
        assert f'echo "{line}"' in push_branch
    assert "ems_impact.py" not in push_branch
    assert "ems_impact.py" in rest


def test_install_job_is_label_gated_and_bounded():
    job = _load()["jobs"]["install"]
    assert " ".join(job["if"].split()) == " ".join(_heavy()["if"].split())
    assert job["timeout-minutes"] == 20
    assert job["needs"] == ["impact", "lint"]
    assert "strategy" not in job
    runs = " ".join(s.get("run", "") for s in job["steps"])
    assert "scripts/ems_install_check.py" in runs
    assert "tests/install/test_clean_install.py" in runs
    assert "grep -E '^pytest-homeassistant-custom-component=='" in runs


def test_heavy_needs_impact_and_lint():
    assert _heavy()["needs"] == ["impact", "lint"]


def test_heavy_has_8_shards_and_60_minute_timeout():
    job = _heavy()
    assert job["strategy"]["matrix"]["shard"] == [1, 2, 3, 4, 5, 6, 7, 8]
    assert job["timeout-minutes"] == 60


def test_heavy_concurrency_is_own_group_per_pr_and_shard():
    conc = _heavy()["concurrency"]
    assert conc["cancel-in-progress"] == CANCEL
    assert conc["group"] == (
        "ems-ng-heavy-${{ github.event.pull_request.number || 'nightly' }}"
        "-${{ matrix.shard }}"
    )
    for name, job in _load()["jobs"].items():
        if name == "install":
            assert job["concurrency"]["group"] == (
                "ems-ng-heavy-${{ github.event.pull_request.number || 'nightly' }}"
                "-install"
            )
        elif name != "heavy":
            assert job["concurrency"]["group"] != conc["group"]
            assert not job["concurrency"]["group"].startswith("ems-ng-heavy-")


def test_heavy_checkout_full_history_and_python_setup():
    steps = _heavy()["steps"]
    assert steps[0]["uses"].startswith("actions/checkout@")
    assert steps[0]["with"]["fetch-depth"] == 0
    # Python 3.13 comes from the job container; the pip cache from actions/cache.
    assert _heavy()["container"].startswith("python:3.13-bookworm")
    # Git must trust the checkout, which another uid owns, before any git call.
    assert steps[1]["run"] == (
        'git config --global --add safe.directory "$GITHUB_WORKSPACE"'
    )
    cache = steps[2]
    assert cache["uses"].startswith("actions/cache@")
    assert cache["with"]["path"] == _heavy()["env"]["PIP_CACHE_DIR"]
    assert cache["with"]["path"].startswith("/")
    assert "hashFiles('requirements-test.txt')" in cache["with"]["key"]
    assert {"run": "pip install -r requirements-test.txt"} in steps


def test_heavy_commands_match_ci_yml():
    ci = _ci_test_job()
    heavy = _heavy()
    assert _step(heavy, "select")["run"] == _step(ci, "select")["run"]
    ci_run = _step(ci, "Run this shard")["run"]
    ci_run = "".join(
        line + "\n" for line in ci_run.splitlines() if "--junitxml" not in line
    )
    assert _step(heavy, "Run this shard")["run"] == ci_run


def test_heavy_hash_seed_and_no_artifacts():
    heavy = _heavy()
    assert _load()["env"]["PYTHONHASHSEED"] == "0"
    assert heavy["env"]["PYTHONHASHSEED"] == "0"
    text = yaml.safe_dump(heavy)
    assert "junitxml" not in text
    assert "upload-artifact" not in text


SMOKE = (
    Path(__file__).resolve().parents[1]
    / ".github"
    / "workflows"
    / "ems-ng-highspy-smoke.yml"
)


def _smoke_wf() -> dict:
    return yaml.safe_load(SMOKE.read_text())


def test_smoke_triggers_and_permissions():
    wf = _smoke_wf()
    on = wf.get("on", wf.get(True))
    assert set(on) == {"pull_request", "push", "workflow_dispatch"}
    assert on["push"] == {"branches": [NIGHTLY]}
    pr = on["pull_request"]
    assert pr["types"] == ["opened", "synchronize", "reopened", "labeled"]
    assert pr["branches"] == [BASE]
    assert "main" not in SMOKE.read_text().split("jobs:")[0].replace(BASE, "")
    assert wf["permissions"] == {"contents": "read"}


def test_smoke_job_runner_timeout_and_concurrency():
    job = _smoke_wf()["jobs"]["smoke"]
    assert job["runs-on"] == "ubuntu-24.04-arm"
    assert job["timeout-minutes"] == 15
    assert job["needs"] == "impact"
    conc = job["concurrency"]
    assert conc["cancel-in-progress"] == CANCEL
    assert conc["group"] == (
        "ems-ng-highspy-smoke-${{ github.event.pull_request.number || github.run_id }}"
    )


def test_smoke_condition_uses_label_event_name():
    cond = _smoke_wf()["jobs"]["smoke"]["if"]
    assert "github.event_name == 'workflow_dispatch'" in cond
    assert "github.event.label.name == 'ci:heavy'" in cond
    assert "contains(github.event.pull_request.labels.*.name, 'ci:heavy')" in cond
    assert "needs.impact.outputs.relevant == 'true'" in cond
    assert (
        "github.event_name == 'push' && github.ref == 'refs/heads/agent/ems-ng-nightly'"
    ) in cond
    assert cond.index("github.ref ==") < cond.index("needs.impact.outputs.relevant")


def test_smoke_impact_is_relevant_on_push():
    steps = _smoke_wf()["jobs"]["impact"]["steps"]
    run = next(s["run"] for s in steps if s.get("id") == "impact")
    assert '"$GITHUB_EVENT_NAME" = "push"' in run.split("exit 0")[0]


def test_smoke_runs_in_musl_container_and_uploads_always():
    steps = _smoke_wf()["jobs"]["smoke"]["steps"]
    run = next(s["run"] for s in steps if "run" in s)
    assert "python:${{ matrix.python }}-alpine" in run
    assert "--only-binary=:all:" in run
    assert "grep -E ^highspy== requirements-test.txt" in run
    assert "scripts/highspy_smoke.py" in run
    upload = steps[-1]
    assert upload["uses"].startswith("actions/upload-artifact@")
    assert upload["if"] == "always()"
    assert upload["with"]["path"] == "highspy-smoke.json"
    assert upload["with"]["name"] == "highspy-smoke-${{ matrix.python }}"


def test_smoke_matrix_covers_python_313_and_314():
    job = _smoke_wf()["jobs"]["smoke"]
    assert job["strategy"]["matrix"] == {"python": ["3.13", "3.14"]}
    assert job["strategy"]["fail-fast"] is False
    assert job["name"] == "HiGHS smoke (aarch64 musl, ${{ matrix.python }})"


def test_highspy_pin_matches_manifest_and_test_requirements():
    root = Path(__file__).resolve().parents[1]
    manifest = json.loads(
        (root / "custom_components/alpha_ems_manager/manifest.json").read_text()
    )
    manifest_pins = [r for r in manifest["requirements"] if r.startswith("highspy")]
    test_pins = [
        line.strip()
        for line in (root / "requirements-test.txt").read_text().splitlines()
        if line.startswith("highspy")
    ]
    assert len(manifest_pins) == 1
    assert len(test_pins) == 1
    assert manifest_pins == test_pins


def test_smoke_impact_job_checks_relevant_paths():
    job = _smoke_wf()["jobs"]["impact"]
    assert job["timeout-minutes"] == 5
    assert job["outputs"]["relevant"] == "${{ steps.impact.outputs.relevant }}"
    assert job["steps"][0]["with"]["fetch-depth"] == 0
    script = job["steps"][1]["run"]
    for path in (
        "manifest",
        "requirements-test",
        "highspy_smoke",
        "ems/optimizer/",
    ):
        assert path in script
    assert "workflow_dispatch" in script


def test_smoke_job_names_do_not_repeat_other_workflows():
    def names(path: Path) -> set[str]:
        jobs = yaml.safe_load(path.read_text())["jobs"]
        return {job.get("name", key) for key, job in jobs.items()}

    others: set[str] = set()
    for path in SMOKE.parent.glob("*.yml"):
        if path != SMOKE:
            others |= names(path)
    assert names(SMOKE) & others == set()
