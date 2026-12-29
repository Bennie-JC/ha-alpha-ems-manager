"""Guard for the fixed benchmark manifest (benchmarks/fixed-2026/manifest.json).

Schema, tariff hashes against the planner commits (read through git, never the
live files), baselines and a privacy checker with in-suite mutation tests.
"""

from __future__ import annotations

import copy
import hashlib
import json
import re
import subprocess
from collections.abc import Callable
from pathlib import Path

import pytest

from tests.test_repo_privacy_guard import PRIVATE_INPUT_MARKER, RESULT_KEYS

ROOT = Path(__file__).resolve().parent.parent
MANIFEST_PATH = ROOT / "benchmarks" / "fixed-2026" / "manifest.json"
HEX64 = re.compile(r"^[0-9a-f]{64}$")
HEX40 = re.compile(r"^[0-9a-f]{40}$")
VERSIONS = ("beta.113", "beta.117")
# copied from the calibration field list of the benchmark derivation script;
# keep in sync
CALIBRATION_FIELDS = (
    "capacity_kwh",
    "max_charge_kw",
    "max_discharge_kw",
    "grid_limit_kw",
    "reserve_frac",
    "floor_frac",
    "wear_eur_per_dc_kwh",
    "flex",
)
REQUIRED_KEYS = (
    "manifest_version",
    "comparability_rule",
    "period",
    "regime",
    "inputs",
    "tariff_set",
    "parameters",
    "harness",
    "tool_versions",
    "baselines",
    "notes",
)
INPUT_KEYS = {"role", "file_name", "sha256"}
BASELINE_IDS = (
    "s0",
    "s1",
    "s2",
    "planner",
    "s5_profile",
    "s5_h24",
    "s5_m002",
    "s5_m005",
    "s5_zero",
    "s5_sigma0",
    "j_causal",
    "j_perfect",
    "r_perfect",
)
BASELINE_FIELDS = ("net_eur_per_year", "cycles", "wear_eur")
CALIBRATION_HASH = "8c4bfd5ce848093312ab8d160f1b4b833f97b59cf962027e0419815c057e37cd"
EXPECTED_TARIFFS = {
    "beta.113": (
        "79cf2ef2c0fb174cd135291f45f1716f094a6711",
        "44c7beaabea48d2042adcc61f897571e22cefe002d1cce7aa6ba7f05ac2048db",
        "5471786acb6e0be6d5576deaad62afb36c6970ef7429e8b5c4fa3b865fa8f03c",
    ),
    "beta.117": (
        "da4ee1e3d7495c376f209ef6b5417e5caedf91ef",
        "96f9ef08cd2098e850695caa6552bb635c329e506deedd1b9ce608722232193e",
        "5a90695060ce8a677c24665333712c2164810636925b7173dad41516f8941ef3",
    ),
}


def load_manifest() -> dict:
    return json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))


# ---------------------------------------------------------------- privacy


def _walk(node):
    if isinstance(node, dict):
        for key, value in node.items():
            yield "key", key
            yield from _walk(value)
    elif isinstance(node, list):
        for value in node:
            yield from _walk(value)
    elif isinstance(node, str):
        yield "value", node


def private_violations(manifest_text: str) -> list[str]:
    """Private markers found in the manifest text (empty when clean)."""
    found = []
    if PRIVATE_INPUT_MARKER in manifest_text:
        found.append(PRIVATE_INPUT_MARKER)
    found += [key for key in RESULT_KEYS if key in manifest_text]
    names = {text for _, text in _walk(json.loads(manifest_text))}
    found += [field for field in CALIBRATION_FIELDS if field in names]
    return found


def _inject(manifest: dict, token: str, as_key: bool) -> str:
    mutated = copy.deepcopy(manifest)
    if as_key:
        mutated["parameters"][token] = 1
    else:
        mutated["notes"] += f" {token}"
    return json.dumps(mutated)


def test_real_manifest_has_no_private_violations() -> None:
    assert private_violations(MANIFEST_PATH.read_text(encoding="utf-8")) == []


@pytest.mark.parametrize("field", CALIBRATION_FIELDS)
def test_each_calibration_field_is_detected_as_key_and_value(field: str) -> None:
    manifest = load_manifest()
    assert field in private_violations(_inject(manifest, field, as_key=True))
    mutated = copy.deepcopy(manifest)
    mutated["parameters"]["x"] = field
    assert field in private_violations(json.dumps(mutated))


@pytest.mark.parametrize("key", RESULT_KEYS)
def test_each_result_key_is_detected(key: str) -> None:
    assert key in private_violations(_inject(load_manifest(), key, as_key=True))
    assert key in private_violations(_inject(load_manifest(), key, as_key=False))


def test_private_input_marker_is_detected() -> None:
    token = PRIVATE_INPUT_MARKER + "xyz"
    assert PRIVATE_INPUT_MARKER in private_violations(
        _inject(load_manifest(), token, as_key=False)
    )


