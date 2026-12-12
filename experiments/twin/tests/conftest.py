import sys
from pathlib import Path

import pytest

# experiments/twin/pytest.ini puts the twin root on sys.path, but only when it is
# the active config. When these tests run from the repository root next to the
# integration tests, the root pytest.ini wins, so add the twin root here as well.
_TWIN_ROOT = str(Path(__file__).resolve().parents[1])
if _TWIN_ROOT not in sys.path:
    sys.path.insert(0, _TWIN_ROOT)

from twin.battery import BatteryParams  # noqa: E402
from twin.synthetic import generate  # noqa: E402
from twin.tariff import TariffParams  # noqa: E402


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


@pytest.fixture(scope="session")
def week_fc(week):
    """The summer week with forecast columns (PV error model, blended load forecast)."""
    from twin.forecast import load_forecast, pv_forecast

    df = week.copy()
    df["pv_forecast_kw"], df["pv_p10_kw"], df["pv_p90_kw"] = pv_forecast(
        df["pv_kw"], 5.0, seed=3
    )
    df["load_forecast_kw"] = load_forecast(df["load_kw"])
    return df
