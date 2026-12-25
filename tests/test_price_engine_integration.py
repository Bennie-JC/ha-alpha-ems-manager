"""Clean HA, no supplier integration: the own price engine runs the whole path.

Nothing but the Alpha EMS entry is loaded. Prices come from the own price
service through scripted source results (no network, one invented 96-quarter
day, rules from 2027-01-01 so there is no netting).
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager.const import (
    CONF_ENERGY_TAX_EUR_KWH,
    CONF_SUPPLIER_ID,
    CONF_TARIFF_RULES_FROM,
    DOMAIN,
)
from custom_components.alpha_ems_manager.ems.prices.quarters import (
    MARKET_TZ,
    market_day_quarters,
)
from custom_components.alpha_ems_manager.ems.prices.types import (
    PriceDay,
    build_price_day,
)
from custom_components.alpha_ems_manager.ems.tariffs.all_in import AllInPriceService
from custom_components.alpha_ems_manager.ems_price_service import PriceService
from custom_components.alpha_ems_manager.ems_runner import RefreshView, _tariff_options
from custom_components.alpha_ems_manager.forecast import DayForecast
from custom_components.alpha_ems_manager.pv_forecast import PvForecast

from .tariff_fixtures import confirmed_tariffs  # noqa: F401

pytestmark = pytest.mark.usefixtures("confirmed_tariffs")

TODAY = date(2027, 3, 10)
TOMORROW = TODAY + timedelta(days=1)
NOW = datetime(2027, 3, 10, 9, 5, tzinfo=MARKET_TZ)
ISSUE = "all_prices_unavailable"
LATE = datetime(2027, 3, 10, 16, 0, tzinfo=MARKET_TZ)


def _day(day: date, source: str) -> PriceDay:
    prices = {
        q: 0.10 + 0.002 * (i % 48) for i, q in enumerate(market_day_quarters(day))
    }
    return build_price_day(day, source, prices, [])


class Sources:
    """Scripted per-source results; a down source reports a failure reason."""

    def __init__(self) -> None:
        self.down: set[str] = set()
        self.calls: list[str] = []

    async def fetch(self, source: str, day: date, now: datetime):
        self.calls.append(source)
        if source in self.down:
            return None, "http_503", True
        return _day(day, source), None, True


@pytest.fixture
def frank_config_entry() -> SimpleNamespace:
    """Override the shared fixture: no Frank (or any supplier) entry exists."""
    return SimpleNamespace(entry_id="")


@pytest.fixture
def sources():
    """Replace the HTTP leg of the price service: no network is ever reached."""
    scripted = Sources()

    async def fetch_source(self, source, day, now):
        return await scripted.fetch(source, day, now)

    with patch.object(PriceService, "_fetch_source", fetch_source):
        yield scripted


async def _setup(
    hass: HomeAssistant, base: MockConfigEntry, freezer, at: datetime
) -> MockConfigEntry:
    """Set up the entry alone: no supplier integration is ever loaded."""
    freezer.move_to(at)
    await hass.config.async_set_time_zone("Europe/Amsterdam")
    entry = MockConfigEntry(
        domain=base.domain,
        title=base.title,
        data=base.data,
        options={
            CONF_SUPPLIER_ID: "",
            CONF_TARIFF_RULES_FROM: "2027-01-01",
            CONF_ENERGY_TAX_EUR_KWH: 0.10,
        },
        version=base.version,
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


async def _refresh(hass: HomeAssistant, entry: MockConfigEntry, at: datetime) -> None:
    """Run the price timer once, then one coordinator refresh."""
    coordinator = entry.runtime_data
    await coordinator._handle_own_price_timer(at)
    await coordinator.async_refresh()
    await hass.async_block_till_done()


def _contract(coordinator):
    """The all-in rows the one price service computes for the stored market."""
    market, starts = [], []
    for day in coordinator.price_store.days():
        stored = coordinator.price_store.get_day(day)
        for start, price in stored.prices:
            starts.append(start)
            market.append(price)
    return AllInPriceService.quarters(
        market, starts, _tariff_options(coordinator.config), MARKET_TZ
    )


def _view(coordinator) -> RefreshView:
    """A refresh view with the engine's prices and invented load and PV."""
    count = 96
    load = [0.2] * count

    def day_load(day: date) -> DayForecast:
        return DayForecast(
            day=day,
            day_type="weekday",
            interval_count=count,
            intervals=list(load),
            source_days=10,
        )

    def pv(day: date) -> PvForecast:
        return PvForecast(
            target_day=day,
            tz_key="Europe/Amsterdam",
            interval_count=count,
            intervals=(0.1,) * count,
            available=True,
        )

    return RefreshView(
        plan=SimpleNamespace(state=SimpleNamespace(energy_kwh=5.0)),
        today=TODAY,
        tomorrow=TOMORROW,
        tz=MARKET_TZ,
        today_interval_count=count,
        baseline_today=day_load(TODAY),
        forecast_tomorrow=day_load(TOMORROW),
        pv_forecasts={TODAY: pv(TODAY), TOMORROW: pv(TOMORROW)},
        price_forecasts=dict(coordinator.price_forecasts),
    )


