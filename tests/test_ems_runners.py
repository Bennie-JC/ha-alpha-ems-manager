"""Runner-pool guard for every workflow under .github/workflows/.

The repository is public: a fork PR must never reach the self-hosted pool.
"""

from __future__ import annotations

import copy
import re
from pathlib import Path

import pytest
import yaml

WORKFLOWS = Path(__file__).resolve().parents[1] / ".github" / "workflows"

# W14 form: a null head repo (deleted fork) gives '' != owner/repo, which is true,
# so it fails closed to the GitHub-hosted runner. Never base the guard on
# head.repo.fork: that is null/falsy for a deleted fork and fails open.
GUARD = (
    "${{ github.event.pull_request && "
    "github.event.pull_request.head.repo.full_name != github.repository && "
    "'ubuntu-latest' || "
    'fromJSON(\'["self-hosted","linux","alpha-ems-ci"]\') }}'
)
# Light tier: the light jobs run on the light runner label; the fork
# exception stays the same fail-closed form.
LIGHT_GUARD = (
    "${{ github.event.pull_request && "
    "github.event.pull_request.head.repo.full_name != github.repository && "
    "'ubuntu-latest' || 'orchestrator-light' }}"
)
LIGHT_JOBS = {
    ("ems-ng-ci.yml", "lint"),
    ("ems-ng-ci.yml", "impact"),
    ("ci.yml", "lint"),
    ("nightly.yml", "nightly-gate"),
    ("ems-ng-highspy-smoke.yml", "impact"),
    ("ems-ng-highspy-smoke.yml", "gate"),
}
# The aarch64 musl smoke test needs a GitHub-hosted arm64 runner (the pool has
# none); it runs only on release events (PR to main, push, dispatch) and no
# untrusted fork code with secrets (permissions: contents read).
ARM_RUNNER = "ubuntu-24.04-arm"
POOL = '${{ fromJSON(\'["self-hosted","linux","alpha-ems-ci"]\') }}'
FORBIDDEN_TRIGGERS = {"pull_request_target", "workflow_run", "issue_comment"}


def _norm(value: object) -> str:
    return "".join(str(value).split())


def _triggers(wf: dict) -> set[str]:
    on = wf.get("on", wf.get(True))
    if isinstance(on, str):
        return {on}
    if isinstance(on, list):
        return set(on)
    if isinstance(on, dict):
        return set(on)
    return set()


def check_workflow(wf: dict, filename: str = "") -> list[str]:
    """Return the violations of one parsed workflow (empty when it is fine)."""
    problems: list[str] = []
    triggers = _triggers(wf)
    if not triggers:
        problems.append("no trigger found (`on` missing or unparsable)")
    for bad in sorted(triggers & FORBIDDEN_TRIGGERS):
        problems.append(f"forbidden trigger {bad}")
    has_pr = any(t.startswith("pull_request") for t in triggers)
    for name, job in (wf.get("jobs") or {}).items():
        if "uses" in job:
            uses = str(job["uses"])
            if not uses.startswith("./"):
                problems.append(f"{name}: external reusable workflow {uses}")
            continue
        if "runs-on" not in job:
            problems.append(f"{name}: no runs-on")
            continue
        runs_on = _norm(job["runs-on"])
        allowed = {_norm(GUARD), _norm(ARM_RUNNER)}
        if not has_pr:
            allowed.add(_norm(POOL))
        if (filename, name) in LIGHT_JOBS:
            allowed.add(_norm(LIGHT_GUARD))
        if runs_on not in allowed:
            problems.append(f"{name}: runs-on is not the fork guard: {runs_on}")
    return problems


def check_workflows(wfs: dict[str, dict]) -> list[str]:
    """Check all workflows and callees reached from a forbidden trigger."""
    problems = [f"{n}: {p}" for n, wf in wfs.items() for p in check_workflow(wf, n)]
    for caller, wf in wfs.items():
        if not _triggers(wf) & FORBIDDEN_TRIGGERS:
            continue
        for job_name, job in (wf.get("jobs") or {}).items():
            uses = str(job.get("uses", ""))
            if uses.startswith("./"):
                callee = uses.rsplit("/", 1)[-1].split("@")[0]
                if callee in wfs and "workflow_call" in _triggers(wfs[callee]):
                    problems.append(
                        f"{callee}: reusable workflow called from {caller}:{job_name}"
                        " under a forbidden trigger"
                    )
    return problems


