"""Restart scenarios: tag resolution, table and failure path (no HA, no network)."""

import argparse
import json

import pytest

from scripts.restart_cycle import run, scenarios, versions
from scripts.restart_cycle.result import RestartResult
from scripts.restart_cycle.versions import Completed, RestartCycleError

V = "1.0.0-beta.63"


@pytest.fixture(autouse=True)
def _no_real_core(monkeypatch):
    """The scenario tests have no Home Assistant: the six checks are stubbed."""
    monkeypatch.setattr(scenarios, "post_restart_checks", lambda *a: None)


class FakeGit:
    """Injected command runner: records calls, answers from a script."""

    def __init__(self, tags=(), fetch_ok=True, tags_after_fetch=None):
        self.tags = list(tags)
        self.fetch_ok = fetch_ok
        self.after = tags_after_fetch
        self.calls = []

    def __call__(self, args, timeout):
        self.calls.append(list(args))
        if args[0] == "tag":
            return Completed(0, "\n".join(self.tags) + "\n", "")
        if not self.fetch_ok:
            return Completed(128, "", "fatal: couldn't find remote ref\nmore")
        if self.after is not None:
            self.tags = list(self.after)
        return Completed(0, "", "")


def test_local_tag_is_used_without_fetch():
    git = FakeGit(tags=[f"v{V}"])
    assert versions.resolve_tag(V, git) == f"v{V}"
    assert all(call[0] == "tag" for call in git.calls)


def test_missing_tag_is_fetched_shallow_from_origin():
    git = FakeGit(tags=[], tags_after_fetch=[f"v{V}"])
    assert versions.resolve_tag(V, git) == f"v{V}"
    assert ["fetch", "--depth", "1", "origin", "tag", f"v{V}"] in git.calls


def test_unknown_tag_name_falls_back_to_fetching_all_tags():
    class Git(FakeGit):
        def __call__(self, args, timeout):
            if args[:2] == ["fetch", "--depth"]:
                self.calls.append(list(args))
                return Completed(128, "", "fatal: no such ref")
            return super().__call__(args, timeout)

    git = Git(tags=[], tags_after_fetch=[f"release-{V}"])
    assert versions.resolve_tag(V, git) == f"release-{V}"
    assert ["fetch", "--tags", "--force", "origin"] in git.calls


def test_missing_tag_fails_loudly():
    git = FakeGit(tags=[], fetch_ok=False)
    with pytest.raises(RestartCycleError) as stop:
        versions.resolve_tag(V, git)
    assert str(stop.value) == (
        f"cannot obtain release tag for {V}: git fetch failed "
        "(fatal: couldn't find remote ref); "
        "fetch tags first (checkout fetch-depth: 0)"
    )


def test_missing_tag_is_a_failed_old_version_available_check(monkeypatch, tmp_path):
    def boom(version, runner=None):
        raise RestartCycleError(f"cannot obtain release tag for {version}: x")

    monkeypatch.setattr(versions, "extract_release", boom)
    result = RestartResult("upgrade-beta63", "1", "1")
    args = argparse.Namespace(workdir=tmp_path)
    scenarios.SCENARIOS["upgrade-beta63"].run(result, args)
    assert [(c.name, c.ok) for c in result.checks] == [("old_version_available", False)]
    assert "cannot obtain release tag for 1.0.0-beta.63" in result.checks[0].detail
    assert result.ok is False


def test_ambiguous_tag_is_an_error():
    git = FakeGit(tags=[f"v{V}", f"x{V}"])
    with pytest.raises(RestartCycleError, match="ambiguous"):
        versions.resolve_tag(V, git)


def test_scenario_table_and_choices():
    assert list(scenarios.SCENARIOS) == [
        "install",
        "upgrade-beta63",
        "upgrade-beta64",
        "core-update",
        "warm",
    ]
    assert [*scenarios.SCENARIOS, "all"] == scenarios.CHOICES
    assert scenarios.SCENARIOS["upgrade-beta63"].old_version == "1.0.0-beta.63"
    assert scenarios.SCENARIOS["upgrade-beta64"].old_version == "1.0.0-beta.64"
    assert run.scenario_names("all") == list(scenarios.SCENARIOS)
    assert run.scenario_names("warm") == ["warm"]


