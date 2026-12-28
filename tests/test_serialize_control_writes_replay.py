"""Replay of the observed "Already running" retriggers (#4780).

Source: the Home Assistant logbook and system log of one installation (30 h).
``automation.alphaess_update_force_charging_duration_2`` logged "Already running"
10 times and ``automation.alphaess_update_dispatch_power`` once; both run in mode
``single``. Each occurrence is a helper written twice within 0.3 to 2.7 s: the
integration's state write returns at once, the automation it starts keeps
running, so the second write lands inside the run. The table below holds only
the entity, the time of day (UTC, seconds) and the value of every logged write
of those pairs. Run durations are lower-bounded by the largest retrigger gap
(2.63 s for the duration automation, 0.33 s for the power automation); the fake
models them as 3.0 s and 1.0 s.

The fake runs on a virtual clock, never on the real one.
"""

from __future__ import annotations

import asyncio
import heapq

from homeassistant.core import HomeAssistant

from custom_components.alpha_ems_manager.alphaess_adapter import (
    HELPER_TRIGGERED_AUTOMATIONS,
    WRITE_SETTLE_TIMEOUT_S,
    ControlWriteGuard,
    async_execute,
)
from custom_components.alpha_ems_manager.alphaess_device import (
    DISPATCH_DURATION,
    DISPATCH_MODE_SELECT,
    DISPATCH_POWER,
    PERMITTED_SERVICES,
    SERVICE_SET_VALUE,
    CommandStep,
)
from custom_components.alpha_ems_manager.const import EXECUTION_INTENT_GRID_CHARGE
from tests.dispatch_labels import STANDARD_OPTIONS

AUTO_DURATION = HELPER_TRIGGERED_AUTOMATIONS[DISPATCH_DURATION]
AUTO_POWER = HELPER_TRIGGERED_AUTOMATIONS[DISPATCH_POWER]
RUN_S = {AUTO_DURATION: 3.0, AUTO_POWER: 1.0}
DAY = 86400.0


def _hms(h: int, m: int, s: float) -> float:
    return h * 3600 + m * 60 + s


# (day, seconds of day, entity, value): the first and the retriggering write.
_PAIRS = [
    (0, _hms(16, 57, 59.9586), DISPATCH_DURATION, 3.0),
    (0, _hms(16, 58, 2.5852), DISPATCH_DURATION, 2.5),
    (0, _hms(17, 7, 59.1780), DISPATCH_DURATION, 3.0),
    (0, _hms(17, 7, 59.9654), DISPATCH_DURATION, 2.5),
    (0, _hms(18, 10, 1.3573), DISPATCH_DURATION, 3.0),
    (0, _hms(18, 10, 1.9354), DISPATCH_DURATION, 2.5),
    (0, _hms(18, 22, 1.4819), DISPATCH_DURATION, 2.5),
    (0, _hms(18, 22, 2.0796), DISPATCH_DURATION, 3.0),
    (1, _hms(2, 34, 4.4359), DISPATCH_DURATION, 3.0),
    (1, _hms(2, 34, 5.0470), DISPATCH_DURATION, 2.5),
    (1, _hms(3, 38, 6.0590), DISPATCH_POWER, -7.0),
    (1, _hms(3, 38, 6.0615), DISPATCH_DURATION, 3.0),
    (1, _hms(3, 38, 6.3919), DISPATCH_POWER, -6.2),
    (1, _hms(3, 38, 6.3937), DISPATCH_DURATION, 2.5),
    (1, _hms(3, 48, 6.9704), DISPATCH_DURATION, 2.5),
    (1, _hms(3, 48, 8.5784), DISPATCH_DURATION, 3.0),
    (1, _hms(4, 38, 7.1475), DISPATCH_DURATION, 3.0),
    (1, _hms(4, 38, 8.5074), DISPATCH_DURATION, 2.5),
    (1, _hms(4, 45, 7.1633), DISPATCH_DURATION, 2.5),
    (1, _hms(4, 45, 8.2889), DISPATCH_DURATION, 3.0),
    (1, _hms(17, 23, 14.5687), DISPATCH_DURATION, 2.5),
    (1, _hms(17, 23, 15.3960), DISPATCH_DURATION, 3.0),
]
TIMELINE = [(d * DAY + t, e, v) for d, t, e, v in _PAIRS]
EXPECTED_RETRIGGERS = {AUTO_DURATION: 10, AUTO_POWER: 1}
# One episode = the writes that follow each other within 100 s (the quarter's
# setpoint change); its final setpoint per entity is the last value written.
EPISODES: list[list[tuple[float, str, float]]] = []
for _row in TIMELINE:
    if EPISODES and _row[0] - EPISODES[-1][-1][0] < 100.0:
        EPISODES[-1].append(_row)
    else:
        EPISODES.append([_row])


