"""Restart scenarios: tag resolution, table and failure path (no HA, no network)."""

import argparse
import json

import pytest

from scripts.dashboard_e2e import drive, seed
from scripts.restart_cycle import checks, run, scenarios, versions
from scripts.restart_cycle.result import RestartResult
from scripts.restart_cycle.versions import Completed, RestartCycleError

V = "1.0.0-beta.63"
#: The real pre-restart wait; the autouse fixture below stubs the module attribute.
_REAL_WAIT_FOR_PLAN_WINDOW = scenarios.wait_for_plan_window
#: How the released const.py spells it (beta.63 and beta.64 both say 8).
OLD_CONST = "CONFIG_ENTRY_VERSION: Final = 2\nCONFIG_ENTRY_MINOR_VERSION: Final = 8\n"


@pytest.fixture(autouse=True)
def _no_real_core(monkeypatch):
    """The scenario tests have no Home Assistant: the six checks are stubbed."""
    monkeypatch.setattr(scenarios, "post_restart_checks", lambda *a: None)


@pytest.fixture(autouse=True)
def _no_plan_window_wait(monkeypatch):
    """No wall clock here: the pre-restart wait is stubbed (tested on its own)."""
    monkeypatch.setattr(scenarios, "wait_for_plan_window", lambda: 0.0)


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
        "planned-charge",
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
    monkeypatch.setattr(
        scenarios,
        "wait_first_boot_saved",
        lambda result, config, **kw: log.append(("saved", None)) or True,
    )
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
    # The saved-state wait comes between the first start and the first stop.
    assert [k for k, _ in log] == ["start", "saved", "stop", "start", "stop"]
    doc = result.as_dict()
    assert doc["ha_version"] == "2025.6.0"
    assert doc["ha_version_after"] == "2026.2.3"
    assert result.ok and result.checks[-1].name == "integration_loaded"
    # The second venv shares the session's workdir (logs, cleanup), no new temp dir.
    assert venvs == [session.workdir / "venv-2026.2.3"]


# == the restart starts where its plan check fits in one quarter ================

_QUARTER = "2027-01-02T11:45:00+00:00"


def _at(seconds_into_quarter: float):
    from datetime import datetime, timedelta

    return datetime.fromisoformat(_QUARTER) + timedelta(seconds=seconds_into_quarter)


@pytest.mark.parametrize(
    ("elapsed", "wait"),
    [
        (0.0, 130.0),  # on the boundary: the lookback still lies ahead
        (5.0, 125.0),  # the quarter tick
        (120.0, 10.0),  # the last second of the admission lookback
        (130.0, 0.0),
        (300.0, 0.0),
        (575.0, 0.0),
        (576.0, 454.0),  # the check would run into the next boundary
        (875.0, 155.0),  # nightly 53292072457: the drive began about here
    ],
)
def test_restart_wait_puts_the_start_inside_the_plan_window(elapsed, wait):
    assert scenarios.restart_wait_seconds(_at(elapsed)) == pytest.approx(wait)
    start = (elapsed + wait) % scenarios.QUARTER_S
    assert scenarios.RESTART_EARLIEST_S <= start <= scenarios.RESTART_LATEST_S


def test_plan_window_skips_the_boundary_lookback_and_fits_the_check():
    from custom_components.alpha_ems_manager.const import (
        PLAN_ADMISSION_LOOKBACK_SECONDS,
    )

    # After the lookback (and the quarter tick at second 5), no refresh of the
    # restarted core can fix the schedule of the quarter.
    assert scenarios.RESTART_EARLIEST_S > PLAN_ADMISSION_LOOKBACK_SECONDS + 5
    # The plan check's nudges, plus two intervals for the settle, end before the
    # next boundary; the window is never empty.
    check_s = checks.PLAN_CYCLE_BOUND * drive.NUDGE_INTERVAL_S
    settle_s = 2 * drive.NUDGE_INTERVAL_S
    assert scenarios.RESTART_LATEST_S + check_s + settle_s <= scenarios.QUARTER_S
    assert scenarios.RESTART_EARLIEST_S < scenarios.RESTART_LATEST_S


