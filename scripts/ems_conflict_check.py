"""Read-only offline check: other controllers writing the EMS's entities.

Reads an exported snapshot (JSON, shape in
``tests/fixtures/conflict_snapshot/snapshot_schema.json``) from ``--snapshot``
or ``EMS_CONFLICT_SNAPSHOT``. The file must lie outside any git work tree.
It never calls Home Assistant, opens no socket and writes nothing but its
report on stdout. The report holds aggregates and the sha256 of the input;
entity and rule ids appear only with ``--show-entities``.
Exit code 0: no conflict; 1: conflicts found; 2: bad input.
"""

# ruff: noqa: E402
from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from custom_components.alpha_ems_manager.ems.discovery.conflicts import (
    AutomationTargets,
    ConflictSnapshot,
    find_conflicts,
)
from custom_components.alpha_ems_manager.ems.discovery.snapshot import (
    EntitySnap,
    StateSnap,
)


class SnapshotError(Exception):
    pass


def _inside_git_tree(path: Path) -> bool:
    directory = path.parent if path.parent.is_dir() else Path.cwd()
    try:
        result = subprocess.run(
            ["git", "-C", str(directory), "rev-parse", "--is-inside-work-tree"],
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError:
        return False
    return result.returncode == 0 and result.stdout.strip() == "true"


def _str_list(value: object, where: str) -> tuple[str, ...]:
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise SnapshotError(f"{where} must be a list of strings")
    return tuple(value)


def parse_snapshot(data: object) -> tuple[ConflictSnapshot, frozenset[str]]:
    if not isinstance(data, dict) or data.get("version") != 1:
        raise SnapshotError("unsupported snapshot: expected an object with version 1")
    autos = data.get("automations")
    if not isinstance(autos, list):
        raise SnapshotError("automations must be a list")
    rules = []
    for item in autos:
        if not isinstance(item, dict) or not isinstance(item.get("id"), str):
            raise SnapshotError("each automation needs a string id")
        kind = item.get("kind", "automation")
        if kind not in ("automation", "user"):
            raise SnapshotError("automation kind must be 'automation' or 'user'")
        rules.append(
            AutomationTargets(
                item["id"], kind, _str_list(item.get("targets", []), "targets")
            )
        )
    entities = tuple(
        EntitySnap(
            entity_id=e["entity_id"],
            platform=e.get("platform", ""),
            domain=e["entity_id"].split(".", 1)[0],
        )
        for e in data.get("entities", [])
        if isinstance(e, dict) and isinstance(e.get("entity_id"), str)
    )
    states = tuple(
        StateSnap(entity_id=s["entity_id"], state=str(s.get("state", "")))
        for s in data.get("states", [])
        if isinstance(s, dict) and isinstance(s.get("entity_id"), str)
    )
    targets = frozenset(_str_list(data.get("ems_write_targets"), "ems_write_targets"))
    return ConflictSnapshot(tuple(rules), entities, states), targets


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--snapshot", help="path to the exported snapshot (JSON)")
    parser.add_argument("--show-entities", action="store_true")
    args = parser.parse_args(argv)
    raw_path = args.snapshot or os.environ.get("EMS_CONFLICT_SNAPSHOT")
    if not raw_path:
        print("error: give --snapshot or set EMS_CONFLICT_SNAPSHOT", file=sys.stderr)
        return 2
    path = Path(raw_path).resolve()
    if _inside_git_tree(path):
        print(
            "error: the snapshot is inside a git work tree; keep private "
            "exports outside the repository",
            file=sys.stderr,
        )
        return 2
    try:
        raw = path.read_bytes()
        snapshot, targets = parse_snapshot(json.loads(raw))
    except (OSError, ValueError, SnapshotError) as err:
        print(f"error: cannot read snapshot: {type(err).__name__}", file=sys.stderr)
        if isinstance(err, SnapshotError):
            print(f"error: {err}", file=sys.stderr)
        return 2
    conflicts = find_conflicts(snapshot, targets)
    print(f"input_sha256: {hashlib.sha256(raw).hexdigest()}")
    print(f"automations: {len(snapshot.automations)}")
    print(f"ems_write_targets: {len(targets)}")
    print(f"conflicting_entities: {len(conflicts)}")
    print(
        f"multiple_writers: {sum(1 for c in conflicts if c.kind == 'multiple_writers')}"
    )
    if args.show_entities:
        for c in conflicts:
            print(f"conflict {c.entity_id} [{c.kind}]: {', '.join(c.rule_ids)}")
    return 1 if conflicts else 0


if __name__ == "__main__":
    sys.exit(main())
