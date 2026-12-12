"""Scan the tracked twin files for concrete installation values (neutral example values only)."""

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


def test_scan_catches_the_old_values():
    assert scan("capacity_kwh: float = 21.6")
    assert scan("floor 4.32 kWh")
    assert scan("--capacity-kwh 21.6 --power-kw 10")
    assert scan("default 5.0 kWp")
    assert not scan("soc 5.0 / 4.32 and +4.32 (100 %)")
