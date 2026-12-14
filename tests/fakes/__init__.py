"""Synthetic fake devices: accept a write, change state, record the call.

All values are invented. Later test issues import from here.
"""

from .airco import FakeAirco
from .alphaess import FakeAlphaEss, ScenarioRunner
from .base import FakeDevice
from .boiler import FakeBoiler
from .ev_charger import FakeEvCharger
from .pv_limit import FakePvLimit

__all__ = [
    "FakeAirco",
    "FakeAlphaEss",
    "FakeBoiler",
    "FakeDevice",
    "FakeEvCharger",
    "FakePvLimit",
    "ScenarioRunner",
]
