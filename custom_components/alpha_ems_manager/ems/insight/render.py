"""Plain-text rendering of an ``Explanation`` for diagnostics and tests.

The caller passes the loaded translated strings (reason key -> text); this
module has no Home Assistant import.
"""

from __future__ import annotations

from collections.abc import Mapping

from .explain import Explanation


def render_reason(explanation: Explanation, strings: Mapping[str, str]) -> str:
    """Return ``"<text> (price 0.123, value 0.456)"``; unknown key -> the key."""
    text = strings.get(explanation.reason_key, explanation.reason_key)
    if not explanation.params:
        return text
    params = ", ".join(f"{k} {v:.3f}" for k, v in explanation.params)
    return f"{text} ({params})"
