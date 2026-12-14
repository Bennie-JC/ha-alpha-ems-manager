"""Single writer per device and ownership yielding (invented data only).

For the battery, boiler, airco and EV charger at most one write path acts per
cycle, a user change makes the EMS yield, and the steering choice keeps the EMS
out while AlphaESS owns the battery. Only the rules that exist today are driven.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from custom_components.alpha_ems_manager import (
    airco_write,
    alphaess_adapter,
    boiler_write,
    easee_write,
)
from custom_components.alpha_ems_manager.alphaess_device import (
    plan_dispatch_power,
    plan_dispatch_stop,
)
from custom_components.alpha_ems_manager.const import CONTROL_MODE_ACTIVE
from custom_components.alpha_ems_manager.ems.execution.airco import AircoIntent
from custom_components.alpha_ems_manager.ems.execution.ev import EvIntent
from custom_components.alpha_ems_manager.ems.execution.external_writes import (
    ExternalWriteTracker,
    classify,
)
from custom_components.alpha_ems_manager.ems.execution.ownership import (
    Decision,
    OwnershipState,
    decide,
)
from custom_components.alpha_ems_manager.ems.execution.steering import Steering
from custom_components.alpha_ems_manager.ems.planner.fallback import (
    FallbackReason,
    choose,
)

from ...test_ems_write_sites import CHECKLIST, parse_block
from .conftest import ServiceCallRecorder

NOW = datetime(2026, 1, 5, 8, 0, tzinfo=UTC)
BOILER = "water_heater.synthetic_boiler"
AIRCO = "synthetic-airco"
CHARGER = "synthetic-charger"
OPTIONS = {
    "boiler_control_enabled": True,
    "boiler_device": BOILER,
    "airco_control_enabled": True,
    "airco_device": AIRCO,
    "ev_control_enabled": True,
    "ev_charger_device": CHARGER,
}


@pytest.fixture
def service_recorder() -> ServiceCallRecorder:
    """The shared recorder, with device states that follow the written values.

    The writers read the device back after a write, so a bare mock would make
    every write end in ``fallback``.
    """
    recorder = ServiceCallRecorder()
    states = {
        BOILER: SimpleNamespace(
            state="heat",
            attributes={"temperature": 40.0, "min_temp": 30.0, "max_temp": 70.0},
        ),
        AIRCO: SimpleNamespace(state="heat", attributes={"temperature": 21.0}),
    }
    recorder.hass.states.get = states.get
    record = recorder._record

    async def follow(domain, service, data, **kwargs) -> None:
        await record(domain, service, data, **kwargs)
        target = data.get("entity_id") or data.get("device_id")
        if domain in ("water_heater", "climate") and target in states:
            states[target].attributes["temperature"] = data["temperature"]

    recorder.hass.services.async_call.side_effect = follow
    return recorder


@pytest.fixture
def released(monkeypatch):
    monkeypatch.setattr(
        "custom_components.alpha_ems_manager.const.BOILER_CONTROL_EXECUTION_AVAILABLE",
        True,
    )
    monkeypatch.setattr(airco_write.const, "AIRCO_CONTROL_EXECUTION_AVAILABLE", True)
    monkeypatch.setattr(easee_write, "EV_CONTROL_EXECUTION_AVAILABLE", True)


def _cycle(hass, now=NOW, *, ev_read=(6.0, 6.0, 6.0), ev_state=None):
    """One cycle: every device writer once, plus the battery steps."""
    ev_state = ev_state if ev_state is not None else easee_write.EvWriteState()

    async def read():
        return ev_read

    async def run():
        results = {
            "boiler": await boiler_write.async_write_boiler_setpoint(
                hass,
                55.0,
                OPTIONS,
                control_mode=CONTROL_MODE_ACTIVE,
                ownership=Decision.WRITE,
                state=boiler_write.BoilerWriteState(),
                now=now,
                base_c=45.0,
            ),
            "airco": await airco_write.async_write_airco_setpoint(
                hass,
                AircoIntent("heat", 1.0, now),
                OPTIONS,
                control_mode=CONTROL_MODE_ACTIVE,
                ownership=Decision.WRITE,
                state=airco_write.AircoWriteState(),
                now=now,
                base_c=21.0,
            ),
            "ev": await easee_write.async_write_ev_limit(
                hass,
                EvIntent(True, 4140.0, 6.0, now),
                OPTIONS,
                control_mode=CONTROL_MODE_ACTIVE,
                state=ev_state,
                read_limit=read,
                now=now,
            ),
        }
        for step in plan_dispatch_power(-1.0):
            await hass.services.async_call(
                step.domain, step.service, {"entity_id": step.entity_id}
            )
        return results

    return asyncio.run(run())


def test_each_target_is_written_by_one_writer_per_cycle(released, service_recorder):
    results = _cycle(service_recorder.hass)
    assert {r.status for k, r in results.items()} == {"written"}
    targets = service_recorder.targets()
    # Every writer really acted, so the uniqueness check is not vacuous.
    assert len(targets) == 4
    assert BOILER in targets and AIRCO in targets and CHARGER in targets
    assert len(set(targets)) == len(targets)


def test_second_cycle_writes_nothing_twice(released, service_recorder):
    """The same state object does not rewrite an unchanged value."""
    hass = service_recorder.hass
    boiler_state = boiler_write.BoilerWriteState()

    async def run():
        out = []
        for _ in range(2):
            out.append(
                await boiler_write.async_write_boiler_setpoint(
                    hass,
                    55.0,
                    OPTIONS,
                    control_mode=CONTROL_MODE_ACTIVE,
                    ownership=Decision.WRITE,
                    state=boiler_state,
                    now=NOW,
                    base_c=45.0,
                )
            )
        return out

    first, second = asyncio.run(run())
    assert (first.status, second.status) == ("written", "unchanged")
    assert service_recorder.targets() == [BOILER]


def test_user_change_yields_then_ems_writes_after_the_window():
    state = OwnershipState()
    decision, state = decide(state, 55.0, 60.0, NOW, tolerance=0.5)
    assert decision is Decision.YIELD
    assert state.yield_until is not None
    # Inside the window: still yielding, the device is not even compared.
    mid = state.yield_until - timedelta(seconds=1)
    decision, state = decide(state, 55.0, 55.0, mid, tolerance=0.5)
    assert decision is Decision.YIELD
    until = state.yield_until
    decision, state = decide(state, 55.0, 60.0, until, tolerance=0.5)
    assert decision is Decision.WRITE
    assert state.yield_until is None


def test_boiler_and_airco_make_no_call_while_yielding(released, service_recorder):
    hass = service_recorder.hass

    async def run():
        boiler = await boiler_write.async_write_boiler_setpoint(
            hass,
            55.0,
            OPTIONS,
            control_mode=CONTROL_MODE_ACTIVE,
            ownership=Decision.YIELD,
            state=boiler_write.BoilerWriteState(),
            now=NOW,
            base_c=45.0,
        )
        airco = await airco_write.async_write_airco_setpoint(
            hass,
            AircoIntent("heat", 1.0, NOW),
            OPTIONS,
            control_mode=CONTROL_MODE_ACTIVE,
            ownership=Decision.YIELD,
            state=airco_write.AircoWriteState(),
            now=NOW,
            base_c=21.0,
        )
        return boiler, airco

    boiler, airco = asyncio.run(run())
    assert boiler.status == boiler_write.YIELD
    assert airco.status == airco_write.YIELD
    assert service_recorder.calls == []


def test_ev_yields_to_an_external_change_until_the_window_passes(
    released, service_recorder
):
    hass = service_recorder.hass
    state = easee_write.EvWriteState()
    first = _cycle(hass, ev_state=state)
    assert first["ev"].status == "written"
    service_recorder.calls.clear()

    # A user set the charger to 10 A; the EMS wants 8 A now.
    def write(now, read):
        async def read_limit():
            # After the EMS wrote its 8 A the charger reports that value.
            return (8.0, 8.0, 8.0) if service_recorder.calls else read

        return asyncio.run(
            easee_write.async_write_ev_limit(
                hass,
                EvIntent(True, 5520.0, 8.0, now),
                OPTIONS,
                control_mode=CONTROL_MODE_ACTIVE,
                state=state,
                read_limit=read_limit,
                now=now,
            )
        )

    external = (10.0, 10.0, 10.0)
    assert write(NOW, external).detail == "yield_external"
    assert state.ownership.yield_until == NOW + easee_write.EV_YIELD_FOR
    inside = NOW + easee_write.EV_YIELD_FOR - timedelta(minutes=1)
    assert write(inside, external).detail == "yield_external"
    assert service_recorder.calls == []
    after = NOW + easee_write.EV_YIELD_FOR
    assert write(after, external).status == "written"
    assert service_recorder.targets() == [CHARGER]


def test_classify_user_own_and_automation():
    own = {"ctx-own"}
    assert classify("ctx-user", "user-1", None, own.__contains__) == "user"
    assert classify("ctx-own", None, None, own.__contains__) is None
    assert classify("ctx-own", "user-1", None, own.__contains__) is None
    assert classify("ctx-x", None, "parent", own.__contains__) == "automation"


def test_tracker_reports_only_external_writes_to_the_owner():
    class Owner:
        def __init__(self):
            self.seen = []

        def observe(self, now, sources):
            self.seen.append((now, sources))

    owner = Owner()
    tracker = ExternalWriteTracker(owner, {"ctx-own"}.__contains__)
    assert tracker.handle("number.dev", "ctx-own", None, None, 1.0) is None
    assert owner.seen == []
    assert tracker.handle("number.dev", "ctx-u", "user-1", None, 2.0) == "user"
    assert owner.seen == [(2.0, {"user:number.dev"})]


def test_alphaess_own_steering_keeps_the_ems_plan_out():
    choice = choose(Steering.ALPHAESS_OWN, None, 0)
    assert choice.reason is FallbackReason.STEERING_OWN
    assert choice.source == "alphaess_own"
    # Control: the same inputs under EMS steering do not select the own mode
    # for the steering reason, so the assertion above is the steering at work.
    assert choose(Steering.EMS_LP, None, 0).reason is not FallbackReason.STEERING_OWN


def test_ems_steps_stay_inside_the_capability_barrier():
    steps = plan_dispatch_power(-1.0) + plan_dispatch_stop()
    assert len(steps) == 2
    assert alphaess_adapter.steps_outside_capability(steps) == ()


def test_write_site_ids_match_the_writers_driven_here():
    listed = {i for i, _c in parse_block(CHECKLIST.read_text(encoding="utf-8"))}
    for module, func in (
        ("boiler_write.py", "async_write_boiler_setpoint"),
        ("airco_write.py", "async_write_airco_setpoint"),
        ("easee_write.py", "async_write_ev_limit.call"),
    ):
        assert f"{module}::{func}::async_call" in listed
        assert callable(
            getattr(
                {
                    "boiler_write.py": boiler_write,
                    "airco_write.py": airco_write,
                    "easee_write.py": easee_write,
                }[module],
                func.split(".")[0],
            )
        )


# -- runner dispatch: one plan per cycle, trial publishes, active dispatches ----


def _runner_cycle(service_recorder, mode):
    """One runner dispatch of the boiler and the airco under ``mode``."""
    from custom_components.alpha_ems_manager import ems_runner

    runner = ems_runner.ShadowRunner()
    coordinator = SimpleNamespace(
        hass=service_recorder.hass,
        entry=SimpleNamespace(data={}, options=OPTIONS),
        control_mode=mode,
    )
    boiler = SimpleNamespace(t_min_c=45.0, t_max_c=60.0)
    airco = SimpleNamespace(
        t_out_c=(5.0,), heat_below_c=15.0, cool_above_c=25.0, start_temp_c=21.0
    )
    inputs = SimpleNamespace(boiler=boiler, airco=airco)
    outcome = SimpleNamespace(
        status=ems_runner.STATUS_OK,
        plan=SimpleNamespace(loads={"boiler_buffer": (3.0,), "airco": (1.0,)}),
    )

    async def run():
        await runner._write_boiler(coordinator, NOW, inputs, outcome)
        await runner._write_airco(coordinator, NOW, inputs, outcome)

    asyncio.run(run())
    return runner


def test_trial_publishes_would_write_for_boiler_and_airco_without_calls(
    released, service_recorder
):
    runner = _runner_cycle(service_recorder, "trial")
    assert runner.would_write == {
        "boiler": {"would_write": True, "mode": "trial"},
        "airco": {"would_write": True, "mode": "trial"},
    }
    assert service_recorder.calls == []


def test_off_mode_makes_no_call_either(released, service_recorder):
    _runner_cycle(service_recorder, "off")
    assert service_recorder.calls == []


def test_active_with_permit_dispatches_boiler_and_airco(released, service_recorder):
    runner = _runner_cycle(service_recorder, "active")
    assert runner.would_write["boiler"]["mode"] == "active"
    assert {d for d, _s, _t in service_recorder.calls} == {"water_heater", "climate"}
    assert BOILER in service_recorder.targets()
    assert AIRCO in service_recorder.targets()
    assert runner.boiler_write.last_written_c is not None


def test_active_without_permit_makes_no_call(released, service_recorder):
    from custom_components.alpha_ems_manager import ems_runner

    runner = ems_runner.ShadowRunner()
    options = {**OPTIONS, "boiler_control_enabled": False}
    coordinator = SimpleNamespace(
        hass=service_recorder.hass,
        entry=SimpleNamespace(data={}, options=options),
        control_mode="active",
    )
    inputs = SimpleNamespace(boiler=SimpleNamespace(t_min_c=45.0, t_max_c=60.0))
    outcome = SimpleNamespace(
        status=ems_runner.STATUS_OK,
        plan=SimpleNamespace(loads={"boiler_buffer": (3.0,)}),
    )
    asyncio.run(runner._write_boiler(coordinator, NOW, inputs, outcome))
    assert service_recorder.calls == []
