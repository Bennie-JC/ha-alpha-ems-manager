"""Injected stand-in for the discovery profile (workstream A, milestone M1).

The generator reads only this dataclass, so replacing it with an adapter over
the real discovery profile is a change in this one file.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class InstallationProfile:
    """Which equipment the installation has, as the dashboard needs to know it."""

    #: Entity-id prefix of the integration's device (``sensor.<prefix>_<slug>``).
    device_prefix: str = "alpha_ems"
    has_pv: bool = False
    has_battery: bool = False
    has_ev: bool = False
    has_heating_cooling: bool = False
    has_boiler: bool = False
    has_outage_management: bool = False
    #: Entity id of the system status sensor (#1095). ``None`` until that sensor
    #: exists for this installation; the status view then omits it.
    system_status_entity: str | None = None
