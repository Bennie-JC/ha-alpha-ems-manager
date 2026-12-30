"""End-to-end year-boundary harness: the whole integration on a shifted 48 h clock.

The harness sets the real integration up in the Home Assistant test harness, moves
the clock to 31-12-2026 00:00 Europe/Amsterdam and steps it in 15-minute rounds
(192 rounds, up to 2-1-2027 00:00). Each round it

1. publishes prices through the price fake (``FakeFrank``, the supplier path),
2. sets the load, PV and battery sensors from the profile and the fake inverter,
3. refreshes the coordinator, which runs the real planner, LP, execution layer,
   reserve, day reports and sensors,
4. lets the fake inverter (``FakeAlphaEss``) apply whatever dispatch the execution
   layer wrote: the SoC moves by the dispatch power, with the configured
   efficiency, over the quarter,
5. records the plan, the dispatch, the SoC, the register writes and a few sensor
   attributes in a :class:`RoundRecord`.

Clock. The ``freezer`` fixture (freezegun, as ``tests/test_flexible_load.py``) is
the only clock: ``dt_util.now()`` and ``datetime.now()`` read it, so the coordinator,
the runner, the stores and the quarter logic all see the same moment. It is moved
with ``move_to`` once per round and never left to run: a frozen clock without an
explicit move deadlocks time-based waits, and a real-time clock would make the run
non-deterministic. ``async_fire_time_changed`` is called after each move so the
integration's own timers fire for the new moment.

Inputs are public or synthetic (``inputs.py``). With ``EMS_E2E_PRIVATE_DIR`` set the
profile is read from the private file instead and the harness reports aggregates
only (:meth:`YearBoundaryHarness.aggregates`); the round log then holds no per-round
household values in anything it prints.
"""

from __future__ import annotations

import csv
import datetime as dt
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from homeassistant.core import HomeAssistant, ServiceCall
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)

from custom_components.alpha_ems_manager.alphaess_device import (
    DISPATCH_CUTOFF_SOC,
    DISPATCH_DURATION,
    DISPATCH_MODE_LABELS,
    DISPATCH_POWER,
    GATED_DISPATCH_MODE_LABELS,
    REQUIRED_ENTITIES,
    SENSOR_DISPATCH_ACTIVE_POWER,
    SENSOR_DISPATCH_MODE,
    SENSOR_DISPATCH_SOC,
    SENSOR_DISPATCH_START,
    SENSOR_DISPATCH_TIME,
)
from tests.conftest import (
    BATTERY_POWER,
    BATTERY_SOC,
    DAILY_HOUSE_LOAD,
    GRID_POWER,
    HOUSE_LOAD,
    PV_POWER,
    FakeFrank,
    FakeSolcast,
    set_sensor,
)
from tests.fakes import FakeAlphaEss
from tests.frank_capture import synthetic_block

from . import inputs

AMS = ZoneInfo("Europe/Amsterdam")
UTC = dt.UTC
START = dt.datetime(2026, 12, 31, 0, 0, tzinfo=AMS)
END = dt.datetime(2027, 1, 2, 0, 0, tzinfo=AMS)
ROUND = dt.timedelta(minutes=15)
ROUNDS = 192
#: Slices per quarter for the inverter model and the execution tick (3 minutes each,
#: the length of the integration's short dispatch dead-man).
SUBSTEPS = 5
#: Local hour from which the next day's prices are published (day-ahead).
TOMORROW_PUBLISHED_HOUR = 13
PRICE_SENSORS = ("sensor.alpha_ems_import_price", "sensor.alpha_ems_export_price")
VALUATION_SENSORS = (
    "sensor.alpha_ems_economic_value",
    "sensor.alpha_ems_plan_net_cost",
    "sensor.alpha_ems_planned_battery_power",
)


@dataclass(frozen=True)
class RoundRecord:
    """What one round did. Values are plain data, safe to compare between runs."""

    index: int
    utc: dt.datetime
    local: dt.datetime
    plan_available: bool
    plan_reason: str | None
    plan_power_kw: float | None
    plan_action: str | None
    control_state: str | None
    dispatch_mode: str
    dispatch_power_kw: float
    soc_before: float
    soc_after: float
    writes: tuple[tuple[str, Any], ...]
    prices: dict[str, str | None] = field(default_factory=dict)
    valuation: dict[str, str | None] = field(default_factory=dict)