@pytest.mark.parametrize("name", scenarios.CHOICES)
def test_scenario_flag_accepts_every_choice(name):
    args = run.build_parser().parse_args(["--out", "x", "--scenario", name])
    assert args.scenario == name


def test_all_writes_one_entry_per_scenario(tmp_path, monkeypatch):
    seen = []

    def fake(name):
        def go(result, args):
            seen.append(name)
            result.add("c", name != "warm")

        return go

    from dataclasses import replace

    monkeypatch.setattr(
        scenarios,
        "SCENARIOS",
        {n: replace(s, run=fake(n)) for n, s in scenarios.SCENARIOS.items()},
    )
    out = tmp_path / "r.json"
    assert run.main(["--out", str(out), "--scenario", "all"]) == 1
    data = json.loads(out.read_text())
    assert [r["scenario"] for r in data["results"]] == seen == list(scenarios.SCENARIOS)
    assert data["ok"] is False


@pytest.fixture(autouse=True)
def _no_dashboard_fetch(monkeypatch):
    """No running Home Assistant here: the post-restart check sees a full export."""
    monkeypatch.setattr(scenarios.dashboard_check, "fetch_states", lambda *a: [])
    monkeypatch.setattr(
        scenarios.dashboard_check, "check_dashboard", lambda result, states, **kw: None
    )


class FakeSession:
    def __init__(self, log, config):
        self.log, self.config = log, config
        self.workdir = config
        self.exe = "venv-a"
        self.base_url, self.access = "http://x", "t"

    def start(self):
        self.log.append(("start", self.exe))

    def wait_settled(self, timeout):
        return "loaded"

    def stop(self):
        self.log.append(("stop", self.exe))
        return True


def test_core_update_restarts_on_a_different_version_and_records_both(
    tmp_path, monkeypatch
):
    log = []
    session = FakeSession(log, tmp_path)
    monkeypatch.setattr(scenarios.harness, "prepare", lambda *a: session)
    venvs = []

    def ensure_venv(venv, py, ver):
        venvs.append(venv)
        return f"venv-{ver}"

    monkeypatch.setattr(scenarios.boot, "ensure_venv", ensure_venv)
    args = argparse.Namespace(
        workdir=None,  # harness.prepare made the session's own temp dir
        python="python3",
        timeout=1,
        ha_version="2026.2.3",
        ha_from_version="2025.6.0",
    )
    result = RestartResult("core-update", args.ha_version, "1")
    scenarios.core_update(result, args)
    starts = [exe for kind, exe in log if kind == "start"]
    assert starts == ["venv-a", "venv-2026.2.3"]
    doc = result.as_dict()
    assert doc["ha_version"] == "2025.6.0"
    assert doc["ha_version_after"] == "2026.2.3"
    assert result.ok and result.checks[-1].name == "integration_loaded"
    # The second venv shares the session's workdir (logs, cleanup), no new temp dir.
    assert venvs == [session.workdir / "venv-2026.2.3"]


def test_core_update_with_equal_versions_fails(tmp_path):
    args = argparse.Namespace(ha_version="1", ha_from_version="1")
    result = RestartResult("core-update", "1", "1")
    scenarios.core_update(result, args)
    assert result.ok is False
    assert result.checks[0].name == "core_versions_differ"


def test_upgrade_overlays_working_tree_between_the_two_boots(tmp_path, monkeypatch):
    old = tmp_path / "tmp" / "custom_components" / "alpha_ems_manager"
    old.mkdir(parents=True)
    (old / "manifest.json").write_text("{}")
    log = []
    session = FakeSession(log, tmp_path / "cfg")
    monkeypatch.setattr(versions, "extract_release", lambda v: old)
    monkeypatch.setattr(scenarios.harness, "prepare", lambda *a: session)
    monkeypatch.setattr(
        scenarios.seed, "copy_integration", lambda cfg: log.append(("overlay", 0))
    )
    args = argparse.Namespace(workdir=tmp_path, python="p", timeout=1, ha_version="1")
    result = RestartResult("upgrade-beta64", "1", "1")
    scenarios.SCENARIOS["upgrade-beta64"].run(result, args)
    order = [k for k, _ in log]
    assert order == ["start", "stop", "overlay", "start", "stop"]
    assert [c.name for c in result.checks][-1] == "integration_loaded"
    assert result.checks[0].name == "old_version_available" and result.ok
