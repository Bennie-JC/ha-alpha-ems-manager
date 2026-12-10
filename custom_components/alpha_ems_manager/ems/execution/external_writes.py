"""Pure classifier and tracker for external writers (no Home Assistant).

Decides from the context of a state change who made it and reports non-own
changes to the battery owner model.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Literal, Protocol

WriterKind = Literal["user", "automation"]


class _OwnerLike(Protocol):
    def observe(self, now: float, sources: set[str]) -> object: ...


def classify(
    context_id: str | None,
    user_id: str | None,
    parent_id: str | None,
    is_own: Callable[[str], bool],
) -> WriterKind | None:
    """Return who wrote, or ``None`` for an own write.

    An own context id wins over everything. A ``user_id`` wins over a
    ``parent_id``. Anything else (a parent, or no ids) is an automation. After a
    restart the registry is empty, so any change counts as external.
    """
    if context_id is not None and is_own(context_id):
        return None
    if user_id:
        return "user"
    return "automation"


class ExternalWriteTracker:
    """Reports non-own state changes to the battery owner as a source sighting."""

    def __init__(self, owner: _OwnerLike, is_own: Callable[[str], bool]) -> None:
        self._owner = owner
        self._is_own = is_own

    def handle(
        self,
        entity_id: str,
        context_id: str | None,
        user_id: str | None,
        parent_id: str | None,
        now: float,
    ) -> WriterKind | None:
        kind = classify(context_id, user_id, parent_id, self._is_own)
        if kind is not None:
            self._owner.observe(now, {f"{kind}:{entity_id}"})
        return kind