def test_wait_for_plan_window_sleeps_the_computed_time():
    sleeps = []
    waited = _REAL_WAIT_FOR_PLAN_WINDOW(now=lambda: _at(875.0), sleep=sleeps.append)
    assert waited == pytest.approx(155.0) and sleeps == [pytest.approx(155.0)]
    sleeps.clear()
    assert _REAL_WAIT_FOR_PLAN_WINDOW(lambda: _at(300.0), sleeps.append) == 0.0
    assert sleeps == []


def test_core_update_waits_for_the_plan_window_right_before_the_second_start(
    tmp_path, monkeypatch
):
    log = []
    session = FakeSession(log, tmp_path)
    monkeypatch.setattr(scenarios.harness, "prepare", lambda *a: session)
    monkeypatch.setattr(
        scenarios.boot,
        "ensure_venv",
        lambda venv, py, ver: log.append(("venv", ver)) or f"venv-{ver}",
    )
    monkeypatch.setattr(scenarios, "wait_first_boot_saved", lambda r, c, **kw: True)
    monkeypatch.setattr(
        scenarios, "wait_for_plan_window", lambda: log.append(("window", None))
    )
    args = argparse.Namespace(
        workdir=None, python="p", timeout=1, ha_version="2", ha_from_version="1"
    )
    scenarios.core_update(RestartResult("core-update", "2", "1"), args)
    # After the core swap (which can take minutes), not before it.
    assert [k for k, _ in log] == ["start", "stop", "venv", "window", "start", "stop"]


def test_restart_waits_for_the_plan_window_after_the_overlay(tmp_path, monkeypatch):
    old = tmp_path / "tmp" / "custom_components" / "alpha_ems_manager"
    old.mkdir(parents=True)
    (old / "const.py").write_text(OLD_CONST)
    log = []
    session = FakeSession(log, tmp_path / "cfg")
    monkeypatch.setattr(versions, "extract_release", lambda v: old)
    monkeypatch.setattr(scenarios.harness, "prepare", lambda *a: session)
    monkeypatch.setattr(scenarios, "wait_first_boot_saved", lambda r, c, **kw: True)
    monkeypatch.setattr(
        scenarios.seed, "copy_integration", lambda cfg: log.append(("overlay", 0))
    )
    monkeypatch.setattr(
        scenarios, "wait_for_plan_window", lambda: log.append(("window", None))
    )
    args = argparse.Namespace(workdir=tmp_path, python="p", timeout=1, ha_version="1")
    scenarios.SCENARIOS["upgrade-beta64"].run(RestartResult("u", "1", "1"), args)
    order = [k for k, _ in log]
    assert order == ["start", "stop", "overlay", "window", "start", "stop"]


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
    (old / "const.py").write_text(OLD_CONST)
    log = []
    session = FakeSession(log, tmp_path / "cfg")
    monkeypatch.setattr(versions, "extract_release", lambda v: old)
    monkeypatch.setattr(scenarios.harness, "prepare", lambda *a: session)
    monkeypatch.setattr(
        scenarios,
        "wait_first_boot_saved",
        lambda result, config, **kw: log.append(("saved", kw.get("minor"))) or True,
    )
    monkeypatch.setattr(
        scenarios.seed, "copy_integration", lambda cfg: log.append(("overlay", 0))
    )
    args = argparse.Namespace(workdir=tmp_path, python="p", timeout=1, ha_version="1")
    result = RestartResult("upgrade-beta64", "1", "1")
    scenarios.SCENARIOS["upgrade-beta64"].run(result, args)
    assert log[1] == ("saved", 8)  # the old release's minor, not the tree's
    order = [k for k, _ in log]
    assert order == ["start", "saved", "stop", "overlay", "start", "stop"]
    assert [c.name for c in result.checks][-1] == "integration_loaded"
    assert result.checks[0].name == "old_version_available" and result.ok


def _write_dashboard(config, hash_value):
    storage = config / ".storage"
    storage.mkdir(parents=True, exist_ok=True)
    (storage / "alpha_ems_manager.dashboard.ABC").write_text(
        json.dumps({"data": {"hash": hash_value, "version": "x"}})
    )


