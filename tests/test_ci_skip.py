"""Gate decisions of scripts/ci_skip.py and the workflow YAML around them."""

import importlib.util
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location(
    "ci_skip", ROOT / "scripts" / "ci_skip.py"
)
ci_skip = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ci_skip)

NOW = datetime(2026, 12, 13, 3, 0, tzinfo=UTC)
GREEN = {"tree": "T1", "tests": ["success"] * 8}


def test_same_tree_green_skips():
    assert ci_skip.decide_push("T1", [GREEN], set()) is True


def test_red_on_the_tree_runs():
    assert ci_skip.decide_push("T1", [GREEN], {"T1"}) is False


def test_different_tree_runs():
    assert ci_skip.decide_push("T2", [GREEN], set()) is False


def test_green_run_with_skipped_tests_is_no_proof():
    run = {"tree": "T1", "tests": ["skipped"] * 8}
    assert ci_skip.decide_push("T1", [run], set()) is False
    assert ci_skip.decide_push("T1", [{"tree": "T1", "tests": []}], set()) is False
    assert ci_skip.decide_push("T1", [{"tree": "T1", "tests": None}], set()) is False


def test_empty_data_runs():
    assert ci_skip.decide_push("T1", [], set()) is False
    assert ci_skip.decide_push("", [GREEN], set()) is False


def test_nightly_decisions():
    day = timedelta(days=1)
    last = {"completed_at": NOW - day}
    assert ci_skip.decide_nightly("h", 0, last, NOW) is False
    assert ci_skip.decide_nightly("h", 3, last, NOW) is True
    assert ci_skip.decide_nightly("h", None, last, NOW) is True
    assert ci_skip.decide_nightly("h", 0, {"completed_at": NOW - 8 * day}, NOW) is True
    assert ci_skip.decide_nightly("h", 0, None, NOW) is True


class FakeApi:
    """Stubbed GitHub API: trees by sha, runs by status, jobs by run id."""

    def __init__(self, runs_by_file, jobs, trees, ahead=0, fail=False):
        self.runs_by_file, self.jobs, self.trees = runs_by_file, jobs, trees
        self.ahead, self.fail, self.paths = ahead, fail, []

    def __call__(self, path):
        self.paths.append(path)
        if self.fail:
            raise OSError("boom")
        if "/git/commits/" in path:
            return {"tree": {"sha": self.trees[path.rsplit("/", 1)[1]]}}
        if "/actions/workflows/" in path:
            file = path.split("/workflows/")[1].split("/")[0]
            status = path.split("status=")[1].split("&")[0]
            return {"workflow_runs": self.runs_by_file.get((file, status), [])}
        if "/actions/runs/" in path:
            run_id = int(path.split("/runs/")[1].split("/")[0])
            return {"jobs": self.jobs[run_id]}
        if "/compare/" in path:
            return {"ahead_by": self.ahead}
        raise AssertionError(path)


def _run(rid, sha, conclusion="success", updated="2026-12-12T03:00:00Z"):
    return {"id": rid, "head_sha": sha, "conclusion": conclusion, "updated_at": updated}


def _push(api, tmp_path, event="push", ref_type="branch", extra=None):
    out = tmp_path / "out"
    env = {
        **(extra or {}),
        "REPO": "o/r",
        "SHA": "cur",
        "REF_TYPE": ref_type,
        "EVENT_NAME": event,
        "GITHUB_OUTPUT": str(out),
    }
    import os

    old = os.environ.get("GITHUB_OUTPUT")
    os.environ["GITHUB_OUTPUT"] = str(out)
    try:
        ci_skip.main(["push"], api=api, env=env, now=NOW)
    finally:
        if old is None:
            del os.environ["GITHUB_OUTPUT"]
        else:
            os.environ["GITHUB_OUTPUT"] = old
    return out.read_text().strip()


TESTS_OK = [{"name": f"Tests (shard {i}/8)", "conclusion": "success"} for i in range(8)]


def test_cli_green_tree_skips(tmp_path):
    api = FakeApi(
        {("ci.yml", "success"): [_run(1, "pr")]}, {1: TESTS_OK}, {"cur": "T", "pr": "T"}
    )
    assert _push(api, tmp_path) == "already_passed=true"


def test_cli_one_green_and_one_red_on_same_tree_runs(tmp_path):
    api = FakeApi(
        {
            ("ci.yml", "success"): [_run(1, "pr")],
            ("ci.yml", "failure"): [_run(2, "other", "failure")],
        },
        {1: TESTS_OK},
        {"cur": "T", "pr": "T", "other": "T"},
    )
    assert _push(api, tmp_path) == "already_passed=false"
    assert any("status=failure" in p for p in api.paths)
    assert any("status=success" in p for p in api.paths)


def test_cli_api_error_runs(tmp_path):
    assert _push(FakeApi({}, {}, {}, fail=True), tmp_path) == "already_passed=false"


def test_cli_malformed_response_runs(tmp_path):
    assert _push(lambda path: {}, tmp_path) == "already_passed=false"