def _load(path: Path) -> dict:
    return yaml.safe_load(path.read_text())


WORKFLOW_FILES = sorted(WORKFLOWS.glob("*.yml")) + sorted(WORKFLOWS.glob("*.yaml"))


def test_workflows_found():
    names = {p.name for p in WORKFLOW_FILES}
    assert {"ci.yml", "ems-ng-ci.yml"} <= names


@pytest.mark.parametrize("path", WORKFLOW_FILES, ids=lambda p: p.name)
def test_real_workflow_is_guarded(path: Path):
    wf = _load(path)
    assert wf.get("jobs"), path.name
    assert check_workflow(wf, path.name) == []


def test_real_workflows_as_a_set_pass():
    assert check_workflows({p.name: _load(p) for p in WORKFLOW_FILES}) == []


def test_no_fork_based_guard_remains_in_workflow_files():
    for path in WORKFLOW_FILES:
        assert "head.repo.fork" not in path.read_text(), path.name


def test_guard_in_real_workflows_is_the_exact_expression():
    for path in WORKFLOW_FILES:
        for name, job in _load(path)["jobs"].items():
            if str(job.get("uses", "")).startswith("./"):
                continue  # local reusable-workflow call: the callee carries runs-on
            allowed = {_norm(GUARD), _norm(ARM_RUNNER)}
            if (path.name, name) in LIGHT_JOBS:
                allowed.add(_norm(LIGHT_GUARD))
            assert _norm(job["runs-on"]) in allowed, f"{path.name}:{name}"


def _synthetic(runs_on: object = GUARD, on: object = None) -> dict:
    wf: dict = {
        "on": {"pull_request": {"branches": ["main"]}} if on is None else on,
        "jobs": {"a": {"runs-on": runs_on, "steps": []}},
    }
    return wf


def test_synthetic_good_workflow_passes():
    assert check_workflow(_synthetic()) == []
    # Without a pull_request trigger the plain pool list is also fine.
    assert check_workflow(_synthetic(POOL, on={"push": {}})) == []


def _bare_self_hosted():
    return _synthetic(POOL)


def _bare_ubuntu():
    return _synthetic("ubuntu-latest")


def _inverted_guard():
    return _synthetic(
        GUARD.replace("&& github.event.pull_request", "&& !github.event.pull_request")
    )


OLD_FORK_GUARD = (
    "${{ (github.event_name == 'pull_request' && "
    "github.event.pull_request.head.repo.fork) && 'ubuntu-latest' || "
    'fromJSON(\'["self-hosted","linux","alpha-ems-ci"]\') }}'
)


def _old_fork_guard():
    return _synthetic(OLD_FORK_GUARD)


def _fork_variant():
    return _synthetic(
        GUARD.replace(
            "head.repo.full_name != github.repository", "head.repo.fork == true"
        )
    )


def _equal_comparison():
    return _synthetic(GUARD.replace("!=", "=="))


def _missing_full_name_clause():
    return _synthetic(
        GUARD.replace(
            "github.event.pull_request.head.repo.full_name != github.repository",
            "github.event.pull_request.head.repo",
        )
    )


def _issue_comment():
    return _synthetic(on={"issue_comment": {}})


def _external_reusable():
    wf = _synthetic()
    wf["jobs"]["b"] = {"uses": "other/repo/.github/workflows/x.yml@v1"}
    return wf


def _pull_request_target():
    return _synthetic(on={"pull_request_target": {}})


def _no_runs_on():
    wf = _synthetic()
    del wf["jobs"]["a"]["runs-on"]
    return wf


def _on_parsed_as_true():
    wf = _synthetic()
    del wf["on"]
    wf[True] = {"pull_request": {}}
    wf["jobs"]["a"]["runs-on"] = POOL
    return wf


MUTATIONS = {
    "bare self-hosted list under pull_request": _bare_self_hosted,
    "bare ubuntu-latest": _bare_ubuntu,
    "inverted guard": _inverted_guard,
    "old head.repo.fork guard": _old_fork_guard,
    "guard variant using fork": _fork_variant,
    "inverted comparison": _equal_comparison,
    "guard without the full_name clause": _missing_full_name_clause,
    "issue_comment workflow": _issue_comment,
    "external reusable workflow": _external_reusable,
    "pull_request_target workflow": _pull_request_target,
    "job without runs-on": _no_runs_on,
    "on key parsed as True": _on_parsed_as_true,
}


