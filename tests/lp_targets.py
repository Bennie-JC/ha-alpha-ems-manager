"""Inject execution targets through the LP live-steering hook in tests."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from typing import Any


def inject_targets(
    coordinator: Any,
    monkeypatch: Any,
    source: Callable[[datetime], tuple[dict[str, Any], ...]]
    | tuple[dict[str, Any], ...],
) -> None:
    """Publish ``source`` (a tuple, or a function of ``now``) every refresh.

    The coordinator takes its execution targets only from ``_async_live_targets``,
    so the hook is replaced on the instance. The payloads then go through
    ``parse_target``, ``admit_plan`` and ``_async_dispatch`` like the LP's own.
    """

    async def hook(now, view, published_before=()):
        return tuple(source(now) if callable(source) else source)

    monkeypatch.setattr(coordinator, "_async_live_targets", hook)
