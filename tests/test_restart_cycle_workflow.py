"""Structure test of .github/workflows/restart-cycle.yml."""

from __future__ import annotations

from pathlib import Path

import yaml

WORKFLOWS = Path(__file__).resolve().parents[1] / ".github" / "workflows"
WORKFLOW = WORKFLOWS / "restart-cycle.yml"
USES_LINE = "uses: ./.github/workflows/restart-cycle.yml"


def _wf() -> dict:
    return yaml.safe_load(WORKFLOW.read_text())


def _job() -> dict:
    return _wf()["jobs"]["restart-cycle"]


def _on() -> dict:
    wf = _wf()
    return wf.get("on", wf.get(True))


def test_permissions_are_read_only():
    assert _wf()["permissions"] == {"contents": "read"}
    assert "permissions" not in _job()


def test_job_has_a_timeout():
    assert isinstance(_job()["timeout-minutes"], int)


def test_job_runs_for_dispatch_nightly_or_pull_requests_to_main():
    # The nightly arrives as event "schedule" through workflow_call, so the
    # condition must only exclude pull requests to other bases.
    cond = " ".join(str(_job()["if"]).split())
    assert cond == "github.event_name != 'pull_request' || github.base_ref == 'main'"


def test_triggers_have_no_schedule_of_their_own():
    on = _on()
    assert set(on) == {"workflow_dispatch", "workflow_call", "pull_request"}
    assert on["pull_request"]["branches"] == ["main"]


def test_workflow_concurrency_cancels_only_pull_requests():
    conc = _wf()["concurrency"]
    assert "github.event.pull_request.number" in conc["group"]
    assert "github.run_id" in conc["group"]
    assert conc["cancel-in-progress"] == "${{ github.event_name == 'pull_request' }}"


def test_paths_filter_and_no_label_gate():
    pr = _on()["pull_request"]
    assert pr["types"] == ["opened", "synchronize", "reopened"]
    assert pr["branches"] == ["main"]
    assert "custom_components/**" in pr["paths"]
    assert "scripts/**" in pr["paths"]
    assert "requirements*.txt" in pr["paths"]
    assert "ci:heavy" not in WORKFLOW.read_text()
    assert "labeled" not in WORKFLOW.read_text()


def test_runner_has_the_fork_fallback():
    runs_on = _job()["runs-on"]
    assert "'ubuntu-latest'" in runs_on
    assert "head.repo.full_name != github.repository" in runs_on
    assert '"alpha-ems-ci"' in runs_on


def test_checkout_fetches_the_full_history():
    checkout = [
        s
        for s in _job()["steps"]
        if str(s.get("uses", "")).startswith("actions/checkout@")
    ]
    assert len(checkout) == 1
    assert checkout[0]["with"]["fetch-depth"] == 0


def test_runs_all_scenarios():
    steps = [
        s for s in _job()["steps"] if "scripts.restart_cycle.run" in s.get("run", "")
    ]
    assert len(steps) == 1
    assert "--scenario all" in steps[0]["run"]


def test_result_is_uploaded_even_after_a_failure():
    uploads = [
        s
        for s in _job()["steps"]
        if str(s.get("uses", "")).startswith("actions/upload-artifact@")
    ]
    assert len(uploads) == 1
    assert uploads[0]["if"] == "always()"
    assert "restart-cycle" in uploads[0]["with"]["path"]


def test_only_the_nightly_calls_the_workflow():
    callers = []
    for other in WORKFLOWS.glob("*.yml"):
        if other == WORKFLOW:
            continue
        text = other.read_text()
        if "restart-cycle" in text:
            callers.append(other.name)
            lines = [ln.strip() for ln in text.splitlines()]
            assert USES_LINE in lines, other.name
    assert callers == ["nightly.yml"]


def test_workflow_does_not_mention_the_dashboard_e2e_workflow():
    assert "dashboard-e2e" not in WORKFLOW.read_text()