def _write_entry(config, minor):
    storage = config / ".storage"
    storage.mkdir(parents=True, exist_ok=True)
    entry = {"domain": "alpha_ems_manager", "minor_version": minor}
    (storage / "core.config_entries").write_text(
        json.dumps({"data": {"entries": [entry]}})
    )


def test_dashboard_record_saved_needs_a_file_with_a_non_empty_hash(tmp_path):
    assert not scenarios._dashboard_record_saved(tmp_path)
    (tmp_path / ".storage").mkdir()
    (tmp_path / ".storage" / "alpha_ems_manager.dashboard.ABC").write_text("{bad")
    assert not scenarios._dashboard_record_saved(tmp_path)
    _write_dashboard(tmp_path, "")
    assert not scenarios._dashboard_record_saved(tmp_path)
    _write_dashboard(tmp_path, "abc123")
    assert scenarios._dashboard_record_saved(tmp_path)


def test_entry_wait_honours_an_explicit_minor_version(tmp_path):
    _write_entry(tmp_path, 3)
    assert scenarios._wait_entry_migration_saved(tmp_path, wait_s=0, minor=3)
    assert not scenarios._wait_entry_migration_saved(tmp_path, wait_s=0, minor=4)


def test_dashboard_wait_succeeds_and_times_out(tmp_path):
    assert scenarios._wait_dashboard_record_saved(tmp_path, wait_s=0) is False
    _write_dashboard(tmp_path, "abc")
    assert scenarios._wait_dashboard_record_saved(tmp_path, wait_s=0) is True


def test_waits_poll_until_the_file_appears_and_stop_at_the_bound(tmp_path, monkeypatch):
    clock = {"now": 0.0}
    sleeps = []

    def fake_sleep(seconds):
        sleeps.append(seconds)
        clock["now"] += seconds
        if clock["now"] >= 3:
            _write_dashboard(tmp_path, "abc")

    monkeypatch.setattr(scenarios.time, "monotonic", lambda: clock["now"])
    monkeypatch.setattr(scenarios.time, "sleep", fake_sleep)
    assert scenarios._wait_dashboard_record_saved(tmp_path, wait_s=30) is True
    assert len(sleeps) == 3
    clock["now"], sleeps[:] = 0.0, []
    for path in (tmp_path / ".storage").iterdir():
        path.unlink()
    monkeypatch.setattr(scenarios.time, "sleep", lambda s: sleeps.append(s))
    monkeypatch.setattr(
        scenarios.time,
        "monotonic",
        lambda: clock.__setitem__("now", clock["now"] + 1) or clock["now"],
    )
    assert scenarios._wait_dashboard_record_saved(tmp_path, wait_s=5) is False
    assert 1 <= len(sleeps) <= 6


def test_first_boot_saved_records_success_with_the_wait_time(tmp_path):
    from custom_components.alpha_ems_manager.const import CONFIG_ENTRY_MINOR_VERSION

    _write_entry(tmp_path, CONFIG_ENTRY_MINOR_VERSION)
    _write_dashboard(tmp_path, "abc")
    result = RestartResult("warm", "1", "1")
    assert scenarios.wait_first_boot_saved(result, tmp_path, wait_s=0) is True
    check = result.checks[-1]
    assert check.name == "first_boot_state_saved" and check.ok
    assert "saved after" in check.detail


@pytest.mark.parametrize("missing", ["entry", "dashboard"])
def test_first_boot_saved_fails_clearly_on_timeout(tmp_path, missing):
    from custom_components.alpha_ems_manager.const import CONFIG_ENTRY_MINOR_VERSION

    if missing != "entry":
        _write_entry(tmp_path, CONFIG_ENTRY_MINOR_VERSION)
    if missing != "dashboard":
        _write_dashboard(tmp_path, "abc")
    result = RestartResult("warm", "1", "1")
    assert scenarios.wait_first_boot_saved(result, tmp_path, wait_s=0) is False
    check = result.checks[-1]
    assert not check.ok and "not saved within" in check.detail
    expected = "core.config_entries" if missing == "entry" else "dashboard record"
    assert expected in check.detail


def test_release_minor_version_is_read_from_the_extracted_const(tmp_path):
    assert scenarios._release_minor_version(tmp_path) is None
    (tmp_path / "const.py").write_text("X = 1\nCONFIG_ENTRY_MINOR_VERSION = 2\n")
    assert scenarios._release_minor_version(tmp_path) == 2


