"""Two small listener registries for EMS-NG code that runs inside the coordinator.

New EMS-NG coordinator code attaches here instead of editing ``coordinator.py``.
A listener that raises is logged and stops neither the other listeners nor the
caller.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any

_LOGGER = logging.getLogger(__name__)

#: ``(coordinator, ((day_key, index), ...))``
FinalisedQuarterListener = Callable[[Any, tuple[tuple[str, int], ...]], None]
#: ``(coordinator, refresh_view)``
RefreshListener = Callable[[Any, Any], None]


class EmsHooks:
    """Holds the listeners of both registries, in registration order."""

    def __init__(self) -> None:
        self.finalised_quarter: list[FinalisedQuarterListener] = []
        self.refresh: list[RefreshListener] = []


def register_finalised_quarter(
    hooks: EmsHooks, listener: FinalisedQuarterListener
) -> None:
    """Register a listener for the quarters stored by one ``_ingest`` batch."""
    hooks.finalised_quarter.append(listener)


def register_refresh(hooks: EmsHooks, listener: RefreshListener) -> None:
    """Register a listener that runs once per coordinator refresh."""
    hooks.refresh.append(listener)


def _fire(listeners: list[Any], name: str, *args: Any) -> None:
    for listener in list(listeners):
        try:
            listener(*args)
        except Exception:
            _LOGGER.warning("EMS %s listener failed", name, exc_info=True)


def fire_finalised_quarter(
    hooks: EmsHooks | None, coord: Any, quarters: tuple[tuple[str, int], ...]
) -> None:
    """Call every finalised-quarter listener once; no-op without ``hooks``."""
    if hooks is None:
        return
    _fire(hooks.finalised_quarter, "finalised-quarter", coord, quarters)


def fire_refresh(hooks: EmsHooks | None, coord: Any, view: Any) -> None:
    """Call every refresh listener once; no-op without ``hooks``."""
    if hooks is None:
        return
    _fire(hooks.refresh, "refresh", coord, view)
