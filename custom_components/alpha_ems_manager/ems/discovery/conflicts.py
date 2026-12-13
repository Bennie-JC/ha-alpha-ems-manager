"""Offline conflict check: other controllers that write the EMS's entities.

Pure and static: it works on an exported snapshot, so there are no context ids
and the live classification in ``ems.execution.external_writes`` is not used;
only its ``WriterKind`` vocabulary is reused.
"""

from __future__ import annotations

from dataclasses import dataclass

from ..execution.external_writes import WriterKind
from .snapshot import EntitySnap, StateSnap


@dataclass(frozen=True)
class AutomationTargets:
    """One exported automation or script and the entity ids it writes."""

    rule_id: str
    kind: WriterKind = "automation"
    targets: tuple[str, ...] = ()


@dataclass(frozen=True)
class ConflictSnapshot:
    automations: tuple[AutomationTargets, ...] = ()
    entities: tuple[EntitySnap, ...] = ()
    states: tuple[StateSnap, ...] = ()


@dataclass(frozen=True)
class Conflict:
    entity_id: str
    rule_ids: tuple[str, ...]
    kind: str  # "multiple_writers" or "writer_of_ems_target"


def find_conflicts(
    snapshot: ConflictSnapshot, ems_write_targets: frozenset[str] | set[str]
) -> tuple[Conflict, ...]:
    """Report every EMS write target that another controller also writes.

    A single foreign writer is a conflict with the EMS; two or more foreign
    writers are additionally flagged ``multiple_writers``.
    """
    writers: dict[str, set[str]] = {}
    for rule in snapshot.automations:
        for entity_id in rule.targets:
            if entity_id in ems_write_targets:
                writers.setdefault(entity_id, set()).add(rule.rule_id)
    return tuple(
        Conflict(
            entity_id=entity_id,
            rule_ids=tuple(sorted(rule_ids)),
            kind="multiple_writers" if len(rule_ids) > 1 else "writer_of_ems_target",
        )
        for entity_id, rule_ids in sorted(writers.items())
    )
