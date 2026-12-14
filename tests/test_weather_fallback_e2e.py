"""End to end: the five-step weather fallback chain, diagnostics and the solver.

Drives the real chain: scripted ``weather.get_forecasts`` responses, the weather
refresh, ``ShadowRunner.async_run`` (selection, ``weather.status``, the repair
issue) and the real solver on the captured ``Problem``. Invented entity ids and
values only. Only the solver case needs the optional solver backend and is
skipped without it.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from homeassistant.core import HomeAssistant, ServiceCall, SupportsResponse
from homeassistant.helpers import issue_registry as ir
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager.const import DOMAIN
from custom_components.alpha_ems_manager.diagnostics import (
    async_get_config_entry_diagnostics,
)
from custom_components.alpha_ems_manager.ems.forecast.state import LearnedState
from custom_components.alpha_ems_manager.ems.forecast.weather_obs import ObsBuffer
from custom_components.alpha_ems_manager.ems_runtime import weather_refresh
from custom_components.alpha_ems_manager.ems_runtime.weather_notice import (
    ISSUE_ID,
    WeatherNotice,
)
from custom_components.alpha_ems_manager.ems_runtime.weather_refresh import (
    WeatherState,
    async_refresh_weather,
)
from tests.test_ems_pv_wiring import _banded_view
from tests.test_ems_shadow_runner import NOW, _coordinator

PRIMARY = "weather.test_primary"
SECONDARY = "weather.test_secondary"
OUTDOOR = "sensor.test_outdoor"
INDOOR = "sensor.test_indoor"
HOURLY, DAILY = 3, 1  # supported_features: forecast_hourly | forecast_daily
STEPS = ("primary", "second", "stored", "seasonal", "current")
STEP_NUMBER = {name: i for i, name in enumerate(STEPS, start=1)}
SOURCE_NAME = {"second": "secondary"}
FETCH_AT = NOW.astimezone(UTC)
OPTIONS = {
    "weather_entity": PRIMARY,
    "weather_fallback_entity": SECONDARY,
    "airco_planning_enabled": True,
    "airco_outdoor_temperature_entity": OUTDOOR,
    "airco_indoor_temperature_entity": INDOOR,
}


def _hourly(base: float, hours: int = 60, start: datetime = FETCH_AT) -> list[dict]:
    first = start.replace(minute=0, second=0, microsecond=0)
    return [
        {
            "datetime": (first + timedelta(hours=h)).isoformat(),
            "temperature": base + 0.1 * h,
        }
        for h in range(hours)
    ]


def _daily(base: float, days: int = 4) -> list[dict]:
    first = FETCH_AT.replace(hour=0, minute=0, second=0, microsecond=0)
    return [
        {
            "datetime": (first + timedelta(days=d)).isoformat(),
            "temperature": base + d,
            "templow": base + d - 4,
        }
        for d in range(days)
    ]


class Script:
    """Scripted ``weather.get_forecasts``: per (entity, type) items or an error."""

    def __init__(self, hass: HomeAssistant) -> None:
        self.responses: dict[tuple[str, str], list[dict] | Exception] = {}
        self.features: dict[str, int | None] = {}
        self.hass = hass
        hass.services.async_register(
            "weather",
            "get_forecasts",
            self._handle,
            supports_response=SupportsResponse.ONLY,
        )
        hass.states.async_set(OUTDOOR, "6.0")
        hass.states.async_set(INDOOR, "21.0")

    async def _handle(self, call: ServiceCall) -> dict:
        entity = call.data["entity_id"]
        item = self.responses.get((entity, call.data["type"]))
        if item is None or isinstance(item, Exception):
            raise item or RuntimeError("no forecast scripted")
        return {entity: {"forecast": item}}

    def serve(
        self, entity: str, hourly: list[dict] | None, daily: list[dict] | None = None
    ) -> None:
        """Make ``entity`` available with the given series (``None`` = absent)."""
        features = (HOURLY if hourly is not None else 0) | (
            DAILY if daily is not None else 0
        )
        attrs = {"supported_features": features, "temperature_unit": "°C"}
        self.hass.states.async_set(entity, "sunny", attrs)
        for kind, items in (("hourly", hourly), ("daily", daily)):
            if items is not None:
                self.responses[(entity, kind)] = items

    def fail(self, entity: str) -> None:
        """The entity is gone: no state, so the fetch reports ``unavailable``."""
        self.hass.states.async_remove(entity)
        for kind in ("hourly", "daily"):
            self.responses.pop((entity, kind), None)


class Rig:
    def __init__(self, hass: HomeAssistant) -> None:
        self.hass = hass
        self.script = Script(hass)
        self.problems: list = []
        self.coord = _coordinator(lambda p, s: self._solve(p))
        self.coord.hass = hass
        self.coord.entry = SimpleNamespace(data={}, options=OPTIONS)
        self.coord.weather = WeatherState()
        self.coord.ems_weather_notice = WeatherNotice()
        self.coord.ems_store = None
        self.coord.ems_learned = LearnedState()
        self.coord.store = MagicMock()
        self.coord.store.learned_days.return_value = []

    def _solve(self, problem):
        self.problems.append(problem)
        return SimpleNamespace(steps=problem.steps)

    async def refresh(self, at: datetime = FETCH_AT) -> None:
        with patch.object(
            weather_refresh, "dt_util", SimpleNamespace(utcnow=lambda: at)
        ):
            await async_refresh_weather(self.coord)

    async def run(self, now: datetime = NOW):
        await self.coord.ems_shadow.async_run(self.coord, now, _banded_view())
        return self.coord.weather.status

    def seed_seasonal(self) -> None:
        """Fifteen days of invented hourly samples before ``NOW`` (profile step)."""
        buf = ObsBuffer()
        quarter = FETCH_AT - timedelta(days=15)
        while quarter < FETCH_AT:
            buf.add(quarter, 4.0 + (quarter.hour % 6))
            quarter += timedelta(minutes=15)
        learned = self.coord.ems_learned
        weather = {**learned.weather, "obs": buf.to_state()}
        self.coord.ems_learned = LearnedState(weather=weather)


async def _reach(rig: Rig, step: str):
    """Script the world so the chain ends at ``step``; run one planning round."""
    script = rig.script
    if step == "primary":
        script.serve(PRIMARY, _hourly(5.0))
        script.serve(SECONDARY, _hourly(9.0))
    elif step == "second":
        script.fail(PRIMARY)
        script.serve(SECONDARY, _hourly(9.0))
    elif step == "stored":
        script.serve(PRIMARY, _hourly(5.0))
        await rig.refresh()  # persists the last good forecast
        rig.coord.weather = WeatherState()
        script.fail(PRIMARY)
        script.fail(SECONDARY)
    elif step == "seasonal":
        rig.seed_seasonal()
        script.fail(PRIMARY)
        script.fail(SECONDARY)
    else:
        script.fail(PRIMARY)
        script.fail(SECONDARY)
    await rig.refresh()
    return await rig.run()


@pytest.fixture
def rig(hass: HomeAssistant) -> Rig:
    return Rig(hass)


def _report_block(status) -> Callable:
    """The diagnostics ``ems_weather`` block of the real report for ``status``."""

    async def read(hass: HomeAssistant, entry: MockConfigEntry) -> dict | None:
        entry.runtime_data.weather.status = status
        report = await async_get_config_entry_diagnostics(hass, entry)
        return report.get("ems_weather")

    return read


@pytest.mark.parametrize("step", STEPS)
async def test_all_chain_steps_reported(
    hass: HomeAssistant, rig: Rig, setup_integration: MockConfigEntry, step: str
) -> None:
    status = await _reach(rig, step)
    assert status is not None
    assert (status.step, status.source) == (
        STEP_NUMBER[step],
        SOURCE_NAME.get(step, step),
    )
    block = await _report_block(status)(hass, setup_integration)
    assert block == {
        "step": STEP_NUMBER[step],
        "source": SOURCE_NAME.get(step, step),
        "age_h": status.age_h,
        "points": status.points,
        "partial": status.partial,
        "sigma": "default",
        "cop_status": "default",
    }
    assert PRIMARY not in str(block) and SECONDARY not in str(block)


async def test_daily_only_entity(rig: Rig) -> None:
    rig.script.serve(PRIMARY, None, _daily(5.0))
    rig.script.fail(SECONDARY)
    await rig.refresh()
    assert rig.coord.weather.primary.forecast_type == "daily"
    status = await rig.run()
    assert (status.step, status.source) == (1, "primary")
    assert len(rig.problems) == 1


async def test_outdated_and_partial_fall_through(rig: Rig) -> None:
    # Outdated: the primary was fetched six hours ago, the secondary just now.
    old = FETCH_AT - timedelta(hours=6)
    rig.script.serve(PRIMARY, _hourly(5.0, start=old))
    await rig.refresh(old)
    rig.script.fail(PRIMARY)  # the refresh keeps the stale fetch in place
    rig.script.serve(SECONDARY, _hourly(9.0))
    await rig.refresh()
    assert rig.coord.weather.primary is not None
    status = await rig.run()
    assert (status.step, status.partial) == (2, False)

    # Partial: the primary covers only a few hours, so the secondary wins again.
    rig.coord.weather = WeatherState()
    rig.script.serve(PRIMARY, _hourly(5.0, hours=6))
    await rig.refresh()
    status = await rig.run()
    assert (status.step, status.partial) == (2, False)


async def test_repair_issue_lifecycle(hass: HomeAssistant, rig: Rig) -> None:
    registry = ir.async_get(hass)
    rig.script.serve(PRIMARY, _hourly(5.0))
    await rig.refresh()
    await rig.run()
    assert registry.async_get_issue(DOMAIN, ISSUE_ID) is None

    rig.script.fail(PRIMARY)
    rig.script.fail(SECONDARY)
    rig.coord.weather = WeatherState()
    await rig.refresh()
    assert (await rig.run()).step >= 3  # degraded
    assert registry.async_get_issue(DOMAIN, ISSUE_ID) is not None

    rig.script.serve(PRIMARY, _hourly(5.0))
    await rig.refresh()
    for _ in range(2):
        assert (await rig.run()).step == 1
        assert registry.async_get_issue(DOMAIN, ISSUE_ID) is not None
    assert (await rig.run()).step == 1
    assert registry.async_get_issue(DOMAIN, ISSUE_ID) is None


@pytest.mark.parametrize("step", STEPS)
async def test_lp_input_valid_every_step(rig: Rig, step: str) -> None:
    pytest.importorskip("highspy")
    from custom_components.alpha_ems_manager.ems.optimizer.result import solve_plan

    await _reach(rig, step)
    assert len(rig.problems) == 1
    problem = rig.problems[0]
    plan = solve_plan(problem, time_limit_s=60.0)
    assert plan.status == "Optimal"
    assert len(plan.steps) == problem.steps
    battery = problem.battery
    low = battery.capacity_kwh * battery.min_soc_frac
    high = battery.capacity_kwh * battery.max_soc_frac
    tolerance = 1e-6
    for planned in plan.steps:
        values = [v for v in vars(planned).values() if isinstance(v, float)]
        assert all(math.isfinite(v) for v in values)
        assert low - tolerance <= planned.soc_kwh <= high + tolerance
    assert all(math.isfinite(v) for v in problem.load_kwh)
