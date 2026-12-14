"""The restart-cycle result model and JSON schema (no Home Assistant started)."""

import json

import pytest

from scripts.restart_cycle import run, scenarios
from scripts.restart_cycle.result import RestartResult


def _result() -> RestartResult:
    return RestartResult("install", "2026.2.3", "1.0.0")


def test_schema_keys_are_stable():
    result = _result()
    result.add("boot_settled", True, "loaded")
    assert list(result.as_dict()) == [
        "schema",
        "scenario",
        "ha_version",
        "integration_version",
        "checks",
        "ok",
    ]
    assert result.as_dict()["checks"] == [
        {"name": "boot_settled", "ok": True, "detail": "loaded"}
    ]


def test_ok_needs_checks_and_all_passing():
    result = _result()
    assert result.ok is False
    result.add("a", True)
    assert result.ok is True
    result.add("b", False, "broken")
    assert result.ok is False


def test_write_creates_parent_and_valid_json(tmp_path):
    result = _result()
    result.add("a", False, "x")
    path = result.write(tmp_path / "deep" / "out.json")
    data = json.loads(path.read_text())
    assert data["ok"] is False
    assert data["checks"][0]["detail"] == "x"


def _patch_install(monkeypatch, fn):
    from dataclasses import replace

    table = dict(scenarios.SCENARIOS)
    table["install"] = replace(table["install"], run=fn)
    monkeypatch.setattr(scenarios, "SCENARIOS", table)


@pytest.mark.parametrize(("passes", "code"), [(True, 0), (False, 1)])
def test_exit_code_follows_ok_and_json_is_written(tmp_path, monkeypatch, passes, code):
    def fake(result, args):
        result.add("c", passes)

    _patch_install(monkeypatch, fake)
    out = tmp_path / "r.json"
    assert run.main(["--out", str(out)]) == code
    assert json.loads(out.read_text())["ok"] is passes


def test_harness_crash_still_writes_failed_json(tmp_path, monkeypatch):
    def boom(result, args):
        raise RuntimeError("no network")

    _patch_install(monkeypatch, boom)
    out = tmp_path / "r.json"
    assert run.main(["--out", str(out)]) == 1
    data = json.loads(out.read_text())["results"][0]
    assert data["ok"] is False
    assert "no network" in data["checks"][0]["detail"]


def test_help_documents_options(capsys):
    with pytest.raises(SystemExit) as stop:
        run.main(["--help"])
    assert stop.value.code == 0
    text = capsys.readouterr().out
    assert "--out" in text and "--ha-version" in text


def test_harness_seed_scenario_is_accepted_by_the_seed_module():
    from scripts.dashboard_e2e import seed

    assert seed.entry_options(scenarios.SEED_SCENARIO)
    assert seed.e2e_environment(scenarios.SEED_SCENARIO) == {}
    with pytest.raises(ValueError, match="unknown scenario"):
        seed.entry_options("install")  # a scenario name is not a seed variant


def test_prepare_seeds_with_the_seed_scenario(tmp_path, monkeypatch):
    from scripts.dashboard_e2e import boot, seed
    from scripts.restart_cycle import harness

    seen = {}
    monkeypatch.setattr(boot, "free_port", lambda: 1)
    monkeypatch.setattr(boot, "ensure_venv", lambda *a: tmp_path / "python")
    monkeypatch.setattr(
        seed, "seed_config_dir", lambda cfg, port, scenario: seen.update(s=scenario)
    )
    args = run.build_parser().parse_args(["--out", "x", "--workdir", str(tmp_path)])
    harness.prepare(args.workdir, "1", "python3", scenarios.SEED_SCENARIO)
    assert seen["s"] == "confirmed"


def test_dashboard_export_check_passes_and_writes_json(tmp_path):
    result = _result()
    run.add_dashboard_export(result, tmp_path)
    (check,) = result.checks
    assert (check.name, check.ok) == ("dashboard_export", True), check.detail
    data = json.loads((tmp_path / run.DASHBOARD_JSON_NAME).read_text())
    assert "views" in data


def test_dashboard_export_check_fails_when_yaml_is_out_of_date(tmp_path, monkeypatch):
    from scripts import export_dashboard

    stale = tmp_path / "alpha-ems.yaml"
    stale.write_text("stale\n", encoding="utf-8")
    monkeypatch.setattr(export_dashboard, "TARGET", stale)
    result = _result()
    run.add_dashboard_export(result, tmp_path / "out")
    (check,) = result.checks
    assert check.ok is False and "out of date" in check.detail
    assert result.ok is False


def test_run_adds_dashboard_export_to_every_result(tmp_path, monkeypatch):
    _patch_install(monkeypatch, lambda result, args: result.add("c", True))
    out = tmp_path / "r.json"
    assert run.main(["--out", str(out)]) == 0
    names = [c["name"] for c in json.loads(out.read_text())["results"][0]["checks"]]
    assert names == ["c", "dashboard_export"]
    assert (tmp_path / run.DASHBOARD_JSON_NAME).exists()