class ProfileSolcast(FakeSolcast):
    """The Solcast fake serving the profile's PV instead of a constant."""

    def __init__(self, pv_kw) -> None:
        super().__init__()
        self._pv_kw = pv_kw

    async def _forecast(self, call: ServiceCall) -> dict[str, Any]:
        self.forecast_calls.append(dict(call.data))
        site = call.data.get("site")
        if site in self.silent_sites:
            return {"data": []}
        share = 1.0 if site is None else 1.0 / max(1, len(self.sites))
        start = dt.datetime.fromisoformat(call.data["start_date_time"])
        end = dt.datetime.fromisoformat(call.data["end_date_time"])
        rows = []
        moment = start
        while moment < end:
            kw = self._pv_kw(moment) * share
            rows.append(
                {
                    "period_start": moment.astimezone(AMS),
                    "pv_estimate": kw,
                    "pv_estimate10": kw * 0.5,
                    "pv_estimate90": kw * 1.2,
                }
            )
            moment += dt.timedelta(minutes=30)
        return {"data": rows}


def load_profile(
    env: dict[str, str] | None = None, seed: int = 1
) -> tuple[dict[str, dict[dt.datetime, float]], bool]:
    """The load/PV profile (kWh per quarter by UTC start) and whether it is private.

    Without ``EMS_E2E_PRIVATE_DIR`` only the committed synthetic profile is used.
    With it, ``history.csv`` (columns ``timestamp_utc,load_kwh,pv_kwh``) supplies the
    values: its rows, in time order, are laid onto the simulated quarters from
    ``START`` on, repeating from the start when the file is shorter than the run.
    """
    raw = (os.environ if env is None else env).get(inputs.PRIVATE_ENV)
    if not raw:
        return inputs.synthetic_profile(seed), False
    folder = Path(raw)
    if inputs.inside_git_tree(folder):
        raise PermissionError(f"{inputs.PRIVATE_ENV} must not point inside a git tree")
    with (folder / inputs.PRIVATE_FILE).open(newline="", encoding="utf-8") as handle:
        rows = sorted(csv.DictReader(handle), key=lambda r: r["timestamp_utc"])
    if not rows:
        raise ValueError("private history is empty")
    slots = [(START + ROUND * i).astimezone(UTC) for i in range(ROUNDS + 4 * 96)]
    load = {s: float(rows[i % len(rows)]["load_kwh"]) for i, s in enumerate(slots)}
    pv = {s: float(rows[i % len(rows)]["pv_kwh"]) for i, s in enumerate(slots)}
    return {"load_kwh": load, "pv_kwh": pv}, True