@pytest.mark.parametrize(
    ("text", "minor"),
    [
        (OLD_CONST, 8),
        ("CONFIG_ENTRY_MINOR_VERSION:Final=7  # comment\n", 7),
        ("CONFIG_ENTRY_MINOR_VERSION: Final[int] = 11\n", 11),
        ("CONFIG_ENTRY_MINOR_VERSION_OLD: Final = 3\n", None),
        ("CONFIG_ENTRY_MINOR_VERSION: Final = OTHER\n", None),
    ],
)
def test_release_minor_version_reads_the_annotated_constant(tmp_path, text, minor):
    """Regression: the released const.py annotates the constant with ``Final``.

    The old pattern only matched ``NAME = 8``, so it returned None and the
    upgrade wait looked for the working tree's minor, which an old release
    never writes: ``first_boot_state_saved`` timed out on every upgrade run.
    """
    (tmp_path / "const.py").write_text(text)
    assert scenarios._release_minor_version(tmp_path) == minor


def test_release_minor_version_reads_the_real_const_of_this_tree():
    from custom_components.alpha_ems_manager import const

    integration = scenarios.versions.REPO_ROOT / scenarios.versions.INTEGRATION_PATH
    found = scenarios._release_minor_version(integration)
    assert found == const.CONFIG_ENTRY_MINOR_VERSION


def _old_release(tmp_path, const_text=OLD_CONST):
    old = tmp_path / "tmp" / "custom_components" / "alpha_ems_manager"
    old.mkdir(parents=True)
    if const_text is not None:
        (old / "const.py").write_text(const_text)
    return old


class OldBootSession(FakeSession):
    """The old release's first boot: ``writes`` stands for what it saves."""

    def __init__(self, log, config, writes):
        super().__init__(log, config)
        self.writes = writes
        self.boots = 0

    def start(self):
        super().start()
        self.boots += 1
        if self.boots == 1:
            self.writes(self.config)


def _run_upgrade(tmp_path, monkeypatch, writes, const_text=OLD_CONST):
    old = _old_release(tmp_path, const_text)
    log = []
    session = OldBootSession(log, tmp_path / "cfg", writes)
    # The seed: the entry on minor 1, no dashboard record yet.
    _write_entry(session.config, 1)
    monkeypatch.setattr(versions, "extract_release", lambda v: old)
    monkeypatch.setattr(scenarios.harness, "prepare", lambda *a: session)
    monkeypatch.setattr(scenarios.seed, "copy_integration", lambda cfg: None)
    # A bounded wait on a fake clock: every look costs one second, sleeps are free.
    clock = {"now": 0.0}
    monkeypatch.setattr(
        scenarios.time,
        "monotonic",
        lambda: clock.__setitem__("now", clock["now"] + 1) or clock["now"],
    )
    monkeypatch.setattr(scenarios.time, "sleep", lambda s: None)
    args = argparse.Namespace(workdir=tmp_path, python="p", timeout=1, ha_version="1")
    result = RestartResult("upgrade-beta63", "1", "1")
    scenarios.SCENARIOS["upgrade-beta63"].run(result, args)
    saved = [c for c in result.checks if c.name == "first_boot_state_saved"]
    return log, result, saved


def _old_release_saves(config):
    _write_entry(config, 8)
    _write_dashboard(config, "abc")


def test_upgrade_passes_the_real_wait_once_the_old_release_saved(tmp_path, monkeypatch):
    """The old release saves the entry on its own minor 8 (the tree is on 9)."""
    log, result, saved = _run_upgrade(tmp_path, monkeypatch, _old_release_saves)
    assert len(saved) == 1 and saved[0].ok, saved
    assert [k for k, _ in log] == ["start", "stop", "start", "stop"]
    assert result.ok


