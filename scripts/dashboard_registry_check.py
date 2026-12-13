#!/usr/bin/env python3
"""Read-only release check: dashboard entities versus a private export.

Usage::

    python scripts/dashboard_registry_check.py --export <export.json> \
        --dashboard <dashboard.yaml|json>

The export is a PRIVATE input from a real installation and must never be
committed. Its shape is::

    {"registry": [{"entity_id": "...", "unique_id": "..."}],
     "states": [{"entity_id": "...", "state": "..."}]}

The tool reports every dashboard entity that is missing from the registry,
missing from the states, or whose state is ``unavailable``, ``unknown`` or
invalid (not a string, or empty). Only counts and the failing dashboard
entity ids are printed; nothing about entities that are in the export but not
in the dashboard ever reaches the report. The tool holds no data, performs no
network access and never writes. Exit code 1 when anything is reported, 2 on
unreadable input, 0 when clean.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

# Dashboard keys that carry an entity id or recurse into more cards. A key
# missing here would hide a failure, so the list is pinned by a test.
ENTITY_KEY = "entity"
ENTITIES_KEY = "entities"
CARDS_KEY = "cards"
WALKED_KEYS = (ENTITY_KEY, ENTITIES_KEY, CARDS_KEY)

# Generic structural containers walked without being an entity carrier.
CONTAINER_KEYS = ("sections", "views", "badges", "card", "statistic")

BAD_STATES = ("unavailable", "unknown")
_ENTITY_ID_RE = re.compile(r"^[a-z0-9_]+\.[a-z0-9_]+$")


def _add_entity(value: Any, found: set[str]) -> None:
    if isinstance(value, str):
        found.add(value)
    elif isinstance(value, dict) and isinstance(value.get(ENTITY_KEY), str):
        found.add(value[ENTITY_KEY])


def collect_entities(node: Any, found: set[str] | None = None) -> set[str]:
    """Return every entity id referenced anywhere in a dashboard tree."""
    if found is None:
        found = set()
    if isinstance(node, list):
        for item in node:
            collect_entities(item, found)
    elif isinstance(node, dict):
        for key, value in node.items():
            if key == ENTITY_KEY:
                _add_entity(value, found)
            elif key == ENTITIES_KEY and isinstance(value, list):
                for item in value:
                    _add_entity(item, found)
            # Recurse into every value so nested cards, sections and
            # `statistic`-style mappings are all reached.
            collect_entities(value, found)
    return found


def load_dashboard(path: Path) -> Any:
    text = path.read_text(encoding="utf-8")
    try:
        return json.loads(text)
    except ValueError:
        import yaml  # imported lazily; only needed for YAML dashboards

        return yaml.safe_load(text)


def check(dashboard: Any, export: dict[str, Any]) -> dict[str, list[str]]:
    """Return failing dashboard entity ids grouped by problem."""
    registry = {
        r.get("entity_id") for r in export.get("registry", []) if isinstance(r, dict)
    }
    states: dict[Any, Any] = {}
    for s in export.get("states", []):
        if isinstance(s, dict):
            states[s.get("entity_id")] = s.get("state")
    report: dict[str, list[str]] = {
        "malformed_id": [],
        "missing_from_registry": [],
        "missing_from_states": [],
        "unavailable": [],
        "unknown": [],
        "invalid_state": [],
    }
    for entity in sorted(collect_entities(dashboard)):
        if not _ENTITY_ID_RE.match(entity):
            report["malformed_id"].append(entity)
            continue
        if entity not in registry:
            report["missing_from_registry"].append(entity)
        if entity not in states:
            report["missing_from_states"].append(entity)
            continue
        state = states[entity]
        if state in BAD_STATES:
            report[state].append(entity)
        elif not isinstance(state, str) or not state.strip():
            report["invalid_state"].append(entity)
    return report


def format_report(report: dict[str, list[str]], total: int) -> str:
    failing = {e for ids in report.values() for e in ids}
    lines = [f"dashboard entities checked: {total}", f"failing: {len(failing)}"]
    for problem, ids in report.items():
        if ids:
            lines.append(f"{problem} ({len(ids)}):")
            lines.extend(f"  {e}" for e in ids)
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--export", required=True, type=Path)
    parser.add_argument("--dashboard", required=True, type=Path)
    args = parser.parse_args(argv)
    try:
        export = json.loads(args.export.read_text(encoding="utf-8"))
        dashboard = load_dashboard(args.dashboard)
        if not isinstance(export, dict):
            raise ValueError("export must be a JSON object")
    except Exception as err:
        print(f"cannot read input: {type(err).__name__}", file=sys.stderr)
        return 2
    report = check(dashboard, export)
    print(format_report(report, len(collect_entities(dashboard))))
    return 1 if any(report.values()) else 0


if __name__ == "__main__":
    sys.exit(main())
