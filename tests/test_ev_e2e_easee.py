"""End-to-end EV live path with a simulated Easee charger and a fake hass.

The real runner (``ShadowRunner._write_ev``), the real gated writer
(``async_write_ev_limit``) and the real status reader (``read_easee_status``)
run against a simulated charger that keeps a status word and a dynamic limit.
The test walks six steps (plugged in, awaiting_authorization, authorization,
charging, pause, departure) cycle by cycle on a fixed fake clock (no sleeps)
and records every service call.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import pytest

from custom_components.alpha_ems_manager import easee_status, ems_runner
from custom_components.alpha_ems_manager.const import EV_WRITE_TIME_TO_LIVE_MINUTES
from custom_components.alpha_ems_manager.coordinator import AlphaEmsCoordinator
from custom_components.alpha_ems_manager.easee_write import (
    WRITTEN,
    EvWriteState,
    async_write_ev_limit,
)
from custom_components.alpha_ems_manager.ems.execution.ev import ev_intent

T0 = datetime(2026, 1, 5, 21, 0, tzinfo=UTC)
CYCLE = timedelta(minutes=5)
QUARTER = timedelta(minutes=15)
DEVICE = "sim-easee-device"
STATUS_ENTITY = "sensor.sim_easee_status"
READBACK = "sensor.sim_easee_dynamic_limit"
CHARGE_KW = 7.0


class Clock:
    """A fixed, test-driven clock; ``ems_runner.datetime`` is patched onto it."""

    def __init__(self) -> None:
        self.now = T0

    def advance(self, delta: timedelta) -> None:
        self.now += delta


@dataclass
class SimEasee:
    """A simulated Easee charger: status word, dynamic limit, service calls."""

    plugged: bool = False
    authorized: bool = False
    refuse_authorization: bool = False
    #: A ``start`` takes effect only at the end of the cycle (charger latency).
    pending_start: bool = False
    #: Cycles a pending ``start`` needs before the charger is authorized.
    start_latency: int = 1
    _pending_cycles: int = 0
    #: The charger reports its configured limit before the EMS ever writes.
    limit: float = 16.0
    limit_written: bool = False
    calls: list[tuple[str, dict[str, Any], datetime]] = field(default_factory=list)
    clock: Clock | None = None

    @property
    def status(self) -> str:
        if not self.plugged:
            return "disconnected"
        if not self.authorized:
            return "awaiting_authorization"
        if not self.limit_written:
            return "awaiting_start"
        return "charging" if self.limit >= 6.0 else "paused"

    async def call(self, domain: str, service: str, data: dict, **_: Any) -> None:
        assert domain == "easee"
        assert self.clock is not None
        self.calls.append((service, dict(data), self.clock.now))
        if service == "set_charger_dynamic_limit":
            assert data["device_id"] == DEVICE
            assert data["time_to_live"] == EV_WRITE_TIME_TO_LIVE_MINUTES
            self.limit = float(data["current"])
            self.limit_written = True
        elif service == "action_command":
            assert data == {"device_id": DEVICE, "action_command": "start"}
            if self.status == "awaiting_authorization" and not (
                self.refuse_authorization
            ):
                self.pending_start = True
                self._pending_cycles = self.start_latency
        else:  # pragma: no cover - the writer must never call anything else
            raise AssertionError(service)

    def settle(self) -> None:
        """The charger applies a pending authorization between two cycles."""
        if self.pending_start:
            self._pending_cycles -= 1
            if self._pending_cycles <= 0:
                self.authorized = True
                self.pending_start = False

    def services(self, name: str | None = None) -> list[str]:
        return [c[0] for c in self.calls if name is None or c[0] == name]

    def hass(self) -> MagicMock:
        hass = MagicMock()
        hass.services.async_call = self.call
        hass.services.has_service.return_value = True

        def get(entity_id: str):
            if entity_id == STATUS_ENTITY:
                return SimpleNamespace(state=self.status, attributes={})
            if entity_id == READBACK:
                return SimpleNamespace(state=str(self.limit), attributes={})
            return None

        hass.states.get = get
        return hass


@pytest.fixture
def clock(monkeypatch) -> Clock:
    clk = Clock()

    class FakeDatetime(datetime):
        @classmethod
        def now(cls, tz=None):
            return clk.now if tz is None else clk.now.astimezone(tz)

    monkeypatch.setattr(ems_runner, "datetime", FakeDatetime)
    return clk


@pytest.fixture
def charger(monkeypatch, clock) -> SimEasee:
    sim = SimEasee(clock=clock)
    entry = SimpleNamespace(
        entity_id=STATUS_ENTITY,
        platform=easee_status.EASEE_PLATFORM,
        domain="sensor",
        translation_key=easee_status.STATUS_TRANSLATION_KEY,
    )
    monkeypatch.setattr(easee_status.er, "async_get", lambda _h: object())
    monkeypatch.setattr(
        easee_status.er,
        "async_entries_for_device",
        lambda _reg, device_id: [entry] if device_id == DEVICE else [],
    )
    return sim


def _coordinator(sim: SimEasee) -> MagicMock:
    coord = MagicMock(spec=AlphaEmsCoordinator)
    coord.hass = sim.hass()
    coord.entry = SimpleNamespace(
        data={},
        options={
            "ev_control_enabled": True,
            "ev_control_stage": "live",
            "ev_charger_device": DEVICE,
            "ev_limit_readback_entity": READBACK,
        },
    )
    coord.control_mode = "active"
    coord.ev_charge_now = False
    return coord


class Harness:
    """Drives the real runner one cycle at a time against the simulated charger."""

    def __init__(self, sim: SimEasee, clock: Clock) -> None:
        self.sim = sim
        self.clock = clock
        self.coord = _coordinator(sim)
        self.runner = ems_runner.ShadowRunner()
        self.statuses: list[str] = []

    def cycle(self, planned_kw: float, reason_off: str | None = None) -> None:
        """One 5-minute runner cycle with the given planned power for now."""
        intent = ev_intent(
            planned_kw, None, now=self.clock.now, min_kw=1.4, max_kw=11.0
        )
        self.runner.ev_plan = ems_runner.EvDevicePlan(
            intent, planned_kw, None, reason_off, 1
        )
        self.runner._ev_charging = self.sim.status == "charging"
        asyncio.run(self.runner._write_ev(self.coord))
        self.sim.settle()
        self.statuses.append(self.sim.status)
        self.clock.advance(CYCLE)

    def quarter(self, planned_kw: float, reason_off: str | None = None) -> None:
        for _ in range(QUARTER // CYCLE):
            self.cycle(planned_kw, reason_off)


def _planned_quarters(sim: SimEasee, planned: list[tuple[datetime, datetime]]) -> bool:
    return all(
        any(start <= at < end for start, end in planned)
        for service, data, at in sim.calls
        if service == "set_charger_dynamic_limit" and data["current"] > 0.0
    )


def test_happy_path_six_steps(charger: SimEasee, clock: Clock) -> None:
    h = Harness(charger, clock)
    runner, sim = h.runner, charger

    # Step 1: plugged in. Nothing is planned yet; the charger is untouched.
    sim.plugged = True
    h.quarter(0.0, "below_min")
    assert sim.status == "awaiting_authorization"
    assert sim.calls == []

    # Step 2: awaiting_authorization in the first planned quarter. The release
    # (start) goes out exactly once, before the limit write.
    q1_start = clock.now
    h.cycle(CHARGE_KW)
    assert h.statuses[-1] == "charging"
    assert sim.services() == ["action_command", "set_charger_dynamic_limit"]
    assert sim.calls[0][1] == {"device_id": DEVICE, "action_command": "start"}

    # Step 3: authorization is confirmed by the read-back: the charger status
    # moved on and its limit equals the written limit.
    written = sim.limit
    assert sim.authorized is True
    assert sim.limit_written and written >= 6.0
    assert runner.ev_write.last_result.status == WRITTEN
    assert runner.ev_write.last_written == written
    assert runner.ev_write.last_readback == written
    assert (
        easee_status.read_easee_status(h.coord.hass, h.coord.entry.options)
        == "charging"
    )

    # Step 4: charging through two planned quarters. No second release; limit
    # writes (renewals of the same value) happen only inside planned quarters.
    h.cycle(CHARGE_KW)
    h.cycle(CHARGE_KW)
    h.quarter(CHARGE_KW)
    q2_end = clock.now
    assert set(h.statuses[-6:]) == {"charging"}
    assert sim.services("action_command") == ["action_command"]
    limit_writes = [c for c in sim.calls if c[0] == "set_charger_dynamic_limit"]
    assert len(limit_writes) >= 2
    assert {c[1]["current"] for c in limit_writes} == {written}
    assert _planned_quarters(sim, [(q1_start, q2_end)])

    # Step 5: pause in an unplanned quarter. The hold (limit 0) is written once
    # and read back; no further write follows within that quarter.
    calls_before_pause = len(sim.calls)
    h.cycle(0.0, "below_min")
    assert len(sim.calls) == calls_before_pause + 1
    assert sim.calls[-1][0] == "set_charger_dynamic_limit"
    assert sim.calls[-1][1]["current"] == 0.0
    assert sim.limit == 0.0
    assert sim.status == "paused"
    assert runner.ev_write.last_result.status == WRITTEN
    assert runner.ev_write.last_written == 0.0
    assert runner.ev_write.last_readback == 0.0
    h.cycle(0.0, "below_min")
    h.cycle(0.0, "below_min")
    assert len(sim.calls) == calls_before_pause + 1

    # Step 6: departure. The car leaves and the plan ends: nothing is sent, not
    # a release, not a limit and not a keep-alive of the hold. Four quarters
    # span more than the renewal point of the written hold.
    calls_before_departure = len(sim.calls)
    sim.plugged = False
    h.quarter(0.0, "after_departure")
    h.quarter(0.0, "after_departure")
    h.quarter(0.0, "after_departure")
    h.quarter(0.0, "after_departure")
    assert sim.status == "disconnected"
    assert len(sim.calls) == calls_before_departure
    # The whole walk: one release, charging limits only in planned quarters.
    assert sim.services("action_command") == ["action_command"]
    assert _planned_quarters(sim, [(q1_start, q2_end)])


def test_hold_is_still_renewed_while_the_car_is_plugged_in(
    charger: SimEasee, clock: Clock
) -> None:
    """The departure rule must not drop the keep-alive of a plugged-in hold."""
    h = Harness(charger, clock)
    charger.plugged = True
    h.cycle(CHARGE_KW)
    h.cycle(0.0, "below_min")
    holds = len(charger.calls)
    h.quarter(0.0, "below_min")
    h.quarter(0.0, "below_min")
    renewals = charger.calls[holds:]
    assert renewals
    assert all(c[0] == "set_charger_dynamic_limit" for c in renewals)
    assert {c[1]["current"] for c in renewals} == {0.0}


def test_release_is_sent_once_while_authorization_is_slow(
    charger: SimEasee, clock: Clock
) -> None:
    """The charger stays in awaiting_authorization for several cycles while the
    planned power (so the limit) keeps changing: still exactly one start."""
    charger.start_latency = 4
    charger.plugged = True
    h = Harness(charger, clock)
    for kw in (6.0, 7.0, 8.0, 9.0):
        h.cycle(kw)
    assert h.statuses[:3] == ["awaiting_authorization"] * 3
    assert (
        charger.services("set_charger_dynamic_limit")
        == ["set_charger_dynamic_limit"] * 4
    )
    assert charger.services("action_command") == ["action_command"]
    assert h.statuses[-1] == "charging"


def test_limits_above_zero_only_inside_planned_quarters(
    charger: SimEasee, clock: Clock
) -> None:
    """Planned, gap, planned: the gap gets a hold, never a charging limit."""
    charger.plugged = True
    h = Harness(charger, clock)
    start = clock.now
    h.quarter(CHARGE_KW)
    gap_start = clock.now
    h.quarter(0.0, "below_min")
    gap_end = clock.now
    h.quarter(CHARGE_KW)
    gap = [c for c in charger.calls if gap_start <= c[2] < gap_end]
    assert gap
    assert all(c[1].get("current") == 0.0 for c in gap)
    assert _planned_quarters(
        charger, [(start, gap_start), (gap_end, gap_end + QUARTER)]
    )
    assert max(c[1]["current"] for c in charger.calls if "current" in c[1]) > 0.0


def test_shadow_stage_sends_nothing_through_the_runner(
    charger: SimEasee, clock: Clock
) -> None:
    charger.plugged = True
    h = Harness(charger, clock)
    h.coord.entry.options["ev_control_stage"] = "shadow"
    h.quarter(CHARGE_KW)
    h.quarter(0.0, "below_min")
    assert charger.calls == []


def test_shadow_stage_sends_nothing_through_the_writer(
    charger: SimEasee, clock: Clock
) -> None:
    """The writer has its own stage gate, independent of the runner's."""
    charger.plugged = True
    coord = _coordinator(charger)
    options = dict(coord.entry.options, ev_control_stage="shadow")
    state = EvWriteState()
    intent = ev_intent(CHARGE_KW, None, now=clock.now, min_kw=1.4, max_kw=11.0)

    async def read() -> float:
        return charger.limit

    result = asyncio.run(
        async_write_ev_limit(
            coord.hass,
            intent,
            options,
            control_mode="active",
            state=state,
            read_limit=read,
            now=clock.now,
        )
    )
    assert (result.status, result.detail) == ("skipped", "ev_shadow")
    assert charger.calls == []
