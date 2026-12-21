"""Guard: ci.yml carries the startup proofs for PRs to main; program PRs get no CI."""

from pathlib import Path

import yaml

WORKFLOWS = Path(__file__).resolve().parent.parent / ".github" / "workflows"
POOL = (
    "${{ github.event.pull_request && github.event.pull_request.head.repo.full_name"
    " != github.repository && 'ubuntu-latest' || "
    'fromJSON(\'["self-hosted","linux","alpha-ems-ci"]\') }}'
)
ARM = "ubuntu-24.04-arm"
PROGRAM_BRANCH = "agent/ems-beta60"

EXPECTED = {
    "HA 2026.11 integration smoke": POOL,
    "HA 2026.11 integration smoke (aarch64)": ARM,
    "HiGHS smoke (aarch64 musl, 3.14)": ARM,
    "Twin tests": POOL,
    "Clean install": POOL,
}


def _load(name):
    return yaml.safe_load((WORKFLOWS / name).read_text(encoding="utf-8"))


def _triggers(wf):
    # PyYAML parses the bare key `on` as boolean True.
    return wf.get("on", wf.get(True)) or {}


def _jobs_by_name():
    return {j.get("name"): j for j in _load("ci.yml")["jobs"].values()}


def test_ci_has_the_five_startup_jobs_with_runners():
    jobs = _jobs_by_name()
    for name, runs_on in EXPECTED.items():
        assert name in jobs, name
        assert jobs[name]["runs-on"] == runs_on, name


LABEL_GUARD = (
    "github.event.action != 'labeled' || github.event.label.name == 'ci:heavy'"
)


def test_startup_jobs_are_unconditional_and_bounded():
    jobs = _jobs_by_name()
    for name in EXPECTED:
        job = jobs[name]
        if name == "Twin tests":
            continue  # gated by the tree-based skip gate, see the test below
        # Only the unrelated-label guard (skip on a non-heavy label event).
        assert job.get("if", LABEL_GUARD) == LABEL_GUARD, name
        assert "needs" not in job, name
        assert isinstance(job.get("timeout-minutes"), int), name
        assert "concurrency" not in job, name


def test_twin_joins_the_tree_skip_gate():
    job = _jobs_by_name()["Twin tests"]
    assert job["needs"] == ["verify_sha"]
    assert job["if"] == (
        "needs.verify_sha.outputs.already_passed != 'true' && "
        "(github.event_name != 'pull_request' || "
        "contains(github.event.pull_request.labels.*.name, 'ci:heavy'))"
    )
    assert isinstance(job.get("timeout-minutes"), int)


def test_ci_is_callable_and_keeps_its_jobs():
    assert "workflow_call" in _triggers(_load("ci.yml"))
    names = set(_jobs_by_name())
    assert {"Lint", "Prior verification", "Coverage report", "Twin tests"} <= names
    assert any(n.startswith("Tests (shard") for n in names)


def test_clean_install_keeps_pinned_image_and_pip_cache():
    job = _jobs_by_name()["Clean install"]
    assert "@sha256:" in job["container"]
    assert job["env"]["PIP_CACHE_DIR"] == "/github/home/.cache/pip"


def test_ci_trigger_is_main_only():
    on = _triggers(_load("ci.yml"))
    assert on["pull_request"]["branches"] == ["main"]
    # `labeled` exists only for the heavy label gate (see ci.yml).
    assert on["pull_request"]["types"] == [
        "opened",
        "synchronize",
        "reopened",
        "labeled",
    ]
    assert on["push"]["branches"] == ["main"]


def test_no_workflow_triggers_on_the_program_branch():
    for path in sorted(WORKFLOWS.glob("*.yml")):
        on = _triggers(yaml.safe_load(path.read_text(encoding="utf-8")))
        if not isinstance(on, dict):
            continue
        for event in ("push", "pull_request"):
            branches = (on.get(event) or {}).get("branches") or []
            assert PROGRAM_BRANCH not in branches, path.name
    push = _triggers(_load("ci.yml")).get("push") or {}
    assert not any(b.startswith("agent/") for b in push.get("branches") or [])