@pytest.mark.parametrize("name", MUTATIONS)
def test_mutation_is_rejected(name: str):
    assert check_workflow(MUTATIONS[name]()) != [], name


def test_workflow_call_reached_from_pull_request_target_is_rejected():
    callee = {
        "on": {"workflow_call": {}},
        "jobs": {"a": {"runs-on": POOL, "steps": []}},
    }
    caller = {
        "on": {"pull_request_target": {}},
        "jobs": {"c": {"uses": "./.github/workflows/callee.yml"}},
    }
    problems = check_workflows({"caller.yml": caller, "callee.yml": callee})
    assert any(
        p.startswith("callee.yml: reusable workflow called from") for p in problems
    )
    # The same callee alone, without a forbidden caller, is fine.
    assert check_workflows({"callee.yml": callee}) == []


def test_local_reusable_workflow_job_is_allowed():
    wf = _synthetic()
    wf["jobs"]["b"] = {"uses": "./.github/workflows/x.yml"}
    assert check_workflow(wf) == []


def test_on_true_key_is_read_and_enforced():
    wf = _on_parsed_as_true()
    assert "on" not in wf and True in wf
    assert _triggers(wf) == {"pull_request"}
    assert any("not the fork guard" in p for p in check_workflow(wf))


def test_removing_guard_from_a_real_job_turns_red():
    wf = copy.deepcopy(_load(WORKFLOWS / "ems-ng-ci.yml"))
    first = next(iter(wf["jobs"]))
    wf["jobs"][first]["runs-on"] = "ubuntu-latest"
    assert check_workflow(wf)


PIP_INSTALL = "pip install -r requirements-test.txt"
CONTAINER_IMAGE = re.compile(r"^python:3\.13-bookworm(@sha256:[0-9a-f]{64})?$")


def _container_image(job: dict) -> str | None:
    container = job.get("container")
    if isinstance(container, dict):
        container = container.get("image")
    return container if isinstance(container, str) else None


def check_pip_jobs_in_container(wf: dict) -> list[str]:
    """Jobs that install requirements-test.txt outside the full Python image.

    Home Assistant pins lru-dict==1.3.0, which has no wheel for Python 3.13; the
    pool runners have no gcc and cannot install one, so pip can only build it in
    python:3.13-bookworm (gcc and headers; the -slim image has neither).
    """
    problems = []
    for name, job in (wf.get("jobs") or {}).items():
        runs = [step.get("run") or "" for step in job.get("steps") or []]
        if not any(PIP_INSTALL in run for run in runs):
            continue
        image = _container_image(job)
        if image is None or not CONTAINER_IMAGE.match(image):
            problems.append(
                f"{name}: pip install outside python:3.13-bookworm: {image}"
            )
    return problems


@pytest.mark.parametrize("path", WORKFLOW_FILES, ids=lambda p: p.name)
def test_pip_install_jobs_run_in_the_full_python_image(path: Path):
    assert check_pip_jobs_in_container(_load(path)) == []


def test_the_pip_install_jobs_are_the_expected_ones():
    found = set()
    for path in WORKFLOW_FILES:
        for name, job in _load(path)["jobs"].items():
            if _container_image(job) is not None:
                found.add(f"{path.name}:{name}")
    assert found == {
        "ci.yml:coverage-report",
        "ci.yml:install",
        "ci.yml:test",
        "ems-ng-ci.yml:targeted",
        "ems-ng-ci.yml:guard-checks",
        "ems-ng-ci.yml:heavy",
        "ems-ng-ci.yml:install",
        "dashboard-e2e.yml:dashboard-e2e",
        "restart-cycle.yml:scenario",
        "release.yml:publish-release",
    }


def _pip_job(container: object = None) -> dict:
    job: dict = {"runs-on": GUARD, "steps": [{"run": PIP_INSTALL}]}
    if container is not None:
        job["container"] = container
    return {"on": {"pull_request": {}}, "jobs": {"a": job}}


def test_container_check_accepts_the_full_image():
    assert check_pip_jobs_in_container(_pip_job("python:3.13-bookworm")) == []
    assert (
        check_pip_jobs_in_container(_pip_job({"image": "python:3.13-bookworm"})) == []
    )


