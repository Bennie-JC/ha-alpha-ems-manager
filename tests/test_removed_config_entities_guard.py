"""Guard: the removed duplicate CONFIG entities must not come back (#5304).

Scans only ``custom_components/`` and ``docs/dashboards/``. The docs and the release
notes are left out on purpose because they must name the removed ids. The registry
cleanup module names them by necessity and is the one allowed exception.
"""

from __future__ import annotations

import re
from pathlib import Path

from custom_components.alpha_ems_manager.const import PLATFORMS

ROOT = Path(__file__).resolve().parent.parent
COMPONENT = ROOT / "custom_components" / "alpha_ems_manager"
ALLOWED = {COMPONENT / "entity_cleanup.py"}

FORBIDDEN = {
    "central climate switch entity id": r"switch\.alpha_ems_automatic_climate_control",
    "room switch entity id": r"switch\.alpha_ems_[a-z0-9_{}<>]*_auto_control",
    "departure time entity id": r"time\.alpha_ems_ev_departure_time",
    "climate_auto unique id": r"""(?:_|["'])climate_auto["']""",
    "room_auto unique id prefix": r"""["']room_auto_|_room_auto_""",
    "departure unique id": r"\}_ev_departure_time|_ev_departure_time[\"']",
}


def _files() -> list[Path]:
    found = []
    for base in (COMPONENT, ROOT / "docs" / "dashboards"):
        for path in base.rglob("*"):
            if (
                path.is_file()
                and path.suffix in {".py", ".json", ".yaml", ".yml"}
                and path not in ALLOWED
                and "__pycache__" not in path.parts
            ):
                found.append(path)
    return found


def test_no_removed_entity_id_or_unique_id_is_referenced() -> None:
    assert _files(), "the scan found no files"
    hits = []
    for path in _files():
        text = path.read_text(encoding="utf-8")
        for label, pattern in FORBIDDEN.items():
            if re.search(pattern, text):
                hits.append(f"{path.relative_to(ROOT)}: {label}")
    assert hits == []


def test_guard_patterns_catch_the_removed_ids() -> None:
    """The patterns really match the strings they guard against."""
    samples = {
        "central climate switch entity id": (
            "switch.alpha_ems_automatic_climate_control"
        ),
        "room switch entity id": "switch.alpha_ems_living_auto_control",
        "departure time entity id": "time.alpha_ems_ev_departure_time",
        "climate_auto unique id": 'f"{entry_id}_climate_auto"',
        "room_auto unique id prefix": 'ROOM = "room_auto_"',
        "departure unique id": 'f"{entry_id}_ev_departure_time"',
    }
    assert set(samples) == set(FORBIDDEN)
    for label, sample in samples.items():
        assert re.search(FORBIDDEN[label], sample), label
    # The option key and the options step keep matching nothing.
    for ok in ('"ev_departure_time"', '"climate_automation"', "climate_central_on"):
        assert not any(re.search(p, ok) for p in FORBIDDEN.values()), ok


def test_no_config_category_entity_and_no_time_platform_in_the_component() -> None:
    assert "time" not in PLATFORMS
    assert not (COMPONENT / "time.py").exists()
    for path in COMPONENT.rglob("*.py"):
        assert "EntityCategory.CONFIG" not in path.read_text(encoding="utf-8"), path
