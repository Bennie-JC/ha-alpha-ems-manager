"""Pure, profile-driven Lovelace dashboard generator (no Home Assistant imports)."""

from __future__ import annotations

from .generator import (
    build_dashboard,
    config_hash,
    registry_resolver,
    resolve_entity_id,
)
from .ownership import DashboardAction, decide_dashboard_action
from .profile_stub import InstallationProfile

__all__ = [
    "DashboardAction",
    "InstallationProfile",
    "build_dashboard",
    "config_hash",
    "decide_dashboard_action",
    "registry_resolver",
    "resolve_entity_id",
]
