"""Shared fixtures for the financial validation tests (synthetic inputs only)."""

from __future__ import annotations

import pytest

from custom_components.alpha_ems_manager.ems.tariffs.registry import (
    Registry,
    load_bundled,
)


@pytest.fixture(scope="session")
def bundled_registry() -> Registry:
    """The registry shipped in the package, loaded once per session."""
    return load_bundled()
