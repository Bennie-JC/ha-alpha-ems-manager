"""Synthetic scenario library of fake registries (test-only)."""

from .builders import Scenario
from .catalog import ALL_SCENARIOS
from .denylist import DENYLIST_TOKENS, find_denied

__all__ = ["ALL_SCENARIOS", "DENYLIST_TOKENS", "Scenario", "find_denied"]
