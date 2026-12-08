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

GUARD = (
    "${{ (github.event_name == 'pull_request' && "
    "github.event.pull_request.head.repo.fork) && 'ubuntu-latest' || "
    'fromJSON(\'["self-hosted","linux","alpha-ems-ci"]\') }}'
)
POOL = '${{ fromJSON(\'["self-hosted","linux","alpha-ems-ci"]\') }}'
FORBIDDEN_TRIGGERS = {"pull_request_target", "workflow_run"}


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


def check_workflow(wf: dict) -> list[str]:
    """Return the violations of one parsed workflow (empty when it is fine)."""
    problems: list[str] = []
    triggers = _triggers(wf)
    if not triggers:
        problems.append("no trigger found (`on` missing or unparsable)")
    for bad in sorted(triggers & FORBIDDEN_TRIGGERS):
        problems.append(f"forbidden trigger {bad}")
    has_pr = any(t.startswith("pull_request") for t in triggers)
    for name, job in (wf.get("jobs") or {}).items():
        if "runs-on" not in job:
            problems.append(f"{name}: no runs-on")
            continue
        runs_on = _norm(job["runs-on"])
        allowed = {_norm(GUARD)} if has_pr else {_norm(GUARD), _norm(POOL)}
        if runs_on not in allowed:
            problems.append(f"{name}: runs-on is not the fork guard: {runs_on}")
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
    assert check_workflow(wf) == []


def test_guard_in_real_workflows_is_the_exact_expression():
    for path in WORKFLOW_FILES:
        for name, job in _load(path)["jobs"].items():
            assert _norm(job["runs-on"]) == _norm(GUARD), f"{path.name}:{name}"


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


def _guard_without_fork():
    return _synthetic(GUARD.replace(".head.repo.fork", ".head.repo"))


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
    "guard without the fork clause": _guard_without_fork,
    "pull_request_target workflow": _pull_request_target,
    "job without runs-on": _no_runs_on,
    "on key parsed as True": _on_parsed_as_true,
}


@pytest.mark.parametrize("name", MUTATIONS)
def test_mutation_is_rejected(name: str):
    assert check_workflow(MUTATIONS[name]()) != [], name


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
    assert found == {"ci.yml:test", "ems-ng-ci.yml:targeted", "ems-ng-ci.yml:heavy"}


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
