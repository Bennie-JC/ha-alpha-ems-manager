"""Tests for scripts/verify_dashboard_entities.py (the dashboard value gate)."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures" / "dashboard_verify"
_spec = importlib.util.spec_from_file_location(
    "verify_dashboard_entities", ROOT / "scripts" / "verify_dashboard_entities.py"
)
vde = importlib.util.module_from_spec(_spec)
sys.modules["verify_dashboard_entities"] = vde
_spec.loader.exec_module(vde)


def run(capsys, name: str, *extra: str) -> tuple[int, dict]:
    code = vde.main([str(FIXTURES / f"{name}.json"), "--format", "json", *extra])
    out = capsys.readouterr().out
    return code, (json.loads(out) if out else {})


def test_all_ok(capsys):
    code, result = run(capsys, "all_ok")
    assert code == 0
    counts = result["counts"]
    assert counts["unmapped"] == 0
    assert counts["ok"] == sum(counts[k] for k in vde.ALL_CLASSES)
    assert result["failing"] == {}


def test_missing_key_listed(capsys):
    code, result = run(capsys, "missing_one")
    assert code == 1
    assert result["failing"]["missing"]["keys"] == ["export_price"]


def test_unavailable_fails(capsys):
    code, result = run(capsys, "unavailable")
    assert code == 1
    assert result["failing"]["unavailable"]["keys"] == ["import_price"]


def test_unknown_without_reason_fails(capsys):
    code, result = run(capsys, "unknown_no_reason")
    assert code == 1
    assert result["failing"]["unknown"]["keys"] == ["import_price"]


def test_unknown_with_supplier_unconfirmed_is_explained(capsys):
    code, result = run(capsys, "unknown_supplier_unconfirmed")
    assert code == 0
    assert result["counts"]["unknown_explained"] == 1
    assert result["counts"]["unknown"] == 0


def test_unknown_with_unlisted_reason_fails(capsys):
    code, result = run(capsys, "unknown_bad_reason")
    assert code == 1
    assert result["failing"]["unknown"]["keys"] == ["import_price"]


def test_zero_on_implausible_key_fails(capsys):
    code, result = run(capsys, "zero_price")
    assert code == 1
    assert result["failing"]["unexplained_zero"]["keys"] == ["import_price"]


def test_zero_outside_the_list_is_ok():
    keys = {"battery_power": "sensor.alpha_ems_battery_power"}
    states = [{"entity_id": "sensor.alpha_ems_battery_power", "state": "0"}]
    assert "battery_power" not in vde.ZERO_IMPLAUSIBLE
    classes = vde.classify(keys, states, "alpha_ems_")
    assert classes["ok"] == ["battery_power"]


def test_key_overlap_matches_each_key_to_its_own_state(capsys):
    code, result = run(capsys, "key_overlap")
    assert code == 0
    assert result["counts"]["missing"] == 0
    assert result["counts"]["ambiguous"] == 0


def test_no_suffix_match_when_the_own_state_is_gone():
    keys = {"import_price": "sensor.alpha_ems_import_price"}
    states = [{"entity_id": "sensor.alpha_ems_net_import_price", "state": "1"}]
    assert vde.classify(keys, states, "alpha_ems_")["missing"] == ["import_price"]


def test_duplicate_state_is_ambiguous():
    keys = {"import_price": "sensor.alpha_ems_import_price"}
    states = [{"entity_id": "sensor.alpha_ems_import_price", "state": "1"}] * 2
    classes = vde.classify(keys, states, "alpha_ems_")
    assert classes["ambiguous"] == ["import_price"]
    assert vde.build_result(classes, 0)["passed"] is False


def test_custom_prefix(tmp_path, capsys):
    states = json.loads((FIXTURES / "all_ok.json").read_text())
    for s in states:
        domain, _, obj = s["entity_id"].partition(".")
        s["entity_id"] = f"{domain}.alpha_ems_manager_{obj.removeprefix('alpha_ems_')}"
    path = tmp_path / "s.json"
    path.write_text(json.dumps(states))
    assert vde.main([str(path), "--prefix", "alpha_ems_manager_"]) == 0
    assert vde.main([str(path)]) == 1


def test_broken_install_is_capped_and_readable(capsys):
    code, result = run(capsys, "broken_install")
    assert code == 1
    info = result["failing"]["unavailable"]
    assert len(info["keys"]) == vde.MAX_LIST
    assert info["truncated"] is True
    assert result["counts"]["unavailable"] > vde.MAX_LIST
    assert vde.main([str(FIXTURES / "broken_install.json")]) == 1  # table too


def test_every_full_profile_entity_maps_to_a_key():
    keys, unmapped = vde.dashboard_entities(vde.build_profile("full"))
    assert unmapped == 0
    assert keys


def test_zero_implausible_entries_are_dashboard_keys_with_a_reason():
    keys, _ = vde.dashboard_entities(vde.build_profile("full"))
    assert set(keys) >= vde.ZERO_IMPLAUSIBLE
    source = Path(vde.__file__).read_text()
    block = source.split("ZERO_IMPLAUSIBLE = frozenset(")[1].split(")\n", 1)[0]
    for key in vde.ZERO_IMPLAUSIBLE:
        line = next(ln for ln in block.splitlines() if f'"{key}"' in ln)
        assert "#" in line and line.split("#", 1)[1].strip()


def test_out_inside_git_worktree_is_refused(capsys):
    target = ROOT / "tests" / "verify_out_should_not_exist.json"
    code = vde.main([str(FIXTURES / "all_ok.json"), "--out", str(target)])
    assert code == 2
    assert not target.exists()
    assert "refusing to write inside a git work tree" in capsys.readouterr().err


def test_helpers_are_imported_not_copied():
    bt = vde._bt
    assert vde.check_output is bt.check_output
    assert vde.inside_git_worktree is bt.inside_git_worktree
    assert vde.MAX_LIST is bt.MAX_LIST


def test_output_passes_the_guard_and_holds_no_entity_ids(capsys):
    _, _ = run(capsys, "broken_install")
    vde.check_output(vde.build_result(vde.classify(*_args()), 0))


def _args():
    keys, _ = vde.dashboard_entities(vde.build_profile("full"))
    states = json.loads((FIXTURES / "broken_install.json").read_text())
    return keys, states, "alpha_ems_"


@pytest.mark.parametrize("content", ["not json", '{"a": 1}', '[{"entity_id": 5}]'])
def test_malformed_input_exits_2(tmp_path, capsys, content):
    path = tmp_path / "s.json"
    path.write_text(content)
    assert vde.main([str(path)]) == 2
    err = capsys.readouterr().err
    assert content not in err


def test_missing_file_exits_2(tmp_path):
    assert vde.main([str(tmp_path / "nope.json")]) == 2


def test_profile_without_equipment_has_fewer_entities():
    full, _ = vde.dashboard_entities(vde.build_profile("full"))
    small, _ = vde.dashboard_entities(vde.build_profile("none"))
    assert len(small) < len(full)
    with pytest.raises(vde.CliError):
        vde.build_profile("bogus")
