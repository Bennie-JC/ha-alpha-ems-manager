"""Pure, profile-driven Lovelace dashboard generator (no Home Assistant imports)."""

from __future__ import annotations

from .generator import (
    build_dashboard,
    config_hash,
    registry_resolver,
    resolve_entity_id,
)
from .profile_stub import InstallationProfile

__all__ = [
    "InstallationProfile",
    "build_dashboard",
    "config_hash",
    "registry_resolver",
    "resolve_entity_id",
]
