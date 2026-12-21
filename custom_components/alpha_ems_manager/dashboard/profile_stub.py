"""Injected stand-in for the discovery profile (workstream A, milestone M1).

The generator reads only this dataclass, so replacing it with an adapter over
the real discovery profile is a change in this one file.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class DeviceView:
    """One energy-dashboard device as the generator may show it."""

    name: str
    area: str | None
    function: str
    confidence: str
    #: Literal entity ids from the discovery snapshot (other integrations').
    entity_ids: tuple[str, ...] = ()


@dataclass(frozen=True)
class InstallationProfile:
    """Which equipment the installation has, as the dashboard needs to know it."""

    has_pv: bool = False
    has_battery: bool = False
    has_ev: bool = False
    #: EV planning is on; the EV expectation cards need it (#2125).
    ev_planning: bool = True
    has_heating_cooling: bool = False
    has_boiler: bool = False
    #: Boiler planning is on; the expected-boiler card needs it (#2173).
    has_boiler_plan: bool = False
    #: Entity id of the boiler temperature sensor; empty means none (#3238).
    boiler_temperature_entity: str = ""
    has_outage_management: bool = False
    #: A deferrable device is mapped, so the start-advice sensor exists.
    has_start_advice: bool = True
    devices: tuple[DeviceView, ...] = ()
