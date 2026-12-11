"""Remember the context ids of the integration's own service calls."""

from __future__ import annotations

from collections import deque

from homeassistant.core import Context

MAX_OWN_CONTEXTS = 64


class OwnContextRegistry:
    """A bounded set of context ids the integration issued itself.

    A listener can ask :meth:`contains` to tell the integration's own battery and
    charger writes apart from writes by users or automations. The oldest id is
    evicted first once :data:`MAX_OWN_CONTEXTS` is reached.
    """

    def __init__(self, max_size: int = MAX_OWN_CONTEXTS) -> None:
        self._ids: deque[str] = deque(maxlen=max_size)

    def new_context(self) -> Context:
        """Create a fresh context and remember its id."""
        context = Context()
        self._ids.append(context.id)
        return context

    def contains(self, context_id: str | None) -> bool:
        """Whether ``context_id`` belongs to one of the remembered contexts."""
        return context_id in self._ids

    def __len__(self) -> int:
        return len(self._ids)
