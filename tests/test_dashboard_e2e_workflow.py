"""Structure test of .github/workflows/dashboard-e2e.yml."""

from __future__ import annotations

import re
from pathlib import Path

import yaml

WORKFLOW = (
    Path(__file__).resolve().parents[1] / ".github" / "workflows" / "dashboard-e2e.yml"
)


def _wf() -> dict:
    return yaml.safe_load(WORKFLOW.read_text())


def _job() -> dict:
    return _wf()["jobs"]["dashboard-e2e"]


def _on() -> dict:
    wf = _wf()
    return wf.get("on", wf.get(True))


def _run_step() -> dict:
    steps = [
        s for s in _job()["steps"] if "scripts.dashboard_e2e.run" in s.get("run", "")
    ]
    assert len(steps) == 1
    return steps[0]


def test_permissions_are_read_only():
    assert _wf()["permissions"] == {"contents": "read"}
    assert "permissions" not in _job()


def test_job_has_a_timeout():
    assert isinstance(_job()["timeout-minutes"], int)


def test_job_runs_for_dispatch_or_pull_requests_to_main():
    cond = " ".join(str(_job()["if"]).split())
    assert cond == "github.event_name != 'pull_request' || github.base_ref == 'main'"


def test_triggers():
    on = _on()
    assert set(on) == {"workflow_dispatch", "pull_request"}
    assert on["pull_request"]["types"] == ["opened", "synchronize", "reopened"]
    assert on["pull_request"]["branches"] == ["main"]
    assert not any(
        b.startswith("agent/ems-beta") for b in on["pull_request"]["branches"]
    )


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


def test_ha_version_input_defaults_to_empty():
    inp = _on()["workflow_dispatch"]["inputs"]["ha_version"]
    assert inp["default"] == ""
    assert inp["required"] is False


def test_ha_version_flag_is_conditional_and_never_interpolated():
    step = _run_step()
    run = step["run"]
    assert step["env"]["HA_VERSION"] == "${{ inputs.ha_version }}"
    assert '[ -n "$HA_VERSION" ]' in run
    assert '--ha-version "$HA_VERSION"' in run
    assert "${{" not in run
    assert not re.search(r"\d{4}\.\d+\.\d+", run)


def test_screenshots_and_report_are_uploaded():
    uploads = [
        s
        for s in _job()["steps"]
        if str(s.get("uses", "")).startswith("actions/upload-artifact@")
    ]
    assert len(uploads) == 1
    assert uploads[0]["if"] == "always()"
    assert "dashboard-e2e" in uploads[0]["with"]["path"]
    assert "report.json" in _run_step()["run"]


def test_workflow_is_not_a_required_check():
    root = WORKFLOW.parents[2]
    for other in (root / ".github" / "workflows").glob("*.yml"):
        if other != WORKFLOW:
            assert "dashboard-e2e" not in other.read_text(), other.name
