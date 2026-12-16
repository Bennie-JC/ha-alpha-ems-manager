"""Synthetic trusted state and gap steps for every self-learning component.

Standard library plus the integration's own learners. Every number is invented
and round; no household data. Built on ``learned_seed`` (same store key
templates and envelope shape). Each ``Learner`` names its module and store
section, builds a trusted state, runs the learner's own step on a gap of
unavailable inputs and reads back the trusted values that must survive.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace
from typing import Any

from custom_components.alpha_ems_manager.const import (
    AIRCO_THERMAL_B,
    EMS_STORAGE_KEY,
    EMS_STORE_DATA_KEY,
)
from custom_components.alpha_ems_manager.ems.forecast import (
    challenger,
    weather_errors,
)
from custom_components.alpha_ems_manager.ems.forecast.battery_learn import (
    BatteryEstimate,
)
from custom_components.alpha_ems_manager.ems.forecast.cop_learn import (
    CopParams,
    gate_cop,
)
from custom_components.alpha_ems_manager.ems.forecast.efficiency_resolve import (
    last_trusted_from_mapping,
    resolve_efficiency,
)
from custom_components.alpha_ems_manager.ems.forecast.load import (
    N_BUCKETS,
    BiasCorrectedLoadForecaster,
)
from custom_components.alpha_ems_manager.ems.forecast.state import (
    LEARNED_STATE_VERSION,
    LearnedState,
)
from custom_components.alpha_ems_manager.ems_runtime import learned as learned_rt
from custom_components.alpha_ems_manager.ems_runtime import load_models

from . import learned_seed

TODAY = date(2026, 8, 19)
NOW = datetime(2026, 8, 19, 7, 0, tzinfo=UTC)
ENTRY_ID = "persist_entry"

#: Previous learned-state layout versions (see ``ems/forecast/state.py``).
LAYOUT_NO_BATTERY = 1
LAYOUT_NO_WEATHER = 2


def ems_key(entry_id: str = ENTRY_ID) -> str:
    return EMS_STORAGE_KEY.format(entry_id=entry_id)


def envelope(data: dict[str, Any], minor: int = 1) -> dict[str, Any]:
    """Storage envelope of the EMS learned store (same shape as learned_seed)."""
    return learned_seed._envelope(ems_key(), 1, data, minor)


@dataclass(frozen=True)
class Learner:
    """One learner: where it lives and how its trusted values are exercised."""

    id: str
    module: str
    section: str
    trusted: Callable[[], LearnedState]
    #: Run the learner's own step on a gap of unavailable inputs.
    gap: Callable[[LearnedState], Awaitable[LearnedState]]
    #: The trusted values that must survive, as plain comparable data.
    values: Callable[[LearnedState], Any]
    #: Raw payload (dict) written by a previous storage layout.
    previous_layout: Callable[[], dict[str, Any]]
    #: What ``values`` must return after loading ``previous_layout``.
    previous_values: Callable[[], Any]
    #: Values that must survive a gap, when they differ from ``values`` (the
    #: live round trip is cleared on thin evidence by design: the trusted
    #: value then lives in ``last_trusted``).
    gap_values: Callable[[LearnedState], Any] | None = None


def _state(**sections: Any) -> LearnedState:
    return LearnedState(**sections)


# --------------------------------------------------------------------- battery

#: The trusted battery model: round trip from 4 valid windows, standby from the
#: whole history and a capacity learned without a configured one is NOT used
#: here (the configured capacity is set, so capacity is a kept learned value).
TRUSTED_BATTERY = BatteryEstimate(
    standby_w=25.0,
    round_trip=0.85,
    capacity_kwh=10.0,
    charge_eff=0.92,
    discharge_eff=0.92,
    confidence={
        "standby_w": 0.75,
        "round_trip": 0.5,
        "charge_eff": 0.25,
        "discharge_eff": 0.25,
    },
    round_trip_raw=0.9,
    round_trip_visible=0.9,
    inverter_efficiency=0.97,
    windows_valid=4,
    windows_skipped=1,
    days_used=28,
    days_skipped=0,
    # The proven round trip the planner falls back on (``resolve_efficiency``).
    last_trusted={"value_pct": 85.0, "confidence": 0.5, "day": "2026-08-18"},
)

#: Battery section as the beta.40-era layout stored it: no windows, no loss
#: accounting, no provenance fields (all optional in today's dataclass).
PREVIOUS_BATTERY = {
    "standby_w": 25.0,
    "round_trip": 0.85,
    "capacity_kwh": 10.0,
    "charge_eff": 0.92,
    "discharge_eff": 0.92,
    "confidence": {"standby_w": 0.75, "round_trip": 0.5},
    "round_trip_raw": 0.9,
}


def trusted_battery_state() -> LearnedState:
    return _state(battery=dataclasses.asdict(TRUSTED_BATTERY))


class _FakeBatteryStore:
    def __init__(self) -> None:
        self.saved: LearnedState | None = None

    def async_save(self, state: LearnedState) -> None:
        self.saved = state


async def battery_gap(state: LearnedState, monkeypatch: Any) -> LearnedState:
    """Run the real daily ``learn_battery`` on a day set without samples.

    Unavailable sensors leave no consistent days, so the estimate comes back
    empty and the job's own keep rules decide what survives.
    """
    info = {
        "days_used": 0,
        "days_skipped": 0,
        "mixed_meter_devices": False,
        "match": "none",
        "legacy_days_used": 0,
    }
    monkeypatch.setattr(learned_rt, "all_days", lambda coord: [])
    monkeypatch.setattr(
        learned_rt, "select_consistent_days", lambda *a, **k: ([], info)
    )
    # ``learn_battery`` stamps ``last_trusted`` with the local date.
    monkeypatch.setattr(learned_rt.dt_util, "now", lambda: NOW)
    store = _FakeBatteryStore()

    async def run_in_executor(func: Callable[[], Any]) -> Any:
        return func()

    coord = SimpleNamespace(
        hass=SimpleNamespace(
            data={EMS_STORE_DATA_KEY: {ENTRY_ID: store}},
            async_add_executor_job=run_in_executor,
        ),
        entry=SimpleNamespace(entry_id=ENTRY_ID),
        config=SimpleNamespace(battery_capacity_kwh=10.0),
        source_tag={},
        inverter_profile=None,
        ems_learned=state,
        learned_battery=None,
    )
    learned_rt.restore_learned_battery(coord)
    assert coord.learned_battery is not None, "battery section was not restored"
    await learned_rt.learn_battery(coord)
    # The job swallows every error: prove that it really ran and saved.
    assert store.saved is not None, "learn_battery did not save"
    assert coord.ems_learned is store.saved
    return coord.ems_learned


def battery_values(*names: str) -> Callable[[LearnedState], Any]:
    def values(state: LearnedState) -> Any:
        return {name: state.battery.get(name) for name in names}

    return values


def resolved_round_trip(state: LearnedState) -> Any:
    """The round-trip efficiency the planner resolves from the battery section."""
    battery = state.battery
    confidence = (battery.get("confidence") or {}).get("round_trip")
    return resolve_efficiency(
        90.0,
        None,
        battery.get("round_trip"),
        confidence,
        windows_valid=battery.get("windows_valid"),
        last_trusted=last_trusted_from_mapping(battery.get("last_trusted")),
        today=TODAY,
    )


def round_trip_trusted_values(state: LearnedState) -> Any:
    """Stored ``last_trusted`` and the value the resolver returns from it."""
    return {
        "last_trusted": state.battery.get("last_trusted"),
        "resolved_pct": resolved_round_trip(state).value_pct,
    }


# ----------------------------------------------------------------- weather error


def _bucket(n: int, bias: float, sigma: float, **extra: Any) -> dict[str, Any]:
    return {"n": n, "bias_k": bias, "sigma_k": sigma, **extra}


TRUSTED_ERROR_TABLE = {
    "0": _bucket(60, 0.5, 1.0, last_trusted_day="2026-08-18"),
    "6": _bucket(60, -0.5, 1.5, last_trusted_day="2026-08-18"),
    "12": _bucket(60, 0.25, 2.0, last_trusted_day="2026-08-18"),
}
#: The layout before ``kept`` and ``last_trusted_day``: only n, bias and sigma.
PREVIOUS_ERROR_TABLE = {
    "0": _bucket(60, 0.5, 1.0),
    "6": _bucket(60, -0.5, 1.5),
    "12": _bucket(60, 0.25, 2.0),
}


def trusted_weather_state() -> LearnedState:
    return _state(weather={"error_table": dict(TRUSTED_ERROR_TABLE)})


async def weather_gap(state: LearnedState) -> LearnedState:
    """A day without forecast issues or observations: no pairs in any bucket."""
    table = weather_errors.learn_error_table(
        [], {}, NOW.timestamp(), state.weather.get("error_table")
    )
    return dataclasses.replace(state, weather={**state.weather, "error_table": table})


def error_table_values(state: LearnedState) -> Any:
    table = state.weather.get("error_table") or {}
    return {
        key: (entry.get("bias_k"), entry.get("sigma_k"))
        for key, entry in table.items()
        if key in TRUSTED_ERROR_TABLE
    }


# ---------------------------------------------------------------------- COP

TRUSTED_COP = {
    "status": "learned",
    "heating": {
        "status": "learned",
        "c0": 3.0,
        "c1": 0.125,
        "last_trusted_day": "2026-08-10",
        "age_days": 0,
    },
    "cooling": {
        "status": "learned",
        "c0": 4.0,
        "c1": -0.0625,
        "last_trusted_day": "2026-08-10",
        "age_days": 0,
    },
}
#: The layout before ``last_trusted_day``/``age_days``: status and c0/c1 only.
PREVIOUS_COP = {
    "status": "learned",
    "heating": {"status": "learned", "c0": 3.0, "c1": 0.125},
    "cooling": {"status": "learned", "c0": 4.0, "c1": -0.0625},
}


def trusted_cop_state() -> LearnedState:
    return _state(thermal={"cop": dict(TRUSTED_COP)})


async def cop_gap(state: LearnedState) -> LearnedState:
    """No COP sample for the day (unavailable heat-pump sensors)."""
    prior = (CopParams(2.0, 0.0), CopParams(3.0, 0.0))
    result = gate_cop((), prior, prior, state.thermal.get("cop"), TODAY)
    return dataclasses.replace(state, thermal={**state.thermal, "cop": result})


def cop_values(state: LearnedState) -> Any:
    cop = state.thermal.get("cop") or {}
    return {
        mode: (cop.get(mode, {}).get("c0"), cop.get(mode, {}).get("c1"))
        for mode in ("heating", "cooling")
    }


# ------------------------------------------------------------------- load bias


class _FlatBase:
    """Base forecaster stub; the bias learner never calls it in these cases."""


def trusted_load_section() -> dict[str, Any]:
    learner = BiasCorrectedLoadForecaster(_FlatBase(), min_samples=2)  # type: ignore[arg-type]
    start = datetime(2026, 8, 3, 0, 0, tzinfo=UTC)
    for day in range(10):
        for quarter in range(N_BUCKETS):
            ts = start + timedelta(days=day, minutes=30 * quarter)
            learner.record(ts, 1.25, 1.0)
    return learner.to_state()


def trusted_load_state() -> LearnedState:
    return _state(load=trusted_load_section())


async def load_gap(state: LearnedState) -> LearnedState:
    """A day of quarters whose actual is missing, NaN or the forecast is zero."""
    learner = BiasCorrectedLoadForecaster.from_state(
        state.load,
        _FlatBase(),  # type: ignore[arg-type]
    )
    start = datetime(2026, 8, 14, 0, 0, tzinfo=UTC)
    nan = float("nan")
    for quarter in range(96):
        ts = start + timedelta(minutes=15 * quarter)
        learner.record(ts, nan, 1.0)
        learner.record(ts, 1.0, nan)
        learner.record(ts, 0.0, 0.0)
    return dataclasses.replace(state, load=learner.to_state())


def load_values(state: LearnedState) -> Any:
    return {
        "ratio": state.load.get("ratio"),
        "count": state.load.get("count"),
    }


#: Load section of the first layout: no ``resets`` counter.
def previous_load_section() -> dict[str, Any]:
    trusted = trusted_load_section()
    return {k: trusted[k] for k in ("ratio", "count", "errors")}


# ------------------------------------------------------------------- challenger

TRUSTED_GATE = {"streak": 12, "last_day": "2026-08-18", "switched": False}


def trusted_challenger_state() -> LearnedState:
    return _state(extra={challenger.GATE_KEY: dict(TRUSTED_GATE)})


async def challenger_gap(state: LearnedState) -> LearnedState:
    """Two days without a valid score: a pause within ``MAX_PAUSE_DAYS``."""
    gate = challenger.read_gate(state)
    for offset in (1, 2):
        gate = challenger.update(gate, None, date(2026, 8, 18) + timedelta(days=offset))
    return challenger.with_gate(state, gate)


def challenger_values(state: LearnedState) -> Any:
    gate = challenger.read_gate(state)
    return {"streak": gate["streak"], "switched": gate["switched"]}


# ------------------------------------------------------------------- airco RC

TRUSTED_RC = {"status": "learned", "a": 0.875, "b": AIRCO_THERMAL_B, "c": 0.5}


def trusted_rc_state() -> LearnedState:
    return _state(thermal={"rc": dict(TRUSTED_RC)})


async def rc_gap(state: LearnedState) -> LearnedState:
    """No indoor/airco observations: ``learn_rc`` must leave ``rc`` untouched."""
    coord = SimpleNamespace(ems_learned=state)
    assert load_models.learn_rc(coord) is False
    return coord.ems_learned


def rc_values(state: LearnedState) -> Any:
    rc = state.thermal.get("rc") or {}
    return {k: rc.get(k) for k in ("a", "b", "c")}


# ---------------------------------------------------------------------- table


def _payload(version: int, **sections: Any) -> dict[str, Any]:
    return {"version": version, **sections}


def learners(monkeypatch: Any) -> dict[str, Learner]:
    async def battery(state: LearnedState) -> LearnedState:
        return await battery_gap(state, monkeypatch)

    battery_previous = _payload(LAYOUT_NO_WEATHER, battery=dict(PREVIOUS_BATTERY))
    out: dict[str, Learner] = {}
    for name, fields in (
        ("battery_round_trip", ("round_trip", "charge_eff", "discharge_eff")),
        ("battery_standby", ("standby_w",)),
        ("battery_capacity", ("capacity_kwh",)),
    ):
        out[name] = Learner(
            id=name,
            module="ems/forecast/battery_learn.py",
            section="battery",
            trusted=trusted_battery_state,
            gap=battery,
            values=battery_values(*fields),
            previous_layout=lambda: dict(battery_previous),
            previous_values=lambda fields=fields: {
                f: PREVIOUS_BATTERY[f] for f in fields
            },
            gap_values=round_trip_trusted_values
            if name == "battery_round_trip"
            else None,
        )
    out["weather_error"] = Learner(
        id="weather_error",
        module="ems/forecast/weather_errors.py",
        section="weather.error_table",
        trusted=trusted_weather_state,
        gap=weather_gap,
        values=error_table_values,
        previous_layout=lambda: _payload(
            LEARNED_STATE_VERSION, weather={"error_table": dict(PREVIOUS_ERROR_TABLE)}
        ),
        previous_values=lambda: {
            k: (v["bias_k"], v["sigma_k"]) for k, v in PREVIOUS_ERROR_TABLE.items()
        },
    )
    out["heat_pump_cop"] = Learner(
        id="heat_pump_cop",
        module="ems/forecast/cop_learn.py",
        section="thermal.cop",
        trusted=trusted_cop_state,
        gap=cop_gap,
        values=cop_values,
        previous_layout=lambda: _payload(
            LAYOUT_NO_WEATHER, thermal={"cop": dict(PREVIOUS_COP)}
        ),
        previous_values=lambda: {"heating": (3.0, 0.125), "cooling": (4.0, -0.0625)},
    )
    out["load_bias"] = Learner(
        id="load_bias",
        module="ems/forecast/load.py",
        section="load",
        trusted=trusted_load_state,
        gap=load_gap,
        values=load_values,
        previous_layout=lambda: _payload(
            LAYOUT_NO_BATTERY, load=previous_load_section()
        ),
        previous_values=lambda: load_values(trusted_load_state()),
    )
    out["challenger_gate"] = Learner(
        id="challenger_gate",
        module="ems/forecast/challenger.py",
        section="extra.challenger",
        trusted=trusted_challenger_state,
        gap=challenger_gap,
        values=challenger_values,
        previous_layout=lambda: _payload(
            LAYOUT_NO_BATTERY, **{challenger.GATE_KEY: dict(TRUSTED_GATE)}
        ),
        previous_values=lambda: {"streak": 12, "switched": False},
    )
    out["airco_rc_reference"] = Learner(
        id="airco_rc_reference",
        module="ems_runtime/load_models.py",
        section="thermal.rc",
        trusted=trusted_rc_state,
        gap=rc_gap,
        values=rc_values,
        previous_layout=lambda: _payload(
            LAYOUT_NO_WEATHER, thermal={"rc": dict(TRUSTED_RC)}
        ),
        previous_values=lambda: rc_values(trusted_rc_state()),
    )
    return out


LEARNER_IDS = (
    "battery_round_trip",
    "battery_standby",
    "battery_capacity",
    "weather_error",
    "heat_pump_cop",
    "load_bias",
    "challenger_gate",
    "airco_rc_reference",
)
