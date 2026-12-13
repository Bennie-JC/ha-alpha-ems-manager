"""Pure, profile-driven Lovelace dashboard generator (no Home Assistant imports)."""

from __future__ import annotations

from .generator import build_dashboard, config_hash
from .profile_stub import InstallationProfile

__all__ = ["InstallationProfile", "build_dashboard", "config_hash"]
