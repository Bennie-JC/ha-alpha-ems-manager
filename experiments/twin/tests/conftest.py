import pytest

from twin.battery import BatteryParams
from twin.synthetic import generate
from twin.tariff import TariffParams


@pytest.fixture(scope="session")
def year():
    return generate(year=2025, seed=7)


@pytest.fixture(scope="session")
def week(year):
    """A summer week (sun, negative midday prices) - small and fast."""
    return year.loc["2025-06-02":"2025-06-08"]


@pytest.fixture(scope="session")
def winter_week(year):
    return year.loc["2025-01-13":"2025-01-19"]


@pytest.fixture
def battery():
    return BatteryParams()


@pytest.fixture
def tariff():
    return TariffParams.scenario("2027")
