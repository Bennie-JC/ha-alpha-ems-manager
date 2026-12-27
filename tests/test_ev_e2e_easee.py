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
from itertools import pairwise
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import pytest

from custom_components.alpha_ems_manager import easee_status, ems_runner
from custom_components.alpha_ems_manager.const import EV_WRITE_TIME_TO_LIVE_MINUTES
from custom_components.alpha_ems_manager.coordinator import AlphaEmsCoordinator
from custom_components.alpha_ems_manager.easee_write import WRITTEN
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
        else:  # pragma: no cover - the writer must never call anything else
            raise AssertionError(service)

    def settle(self) -> None:
        """The charger applies a pending authorization between two cycles."""
        if self.pending_start:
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

    # Step 6: departure. The car leaves and the plan ends: no release, no limit
    # above 0 and no new value is sent. The only thing the writer still does is
    # keep the existing hold (0 A) alive when its time to live runs out half
    # way (a renewal of the same value, never more often than that).
    calls_before_departure = len(sim.calls)
    sim.plugged = False
    h.quarter(0.0, "after_departure")
    h.quarter(0.0, "after_departure")
    assert sim.status == "disconnected"
    after = sim.calls[calls_before_departure:]
    assert all(
        c[0] == "set_charger_dynamic_limit" and c[1]["current"] == 0.0 for c in after
    )
    renewal_gap = timedelta(minutes=EV_WRITE_TIME_TO_LIVE_MINUTES) / 2
    times = [sim.calls[calls_before_departure - 1][2]] + [c[2] for c in after]
    assert all(b - a >= renewal_gap for a, b in pairwise(times))
    # The whole walk: one release, charging limits only in planned quarters.
    assert sim.services("action_command") == ["action_command"]
    assert _planned_quarters(sim, [(q1_start, q2_end)])
