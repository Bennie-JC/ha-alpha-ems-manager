"""The release readiness document names only diagnostics keys that exist."""

from __future__ import annotations

import ast
import json
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = ROOT / "custom_components" / "alpha_ems_manager"
DOC = ROOT / "docs" / "ems-ng" / "RELEASE_READINESS.md"
README = ROOT / "docs" / "ems-ng" / "README.md"
SOURCES = (
    "diagnostics.py",
    "ems/insight/report.py",
    "ems/insight/ledger.py",
    "ems/planner/timing.py",
)
BLOCK_RE = re.compile(r"^```diagnostics-keys\n(.*?)^```", re.S | re.M)


def _literals() -> set[str]:
    found: set[str] = set()
    for rel in SOURCES:
        tree = ast.parse((PACKAGE / rel).read_text(encoding="utf-8"))
        found |= {
            n.value
            for n in ast.walk(tree)
            if isinstance(n, ast.Constant) and isinstance(n.value, str)
        }
    return found


def _keys(text: str) -> list[str]:
    match = BLOCK_RE.search(text)
    assert match, "the document has no diagnostics-keys block"
    keys = [line.strip() for line in match.group(1).splitlines() if line.strip()]
    assert keys, "the diagnostics-keys block is empty"
    return keys


def _missing(text: str) -> list[str]:
    literals = _literals()
    return [key for key in _keys(text) if key not in literals]


def test_every_documented_key_exists_in_the_code():
    assert _missing(DOC.read_text(encoding="utf-8")) == []


def test_a_renamed_key_is_detected():
    text = DOC.read_text(encoding="utf-8")
    mutated = text.replace("\nweekly_ledger\n", "\nweekly_ledger_renamed\n", 1)
    assert mutated != text
    assert _missing(mutated) == ["weekly_ledger_renamed"]


def test_the_document_states_the_rules_and_eleven_gates():
    text = DOC.read_text(encoding="utf-8")
    assert len(re.findall(r"^### (?:[1-9]|1[01])\. ", text, re.M)) == 11
    assert text.count("- Result: pass / fail") == 11
    assert "default stays the legacy DP" in text
    assert "director's" in text
    assert "No live timings, ledger figures or installation" in text
    assert "2000 ms" in text and "proposal" in text
    assert "10 s" in text


@pytest.mark.parametrize("name", ["RELEASE_READINESS.md"])
def test_the_readme_links_the_document(name: str):
    assert name in README.read_text(encoding="utf-8")


VALIDATION_DOC = ROOT / "docs" / "ems-ng" / "RELEASE_VALIDATION_BETA63.md"
REPLAY_CMD = "python -m twin.replay_private_run"
PLAUSIBILITY_CMD = "python scripts/check_expectation_plausibility.py"
CITED_PATHS = (
    "experiments/twin/twin/replay_private_run.py",
    "scripts/check_expectation_plausibility.py",
)


def test_the_validation_document_names_both_commands_and_existing_paths():
    text = VALIDATION_DOC.read_text(encoding="utf-8")
    assert REPLAY_CMD in text
    assert PLAUSIBILITY_CMD in text
    for rel in CITED_PATHS:
        assert rel in text
        assert (ROOT / rel).is_file(), rel
    assert text.count("- Result: pass / fail") == 2
    assert text.count("- Date:") == 2


KEY = "tolerate_role_gaps"
ROLLBACK = (
    "Switch it off again when the load double-count check deviates after 3 valid days."
)
NOTES_122 = ROOT / "docs" / "ems-ng" / "RELEASE_NOTES_1.0.0-beta.122.md"
CONST = PACKAGE / "const.py"


def test_the_tolerance_option_key_is_the_code_key_and_defaults_to_false():
    const = CONST.read_text(encoding="utf-8")
    assert f'CONF_TOLERATE_ROLE_GAPS: Final = "{KEY}"' in const
    assert "DEFAULT_TOLERATE_ROLE_GAPS: Final = False" in const


@pytest.mark.parametrize(
    "path",
    [
        ROOT / "docs" / "en" / "configuration.md",
        NOTES_122,
    ],
)
def test_the_rollback_sentence_sits_with_the_key(path):
    text = path.read_text(encoding="utf-8")
    assert KEY in text
    assert ROLLBACK in text


