"""Shared fixtures for the EMS integration tests (invented data only).

Later integration modules append fixtures here; keep existing ones unchanged.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from unittest.mock import AsyncMock, MagicMock
from zoneinfo import ZoneInfo

import pytest

from custom_components.alpha_ems_manager.ems.optimizer.solver import highspy_available
from custom_components.alpha_ems_manager.ems.tariffs.calculator import (
    QuarterTariff,
    supplier_quarter_tariffs,
)
from custom_components.alpha_ems_manager.ems.tariffs.registry import (
    Registry,
    load_effective,
)

# Skip (not fail) a module that needs the LP solver when it is unavailable.
requires_solver = pytest.mark.skipif(
    not highspy_available(), reason="highspy is not available"
)

TZ = ZoneInfo("Europe/Amsterdam")
SUPPLIER = "frank-energie"
CONTRACT = "dynamic"
ENERGY_TAX_EXCL = 0.1228
VAT = 0.21
QUARTERS = 96


def synthetic_market() -> list[float]:
    """One day of market prices (EUR/kWh excl. VAT) with a negative midday."""
    out = []
    for q in range(QUARTERS):
        hour = q / 4
        if 10 <= hour < 15:
            out.append(-0.05)
        elif 17 <= hour < 21:
            out.append(0.20)
        else:
            out.append(0.08)
    return out


def day_starts(day: date) -> list[datetime]:
    """96 aware UTC quarter starts of a local (non clock-change) day."""
    first = datetime(day.year, day.month, day.day, tzinfo=TZ)
    return [
        (first + timedelta(minutes=15 * q)).astimezone(ZoneInfo("UTC"))
        for q in range(QUARTERS)
    ]


@pytest.fixture(scope="session")
def bundled_registry() -> Registry:
    registry, state = load_effective(None)
    assert state.source == "bundled"
    return registry


@pytest.fixture
def day_tariffs(bundled_registry: Registry):
    """Factory: the 96 ``QuarterTariff`` of a local day, never containing None."""

    def build(day: date) -> list[QuarterTariff]:
        tariffs = supplier_quarter_tariffs(
            synthetic_market(),
            day_starts(day),
            bundled_registry,
            SUPPLIER,
            CONTRACT,
            TZ,
            energy_tax_excl=ENERGY_TAX_EXCL,
            vat=VAT,
        )
        assert len(tariffs) == QUARTERS
        assert all(t is not None for t in tariffs)
        return [t for t in tariffs if t is not None]

    return build


class ServiceCallRecorder:
    """Fake ``hass.services`` that records the target of every service call.

    The target is the ``entity_id`` or, for the device-addressed writers, the
    ``device_id`` of the call data.
    """

    def __init__(self) -> None:
        self.calls: list[tuple[str, str, str]] = []
        self.hass = MagicMock()
        self.hass.services.async_call = AsyncMock(side_effect=self._record)

    async def _record(self, domain, service, data, **_kwargs) -> None:
        target = data.get("entity_id") or data.get("device_id")
        self.calls.append((domain, service, str(target)))

    def targets(self) -> list[str]:
        return [target for _d, _s, target in self.calls]


@pytest.fixture
def service_recorder() -> ServiceCallRecorder:
    return ServiceCallRecorder()