class VirtualClock:
    def __init__(self) -> None:
        self.now = 0.0
        self._queue: list = []
        self._n = 0

    def at(self, when: float, fn) -> None:
        heapq.heappush(self._queue, (when, self._n, fn))
        self._n += 1

    async def sleep(self, seconds: float) -> None:
        future = asyncio.get_running_loop().create_future()
        self.at(self.now + seconds, lambda: future.set_result(None))
        await future

    @staticmethod
    async def _settle() -> None:
        for _ in range(60):
            await asyncio.sleep(0)

    async def advance_to(self, when: float) -> None:
        await self._settle()
        while self._queue and self._queue[0][0] <= when:
            at, _, fn = heapq.heappop(self._queue)
            self.now = max(self.now, at)
            fn()
            await self._settle()
        self.now = max(self.now, when)
        await self._settle()


class FakeAutomations:
    """The two helper entities and their ``single``-mode automations."""

    def __init__(
        self, hass: HomeAssistant, clock: VirtualClock, run_s=None, *, publish=True
    ) -> None:
        self.hass = hass
        self.clock = clock
        self.publish = publish
        self.run_s = dict(run_s or RUN_S)
        self.retriggers = {AUTO_DURATION: 0, AUTO_POWER: 0}
        self.runs = {AUTO_DURATION: 0, AUTO_POWER: 0}
        self.running = {AUTO_DURATION: False, AUTO_POWER: False}
        self.written: list[tuple[str, float]] = []
        hass.states.async_set(
            DISPATCH_MODE_SELECT,
            STANDARD_OPTIONS[1],
            {"options": list(STANDARD_OPTIONS)},
        )
        for auto in self.running:
            self._publish(auto)
        for domain, service in PERMITTED_SERVICES:
            hass.services.async_register(domain, service, self._handle)

    def _publish(self, auto: str) -> None:
        if not self.publish:
            return
        self.hass.states.async_set(
            auto, "on", {"current": 1 if self.running[auto] else 0}
        )

    def prime(self, entity: str, value: float) -> None:
        self.hass.states.async_set(entity, str(value))

    async def _handle(self, call) -> None:
        entity = call.data["entity_id"]
        if call.service != "set_value" or entity not in HELPER_TRIGGERED_AUTOMATIONS:
            return
        value = float(call.data["value"])
        self.written.append((entity, value))
        old = self.hass.states.get(entity)
        if old is not None and float(old.state) == value:
            return  # no state change, no trigger (Home Assistant behaviour)
        self.hass.states.async_set(entity, str(value))
        auto = HELPER_TRIGGERED_AUTOMATIONS[entity]
        if self.running[auto]:
            self.retriggers[auto] += 1  # mode single: "Already running"
            return
        self.running[auto] = True
        self.runs[auto] += 1
        self._publish(auto)
        self.clock.at(self.clock.now + self.run_s[auto], lambda: self._end(auto))

    def _end(self, auto: str) -> None:
        self.running[auto] = False
        self._publish(auto)


async def _replay(hass: HomeAssistant, option_on: bool):
    clock = VirtualClock()
    fake = FakeAutomations(hass, clock)
    guard = ControlWriteGuard(sleep=clock.sleep) if option_on else None
    results = []
    for episode in EPISODES:
        expected: dict[str, float] = {}
        for _, entity, value in episode:
            expected[entity] = value
        # The logbook records state changes only, so the state before the first
        # write of an episode was another value than the one it wrote first.
        for entity, value in expected.items():
            fake.prime(entity, value)
        for when, entity, value in episode:
            await clock.advance_to(when)
            await async_execute(
                hass,
                (CommandStep(*SERVICE_SET_VALUE, entity, value),),
                intent=EXECUTION_INTENT_GRID_CHARGE,
                write_guard=guard,
            )
        await clock.advance_to(episode[-1][0] + 30.0)
        results.append(
            (expected, {e: float(hass.states.get(e).state) for e in expected})
        )
    return fake, guard, results


