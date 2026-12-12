"""Guard: the DP optimizer and ``safety_buy`` are removed from the package.

Management decision D-0229: the LP with capability bounds is the only economic
decision maker. ``docs/ems-beta60/DP_REMOVAL_INVENTORY.md`` maps every path. This
test scans the package (py and json) and the public docs for the forbidden
strings below and fails while any exist, so it is ``xfail(strict=False)`` until
P-375 removes the marker.

Scope notes:

* The bare ``build_outcome`` is NOT forbidden: ``forecast_history.build_outcome``
  (used by ``forecast_recorder.py``) is not part of the DP. Only
  ``economic.build_outcome`` and the ``from .economic import (... build_outcome``
  forms match.
* The three retired sensors are matched by constant NAME only
  (``SENSOR_BATTERY_RECOMMENDATION`` and friends), never by their string values,
  which survive in the P-372 registry cleanup, translation keys and docs.
* Allow-list (exactly one entry, ``ALLOWED_LEGACY_DP_LITERAL``): the literal
  ``"legacy_dp"`` inside ``_migrate_2_2_to_2_3`` in ``__init__.py``, because the
  migration must recognise the stored value. ``docs/ems-beta60/`` is outside the
  scanned docs by design.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
PACKAGE = ROOT / "custom_components" / "alpha_ems_manager"
DOC_PATHS = (
    ROOT / "docs" / "en",
    ROOT / "docs" / "nl",
    ROOT / "docs" / "ARCHITECTURE.md",
    ROOT / "docs" / "EMS_NG_ARCHITECTURE.md",
)

#: The one allowed place: file, function and literal.
ALLOWED_LEGACY_DP_LITERAL = (
    PACKAGE / "__init__.py",
    "_migrate_2_2_to_2_3",
    '"legacy_dp"',
)

FORBIDDEN: dict[str, re.Pattern[str]] = {
    "safety_buy": re.compile(r"safety_buy"),
    "legacy_dp": re.compile(r"legacy_dp"),
    "dp_available": re.compile(r"dp_available"),
    "build_horizon": re.compile(r"build_horizon"),
    "build_physics_table": re.compile(r"build_physics_table"),
    "economic.build_outcome": re.compile(r"economic\.build_outcome"),
    "from .economic import build_outcome": re.compile(
        r"from\s+\.economic\s+import[^\n]*?(\([^)]*)?\bbuild_outcome\b", re.DOTALL
    ),
    "dp planner": re.compile(r"dp planner", re.IGNORECASE),
    "SENSOR_BATTERY_RECOMMENDATION": re.compile(r"SENSOR_BATTERY_RECOMMENDATION"),
    "SENSOR_CURRENT_CAMPAIGN": re.compile(r"SENSOR_CURRENT_CAMPAIGN"),
    "SENSOR_LAST_CAMPAIGN_RESULT": re.compile(r"SENSOR_LAST_CAMPAIGN_RESULT"),
}


def find_forbidden(text: str) -> list[str]:
    """Names of the forbidden patterns that match ``text``."""
    return [name for name, pattern in FORBIDDEN.items() if pattern.search(text)]


def _strip_allowed(path: Path, text: str) -> str:
    """Drop the one allow-listed literal from ``text`` (only in its own file)."""
    allowed_path, function, literal = ALLOWED_LEGACY_DP_LITERAL
    if path != allowed_path:
        return text
    for node in ast.walk(ast.parse(text)):
        if isinstance(node, ast.FunctionDef) and node.name == function:
            segment = ast.get_source_segment(text, node) or ""
            return text.replace(segment, segment.replace(literal, '""'))
    return text


def _scanned_files() -> list[Path]:
    files = [*PACKAGE.rglob("*.py"), *PACKAGE.rglob("*.json")]
    for entry in DOC_PATHS:
        files.extend(entry.rglob("*.md") if entry.is_dir() else [entry])
    return sorted(files)


def scan() -> list[str]:
    """``path: pattern`` for every forbidden reference that is still present."""
    hits: list[str] = []
    for path in _scanned_files():
        text = _strip_allowed(path, path.read_text(encoding="utf-8"))
        hits.extend(f"{path.relative_to(ROOT)}: {n}" for n in find_forbidden(text))
    return hits


@pytest.mark.xfail(strict=False, reason="DP removal in progress, D-0229")
def test_no_dp_or_safety_buy_references_remain() -> None:
    hits = scan()
    assert not hits, "DP references remain:\n" + "\n".join(hits)


def test_build_outcome_patterns_match_only_the_economic_one() -> None:
    assert "economic.build_outcome" in find_forbidden("x = economic.build_outcome(a)")
    block = "from .economic import (\n    EconomicOutcome,\n    build_outcome,\n)\n"
    assert "from .economic import build_outcome" in find_forbidden(block)
    one_line = "from .economic import build_outcome, solve\n"
    assert "from .economic import build_outcome" in find_forbidden(one_line)
    assert find_forbidden("from .forecast_history import build_outcome\n") == []
    assert find_forbidden("outcome = build_outcome(record)\n") == []
    other = "from .economic import (\n    EconomicOutcome,\n)\nbuild_outcome = 1\n"
    assert find_forbidden(other) == []


def test_sensor_patterns_match_constant_names_not_string_values() -> None:
    for value in ("battery_recommendation", "current_campaign", "last_campaign_result"):
        assert find_forbidden(f'    "{value}",') == []
    assert find_forbidden("SENSOR_BATTERY_RECOMMENDATION: Final = 'x'") == [
        "SENSOR_BATTERY_RECOMMENDATION"
    ]
    assert find_forbidden("SENSOR_CURRENT_CAMPAIGN") == ["SENSOR_CURRENT_CAMPAIGN"]
    assert find_forbidden("SENSOR_LAST_CAMPAIGN_RESULT") == [
        "SENSOR_LAST_CAMPAIGN_RESULT"
    ]


def test_allow_list_exempts_only_the_migration_literal() -> None:
    path, function, literal = ALLOWED_LEGACY_DP_LITERAL
    source = (
        f"def {function}(data):\n    return data == {literal}\n\n"
        f"def other():\n    return {literal}\n"
    )
    stripped = _strip_allowed(path, source)
    assert stripped.count("legacy_dp") == 1  # only the one in other() remains
    assert _strip_allowed(path.with_name("sensor.py"), source) == source
