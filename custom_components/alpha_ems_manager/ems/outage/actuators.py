"""Actuator protocol, the gate-only approved action and a dry-run executor.

Pure code: no Home Assistant imports. Every real write must have passed the
gate (``gate.py``), which is the only module allowed to build an
``ApprovedAction``. Python cannot truly hide the token, so an AST test over
``ems/outage/`` enforces that only ``gate.py`` references ``_GATE_TOKEN``.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol, runtime_checkable

_GATE_TOKEN: object = object()


@dataclass(frozen=True)
class ApprovedAction:
    """One action approved by the gate; cannot be built without the token."""

    target_id: str
    action: str
    value: Any
    reason: str
    token: object = field(default=None, repr=False, compare=False)

    def __post_init__(self) -> None:
        if self.token is not _GATE_TOKEN:
            raise PermissionError("ApprovedAction can only be built by the gate")


@dataclass(frozen=True)
class ActionResult:
    """Outcome of applying or restoring one action."""

    ok: bool
    dry_run: bool
    error: str | None = None


@runtime_checkable
class Actuator(Protocol):
    """Executes gate-approved actions and restores the previous state."""

    def apply(self, action: ApprovedAction) -> ActionResult: ...

    def restore(self, action: ApprovedAction) -> ActionResult: ...


class DryRunExecutor:
    """Records what it would do; never writes and calls nothing external."""

    def __init__(self) -> None:
        self.applied: list[ApprovedAction] = []
        self.restored: list[ApprovedAction] = []

    def apply(self, action: ApprovedAction) -> ActionResult:
        self.applied.append(action)
        return ActionResult(ok=True, dry_run=True)

    def restore(self, action: ApprovedAction) -> ActionResult:
        self.restored.append(action)
        return ActionResult(ok=True, dry_run=True)