@pytest.mark.parametrize(
    "writes",
    [
        pytest.param(lambda config: None, id="nothing-saved"),
        pytest.param(
            lambda config: _write_dashboard(config, "abc"), id="entry-still-seed"
        ),
        pytest.param(lambda config: _write_entry(config, 8), id="no-dashboard"),
        pytest.param(lambda config: _write_entry(config, 7), id="entry-half-way"),
    ],
)
def test_upgrade_fails_the_real_wait_when_the_old_boot_did_not_save(
    tmp_path, monkeypatch, writes
):
    """Unsaved state must still fail the check, and hass is never restarted."""
    log, result, saved = _run_upgrade(tmp_path, monkeypatch, writes)
    assert len(saved) == 1 and not saved[0].ok
    assert "not saved within" in saved[0].detail
    assert [k for k, _ in log] == ["start", "stop"] and not result.ok


def test_upgrade_with_an_unreadable_release_minor_fails_before_booting(
    tmp_path, monkeypatch
):
    """No silent fallback to the tree's minor: the check fails and names it."""
    log, result, saved = _run_upgrade(
        tmp_path, monkeypatch, _old_release_saves, const_text="X = 1\n"
    )
    assert len(saved) == 1 and not saved[0].ok
    assert "CONFIG_ENTRY_MINOR_VERSION not found" in saved[0].detail
    assert [k for k, _ in log] == ["stop"] and not result.ok


def test_upgrade_stops_before_the_restart_when_the_state_is_not_saved(
    tmp_path, monkeypatch
):
    old = _old_release(tmp_path)
    log = []
    session = FakeSession(log, tmp_path / "cfg")
    monkeypatch.setattr(versions, "extract_release", lambda v: old)
    monkeypatch.setattr(scenarios.harness, "prepare", lambda *a: session)
    monkeypatch.setattr(scenarios, "SAVE_WAIT_S", 0)
    monkeypatch.setattr(
        scenarios,
        "wait_first_boot_saved",
        lambda r, c, **kw: r.add("x", False) and False,
    )
    args = argparse.Namespace(workdir=tmp_path, python="p", timeout=1, ha_version="1")
    result = RestartResult("upgrade-beta63", "1", "1")
    scenarios.SCENARIOS["upgrade-beta63"].run(result, args)
    assert [k for k, _ in log] == ["start", "stop"] and not result.ok


def test_install_waits_for_the_saved_state_before_the_restart(tmp_path, monkeypatch):
    log = []
    session = FakeSession(log, tmp_path)
    prepared = {}
    monkeypatch.setattr(
        scenarios.harness,
        "prepare",
        lambda *a, **kw: prepared.update(kw) or session,
    )
    monkeypatch.setattr(
        scenarios,
        "wait_first_boot_saved",
        lambda result, config, **kw: log.append(("saved", None)) or True,
    )
    monkeypatch.setattr(scenarios, "_restart", lambda *a: log.append(("restart", None)))
    args = argparse.Namespace(workdir=tmp_path, python="p", timeout=1, ha_version="1")
    scenarios.SCENARIOS["install"].run(RestartResult("install", "1", "1"), args)
    assert [k for k, _ in log] == ["start", "saved", "restart", "stop"]
    # No charge_ahead trough: the post-restart plan check gives up after
    # PLAN_CYCLE_BOUND nudges, before the earliest trough could even open.
    assert prepared == {}
    window_s = checks.PLAN_CYCLE_BOUND * drive.NUDGE_INTERVAL_S
    assert seed.WRITE_CHARGE_LEAD.total_seconds() > window_s


@pytest.mark.parametrize("name", ["install", "core-update"])
def test_scenarios_do_not_stop_when_the_state_is_not_saved(tmp_path, monkeypatch, name):
    log = []
    session = FakeSession(log, tmp_path)
    monkeypatch.setattr(scenarios.harness, "prepare", lambda *a, **kw: session)
    monkeypatch.setattr(
        scenarios,
        "wait_first_boot_saved",
        lambda r, c, **kw: r.add("x", False) and False,
    )
    args = argparse.Namespace(
        workdir=tmp_path, python="p", timeout=1, ha_version="2", ha_from_version="1"
    )
    result = RestartResult(name, "1", "1")
    scenarios.SCENARIOS[name].run(result, args)
    # Only the final cleanup stop: no restart happened.
    assert [k for k, _ in log] == ["start", "stop"] and not result.ok


# == restart just before a planned charge ======================================


