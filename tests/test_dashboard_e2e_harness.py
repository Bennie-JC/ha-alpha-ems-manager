"""Pure parts of the real-HA dashboard harness. None of these start Home Assistant."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from scripts.dashboard_e2e import RELEASE_CHECK_HA_VERSION, boot, seed, token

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
