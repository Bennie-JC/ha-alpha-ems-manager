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

Optional explanations: ``--explain <file>`` takes a JSON object mapping an
entity id to a reason category (optionally ``"category: free note"``). The
allowed categories are ``REASON_CATEGORIES``; any other category makes the
tool exit 2. Explained entries are listed with their reason. ``--strict``
exits 1 while any dashboard entity is missing, malformed or invalid, or any
unknown/unavailable entity has no explanation, and 0 otherwise. Without
``--strict`` the exit code is unchanged.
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
# Reason categories an explain file may use for unknown/unavailable entities.
REASON_CATEGORIES = (
    "disabled_by_default",
    "optional_integration",
    "not_yet_published",
)
EXPLAINABLE = BAD_STATES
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


def load_explanations(path: Path) -> dict[str, str]:
    """Read an explain file; raise ValueError on a bad shape or category."""
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("explain file must be a JSON object")
    explanations: dict[str, str] = {}
    for entity, reason in data.items():
        if not isinstance(reason, str):
            raise ValueError("explain reason must be a string")
        if reason.split(":", 1)[0].strip() not in REASON_CATEGORIES:
            raise ValueError("unknown reason category")
        explanations[entity] = reason.strip()
    return explanations


def classify(
    report: dict[str, list[str]], explanations: dict[str, str]
) -> tuple[dict[str, dict[str, str]], dict[str, list[str]]]:
    """Split reported entries into explained (with reason) and unexplained."""
    explained: dict[str, dict[str, str]] = {}
    unexplained: dict[str, list[str]] = {}
    for problem, ids in report.items():
        for entity in ids:
            if entity in explanations:
                explained.setdefault(problem, {})[entity] = explanations[entity]
            else:
                unexplained.setdefault(problem, []).append(entity)
    return explained, unexplained


def strict_failed(
    report: dict[str, list[str]], unexplained: dict[str, list[str]]
) -> bool:
    """Strict fails on anything not explainable, or an unexplained unknown."""
    if any(ids for problem, ids in report.items() if problem not in EXPLAINABLE):
        return True
    return any(unexplained.get(problem) for problem in EXPLAINABLE)


def format_report(
    report: dict[str, list[str]],
    total: int,
    explained: dict[str, dict[str, str]] | None = None,
) -> str:
    failing = {e for ids in report.values() for e in ids}
    lines = [f"dashboard entities checked: {total}", f"failing: {len(failing)}"]
    for problem, ids in report.items():
        if ids:
            lines.append(f"{problem} ({len(ids)}):")
            reasons = (explained or {}).get(problem, {})
            lines.extend(
                f"  {e} [{reasons[e]}]" if e in reasons else f"  {e}" for e in ids
            )
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--export", required=True, type=Path)
    parser.add_argument("--dashboard", required=True, type=Path)
    parser.add_argument("--explain", type=Path, default=None)
    parser.add_argument("--strict", action="store_true")
    args = parser.parse_args(argv)
    try:
        export = json.loads(args.export.read_text(encoding="utf-8"))
        dashboard = load_dashboard(args.dashboard)
        if not isinstance(export, dict):
            raise ValueError("export must be a JSON object")
        explanations = load_explanations(args.explain) if args.explain else {}
    except Exception as err:
        print(f"cannot read input: {type(err).__name__}", file=sys.stderr)
        return 2
    report = check(dashboard, export)
    explained, unexplained = classify(report, explanations)
    print(format_report(report, len(collect_entities(dashboard)), explained))
    if args.strict:
        return 1 if strict_failed(report, unexplained) else 0
    return 1 if any(report.values()) else 0


if __name__ == "__main__":
    sys.exit(main())
