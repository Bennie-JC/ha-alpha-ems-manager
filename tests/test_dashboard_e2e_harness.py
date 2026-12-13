"""Pure parts of the real-HA dashboard harness. None of these start Home Assistant."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from scripts.dashboard_e2e import RELEASE_CHECK_HA_VERSION, boot, expect, seed, token

ROOT = Path(__file__).resolve().parents[1]


def test_default_version_is_the_release_check_version() -> None:
    assert boot.build_parser().parse_args([]).ha_version == RELEASE_CHECK_HA_VERSION


def test_help_exits_zero() -> None:
    result = subprocess.run(
        [sys.executable, "-m", "scripts.dashboard_e2e.boot", "--help"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode == 0
    assert "--ha-version" in result.stdout


def test_workdir_inside_the_repo_is_refused(capsys) -> None:
    inside = ROOT / "tmp-e2e-workdir"
    with pytest.raises(ValueError, match="inside the repository"):
        boot.resolve_workdir(inside)
    assert not inside.exists()
    assert boot.main(["--workdir", str(inside)]) == 2
    assert '"ok": false' in capsys.readouterr().out
    assert not inside.exists()


def test_paths_are_outside_the_repo(tmp_path) -> None:
    workdir = boot.resolve_workdir(tmp_path / "w")
    for path in boot.paths(workdir, "1.2.3").values():
        assert not boot.inside_repo(path)
    assert boot.paths(workdir, "1.2.3")["token"] == token.token_path(workdir)


def test_default_workdir_is_outside_the_repo() -> None:
    assert not boot.inside_repo(boot.resolve_workdir(None))


def test_seed_content_is_synthetic_only(tmp_path) -> None:
    assert seed.SOURCE_ENTITY_IDS
    assert all(i.startswith("sensor.test_") for i in seed.SOURCE_ENTITY_IDS)
    yaml = seed.configuration_yaml(8123)
    assert "server_port: 8123" in yaml
    template = json.loads(yaml.split("template: ", 1)[1])
    unique = {s["unique_id"] for s in template[0]["sensor"]}
    assert unique == {i.split(".", 1)[1] for i in seed.SOURCE_ENTITY_IDS}


def test_seed_copies_the_working_tree_integration(tmp_path) -> None:
    assert seed.INTEGRATION_SOURCE == ROOT / "custom_components" / "alpha_ems_manager"
    entry_id = seed.seed_config_dir(tmp_path, 8123)
    copied = tmp_path / "custom_components" / "alpha_ems_manager"
    assert (copied / "manifest.json").read_bytes() == (
        seed.INTEGRATION_SOURCE / "manifest.json"
    ).read_bytes()
    store = json.loads((tmp_path / ".storage" / "core.config_entries").read_text())
    entries = store["data"]["entries"]
    assert entries[0]["entry_id"] == entry_id
    assert entries[0]["disabled_by"] is None
    assert entries[0]["domain"] == "alpha_ems_manager"
    assert (tmp_path / "configuration.yaml").exists()


def test_token_is_written_to_the_temp_dir_only(tmp_path) -> None:
    path = token.write_token(tmp_path, "abc")
    assert path.parent == tmp_path
    assert json.loads(path.read_text()) == {"access_token": "abc"}
    assert path.stat().st_mode & 0o777 == 0o600


def test_dashboards_reads_the_storage_list(tmp_path) -> None:
    assert boot.dashboards(tmp_path) == []
    (tmp_path / ".storage").mkdir()
    (tmp_path / ".storage" / "lovelace_dashboards").write_text(
        json.dumps({"data": {"items": [{"url_path": "alpha-ems"}]}})
    )
    assert boot.dashboards(tmp_path) == ["alpha-ems"]


def test_managed_dashboard_path_matches_the_integration() -> None:
    source = (
        ROOT / "custom_components/alpha_ems_manager/ems_runtime/dashboard_sync.py"
    ).read_text()
    assert f'DASHBOARD_URL_PATH = "{boot.DASHBOARD_URL_PATH}"' in source
    parsed = boot.build_parser().parse_args(["--expect-dashboard"])
    assert parsed.expect_dashboard == boot.DASHBOARD_URL_PATH
    assert boot.build_parser().parse_args([]).expect_dashboard is None


def test_blocked_seed_leaves_tariffs_unset_and_confirmed_sets_them() -> None:
    blocked = seed.entry_options("blocked")
    confirmed = seed.entry_options("confirmed")
    for key in seed.CONFIRMED_TARIFF_OPTIONS:
        assert key not in blocked
        assert confirmed[key] == seed.CONFIRMED_TARIFF_OPTIONS[key]
    with pytest.raises(ValueError, match="unknown scenario"):
        seed.entry_options("nope")


def test_every_scenario_seed_is_synthetic() -> None:
    for scenario in expect.SCENARIOS:
        options = seed.entry_options(scenario)
        entities = [v for k, v in options.items() if k.endswith("_entity")]
        assert entities
        assert all(e.startswith("sensor.test_") for e in entities)
        store = seed.config_entries_store("E", "F", scenario)
        assert store["data"]["entries"][0]["domain"] == seed.DOMAIN


def test_boot_accepts_the_scenario() -> None:
    args = boot.build_parser().parse_args(["--scenario", "confirmed"])
    assert args.scenario == "confirmed"
    assert boot.build_parser().parse_args([]).scenario == "blocked"


@pytest.mark.parametrize("language", ["nl", "en"])
def test_blocked_expectations_find_title_and_notice(language) -> None:
    titles = expect._load_titles()[language]
    page = (
        f"{titles['card_plan_blocked']}\n"
        f"{expect._plain(titles['plan_blocked_warning'])}\n"
    )
    assert expect.missing("blocked", language, page) == []
    assert len(expect.missing("blocked", language, "empty page")) == 2
    only_title = titles["card_plan_blocked"]
    assert len(expect.missing("blocked", language, only_title)) == 1


def test_blocked_state_is_asserted_per_scenario() -> None:
    held = [{"state": expect.BLOCKED_STATE}, {"state": "on"}]
    other = [{"state": "on"}]
    assert expect.state_problems("blocked", held) == []
    assert expect.state_problems("blocked", other)
    assert expect.state_problems("confirmed", other) == []
    assert expect.state_problems("confirmed", held)
    page = "x"
    assert expect.missing("blocked", "en", page, other)[-1].startswith("missing state")


@pytest.mark.parametrize("language", ["nl", "en"])
def test_confirmed_expectations_need_the_euro_benefit(language) -> None:
    titles = expect._load_titles()[language]
    card = titles["card_plan_decision"]
    label = titles["plan_label_benefit"]
    assert expect.missing("confirmed", language, f"{card} {label}: 1.25 EUR") == []
    assert expect.missing("confirmed", language, f"{card} {label}:") != []
    blocked_title = titles["card_plan_blocked"]
    page = f"{card} {label}: 1.25 EUR {blocked_title}"
    assert expect.missing("confirmed", language, page) != []


def test_expectation_texts_are_nl_and_en_distinct() -> None:
    nl = expect.expectations("blocked", "nl")["present"]
    en = expect.expectations("blocked", "en")["present"]
    assert nl[1] != en[1]
    with pytest.raises(ValueError, match="unknown scenario"):
        expect.expectations("nope", "en")


def test_text_walker_skips_hidden_subtrees() -> None:
    from scripts.dashboard_e2e import browser

    assert "display === 'none'" in browser.TEXT_JS
    assert "visibility === 'hidden'" in browser.TEXT_JS
    assert "shadowRoot" in browser.TEXT_JS


@pytest.mark.parametrize("language", ["nl", "en"])
def test_blocked_state_failure_is_reported_per_language(language) -> None:
    titles = expect._load_titles()[language]
    page = (
        f"{titles['card_plan_blocked']} {expect._plain(titles['plan_blocked_warning'])}"
    )
    assert expect.missing("blocked", language, page, [{"state": "on"}]) == [
        f"missing state: {expect.BLOCKED_STATE}"
    ]


def test_finish_onboarding_posts_only_the_open_steps(monkeypatch) -> None:
    calls: list = []

    def fake(url, *, data=None, headers=None):
        calls.append((url, data, headers))
        if url.endswith("/api/onboarding"):
            return [
                {"step": "user", "done": True},
                {"step": "core_config", "done": True},
                {"step": "analytics", "done": False},
                {"step": "integration", "done": False},
            ]
        return {}

    monkeypatch.setattr(token, "_request", fake)
    assert token.finish_onboarding("http://h:1", "tok") == ["analytics", "integration"]
    posted = {url.rsplit("/", 1)[1]: (data, headers) for url, data, headers in calls}
    assert "core_config" not in posted
    assert posted["analytics"][1]["Authorization"] == "Bearer tok"
    body = json.loads(posted["integration"][0])
    assert body["client_id"] == "http://h:1/"
    assert body["redirect_uri"].startswith("http://h:1/")


def _component(root: Path, name: str, reqs=(), deps=(), after=()) -> None:
    (root / name).mkdir(parents=True)
    manifest = {
        "requirements": list(reqs),
        "dependencies": list(deps),
        "after_dependencies": list(after),
    }
    (root / name / "manifest.json").write_text(json.dumps(manifest))


def test_base_component_requirements_follow_dependencies(tmp_path) -> None:
    package = tmp_path / "homeassistant"
    components = package / "components"
    (package / "helpers").mkdir(parents=True)
    (package / "helpers" / "service.py").write_text(
        "def _base_components():\n"
        "    from homeassistant.components import (  # noqa: PLC0415\n"
        "        ai_task,\n"
        "        camera,\n"
        "    )\n"
    )
    _component(components, "ai_task", deps=["conversation"])
    _component(components, "conversation", reqs=["hassil==1"], deps=["http"])
    _component(components, "camera", reqs=["PyTurboJPEG==1"], after=["stream"])
    _component(components, "stream", reqs=["av==1"])
    _component(components, "http", reqs=["aiohttp==1"])
    _component(components, "unused", reqs=["never==1"])
    assert boot.base_component_requirements(components) == [
        "PyTurboJPEG==1",
        "aiohttp==1",
        "av==1",
        "hassil==1",
    ]


def test_base_component_requirements_without_the_function_is_empty(tmp_path) -> None:
    (tmp_path / "helpers").mkdir()
    (tmp_path / "helpers" / "service.py").write_text("x = 1\n")
    assert boot.base_component_requirements(tmp_path / "components") == []