def _price_store(config, prices):
    storage = config / ".storage"
    storage.mkdir(parents=True, exist_ok=True)
    document = {"data": {"days": {"d": {"prices": prices}}}}
    (storage / "alpha_ems_manager.E1.prices").write_text(json.dumps(document))


def test_planned_charge_start_is_the_cheapest_quarter_of_the_store(tmp_path):
    assert scenarios.planned_charge_start(tmp_path) is None
    _price_store(
        tmp_path,
        {
            "2026-12-15T10:00:00+00:00": 0.2,
            "2026-12-15T10:15:00+00:00": 0.0,
            "2026-12-15T10:30:00+00:00": 0.002,
        },
    )
    start = scenarios.planned_charge_start(tmp_path)
    assert start is not None and start.isoformat() == "2026-12-15T10:15:00+00:00"


def _planned_charge_run(tmp_path, monkeypatch, *, problems, start_in_s=90.0):
    from datetime import UTC, datetime, timedelta

    log = []
    sleeps = []
    session = FakeSession(log, tmp_path)
    prepared = {}

    def prepare(*a, **kw):
        prepared.update(kw)
        return session

    monkeypatch.setattr(scenarios.harness, "prepare", prepare)
    monkeypatch.setattr(
        scenarios,
        "planned_charge_start",
        lambda config: datetime.now(UTC) + timedelta(seconds=start_in_s),
    )
    monkeypatch.setattr(scenarios, "wait_first_boot_saved", lambda r, c, **kw: True)
    monkeypatch.setattr(scenarios.time, "sleep", sleeps.append)
    drives = []
    monkeypatch.setattr(
        scenarios.drive,
        "drive",
        lambda *a, **kw: drives.append((a[2], kw)) or {"reached": not problems},
    )
    monkeypatch.setattr(scenarios.drive, "states", lambda *a: [])
    monkeypatch.setattr(scenarios.expect, "write_problems", lambda states: problems)
    args = argparse.Namespace(workdir=tmp_path, python="p", timeout=1, ha_version="1")
    result = RestartResult("planned-charge", "1", "1")
    scenarios.SCENARIOS["planned-charge"].run(result, args)
    return result, log, sleeps, drives, prepared


def test_planned_charge_restarts_just_before_the_charge_and_waits_for_a_write(
    tmp_path, monkeypatch
):
    windows = []
    monkeypatch.setattr(scenarios, "wait_for_plan_window", lambda: windows.append(1))
    result, log, sleeps, drives, prepared = _planned_charge_run(
        tmp_path, monkeypatch, problems=[]
    )
    # Timed against its own trough: the plan-window wait would move the stop.
    assert windows == []
    assert prepared == {"charge_ahead": True}
    # One boot, the stop before the charge opens, one more start, a final stop.
    assert [k for k, _ in log] == ["start", "stop", "start", "stop"]
    assert len(sleeps) == 1
    assert 0 < sleeps[0] <= 90 - scenarios.PLANNED_CHARGE_RESTART_LEAD_S + 1
    assert drives == [
        (
            scenarios.seed.WRITE_SCENARIO,
            {"timeout_s": scenarios.PLANNED_CHARGE_WRITE_TIMEOUT_S},
        )
    ]
    # The wait covers a re-anchor of one quarter plus the refresh that arms it.
    assert (
        scenarios.PLANNED_CHARGE_WRITE_TIMEOUT_S
        >= 900 + 2 * scenarios.drive.NUDGE_INTERVAL_S
    )
    assert result.ok
    assert result.checks[-1].name == "planned_charge_written"


def test_planned_charge_fails_when_no_charge_is_written(tmp_path, monkeypatch):
    result, *_ = _planned_charge_run(
        tmp_path, monkeypatch, problems=["no write recorded on x"]
    )
    last = result.checks[-1]
    assert last.name == "planned_charge_written" and not last.ok
    assert "no write recorded" in last.detail
    assert not result.ok


def test_planned_charge_does_not_wait_when_the_charge_has_opened(tmp_path, monkeypatch):
    _, _, sleeps, _, _ = _planned_charge_run(
        tmp_path, monkeypatch, problems=[], start_in_s=-60.0
    )
    assert sleeps == []