def test_the_dutch_configuration_page_names_the_key_and_the_rollback():
    text = (ROOT / "docs" / "nl" / "configuration.md").read_text(encoding="utf-8")
    assert KEY in text
    assert ROLLBACK in text


def test_the_122_notes_have_the_install_step_and_no_placeholders():
    text = NOTES_122.read_text(encoding="utf-8")
    assert "Switch it ON at install of 1.0.0-beta.122" in text
    assert "hands the coordinator the option key" in text
    assert "freezes the default of every field" in text
    assert not re.search(r"<[A-Za-z]+>|TODO-", text)
    changelog = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    unreleased = changelog.split("## [1.0.0-beta.121]")[0]
    assert not re.search(r"<[A-Za-z]+>|TODO-", unreleased)


def _gate9(text: str) -> str:
    return text.split("### 9. Sensor values")[1].split("### 10.")[0]


def test_gate_9_documents_the_agreed_unknown_reasons():
    from custom_components.alpha_ems_manager.data_provider.reasons import (
        REASON_NOT_CONNECTED,
        REASON_TOO_FEW_SAMPLES,
    )

    gate = " ".join(_gate9(DOC.read_text(encoding="utf-8")).split())
    assert "Expected unknown values" in gate
    assert f"`{REASON_TOO_FEW_SAMPLES}`" in gate
    assert f"`{REASON_NOT_CONNECTED}`" in gate
    assert "Any other unknown, or an unknown without a reason, still fails" in gate
    source = (PACKAGE / "sensor_provider.py").read_text(encoding="utf-8")
    for key in (
        "forecast_reliability",
        "ev_charge_plan",
        "ev_expected_soc_at_departure",
        "ev_expected_cost",
        "expected_ev_need",
    ):
        assert f"`{key}`" in gate
        assert f'"{key}"' in source


def test_the_log_check_section_keeps_a_repeating_warning_out_of_the_count():
    text = " ".join(DOC.read_text(encoding="utf-8").split())
    assert "## Log check" in text
    assert "while the fallback source works, and that does not keep repeating" in text
    assert "is not a new warning" in text


FULL_RELEASE_RE = re.compile(
    r"full release \(Latest\)|prerelease`? ?(set to )?false", re.I
)
SUFFIX_RE = re.compile(r"-(alpha|beta|rc)\.\d+")


def _full_release_findings(
    version: str, changelog: str, notes: str | None
) -> list[str]:
    """Return the places where a suffixed version is called a full release."""
    if not SUFFIX_RE.search(version):
        return []
    found: list[str] = []
    head = f"## [{version}]"
    start = changelog.find(head)
    if start >= 0:
        end = changelog.find("\n## [", start + len(head))
        section = changelog[start : end if end >= 0 else len(changelog)]
        found += [f"CHANGELOG: {m.group(0)}" for m in FULL_RELEASE_RE.finditer(section)]
    if notes is not None:
        found += [f"notes: {m.group(0)}" for m in FULL_RELEASE_RE.finditer(notes)]
    return found


def test_the_current_suffixed_version_is_never_described_as_a_full_release():
    manifest = json.loads((PACKAGE / "manifest.json").read_text(encoding="utf-8"))
    version = manifest["version"]
    changelog = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    notes_path = ROOT / "docs" / "ems-ng" / f"RELEASE_NOTES_{version}.md"
    notes = notes_path.read_text(encoding="utf-8") if notes_path.exists() else None
    assert _full_release_findings(version, changelog, notes) == []


def test_the_full_release_guard_flags_the_old_sentence():
    old = (
        "## [1.0.0-beta.200]\n\nPublish as a full release (Latest) with "
        "`prerelease` false.\n\n## [1.0.0-beta.199]\n"
    )
    assert _full_release_findings("1.0.0-beta.200", old, None)
    assert _full_release_findings("1.0.0-beta.200", "", "is `prerelease` set to false")
    assert not _full_release_findings("1.0.0", old, old)
    # Only the named version's section is read, not older history.
    older = (
        "## [1.0.0-beta.200]\n\nok\n\n## [1.0.0-beta.199]\n\nfull release (Latest)\n"
    )
    assert not _full_release_findings("1.0.0-beta.200", older, None)
