"""Structure test of .github/workflows/ems-ng-ci.yml."""

from __future__ import annotations

from pathlib import Path

import yaml

WORKFLOW = (
    Path(__file__).resolve().parents[1] / ".github" / "workflows" / "ems-ng-ci.yml"
)
BASE = "agent/ems-next-generation"


def _load() -> dict:
    return yaml.safe_load(WORKFLOW.read_text())


def test_trigger_only_pull_request_for_dev_branch():
    wf = _load()
    on = wf.get("on", wf.get(True))
    assert set(on) == {"pull_request"}
    pr = on["pull_request"]
    assert pr["types"] == ["opened", "synchronize", "reopened", "labeled"]
    assert pr["branches"] == [BASE]
    assert "main" not in pr["branches"]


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
        assert conc["cancel-in-progress"] is True, name
        assert conc["group"].startswith("ems-ng-light-"), name
        assert conc["group"].endswith(f"-{name}"), name
        groups.add(conc["group"])
    assert len(groups) == len(jobs)


def test_no_sharded_jobs():
    for name, job in _load()["jobs"].items():
        assert "strategy" not in job, name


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