@pytest.mark.parametrize(
    "container",
    [None, "python:3.13-slim-bookworm", "python:3.12-bookworm", {"options": "--x"}],
    ids=["no container", "slim image", "wrong python", "no image"],
)
def test_pip_install_job_without_the_full_image_is_rejected(container):
    problems = check_pip_jobs_in_container(_pip_job(container))
    assert len(problems) == 1 and problems[0].startswith("a: pip install outside")


SAFE_DIRECTORY = 'git config --global --add safe.directory "$GITHUB_WORKSPACE"'


def check_container_jobs_trust_checkout(wf: dict) -> list[str]:
    """Container jobs whose checkout is not followed directly by safe.directory.

    The job container runs as another uid than the owner of the checkout, so every
    git call fails with "dubious ownership" unless git is told to trust it.
    """
    problems = []
    for name, job in (wf.get("jobs") or {}).items():
        if "container" not in job:
            continue
        steps = job.get("steps") or []
        idx = [
            i
            for i, step in enumerate(steps)
            if str(step.get("uses", "")).startswith("actions/checkout@")
        ]
        if not idx:
            problems.append(f"{name}: container job without actions/checkout")
            continue
        nxt = steps[idx[0] + 1] if idx[0] + 1 < len(steps) else {}
        if " ".join(str(nxt.get("run", "")).split()) != SAFE_DIRECTORY:
            problems.append(f"{name}: no safe.directory step right after checkout")
    return problems


@pytest.mark.parametrize("path", WORKFLOW_FILES, ids=lambda p: p.name)
def test_container_jobs_trust_the_checkout(path: Path):
    assert check_container_jobs_trust_checkout(_load(path)) == []


def _container_job(steps: list[dict]) -> dict:
    job = {"runs-on": GUARD, "container": "python:3.13-bookworm", "steps": steps}
    return {"on": {"pull_request": {}}, "jobs": {"a": job}}


CHECKOUT = {"uses": "actions/checkout@v5"}


def test_safe_directory_check_accepts_the_step_after_checkout():
    wf = _container_job([CHECKOUT, {"run": SAFE_DIRECTORY}, {"run": PIP_INSTALL}])
    assert check_container_jobs_trust_checkout(wf) == []


@pytest.mark.parametrize(
    "steps",
    [
        [CHECKOUT, {"run": PIP_INSTALL}],
        [CHECKOUT, {"run": PIP_INSTALL}, {"run": SAFE_DIRECTORY}],
        [CHECKOUT],
        [{"run": SAFE_DIRECTORY}, {"run": PIP_INSTALL}],
    ],
    ids=["missing", "not right after checkout", "checkout last", "no checkout"],
)
def test_container_job_without_safe_directory_is_rejected(steps):
    assert len(check_container_jobs_trust_checkout(_container_job(steps))) == 1


def test_pip_cache_path_is_the_same_for_pip_and_actions_cache():
    for path in WORKFLOW_FILES:
        for name, job in _load(path)["jobs"].items():
            if "container" not in job:
                continue
            caches = [
                s
                for s in job["steps"]
                if str(s.get("uses", "")).startswith("actions/cache@")
            ]
            assert len(caches) == 1, f"{path.name}:{name}"
            pip_dir = job["env"]["PIP_CACHE_DIR"]
            assert pip_dir.startswith("/") and "~" not in pip_dir
            assert caches[0]["with"]["path"] == pip_dir, f"{path.name}:{name}"


def test_boiler_role_not_double_counted():
    from types import SimpleNamespace

    from custom_components.alpha_ems_manager import ems_runner as r
    from custom_components.alpha_ems_manager.const import (
        CONF_BOILER_TEMPERATURE_ENTITY,
    )

    states = {"sensor.tank": SimpleNamespace(state="55", attributes={})}
    coord = SimpleNamespace(
        hass=SimpleNamespace(states=SimpleNamespace(get=states.get))
    )
    temp = {CONF_BOILER_TEMPERATURE_ENTITY: "sensor.tank"}
    on = {"boiler_planning_enabled": True, **temp}
    assert "boiler" in r._modelled_roles(coord, on)
    assert "boiler" not in r._modelled_roles(coord, temp)
    assert "boiler" not in r._modelled_roles(coord, {**on, "boiler_volume_l": 0})
    # #1420: planning on but no readable temperature -> role not modelled.
    assert "boiler" not in r._modelled_roles(coord, {"boiler_planning_enabled": True})