def test_the_reconstructed_sequence_has_the_logged_shape() -> None:
    assert len(EPISODES) == 10
    assert sum(1 for ep in EPISODES for _, e, _ in ep if e == DISPATCH_POWER) == 2
    gaps = [ep[1][0] - ep[0][0] for ep in EPISODES]
    assert max(gaps) < RUN_S[AUTO_DURATION]  # every second write lands inside a run


async def test_option_off_reproduces_the_logged_retriggers(hass: HomeAssistant):
    fake, guard, _ = await _replay(hass, option_on=False)
    assert guard is None
    assert fake.retriggers == EXPECTED_RETRIGGERS


async def test_option_on_gives_no_retrigger_and_keeps_every_final_setpoint(
    hass: HomeAssistant,
):
    fake, guard, results = await _replay(hass, option_on=True)
    assert fake.retriggers == {AUTO_DURATION: 0, AUTO_POWER: 0}
    for expected, actual in results:
        assert actual == expected  # the quarter's final setpoint arrived
    # Every second write of an episode arrived while the helper was held.
    assert guard.skipped == 11
    assert guard.held == set() and guard.pending == {} and guard.tasks == set()
    assert guard.in_flight == set()
    # Held writes were sent after the run: the helpers were written 22 times.
    assert len(fake.written) == len(TIMELINE)


async def test_a_run_that_never_ends_releases_the_helper_after_the_timeout(
    hass: HomeAssistant,
):
    clock = VirtualClock()
    fake = FakeAutomations(hass, clock, run_s={AUTO_DURATION: 1e9, AUTO_POWER: 1.0})
    guard = ControlWriteGuard(sleep=clock.sleep)
    fake.prime(DISPATCH_DURATION, 2.5)

    async def write(value: float) -> None:
        await async_execute(
            hass,
            (CommandStep(*SERVICE_SET_VALUE, DISPATCH_DURATION, value),),
            intent=EXECUTION_INTENT_GRID_CHARGE,
            write_guard=guard,
        )

    await write(3.0)
    await clock.advance_to(0.5)
    await write(2.5)  # held
    await write(4.0)  # held, replaces the previous pending value
    assert guard.skipped == 2
    await clock.advance_to(WRITE_SETTLE_TIMEOUT_S + 1.0)
    assert guard.held == set() or guard.tasks  # bounded: no hold forever
    await clock.advance_to(WRITE_SETTLE_TIMEOUT_S + 30.0)
    assert float(hass.states.get(DISPATCH_DURATION).state) == 4.0  # latest wins
    assert guard.held == set() and guard.pending == {}


async def test_no_hold_without_the_automation_entity(hass: HomeAssistant):
    clock = VirtualClock()
    FakeAutomations(hass, clock, publish=False)
    guard = ControlWriteGuard(sleep=clock.sleep)
    for value in (3.0, 2.5):
        await async_execute(
            hass,
            (CommandStep(*SERVICE_SET_VALUE, DISPATCH_DURATION, value),),
            intent=EXECUTION_INTENT_GRID_CHARGE,
            write_guard=guard,
        )
    assert guard.skipped == 0 and guard.held == set()
    assert float(hass.states.get(DISPATCH_DURATION).state) == 2.5


async def test_a_failing_held_write_frees_the_entity(hass: HomeAssistant):
    clock = VirtualClock()
    fake = FakeAutomations(hass, clock)
    guard = ControlWriteGuard(sleep=clock.sleep)
    fake.prime(DISPATCH_DURATION, 2.5)
    steps = lambda v: (CommandStep(*SERVICE_SET_VALUE, DISPATCH_DURATION, v),)  # noqa: E731
    await async_execute(
        hass, steps(3.0), intent=EXECUTION_INTENT_GRID_CHARGE, write_guard=guard
    )
    await async_execute(
        hass, steps(2.5), intent=EXECUTION_INTENT_GRID_CHARGE, write_guard=guard
    )
    assert guard.pending

    async def boom(call) -> None:
        raise RuntimeError("boom")

    hass.services.async_remove("input_number", "set_value")
    hass.services.async_register("input_number", "set_value", boom)
    await clock.advance_to(10.0)
    assert guard.held == set() and guard.pending == {}