async def test_setup_succeeds_with_no_supplier_integration(
    hass, mock_config_entry, source_entities, sources, freezer
):
    entry = await _setup(hass, mock_config_entry, freezer, NOW)
    assert entry.state is ConfigEntryState.LOADED
    assert [e.domain for e in hass.config_entries.async_entries()] == [DOMAIN]
    assert (
        not {"frank_energie", "nordpool", "entsoe", "tibber"} & hass.config.components
    )
    assert entry.runtime_data.price_service is not None
    assert sources.calls == []


async def test_sensors_show_the_contract_values_from_the_engine(
    hass, mock_config_entry, source_entities, sources, freezer
):
    entry = await _setup(hass, mock_config_entry, freezer, NOW)
    await _refresh(hass, entry, NOW)
    coordinator = entry.runtime_data
    # The second source is fetched once per newly stored day for the
    # plausibility cross-check (#4104); nordpool stays the active source.
    assert set(sources.calls) == {"nordpool", "energycharts"}
    assert coordinator.price_service.active_source == "nordpool"
    assert coordinator.price_store.days() == [TODAY, TOMORROW]
    rows = _contract(coordinator)
    assert len(rows) == 192
    current = next(r for r in rows if r.start == NOW.replace(minute=0))
    imp = hass.states.get("sensor.alpha_ems_import_price")
    exp = hass.states.get("sensor.alpha_ems_export_price")
    assert float(imp.state) == pytest.approx(current.import_price, abs=1e-4)
    assert float(exp.state) == pytest.approx(current.export_price, abs=1e-4)
    assert imp.attributes["unavailable_reason"] is None
    assert imp.attributes["market_eur_kwh"] == pytest.approx(current.market, abs=1e-4)


async def test_lp_solves_on_the_engine_prices(
    hass, mock_config_entry, source_entities, sources, freezer
):
    entry = await _setup(hass, mock_config_entry, freezer, NOW)
    await _refresh(hass, entry, NOW)
    coordinator = entry.runtime_data
    await coordinator.ems_shadow.async_run(coordinator, NOW, _view(coordinator))
    assert coordinator.ems_shadow.last_reason == "ok"
    view = coordinator.ems_shadow.last_plan_view
    assert view is not None and view.plan.steps
    rows = {r.start: r for r in _contract(coordinator)}
    anchor = view.anchor
    for k in range(len(view.plan.steps)):
        row = rows[anchor + timedelta(minutes=15 * k)]
        assert view.import_price[k] == pytest.approx(row.import_price, abs=1e-6)
        assert view.export_price[k] == pytest.approx(row.export_price, abs=1e-6)


async def test_fallback_to_energy_charts_and_recovery(
    hass, mock_config_entry, source_entities, sources, freezer
):
    entry = await _setup(hass, mock_config_entry, freezer, NOW)
    service = entry.runtime_data.price_service
    sources.down = {"nordpool"}
    await _refresh(hass, entry, NOW)
    coordinator = entry.runtime_data
    assert service.active_source == "energycharts"
    assert [e.kind for e in service.fallback_history] == ["fallback"]
    assert coordinator.price_store.get_day(TODAY).source == "energycharts"
    assert float(hass.states.get("sensor.alpha_ems_import_price").state) > 0
    assert ir.async_get(hass).async_get_issue(DOMAIN, ISSUE) is None
    # Nord Pool comes back: the next refresh (new day to fetch) is served by it.
    sources.down = set()
    later = NOW + timedelta(days=1)
    freezer.move_to(later)
    await _refresh(hass, entry, later)
    assert service.active_source == "nordpool"
    assert [e.kind for e in service.fallback_history] == ["fallback", "recovered"]
    assert coordinator.price_store.get_day(TOMORROW + timedelta(days=1)).source == (
        "nordpool"
    )
    assert float(hass.states.get("sensor.alpha_ems_import_price").state) > 0


async def test_both_sources_down_raises_the_repair_and_does_not_steer(
    hass, mock_config_entry, source_entities, sources, freezer
):
    entry = await _setup(hass, mock_config_entry, freezer, LATE)
    coordinator = entry.runtime_data
    sources.down = {"nordpool", "energycharts"}
    await _refresh(hass, entry, LATE)
    assert coordinator.price_service.last_status.all_sources_down
    assert ir.async_get(hass).async_get_issue(DOMAIN, ISSUE) is not None
    assert coordinator.price_store.days() == []
    assert hass.states.get("sensor.alpha_ems_import_price").state == "unknown"
    await coordinator.ems_shadow.async_run(coordinator, LATE, _view(coordinator))
    assert coordinator.ems_shadow.last_plan_view is None
    assert coordinator.lp_plan_view() is None
    # Recovery clears the notice and the sensors fill again.
    sources.down = set()
    freezer.move_to(LATE + timedelta(hours=1))
    await _refresh(hass, entry, LATE + timedelta(hours=1))
    assert ir.async_get(hass).async_get_issue(DOMAIN, ISSUE) is None
    assert float(hass.states.get("sensor.alpha_ems_import_price").state) > 0
