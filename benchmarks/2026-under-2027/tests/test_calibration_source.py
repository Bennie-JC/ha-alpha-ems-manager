"""The canonical calibration lives outside git (D-0487/D-0488, lessons fd8e09e5,
7b6072b6): guard test on the tracked files plus the loader's hash check."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

_BASE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_BASE / "scripts"))
sys.path.insert(0, str(_BASE / "runners"))

import calibration_source as cs  # noqa: E402
import private_results  # noqa: E402
from calibration_fixtures import (  # noqa: E402
    REAL_CALIBRATION,
    install_fake_canonical,
    needs_real_calibration,
)

ALLOWED = {"config/calibration.example.json"}
PIN = "1c265280e210803767d3c1f2f32da7a43cc945d39ea6d0833dc0cf3ea40638ff"


@pytest.fixture
def fake_canonical(tmp_path, monkeypatch) -> Path:
    """A copy of the example pinned as canonical and set in BENCH_CALIBRATION."""
    return install_fake_canonical(monkeypatch, tmp_path)


def non_example_calibrations(tracked: list[str]) -> list[str]:
    """Tracked ``config/calibration*.json`` paths other than the example."""
    return sorted(
        p
        for p in tracked
        if Path(p).parent.as_posix() == "config"
        and Path(p).name.startswith("calibration")
        and p.endswith(".json")
        and p not in ALLOWED
    )


def _tracked() -> list[str]:
    out = subprocess.run(
        ["git", "ls-files", "--cached", "--", "config"],
        cwd=_BASE,
        capture_output=True,
        text=True,
        check=False,
    )
    if out.returncode:
        pytest.skip("not a git checkout")
    return out.stdout.split()


# ------------------------------------------------------------------ guard


def test_no_calibration_other_than_the_example_is_in_git():
    tracked = _tracked()
    assert "config/calibration.example.json" in tracked  # the guard sees config/
    assert non_example_calibrations(tracked) == []


def test_guard_flags_a_committed_real_calibration():
    """Mutation check of the guard: the old file or any other name is caught."""
    listing = [
        "config/calibration.example.json",
        "config/calibration.2026.json",
        "config/calibration.private.json",
        "config/data-manifest.schema.json",
    ]
    assert non_example_calibrations(listing) == [
        "config/calibration.2026.json",
        "config/calibration.private.json",
    ]


def test_gitignore_keeps_real_calibrations_out():
    probe = subprocess.run(
        ["git", "check-ignore", "-q", "config/calibration.2026.json"],
        cwd=_BASE,
        check=False,
    )
    assert probe.returncode == 0
    example = subprocess.run(
        ["git", "check-ignore", "-q", "config/calibration.example.json"],
        cwd=_BASE,
        check=False,
    )
    assert example.returncode == 1


# ------------------------------------------------------------- redaction

ABSOLUTE_KEYS = {
    "capacity_kwh",
    "max_charge_kw",
    "max_discharge_kw",
    "inverter_default_max_kw",
    "inverter_ac_max_kw",
    "grid_limit_kw",
    "efficiency_one_way",
    "wear_eur_per_dc_kwh",
    "end_soc_target_kwh",
}


def _tracked_text_files() -> list[Path]:
    out = subprocess.run(
        ["git", "ls-files", "--", "."], cwd=_BASE, capture_output=True, text=True
    )
    if out.returncode:
        pytest.skip("not a git checkout")
    keep = {".py", ".md", ".json"}
    return [_BASE / p for p in out.stdout.split() if Path(p).suffix in keep]


def test_committed_assumptions_hold_no_absolute_installation_values():
    """Result files record fractions and the calibration sha256 only (D-0488)."""
    for path in sorted((_BASE / "results").rglob("*.json")):
        doc = json.loads(path.read_text())
        if isinstance(doc, dict) and isinstance(doc.get("assumptions"), dict):
            assert not ABSOLUTE_KEYS & doc["assumptions"].keys(), path.name


def test_final_table_holds_no_absolute_soc():
    doc = json.loads(private_results.path("combined.json").read_text())
    for name, row in doc["strategies"].items():
        assert not {"start_soc_kwh", "end_soc_kwh", "residual_kwh"} & row.keys(), name
    for row in doc["superseded_free_end"]:
        assert "end_soc_kwh" not in row and row["end_soc_vs_start_pct"] > 0


@needs_real_calibration
def test_no_learned_calibration_value_in_tracked_text():
    """The installation's efficiency, wear rate and capacity appear nowhere in the
    tracked text (values read from the real file, never written in a test)."""
    import re

    real = json.loads(REAL_CALIBRATION.read_text())
    values = [
        real["eff_charge"],
        real["eff_discharge"],
        real["wear_eur_per_dc_kwh"],
        real["wear_eur_per_kwh_throughput"],
        real["round_trip_efficiency"],
        real["capacity_kwh"],
    ]
    needles = set()
    for v in values:
        text = f"{v:g}"
        needles |= {text, text.replace(".", ",")}
    pattern = re.compile(
        r"(?<![\d.,])(" + "|".join(re.escape(n) for n in needles) + r")(?![\d])"
    )
    hits = []
    for path in _tracked_text_files():
        for no, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if pattern.search(line):
                hits.append(f"{path.relative_to(_BASE)}:{no}")
    assert hits == []


# ------------------------------------------------------------------ loader


def test_pin_is_the_hash_behind_every_committed_result():
    assert cs.CANONICAL_SHA256 == PIN
    for rel in (
        "results/flex_ev_airco/flex_ev_airco.json",
        "results/causal_variants/causal_variants.json",
    ):
        doc = json.loads((_BASE / rel).read_text())
        assert doc["calibration_sha256"] == PIN, rel


@pytest.mark.parametrize("rel", ["reference.json", "s3.json", "joint.json"])
def test_pin_is_the_hash_behind_every_private_result(rel):
    doc = json.loads(private_results.path(rel).read_text())
    assert doc["calibration_sha256"] == PIN, rel


def test_missing_calibration_gives_a_clear_error(monkeypatch, tmp_path):
    monkeypatch.delenv(cs.ENV_VAR, raising=False)
    with pytest.raises(cs.CalibrationError) as err:
        cs.given(None)
    msg = str(err.value)
    assert "--calibration" in msg and cs.ENV_VAR in msg
    assert "outside git" in msg and PIN in msg and "calibration.example.json" in msg
    with pytest.raises(cs.CalibrationError, match="does not exist"):
        cs.canonical(tmp_path / "nope.json")
    monkeypatch.setenv(cs.ENV_VAR, str(tmp_path / "gone.json"))
    with pytest.raises(cs.CalibrationError, match="does not exist"):
        cs.canonical()


def test_wrong_bytes_are_refused_with_both_hashes(monkeypatch, tmp_path):
    other = tmp_path / "cal.json"
    other.write_bytes(cs.EXAMPLE.read_bytes())
    with pytest.raises(cs.CalibrationError) as err:
        cs.canonical(other)
    assert cs.sha256(other) in str(err.value) and PIN in str(err.value)
    monkeypatch.setenv(cs.ENV_VAR, str(other))
    assert cs.find() is None


def test_env_var_and_argument_select_the_file(fake_canonical, tmp_path):
    assert cs.canonical() == fake_canonical  # from BENCH_CALIBRATION
    assert cs.find() == fake_canonical
    copy = tmp_path / "copy.json"
    copy.write_bytes(fake_canonical.read_bytes())
    assert cs.canonical(copy) == copy  # the argument wins over the env var
    assert cs.given("") == fake_canonical  # empty argument: env var


def test_canonical_bytes_inside_a_git_tree_are_refused(monkeypatch):
    monkeypatch.setattr(cs, "CANONICAL_SHA256", cs.sha256(cs.EXAMPLE))
    with pytest.raises(cs.CalibrationError, match="inside a git tree"):
        cs.canonical(cs.EXAMPLE)


def test_label_names_the_canonical_file_and_only_repo_paths(fake_canonical, tmp_path):
    assert cs.label(fake_canonical) == cs.CANONICAL_LABEL
    assert cs.CANONICAL_LABEL.endswith(cs.CANONICAL_REL)
    other = tmp_path / "x.json"
    other.write_text("{}")
    assert cs.label(other) is None


def test_label_of_a_repo_file_is_its_repo_path():
    assert cs.label(cs.EXAMPLE) == (
        "benchmarks/2026-under-2027/config/calibration.example.json"
    )


def test_a_script_entry_point_refuses_without_a_calibration(monkeypatch, tmp_path):
    """Through a real call site: the S3 runner without --calibration or env."""
    import run_continuous_planner as rcp

    monkeypatch.delenv(cs.ENV_VAR, raising=False)
    with pytest.raises(SystemExit, match="no calibration file given"):
        rcp.main(["--bundle", "b.csv", "--out", str(tmp_path / "o")])
