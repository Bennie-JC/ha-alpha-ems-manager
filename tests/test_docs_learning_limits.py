"""Guard for docs/en/learning-limits.md: every learner row names real code."""

from __future__ import annotations

import importlib
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
PAGE = ROOT / "docs" / "en" / "learning-limits.md"
DIAGNOSTICS = ROOT / "docs" / "en" / "diagnostics.md"
PACKAGE = "custom_components.alpha_ems_manager"

LEARNERS = (
    "Battery round trip",
    "Standby loss",
    "Capacity",
    "Load bias",
    "Load components",
    "PV correction per day part",
    "Heat-pump COP",
    "Weather error",
    "Airco room model (RC)",
    "Signatures and device demand",
    "Challenger gate",
    "Learned emergency-reserve profile",
    "Price forecast",
    "Legacy day profile",
    "Error trend",
)
COLUMNS = (
    "Learner",
    "Module",
    "Constants",
    "Bound or minimum evidence",
    "Source",
    "Fallback",
    "Persistence",
)


def parse_table(text: str) -> dict[str, dict[str, str]]:
    """Return rows keyed by learner, each a column -> cell mapping."""
    rows: dict[str, dict[str, str]] = {}
    for line in text.splitlines():
        if not line.startswith("| ") or line.startswith("| ---"):
            continue
        cells = [c.strip() for c in line.strip().strip("|").split(" | ")]
        if cells[0] == "Learner":
            assert tuple(cells) == COLUMNS
            continue
        assert len(cells) == len(COLUMNS), line
        rows[cells[0]] = dict(zip(COLUMNS, cells, strict=True))
    return rows


def _ticks(cell: str) -> list[str]:
    return re.findall(r"`([^`]+)`", cell)


def _missing(row: dict[str, str]) -> list[str]:
    """Modules that do not import and constants found in none of them."""
    problems: list[str] = []
    modules = []
    for path in _ticks(row["Module"]):
        name = PACKAGE + "." + path.removesuffix(".py").replace("/", ".")
        try:
            modules.append(importlib.import_module(name))
        except ImportError:
            problems.append(f"module {path}")
    for const in _ticks(row["Constants"]):
        if not any(hasattr(m, const) for m in modules):
            problems.append(f"constant {const}")
    return problems


def test_all_learners_have_a_complete_row() -> None:
    rows = parse_table(PAGE.read_text())
    assert set(rows) == set(LEARNERS)
    for name, row in rows.items():
        for column in COLUMNS:
            assert row[column], f"{name}: empty {column}"
        assert _ticks(row["Module"]), name
        assert _ticks(row["Constants"]), name


@pytest.mark.parametrize("learner", LEARNERS)
def test_named_modules_and_constants_exist(learner: str) -> None:
    row = parse_table(PAGE.read_text())[learner]
    assert _missing(row) == []


def test_missing_module_or_constant_is_detected() -> None:
    row = {
        "Module": "`ems/forecast/pv.py`",
        "Constants": "`FACTOR_MIN`, `NO_SUCH_CONSTANT`",
    }
    assert _missing(row) == ["constant NO_SUCH_CONSTANT"]
    row = {"Module": "`ems/forecast/no_such_module.py`", "Constants": "`X`"}
    assert _missing(row) == ["module ems/forecast/no_such_module.py", "constant X"]


def test_diagnostics_links_to_the_page() -> None:
    assert "(learning-limits.md)" in DIAGNOSTICS.read_text()


SINCE_INSTALL_FIELDS = (
    "installed_version",
    "started_at",
    "quarters",
    "bias_pct",
    "mae_kwh",
    "mae_pct_of_mean",
    "status",
)


@pytest.mark.parametrize(
    "path",
    ["en/learning-limits.md", "en/diagnostics.md", "nl/diagnostics.md"],
)
def test_since_install_is_documented_in_every_page(path: str) -> None:
    from custom_components.alpha_ems_manager.ems.forecast.load_metric import (
        SINCE_INSTALL_MIN_QUARTERS,
    )

    text = (ROOT / "docs" / path).read_text()
    assert "since_install" in text
    for field in SINCE_INSTALL_FIELDS:
        assert f"`{field}`" in text, f"{path}: {field}"
    assert str(SINCE_INSTALL_MIN_QUARTERS) in text
