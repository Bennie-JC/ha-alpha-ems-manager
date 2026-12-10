"""The committed price-scenario aggregates (results/price-scenarios, see PRICE_SCENARIOS.md)."""

from __future__ import annotations

import json
import math
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1] / "results" / "price-scenarios"
SCENARIOS = ("A", "B", "C", "D", "E")
WEARS = ("0.01", "0.07")
FILES = {"summary.json", "summary.md", "timings.json"}
STRATEGIES = {
    "no_battery",
    "self_consumption",
    "ems_lp",
    "ems_lp_pessimistic",
    "perfect_foresight_lp",
}
# Scenario C makes the perfect-foresight LP unbounded (see PRICE_SCENARIOS.md): its runs omit that strategy.
NO_PF = {"C"}
ENTITY_ID = re.compile(
    r"\b(?:sensor|binary_sensor|switch|number|select|climate|input_[a-z]+)\.[a-z0-9_]+\b"
)
ABS_PATH = re.compile(r"(?<![\w.:])/(?:workspace|home|root|tmp|usr|var|opt|Users|mnt)/")
CASES = [(s, w) for s in SCENARIOS for w in WEARS]


def _dir(scenario: str, wear: str) -> Path:
    return ROOT / scenario / f"deg{wear}"


def _numbers(value):
    if isinstance(value, dict):
        for v in value.values():
            yield from _numbers(v)
    elif isinstance(value, list):
        for v in value:
            yield from _numbers(v)
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        yield value


def test_ten_run_directories():
    found = {(p.parent.name, p.name) for p in ROOT.glob("*/deg*") if p.is_dir()}
    assert found == {(s, f"deg{w}") for s, w in CASES}


@pytest.mark.parametrize(("scenario", "wear"), CASES)
def test_run_directory_holds_exactly_the_three_files(scenario, wear):
    assert {p.name for p in _dir(scenario, wear).iterdir()} == FILES


@pytest.mark.parametrize(("scenario", "wear"), CASES)
def test_summary_content(scenario, wear):
    s = json.loads((_dir(scenario, wear) / "summary.json").read_text())
    expected = (
        STRATEGIES - {"perfect_foresight_lp"} if scenario in NO_PF else STRATEGIES
    )
    assert set(s["strategies"]) == expected
    assert s["calibration"] == "none/example"
    assert s["external_files_sha256"] == "none"
    assert s["price_scenario"] == scenario
    assert s["battery"]["degradation_eur_kwh"] == float(wear)
    for name, entry in s["strategies"].items():
        assert all(math.isfinite(x) for x in _numbers(entry)), name
    for name in ("ems_lp", "perfect_foresight_lp"):
        if name in s["strategies"]:
            assert s["strategies"][name]["bound_label"] == "near-upper-bound"


def test_same_period_in_all_runs():
    periods = {
        tuple(json.loads((_dir(s, w) / "summary.json").read_text())["period"])
        for s, w in CASES
    }
    assert (
        len(periods) == 1
    )  # no --window was used: the full year, identical everywhere


@pytest.mark.parametrize(("scenario", "wear"), CASES)
def test_no_entity_ids_or_absolute_paths(scenario, wear):
    for name in FILES:
        text = (_dir(scenario, wear) / name).read_text()
        assert not ENTITY_ID.search(text), name
        assert not ABS_PATH.search(text), name