class YearBoundaryHarness:
    """Drives the real integration through the year boundary, quarter by quarter."""

    def __init__(
        self,
        hass: HomeAssistant,
        freezer,
        entry: MockConfigEntry,
        frank: FakeFrank,
        inverter: FakeAlphaEss,
        profile: dict[str, dict[dt.datetime, float]],
        *,
        private: bool = False,
        capacity_kwh: float = 10.0,
        min_soc: float = 10.0,
        efficiency: float = 0.95,
        price_scale: float = 1.0,
        tomorrow_hour: int = TOMORROW_PUBLISHED_HOUR,
        start: dt.datetime = START,
        price_days: dict[dt.date, dt.date] | None = None,
        price_override: dict[dt.datetime, float] | None = None,
    ) -> None:
        self.hass = hass
        self.freezer = freezer
        self.entry = entry
        self.frank = frank
        self.inverter = inverter
        self.profile = profile
        self.private = private
        self.min_soc = min_soc
        self.efficiency = efficiency
        self.price_scale = price_scale
        self.tomorrow_hour = tomorrow_hour
        self.start = start
        #: target local day -> public source day whose prices it publishes
        #: (``inputs.relabel``); default ``inputs.DAY_MAP`` (31-12 .. 3-1).
        self.price_days = dict(inputs.DAY_MAP if price_days is None else price_days)
        #: published price (after ``price_scale``) per quarter, keyed by quarter
        #: start; replaces the public series on those quarters only.
        self.price_override = {
            k.astimezone(UTC): v for k, v in (price_override or {}).items()
        }
        self.now = start
        self.round_index = 0
        self.log: list[RoundRecord] = []
        self.restarts: list[int] = []
        self._late: dict[dt.date, int] = {}
        inverter.battery_capacity_kwh = capacity_kwh
        inverter.charge_efficiency = efficiency
        inverter.discharge_efficiency = efficiency
        inverter.cutoff_enforced = True
        inverter.mode_options = (
            *DISPATCH_MODE_LABELS.values(),
            *GATED_DISPATCH_MODE_LABELS.values(),
        )
        inverter._publish()
        # The owner's own discharge cutoff in the inverter: a hard physical floor.
        inverter.inverter_cutoff = min_soc
        inverter.registers[DISPATCH_CUTOFF_SOC] = min_soc

    # -- views --------------------------------------------------------------
    @property
    def coordinator(self):
        return self.entry.runtime_data

    @property
    def register_writes(self) -> list[tuple[str, Any]]:
        """Every register write the fake inverter received, in order."""
        return list(self.inverter.write_log)

    def seed_history(self, days: int = 14) -> None:
        """Give the learner ``days`` of load history before the start of the run.

        The planner makes no forecast without learned days. They repeat the four
        profile days cyclically (``profile`` covers 31-12 .. 3-1), so they carry
        the same shape and no extra input.
        """
        first = self.start.astimezone(AMS).date()
        store = self.coordinator.store
        for back in range(1, days + 1):
            day = first - dt.timedelta(days=back)
            source = first + dt.timedelta(days=(-back) % 4)
            record = store.get_or_create(day, AMS)
            for i, slot in enumerate(inputs.day_quarters(source)):
                record.record_interval(
                    i,
                    measured_kwh=self.profile["load_kwh"][slot],
                    ev_kwh=None,
                    ev_expected=False,
                )

    # -- hooks --------------------------------------------------------------
    def late_prices(self, day: dt.date, until_round: int) -> None:
        """Withhold the prices of ``day`` until round ``until_round`` (exclusive)."""
        self._late[day] = until_round

    async def restart_ha(self) -> None:
        """Reload the entry; the fake inverter and the HA stores are kept."""
        assert await self.hass.config_entries.async_reload(self.entry.entry_id)
        await self.hass.async_block_till_done()
        self.inverter.restart_ha(self.hass)
        self.restarts.append(self.round_index)
        self.publish_all()

    def publish_all(self) -> None:
        """Publish prices, sensors and the inverter surface for the current moment."""
        self._publish_prices()
        self._publish_sensors()
        self._publish_surface()

    # -- stepping -----------------------------------------------------------
    async def run_rounds(self, n: int) -> list[RoundRecord]:
        """Run ``n`` rounds from the current moment; return the new records."""
        out = []
        for _ in range(n):
            out.append(await self._round())
        return out

    async def advance_to(self, when: dt.datetime) -> list[RoundRecord]:
        """Run rounds until the clock reaches ``when`` (a multiple of 15 minutes)."""
        delta = when - self.now
        if delta < dt.timedelta(0) or delta % ROUND:
            raise ValueError("advance_to needs a future quarter boundary")
        return await self.run_rounds(delta // ROUND)

    def _quarter(self, series: str, moment: dt.datetime) -> float:
        slot = moment.astimezone(UTC)
        return self.profile[series][slot]

    def _publish_prices(self) -> None:
        local = self.now.astimezone(AMS)
        today = local.date()
        tomorrow = today + dt.timedelta(days=1)

        def blocks(day: dt.date):
            if self._late.get(day, -1) > self.round_index:
                return None
            if day == tomorrow and local.hour < self.tomorrow_hour:
                return None
            return _price_blocks(
                day, self.price_scale, self.price_days, self.price_override
            )

        self.frank.publish(
            today=blocks(today),
            tomorrow=blocks(tomorrow),
            current_price=_retail(today, local),
            current_return_price=0.05,
        )

    def _publish_sensors(self) -> None:
        inv = self.inverter
        load_kw = self._quarter("load_kwh", self.now) * 4.0
        pv_kw = self._quarter("pv_kwh", self.now) * 4.0
        set_sensor(self.hass, HOUSE_LOAD, round(load_kw * 1000), "W", "power")
        set_sensor(self.hass, PV_POWER, round(pv_kw * 1000), "W", "power")
        set_sensor(self.hass, BATTERY_SOC, round(inv.soc, 1), "%", "battery")
        power_w = (
            -float(inv.registers[DISPATCH_POWER]) * 1000 if self._dispatching() else 0
        )
        set_sensor(self.hass, BATTERY_POWER, round(power_w), "W", "power")
        grid = load_kw - pv_kw - power_w / 1000.0
        set_sensor(self.hass, GRID_POWER, round(grid * 1000), "W", "power")
        cumulative = sum(
            self._quarter("load_kwh", s) for s in self._day_slots(self.now)
        )
        set_sensor(
            self.hass, DAILY_HOUSE_LOAD, round(cumulative, 3), "kWh", "energy", "total"
        )

    def _publish_surface(self) -> None:
        """The inverter's read-only surface the capability check walks.

        ``FakeAlphaEss`` models the dispatch registers only. The remaining
        required entities (helper families, timers, the reset automation) are
        published once as idle placeholders; the five dispatch sensors mirror the
        registers every round.
        """
        inv = self.inverter
        states = self.hass.states
        idle = {"input_boolean": "off", "input_number": "0", "timer": "idle"}
        for entity_id in REQUIRED_ENTITIES:
            if states.get(entity_id) is None:
                domain = entity_id.split(".", 1)[0]
                states.async_set(entity_id, idle.get(domain, "on"), {})
        on = self._dispatching()
        mirrors = {
            SENSOR_DISPATCH_START: 1 if on else 0,
            SENSOR_DISPATCH_MODE: 1 if on else 0,
            SENSOR_DISPATCH_ACTIVE_POWER: round(
                float(inv.registers[DISPATCH_POWER]) * 1000
            )
            if on
            else 0,
            SENSOR_DISPATCH_SOC: float(inv.registers[DISPATCH_CUTOFF_SOC]),
            SENSOR_DISPATCH_TIME: float(inv.registers[DISPATCH_DURATION]),
        }
        for entity_id, value in mirrors.items():
            states.async_set(entity_id, value, {})

    def _day_slots(self, moment: dt.datetime):
        local = moment.astimezone(AMS)
        midnight = dt.datetime.combine(local.date(), dt.time(), tzinfo=AMS)
        slot = midnight
        while slot <= local:
            yield slot
            slot += ROUND

    def _dispatching(self) -> bool:
        return self.inverter.inverter_mode() == "dispatch"

    async def _round(self) -> RoundRecord:
        index = self.round_index
        # Counted from before the clock move: the integration's own timers (the
        # execution tick) fire on it and may write registers.
        writes_before = len(self.inverter.write_log)
        soc_before = self.inverter.soc
        self.freezer.move_to(self.now)
        async_fire_time_changed(self.hass)
        await self.hass.async_block_till_done()
        self.publish_all()
        await self.coordinator.async_refresh()
        await self.hass.async_block_till_done()

        # The dispatch the execution layer left in the registers is what the
        # inverter applies for this quarter. The quarter is run in ``SUBSTEPS``
        # slices: the dispatch duration is a short dead-man timer that the
        # execution tick renews, so a single 15-minute jump would let it lapse
        # for most of the quarter.
        mode = self.inverter.inverter_mode()
        power = (
            float(self.inverter.registers[DISPATCH_POWER])
            if mode == "dispatch"
            else 0.0
        )
        load_kw = self._quarter("load_kwh", self.now) * 4.0
        pv_kw = self._quarter("pv_kwh", self.now) * 4.0
        # Self-consumption serves the net house load (negative: PV surplus charges).
        self.inverter.house_load_kw = load_kw - pv_kw
        slice_min = ROUND.total_seconds() / 60 / SUBSTEPS
        for k in range(1, SUBSTEPS + 1):
            self.inverter.advance(slice_min)
            if k < SUBSTEPS:
                self.freezer.move_to(self.now + dt.timedelta(minutes=slice_min * k))
                self._publish_sensors()
                self._publish_surface()
                async_fire_time_changed(self.hass)
                await self.hass.async_block_till_done()
        record = RoundRecord(
            index=index,
            utc=self.now.astimezone(UTC),
            local=self.now.astimezone(AMS),
            plan_available=self._plan_available(),
            plan_reason=self._plan_reason(),
            plan_power_kw=self._plan_power(),
            plan_action=self._plan_action(),
            control_state=self._state("sensor.alpha_ems_control_state"),
            dispatch_mode=mode,
            dispatch_power_kw=power,
            soc_before=soc_before,
            soc_after=self.inverter.soc,
            writes=tuple(self.inverter.write_log[writes_before:]),
            prices={e: self._state(e) for e in PRICE_SENSORS},
            valuation={e: self._state(e) for e in VALUATION_SENSORS},
        )
        self.log.append(record)
        self.round_index += 1
        self.now = self.start + ROUND * self.round_index
        return record

    def _state(self, entity_id: str) -> str | None:
        state = self.hass.states.get(entity_id)
        return None if state is None else state.state

    def six_figures(self) -> dict[str, Any]:
        """State and attributes of the six-figures sensor in ``hass.states``."""
        state = self.hass.states.get("sensor.alpha_ems_net_return_after_wear")
        assert state is not None, "six-figures sensor is not published"
        return {"state": state.state, "attributes": dict(state.attributes)}

    def _plan(self):
        data = self.coordinator.data or {}
        return data.get("battery_plan")

    def _plan_available(self) -> bool:
        plan = self._plan()
        return bool(plan is not None and plan.available)

    def _plan_reason(self) -> str | None:
        plan = self._plan()
        return None if plan is None else plan.unavailable_reason

    def _plan_action(self) -> str | None:
        """Action of the plan's first quarter, from the plan-series sensor."""
        state = self.hass.states.get("sensor.alpha_ems_lp_plan_series")
        quarters = (state.attributes.get("quarters") or []) if state else []
        return quarters[0].get("action") if quarters else None

    def _plan_power(self) -> float | None:
        state = self._state("sensor.alpha_ems_planned_battery_power")
        try:
            return float(state)
        except (TypeError, ValueError):
            return None

    # -- reporting ----------------------------------------------------------
    def aggregates(self) -> dict[str, Any]:
        """Aggregate figures of the run; never a per-round value or timestamp."""
        log = self.log
        soc = [r.soc_after for r in log]
        return {
            "rounds": len(log),
            "plans": sum(r.plan_available for r in log),
            "dispatch_rounds": sum(r.dispatch_mode == "dispatch" for r in log),
            "register_writes": len(self.inverter.write_log),
            "soc_min": round(min(soc), 2) if soc else None,
            "soc_max": round(max(soc), 2) if soc else None,
            "restarts": len(self.restarts),
            "private": self.private,
        }


def report_lines(rig: YearBoundaryHarness) -> dict[str, Any]:
    """What a run may print: aggregates only for a private profile, else rounds too."""
    out: dict[str, Any] = {"aggregates": rig.aggregates()}
    if not rig.private:
        out["rounds"] = [
            (r.utc.isoformat(), r.plan_action, r.dispatch_mode, round(r.soc_after, 2))
            for r in rig.log
        ]
    return out


def _retail(day: dt.date, local: dt.datetime) -> float:
    return round(0.30 + 0.0001 * local.hour, 4)


def _price_blocks(
    day: dt.date,
    scale: float = 1.0,
    price_days: dict[dt.date, dt.date] | None = None,
    override: dict[dt.datetime, float] | None = None,
) -> list[dict[str, Any]]:
    """The day's 96 published quarters in the price source's block shape."""
    if price_days is None:
        prices = inputs.prices_for(day)
    elif day in price_days:
        prices = inputs.relabel(price_days[day], day)
    else:
        raise ValueError(f"{day} has no public source day")
    return [
        synthetic_block(
            start.astimezone(AMS).isoformat(),
            (start + ROUND).astimezone(AMS).isoformat(),
            (override or {}).get(start, prices[start] * scale),
        )
        for start in inputs.day_quarters(day)
    ]