def _branch_pattern_matches(pattern: str, branch: str) -> bool:
    """GitHub branch filter: `*` stays inside a path segment, `**` crosses `/`."""
    regex = re.escape(pattern).replace(r"\*\*", ".*").replace(r"\*", "[^/]*")
    return re.fullmatch(regex, branch) is not None


def _pull_request_branches(wf: dict) -> list[str]:
    on = wf.get("on", wf.get(True))
    pr = on.get("pull_request") if isinstance(on, dict) else None
    return list((pr or {}).get("branches") or [])


def _arm_jobs(wf: dict) -> list[str]:
    return [
        name
        for name, job in (wf.get("jobs") or {}).items()
        if "arm" in str(job.get("runs-on", "")).lower()
    ]


PROGRAMME_BRANCHES = (
    "agent/ems-next-generation",
    "agent/ems-beta68",
    "agent/ems-beta70",
)


def test_arm_jobs_are_not_reachable_from_programme_branch_prs():
    # There is no aarch64 pool (W14 exception): ARM jobs run on GitHub-hosted
    # runners, so only release events may reach them.
    seen = 0
    for path in WORKFLOW_FILES:
        wf = _load(path)
        if not _arm_jobs(wf):
            continue
        seen += 1
        for pattern in _pull_request_branches(wf):
            for branch in PROGRAMME_BRANCHES:
                assert not _branch_pattern_matches(pattern, branch), path.name
    assert seen == 2  # ci.yml and ems-ng-highspy-smoke.yml


def test_arm_runner_is_used_only_by_the_allow_listed_workflows():
    users = {p.name for p in WORKFLOW_FILES if _arm_jobs(_load(p))}
    assert users == {"ci.yml", "ems-ng-highspy-smoke.yml"}


def test_branch_pattern_matcher():
    assert _branch_pattern_matches("agent/ems-*", "agent/ems-beta68")
    assert not _branch_pattern_matches("main", "agent/ems-beta68")
    assert not _branch_pattern_matches("agent/ems-*", "agent/ems-a/b")
    assert _branch_pattern_matches("release/**", "release/1/2")


def test_light_guard_is_rejected_on_any_other_job():
    # Synthetic workflow: no file name, so no job is a light job.
    assert check_workflow(_synthetic(LIGHT_GUARD)) != []
    assert check_workflow(_synthetic(LIGHT_GUARD), "ems-ng-ci.yml") != []
    # A real file name with a job id that is not in LIGHT_JOBS.
    wf = copy.deepcopy(_load(WORKFLOWS / "ems-ng-ci.yml"))
    wf["jobs"]["targeted"]["runs-on"] = LIGHT_GUARD
    assert any(p.startswith("targeted:") for p in check_workflow(wf, "ems-ng-ci.yml"))
    # A light job id in the wrong file.
    wf = copy.deepcopy(_load(WORKFLOWS / "ems-ng-ci.yml"))
    assert check_workflow(wf, "ems-ng-highspy-smoke.yml") != []


def test_light_guard_is_accepted_on_the_three_named_jobs():
    assert {
        ("ems-ng-ci.yml", "lint"),
        ("ems-ng-ci.yml", "impact"),
        ("ci.yml", "lint"),
        ("nightly.yml", "nightly-gate"),
        ("ems-ng-highspy-smoke.yml", "impact"),
        ("ems-ng-highspy-smoke.yml", "gate"),
    } == LIGHT_JOBS
    for filename, job in sorted(LIGHT_JOBS):
        wf = _load(WORKFLOWS / filename)
        assert _norm(wf["jobs"][job]["runs-on"]) == _norm(LIGHT_GUARD)
        assert check_workflow(wf, filename) == []
    # Heavy jobs of the same files stay on the pool guard.
    for filename in {f for f, _ in LIGHT_JOBS}:
        for job, body in _load(WORKFLOWS / filename)["jobs"].items():
            if (filename, job) not in LIGHT_JOBS and "runs-on" in body:
                assert _norm(body["runs-on"]) != _norm(LIGHT_GUARD)
