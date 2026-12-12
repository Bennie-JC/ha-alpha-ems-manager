"""Scan tracked twin files and the changelog for concrete installation values."""

import re
import subprocess
from pathlib import Path

TWIN = Path(__file__).resolve().parents[1]

# Excluded top-level directories, each with its reason:
#   results/ - derived output awaiting an owner decision, not regenerated
#   data/    - public price/weather CSV files
#   tests/   - fixtures (and this file, which holds the patterns)
EXCLUDED = ("results/", "data/", "tests/")

PATTERNS = [
    r"\b21\.6\b",
    r"4\.32 kWh",
    r"(?i)reference install",
    r"--capacity-kwh 21\.6",
    r"\b10(\.0)? ?kW\b",
    r"--power-kw 10\b",
    r"\b5(\.0)? ?kWp\b",
]


def _tracked_files():
    out = subprocess.run(
        ["git", "ls-files", "-z", "."], cwd=TWIN, capture_output=True, check=True
    ).stdout.decode()
    return [f for f in out.split("\0") if f and not f.startswith(EXCLUDED)]


def scan(text):
    return [p for p in PATTERNS if re.search(p, text)]


def test_scoped_files_hold_no_installation_values():
    hits = []
    for name in _tracked_files():
        try:
            text = (TWIN / name).read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        hits += [f"{name}: {p}" for p in scan(text)]
    assert not hits, hits


# Changelog-specific section: the full documented pattern, unanchored on the right so
# derived figures such as 21.61 or 21.65 are caught too.
REPO = TWIN.parents[1]
CHANGELOG_FILES = (
    "CHANGELOG.md",
    "docs/ems-ng/RELEASE_NOTES_1.0.0-beta.59.md",
)
CHANGELOG_PATTERNS = [
    r"21\.6",
    r"4\.32",
    r"\b10(\.0)? ?kW\b",
    r"\b5(\.0)? ?kWp\b",
    r"\b3\.2 kWh",
    r"\b18\.4\b",
    r"(?i)reference install",
]


def scan_changelog(text):
    return [p for p in CHANGELOG_PATTERNS if re.search(p, text)]


def test_changelog_and_release_notes_hold_no_installation_values():
    hits = []
    for name in CHANGELOG_FILES:
        path = REPO / name
        if not path.exists():
            continue
        text = path.read_text(encoding="utf-8")
        hits += [f"{name}: {p}" for p in scan_changelog(text)]
    assert not hits, hits


def test_changelog_scan_catches_the_old_values():
    assert scan_changelog("a 21.6 kWh pack")
    assert scan_changelog("published 21.61 kWh")
    assert scan_changelog("`21.6 - 3.2 = 18.4`")
    assert scan_changelog("on the reference installation")
    assert scan_changelog("a 10 kW connection")
    assert not scan_changelog("a 10.0 kWh pack and a 2.0 kWh floor at 5.0 kW")


def test_scan_catches_the_old_values():
    assert scan("capacity_kwh: float = 21.6")
    assert scan("floor 4.32 kWh")
    assert scan("--capacity-kwh 21.6 --power-kw 10")
    assert scan("default 5.0 kWp")
    assert not scan("soc 5.0 / 4.32 and +4.32 (100 %)")