# ------------------------------------------------------------------ schema


def test_manifest_schema() -> None:
    manifest = load_manifest()
    for key in REQUIRED_KEYS:
        assert key in manifest, key
    assert manifest["manifest_version"] == "fixed-2026-v1"
    assert "every input sha256" in manifest["comparability_rule"]
    assert manifest["regime"] == "2026 quarters priced with the 2027 profile"
    period = manifest["period"]
    assert period["start"] == "2026-01-01T00:00"
    assert period["end"] == "2026-12-27T23:45"
    assert period["timezone"] == "Europe/Amsterdam"
    assert period["days"] == 361.00
    assert period["quarters"] == 34656
    assert manifest["tool_versions"] == {
        "python": "3.13.5",
        "numpy": "2.5.5",
        "highspy": "1.16.1",
    }
    harness = manifest["harness"]
    assert harness["commit"] == "9b60943cdfbe113eb46f870e18553412b2d67177"
    assert harness["archive_tag"] == "archive/benchmark-2026-final-20261229"
    assert HEX64.match(harness["pin_patch_sha256"])
    assert harness["pin_patch_sha256"].startswith("17e970a9")


def test_manifest_file_format_is_stable() -> None:
    text = MANIFEST_PATH.read_text(encoding="utf-8")
    assert text.endswith("\n")
    assert text == json.dumps(json.loads(text), indent=2) + "\n"


def test_inputs_have_role_unique_name_and_hash_only() -> None:
    inputs = load_manifest()["inputs"]
    assert {i["role"] for i in inputs} >= {
        "raw_bundle",
        "trimmed_bundle",
        "modelled_bundle",
        "joint_bundle",
        "mapping",
        "calibration",
    }
    assert len({i["role"] for i in inputs}) == len(inputs)
    names = [i["file_name"] for i in inputs]
    assert len(set(names)) == len(names)
    for item in inputs:
        assert set(item) == INPUT_KEYS  # no path, no content
        assert "/" not in item["file_name"]
        assert HEX64.match(item["sha256"]), item["role"]
    calibration = [i for i in inputs if i["role"] == "calibration"]
    assert len(calibration) == 1
    assert calibration[0]["sha256"] == CALIBRATION_HASH


def test_tariff_set_records_source_and_both_versions() -> None:
    tariff = load_manifest()["tariff_set"]
    assert tariff["label"] == "regime 2026 quarters under 2027 profile"
    assert tariff["source"] in ("planner_ref_registry", "harness_profile")
    assert tariff["source"] == "harness_profile"
    assert tariff["note"]
    assert HEX64.match(tariff["harness_profile_file"]["sha256"])
    assert set(tariff["versions"]) == set(VERSIONS)
    for version, (commit, registry, index) in EXPECTED_TARIFFS.items():
        entry = tariff["versions"][version]
        assert entry["planner_commit"] == commit
        assert entry["registry_sha256"] == registry
        assert entry["registry_index_sha256"] == index
        assert HEX40.match(entry["planner_commit"])


def _field_ok(row: dict, name: str) -> bool:
    value = row.get(name)
    if value is None:
        return bool(row.get("missing_reason"))
    return isinstance(value, int | float)


def check_baseline_rows(rows: list[dict]) -> list[str]:
    """Schema problems of one version's baseline rows."""
    problems = []
    by_id = {row.get("id"): row for row in rows}
    for row_id in BASELINE_IDS:
        row = by_id.get(row_id)
        if row is None:
            problems.append(f"{row_id}: missing")
            continue
        expected = "reproduced" if row_id == "planner" else "research report"
        if row.get("source") != expected:
            problems.append(f"{row_id}: source {row.get('source')!r}")
        for name in BASELINE_FIELDS:
            if not _field_ok(row, name):
                problems.append(f"{row_id}: {name} null without missing_reason")
    return problems


def test_baselines_exist_for_both_versions_with_sources() -> None:
    baselines = load_manifest()["baselines"]
    for version in VERSIONS:
        rows = baselines[version]
        assert check_baseline_rows(rows) == [], version
        assert [r["id"] for r in rows] == list(BASELINE_IDS)
        planner = next(r for r in rows if r["id"] == "planner")
        assert planner["net_eur_per_year"] == 837.2302
        assert planner["cycles"] == 158.2
        assert planner["wear_eur"] == 154.27
        assert planner["source"] == "reproduced"
        assert all(r["source"] == "research report" for r in rows if r is not planner)


def test_planner_difference_117_minus_113_is_zero() -> None:
    baselines = load_manifest()["baselines"]

    def net(version: str) -> float:
        rows = baselines[version]
        return next(r for r in rows if r["id"] == "planner")["net_eur_per_year"]

    assert round(net("beta.117") - net("beta.113"), 4) == 0
    assert baselines["difference_117_minus_113"]["planner_net_eur_per_year"] == 0.0
    assert baselines["beta.113"] == baselines["beta.117"]


