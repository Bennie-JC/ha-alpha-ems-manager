"""Privacy guard for outage code, tests, fixtures and docs (public repo).

Fails when a tracked outage file contains an example entity id that is not
on the explicit synthetic allow-list, an address-like string, or when a
private-run output file is tracked in git.
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
THIS_FILE = Path(__file__).resolve()

_DOMAINS = (
    "sensor|binary_sensor|switch|light|climate|input_boolean|input_number|"
    "input_select|input_text|input_datetime|number|select|lock|cover|fan|"
    "button|automation|script|scene|device_tracker|person|zone|sun|weather|"
    "update|water_heater|vacuum|media_player|camera|alarm_control_panel|"
    "counter|timer"
)
# ``(?!\.)`` after the object id skips dotted module paths and file names.
ENTITY_ID = re.compile(rf"\b(?:{_DOMAINS})\.([a-z0-9_]+)\b(?!\.[a-z])")

# Allow-list: object ids that start with one of these are synthetic.
SYNTHETIC_PREFIXES = ("example_", "fixture_", "test_", "device_", "synthetic_")
# Generic exact ids used by existing tests (no location or household info).
SYNTHETIC_EXACT = frozenset(
    {
        "boiler",
        "ev",
        "kitchen_heater",
        "ups",
        "ups_outlet_1",
        "v1",
        "v2",
        "example",
    }
)
# Service names (``switch.turn_off``) are not entity ids.
SERVICE_NAMES = frozenset(
    {"turn_on", "turn_off", "toggle", "set_value", "set_temperature", "press"}
)

# Obvious placeholder postcodes (no real location).
PLACEHOLDER_POSTCODES = frozenset({"1234AB", "1234CD"})

ADDRESS_PATTERNS = (
    re.compile(r"\b[1-9]\d{3}\s?[A-Z]{2}\b"),  # Dutch postcode
    re.compile(
        r"\b[A-Z][a-z]+(?:straat|laan|weg|plein|singel|gracht|kade|steeg)"
        r"\s+\d+[a-zA-Z]?\b"
    ),
    re.compile(r"\b\d+\s+[A-Z][a-z]+\s+(?:Street|Road|Avenue|Lane|Drive)\b"),
)

PRIVATE_OUTPUT_NAME = re.compile(
    r"(private[-_]?run[-_]?(out|output|result|report)|\.private-out)", re.I
)
TEXT_SUFFIXES = {".py", ".json", ".md", ".yaml", ".yml", ".csv", ".txt"}


def _tracked() -> list[str]:
    out = subprocess.check_output(["git", "ls-files"], cwd=ROOT, text=True)
    return [f for f in out.splitlines() if f]


# Handbook pages about outage management whose names do not contain "outage".
EXTRA_PAGES = ("docs/en/emergency-power.md", "docs/nl/emergency-power.md")
# Questions about the installation hardware belong in the private report only.
FORBIDDEN_TERMS = re.compile(r"manufacturer|firmware|serial number|fabrikant", re.I)


def forbidden_terms(text: str) -> list[str]:
    return sorted({m.group(0).lower() for m in FORBIDDEN_TERMS.finditer(text)})


def _in_scope(path: str) -> bool:
    low = path.lower()
    if path in EXTRA_PAGES:
        return True
    if Path(path).suffix not in TEXT_SUFFIXES:
        return False
    if (ROOT / path).resolve() == THIS_FILE:
        return False
    return "outage" in low


def scan_text(text: str) -> list[str]:
    """Return findings (never echoing more than the offending token)."""
    found: list[str] = []
    for m in ENTITY_ID.finditer(text):
        obj = m.group(1)
        if obj in SERVICE_NAMES or obj in SYNTHETIC_EXACT:
            continue
        if obj.startswith(SYNTHETIC_PREFIXES):
            continue
        found.append(f"entity id {m.group(0)}")
    for pat in ADDRESS_PATTERNS:
        for m in pat.finditer(text):
            if m.group(0).replace(" ", "") in PLACEHOLDER_POSTCODES:
                continue
            found.append(f"address-like {m.group(0)}")
    return found


def scan_file(path: Path) -> list[str]:
    return scan_text(path.read_text(errors="ignore"))


def _scoped_files() -> list[str]:
    return [p for p in _tracked() if _in_scope(p)]


def test_scope_is_not_empty() -> None:
    files = _scoped_files()
    assert any(f.startswith("custom_components/") for f in files)
    assert any(f.startswith("tests/ems/outage/") for f in files)
    assert any("fixtures" in f for f in files)


def test_no_unlisted_entity_ids_or_addresses_in_tracked_outage_files() -> None:
    problems = {}
    for rel in _scoped_files():
        hits = scan_file(ROOT / rel)
        if hits:
            problems[rel] = sorted(set(hits))
    assert not problems, f"non-synthetic content: {problems}"


def test_extra_pages_are_in_scope_and_free_of_forbidden_terms() -> None:
    files = _scoped_files()
    for rel in EXTRA_PAGES:
        assert rel in files
        assert forbidden_terms((ROOT / rel).read_text()) == []


@pytest.mark.parametrize(
    "text",
    ["Ask the Manufacturer", "firmware version", "Serial Number", "de fabrikant"],
)
def test_forbidden_terms_are_flagged(text: str) -> None:
    assert forbidden_terms(text)


def test_no_private_run_output_files_are_tracked() -> None:
    bad = [f for f in _tracked() if PRIVATE_OUTPUT_NAME.search(Path(f).name)]
    assert not bad, f"private-run output files in git tree: {bad}"


def test_allow_list_is_small_and_explicit() -> None:
    assert len(SYNTHETIC_PREFIXES) <= 6
    assert len(SYNTHETIC_EXACT) <= 10


@pytest.mark.parametrize(
    "text",
    [
        "sensor.casa_bellavista_pv_power",
        "switch.woonkamer_stopcontact",
        '{"entity": "binary_sensor.mains_grid_ok"}',
        "Keizersgracht 123",
        "Home at 5611 KX",
        "12 Main Street",
    ],
)
def test_scanner_flags_injected_non_synthetic_content(text: str) -> None:
    assert scan_text(text)


@pytest.mark.parametrize(
    "text",
    [
        "sensor.example_battery switch.device_a_power",
        "switch.turn_off light.turn_on number.set_value",
        "sensor.fixture_house_load sensor.test_a",
    ],
)
def test_scanner_accepts_synthetic_content(text: str) -> None:
    assert scan_text(text) == []


def test_injected_file_in_tmp_dir_is_reported(tmp_path: Path) -> None:
    clean = tmp_path / "clean.md"
    clean.write_text("uses sensor.example_soc and switch.turn_off\n")
    dirty = tmp_path / "dirty.md"
    dirty.write_text("uses sensor.real_house_meter\n")
    assert scan_file(clean) == []
    assert scan_file(dirty) == ["entity id sensor.real_house_meter"]