def test_cli_non_push_event_runs(tmp_path):
    api = FakeApi(
        {("ci.yml", "success"): [_run(1, "pr")]}, {1: TESTS_OK}, {"cur": "T", "pr": "T"}
    )
    assert _push(api, tmp_path, event="schedule") == "already_passed=false"


def _nightly(api, tmp_path, *args):
    import os

    out = tmp_path / "nout"
    out.unlink(missing_ok=True)
    os.environ["GITHUB_OUTPUT"] = str(out)
    try:
        ci_skip.main(
            ["nightly", *args], api=api, env={"REPO": "o/r", "SHA": "cur"}, now=NOW
        )
    finally:
        del os.environ["GITHUB_OUTPUT"]
    return out.read_text().strip()


REAL = [{"name": "Nightly full suite / Tests (shard 1/8)", "conclusion": "success"}]
SKIPPED = [{"name": "Nightly full suite", "conclusion": "skipped"}]


def test_nightly_cli_skips_when_nothing_changed(tmp_path):
    api = FakeApi(
        {("nightly.yml", "success"): [_run(5, "old")]}, {5: REAL}, {}, ahead=0
    )
    assert _nightly(api, tmp_path) == "run=false"


def test_nightly_cli_runs_on_new_commits(tmp_path):
    api = FakeApi(
        {("nightly.yml", "success"): [_run(5, "old")]}, {5: REAL}, {}, ahead=2
    )
    assert _nightly(api, tmp_path) == "run=true"


def test_nightly_cli_runs_when_last_real_run_is_old(tmp_path):
    run = _run(5, "old", updated="2026-12-05T03:00:00Z")
    api = FakeApi({("nightly.yml", "success"): [run]}, {5: REAL}, {}, ahead=0)
    assert _nightly(api, tmp_path) == "run=true"


def test_nightly_skipped_full_suite_is_not_a_success(tmp_path):
    # Newest night succeeded only because full-suite was skipped; the real one is old.
    runs = [
        _run(6, "old", updated="2026-12-12T03:00:00Z"),
        _run(5, "old", updated="2026-12-04T03:00:00Z"),
    ]
    api = FakeApi(
        {("nightly.yml", "success"): runs}, {6: SKIPPED, 5: REAL}, {}, ahead=0
    )
    assert _nightly(api, tmp_path) == "run=true"
    api = FakeApi({("nightly.yml", "success"): runs[:1]}, {6: SKIPPED}, {}, ahead=0)
    (tmp_path / "nout").unlink()
    assert _nightly(api, tmp_path) == "run=true"


def test_nightly_api_error_runs(tmp_path):
    assert _nightly(FakeApi({}, {}, {}, fail=True), tmp_path) == "run=true"


def test_nightly_max_age_days_option_is_used(tmp_path):
    old = _run(5, "old", updated="2026-12-09T03:00:00Z")  # 4 days old
    api = FakeApi({("nightly.yml", "success"): [old]}, {5: REAL}, {}, ahead=0)
    assert _nightly(api, tmp_path, "--max-age-days", "3") == "run=true"
    assert _nightly(api, tmp_path, "--max-age-days", "7") == "run=false"
    fresh = _run(5, "old", updated="2026-12-11T03:00:00Z")  # 2 days old
    api = FakeApi({("nightly.yml", "success"): [fresh]}, {5: REAL}, {}, ahead=0)
    assert _nightly(api, tmp_path, "--max-age-days", "3") == "run=false"


@pytest.mark.parametrize("value", ["0", "-1", "abc", "1.5"])
def test_nightly_max_age_days_rejects_invalid(value):
    with pytest.raises(SystemExit) as exc:
        ci_skip.main(["nightly", "--max-age-days", value], env={"REPO": "o/r"})
    assert exc.value.code == 2


def test_decide_nightly_custom_max_age():
    last = {"completed_at": NOW - timedelta(days=4)}
    assert ci_skip.decide_nightly("h", 0, last, NOW, timedelta(days=3)) is True
    assert ci_skip.decide_nightly("h", 0, last, NOW) is False


def _wf(name):
    return yaml.safe_load((ROOT / ".github" / "workflows" / name).read_text("utf-8"))


def test_ci_concurrency_cancels_only_pull_requests():
    conc = _wf("ci.yml")["concurrency"]
    assert conc["cancel-in-progress"] == "${{ github.event_name == 'pull_request' }}"
    assert "ref_type" in conc["group"]
    assert "github.event.label.name != 'ci:heavy'" in conc["group"]