def test_schema_accepts_null_only_together_with_missing_reason() -> None:
    rows = copy.deepcopy(load_manifest()["baselines"]["beta.113"])
    rows[0]["cycles"] = None
    assert check_baseline_rows(rows) == ["s0: cycles null without missing_reason"]
    rows[0]["missing_reason"] = "not reported in research report"
    assert check_baseline_rows(rows) == []


def test_schema_rejects_wrong_source_and_missing_row() -> None:
    rows = copy.deepcopy(load_manifest()["baselines"]["beta.113"])
    rows[3]["source"] = "research report"  # planner must be reproduced
    rows[1]["source"] = "reproduced"  # others must be research report
    del rows[-1]
    problems = check_baseline_rows(rows)
    assert "planner: source 'research report'" in problems
    assert "s1: source 'reproduced'" in problems
    assert "r_perfect: missing" in problems


def test_notes_state_reconstructed_mapping_difference() -> None:
    manifest = load_manifest()
    notes = manifest["notes"]
    for fragment in ("760e4f27", "a2a5e180", "fa3057e0", "abdcd4bb", "9a865bac"):
        assert fragment in notes
    assert "self-reconstructed" in notes
    assert "not of a bundle" in notes
    inputs = {i["role"]: i["sha256"] for i in manifest["inputs"]}
    assert inputs["raw_bundle"].startswith("fa3057e0")
    assert inputs["modelled_bundle"].startswith("abdcd4bb")
    assert inputs["mapping"].startswith("9a865bac")
    rerun = manifest["rerun"]
    assert rerun["reconstructed_mapping_raw_bundle_sha256"].startswith("760e4f27")
    assert rerun["reconstructed_mapping_modelled_bundle_sha256"].startswith("a2a5e180")


# ----------------------------------------------------- tariff blobs via git


def git_blob_reader(ref: str) -> bytes:
    """Bytes of ``<commit>:<path>`` straight from the git object store."""
    return subprocess.run(
        ["git", "cat-file", "blob", ref], cwd=ROOT, check=True, capture_output=True
    ).stdout


def tariff_mismatches(manifest: dict, reader: Callable[[str], bytes]) -> list[str]:
    """Recorded hashes that differ from the blobs at each planner commit."""
    tariff = manifest["tariff_set"]
    bad = []
    for version, entry in tariff["versions"].items():
        for path_key, hash_key in (
            ("registry_path", "registry_sha256"),
            ("registry_index_path", "registry_index_sha256"),
        ):
            ref = f"{entry['planner_commit']}:{tariff[path_key]}"
            actual = hashlib.sha256(reader(ref)).hexdigest()
            if actual != entry[hash_key]:
                bad.append(f"{version} {hash_key}")
    return bad


def _commit_present(commit: str) -> bool:
    result = subprocess.run(
        ["git", "cat-file", "-e", f"{commit}^{{commit}}"], cwd=ROOT, capture_output=True
    )
    return result.returncode == 0


@pytest.mark.parametrize("version", VERSIONS)
def test_tariff_hashes_match_blobs_at_the_planner_commit(version: str) -> None:
    manifest = load_manifest()
    commit = manifest["tariff_set"]["versions"][version]["planner_commit"]
    if not _commit_present(commit):
        pytest.skip(f"planner commit {commit} is absent (shallow clone)")
    single = copy.deepcopy(manifest)
    single["tariff_set"]["versions"] = {
        version: manifest["tariff_set"]["versions"][version]
    }
    assert tariff_mismatches(single, git_blob_reader) == []


def test_tariff_check_reads_only_commit_blobs_and_fails_on_a_wrong_hash() -> None:
    manifest = load_manifest()
    refs: list[str] = []

    def fake_reader(ref: str) -> bytes:
        refs.append(ref)
        return b"not the recorded bytes"

    mismatches = tariff_mismatches(manifest, fake_reader)
    assert len(mismatches) == 4  # 2 versions x (registry, index)
    assert len(refs) == 4
    for ref in refs:
        commit, _, path = ref.partition(":")
        assert HEX40.match(commit)
        assert path.startswith("custom_components/")  # a blob ref, not a live path


def test_tariff_check_passes_for_matching_fake_blobs() -> None:
    manifest = load_manifest()
    for entry in manifest["tariff_set"]["versions"].values():
        for key in ("registry_sha256", "registry_index_sha256"):
            entry[key] = hashlib.sha256(key.encode()).hexdigest()

    def reader(ref: str) -> bytes:
        path = ref.partition(":")[2]
        return (
            b"registry_sha256"
            if path.endswith("registry.json")
            else (b"registry_index_sha256")
        )

    assert tariff_mismatches(manifest, reader) == []
