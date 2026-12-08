"""Solver availability for the shared optimizer core (no Home Assistant imports)."""

from __future__ import annotations


def highspy_available() -> bool:
    """Return True when the HiGHS Python bindings can be imported."""
    try:
        import highspy  # noqa: F401
    except ImportError:
        return False
    return True