def test_nightly_workflow_shape():
    wf = _wf("nightly.yml")
    assert wf["permissions"] == {"contents": "read", "actions": "read"}
    assert wf["concurrency"] == {
        "group": "nightly-gate-${{ github.ref }}",
        "cancel-in-progress": False,
    }
    on = wf.get("on", wf.get(True))
    assert "schedule" in on and "workflow_dispatch" in on
    assert on["schedule"] == [{"cron": "29 4 * * *"}]
    gate = wf["jobs"]["nightly-gate"]["steps"][-1]
    assert gate["run"] == "python scripts/ci_skip.py nightly --max-age-days 7"
    assert set(wf["jobs"]) == {
        "nightly-gate",
        "full-suite",
        "restart-cycle",
        "programme-preview",
    }
    full = wf["jobs"]["full-suite"]
    assert full["name"] == "Nightly full suite"
    assert full["uses"] == "./.github/workflows/ci.yml"
    assert full["needs"] == "nightly-gate"
    assert full["if"] == "needs.nightly-gate.outputs.run == 'true'"
    restart = wf["jobs"]["restart-cycle"]
    assert restart["needs"] == "nightly-gate"
    assert restart["if"] == "needs.nightly-gate.outputs.run == 'true'"
    assert restart["uses"] == "./.github/workflows/restart-cycle.yml"


class _NoApi:
    def __call__(self, path):
        raise AssertionError(f"API must not be called: {path}")


def test_push_with_programme_ref_runs_without_api(tmp_path):
    out = _push(_NoApi(), tmp_path, extra={"PROGRAMME_REF": "agent/x"})
    assert out == "already_passed=false"


def test_push_without_programme_ref_still_uses_api(tmp_path):
    calls = []

    def api(path):
        calls.append(path)
        raise RuntimeError("stop")

    out = _push(api, tmp_path, extra={"PROGRAMME_REF": ""})
    assert calls and out == "already_passed=false"


def test_ci_workflow_call_declares_programme_ref():
    on = _wf("ci.yml").get("on", _wf("ci.yml").get(True))
    spec = on["workflow_call"]["inputs"]["programme_ref"]
    assert (
        spec["type"] == "string" and spec["default"] == "" and not spec.get("required")
    )
    for trigger in ("push", "pull_request", "workflow_dispatch"):
        assert "programme_ref" not in str(on[trigger])


def test_ci_concurrency_group_separates_programme_legs():
    group = _wf("ci.yml")["concurrency"]["group"]
    assert "-${{ inputs.programme_ref }}" in group


def test_programme_preview_job_shape():
    job = _wf("nightly.yml")["jobs"]["programme-preview"]
    assert job["name"] == "Nightly programme preview"
    assert not job["name"].startswith(ci_skip.NIGHTLY_JOB_PREFIX)
    assert job["uses"] == "./.github/workflows/ci.yml"
    assert job["if"] == "vars.PROGRAMME_BRANCH != ''"
    assert job["with"] == {"programme_ref": "${{ vars.PROGRAMME_BRANCH }}"}
    assert "needs" not in job


PREVIEW_JOBS = {
    "lint",
    "test",
    "coverage-report",
    "hassfest",
    "hacs",
    "ha_smoke",
    "ha_smoke_arm",
    "highspy_smoke_314",
    "twin",
    "install",
}
TRUST_JOBS = {"test", "coverage-report", "install"}


@pytest.mark.parametrize("name", sorted(PREVIEW_JOBS))
def test_ci_preview_jobs_checkout_then_merge(name):
    steps = _wf("ci.yml")["jobs"][name]["steps"]
    assert steps[0]["uses"] == "actions/checkout@v5"
    assert steps[0]["with"]["ref"] == "${{ inputs.programme_ref }}"
    assert steps[0]["with"]["fetch-depth"] == 0
    merge = next(i for i, st in enumerate(steps) if "merge-main" in st.get("uses", ""))
    assert steps[merge]["if"] == "inputs.programme_ref != ''"
    if name in TRUST_JOBS:
        assert steps[merge - 1]["name"].startswith("Trust the checkout")
    else:
        assert merge == 1


def test_ci_verify_sha_has_no_preview_checkout():
    job = _wf("ci.yml")["jobs"]["verify_sha"]
    assert not any("merge-main" in st.get("uses", "") for st in job["steps"])
    assert all("ref" not in st.get("with", {}) for st in job["steps"])
    assert job["steps"][-1]["env"]["PROGRAMME_REF"] == "${{ inputs.programme_ref }}"


def test_merge_main_action_shape():
    action = yaml.safe_load(
        (ROOT / ".github/actions/merge-main/action.yml").read_text("utf-8")
    )
    assert action["runs"]["using"] == "composite"
    step = action["runs"]["steps"][0]
    assert step["shell"] == "bash"
    assert "merge --no-edit origin/main" in step["run"]
    assert "programme branch conflicts with main" in step["run"]
    assert "git merge --abort" in step["run"]


def test_cli_workflow_dispatch_on_programme_branch_runs_everything(tmp_path):
    # No API data at all: the gate must not need it to decide to run.
    class NoApi:
        def __getattr__(self, name):
            raise AssertionError(f"api used: {name}")

    out = _push(
        NoApi(),
        tmp_path,
        event="workflow_dispatch",
        extra={"REF": "refs/heads/agent/ems-beta70"},
    )
    assert out == "already_passed=false"
