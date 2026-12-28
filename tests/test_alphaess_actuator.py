"""AlphaEssActuator: permission, read-back, reset and the permit_battery read."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest
from homeassistant.core import HomeAssistant

from custom_components.alpha_ems_manager.alphaess_adapter import (
    AlphaEssActuator,
    ControlActionNotPermitted,
    actuate_battery,
    async_execute,
    battery_permission,
)
from custom_components.alpha_ems_manager.alphaess_device import (
    DISPATCH_MODE_SELECT,
    PERMITTED_SERVICES,
    plan_dispatch_arm,
)
from custom_components.alpha_ems_manager.const import (
    EXECUTION_INTENT_GRID_CHARGE,
    EXECUTION_INTENT_NET_EXPORT,
)
from custom_components.alpha_ems_manager.coordinator import SourceConfig
from custom_components.alpha_ems_manager.ems.execution.actuator import run_actuation
from custom_components.alpha_ems_manager.ems.execution.permission import (
    PermissionSafety,
)
from tests.dispatch_labels import STANDARD_MODE_LABELS, STANDARD_OPTIONS

ENTITY = "number.dispatch_power"


def _steps():
    return (SimpleNamespace(entity_id=ENTITY, value=-2000.0),)


def _run(mode, permit, owner, safety=None, read=None, reset=None):
    sent: list = []
    reports: list = []
    actuator = AlphaEssActuator(
        _steps(),
        sent.append,
        read or (lambda: {ENTITY: -2000.0}),
        reset,
    )
    permission = battery_permission(
        mode,
        permit,
        owner,
        safety or PermissionSafety(reserve_floor_kwh=1.0, soc_kwh=5.0),
    )
    result = actuate_battery(actuator, permission, reports.append, clock=lambda s: None)
    return result, sent, reports


def test_active_permitted_automatic_writes_and_verifies():
    result, sent, reports = _run("active", True, "automatic")
    assert result.status == "verified" and result.wrote
    assert len(sent) == 1 and reports == [result]


@pytest.mark.parametrize(
    ("mode", "permit", "owner"),
    [
        ("trial", True, "automatic"),
        ("off", True, "automatic"),
        ("active", False, "automatic"),
        ("active", True, "external"),
        ("active", True, "manual"),
    ],
)
def test_no_write_unless_active_permitted_and_owned(mode, permit, owner):
    result, sent, reports = _run(mode, permit, owner)
    assert result.status == "denied" and not result.wrote
    assert sent == [] and reports == [result]


@pytest.mark.parametrize(
    ("state", "floor", "raised", "soc", "allowed"),
    [
        # No emergency reserve: nothing to hold back.
        ("none", 0.0, False, 0.5, True),
        # Base reserve: allowed above the floor, denied below it.
        ("base_above", 2.0, False, 3.0, True),
        ("base_below", 2.0, False, 1.0, False),
        # Raised reserve: the higher effective floor wins over the base one.
        ("raised", 4.0, True, 3.0, False),
    ],
)
def test_the_three_reserve_states_with_the_raised_floor_winning(
    state, floor, raised, soc, allowed
):
    safety = PermissionSafety(
        reserve_floor_kwh=floor, reserve_raised=raised, soc_kwh=soc
    )
    result, sent, _ = _run("active", True, "automatic", safety)
    if allowed:
        assert result.status == "verified" and len(sent) == 1
    else:
        assert result.status == "denied" and result.reason == "safety_reserve"
        assert sent == []


def test_unverified_write_resets_only_when_reset_supplied():
    calls: list = []
    result, sent, _ = _run(
        "active",
        True,
        "automatic",
        read=lambda: {ENTITY: 0.0},
        reset=lambda: calls.append(1),
    )
    assert result.status == "fallback" and len(sent) == 2 and calls == [1]
    result, _, _ = _run("active", True, "automatic", read=lambda: None)
    assert result.status == "fallback"


class _Entry:
    def __init__(self, data=None, options=None):
        self.data = data or {}
        self.options = options or {}


@pytest.mark.parametrize(
    ("data", "options", "expected"),
    [
        ({}, {"permit_battery": True, "control_execution_enabled": False}, True),
        ({}, {"permit_battery": False, "control_execution_enabled": True}, False),
        ({}, {"control_execution_enabled": True}, True),
        ({}, {"control_execution_enabled": False}, False),
    ],
)
def test_permit_battery_overrides_old_flag(data, options, expected):
    cfg = SourceConfig.from_entry(_Entry(data, options))
    assert cfg.control_execution_enabled is expected


# -- through the real send site (async_execute) --------------------------------


def _record_services(hass):
    hass.states.async_set(
        DISPATCH_MODE_SELECT, STANDARD_OPTIONS[1], {"options": list(STANDARD_OPTIONS)}
    )
    calls: list = []

    async def record(call) -> None:
        calls.append((call.domain, call.service, call.data.get("entity_id"), call.data))

    for domain, service in PERMITTED_SERVICES:
        hass.services.async_register(domain, service, record)
    return calls


def _arm(power_kw):
    return plan_dispatch_arm(
        mode=2,
        mode_labels=STANDARD_MODE_LABELS,
        power_kw=power_kw,
        cutoff_soc_percent=95,
        duration_minutes=20,
    )


async def _actuate_through_send_site(
    hass, steps, intent, mode="active", owner="automatic"
):
    """Run the actuator with ``send`` wired to the real :func:`async_execute`."""
    loop = asyncio.get_running_loop()
    errors: list = []

    def send(batch):
        try:
            asyncio.run_coroutine_threadsafe(
                async_execute(hass, batch, intent=intent), loop
            ).result()
        except ControlActionNotPermitted as err:
            errors.append(err)
            raise

    def read():
        # The read-back echoes what the service calls wrote.
        return {c[2]: c[3]["value"] for c in calls if "value" in c[3]}

    calls = _record_services(hass)
    actuator = AlphaEssActuator(steps, send, read)
    permission = battery_permission(
        mode, True, owner, PermissionSafety(reserve_floor_kwh=1.0, soc_kwh=5.0)
    )
    result = await asyncio.to_thread(
        run_actuation, actuator, None, permission, clock=lambda s: None
    )
    return result, calls, errors


@pytest.mark.parametrize(
    ("power_kw", "intent"),
    [(-2.3, EXECUTION_INTENT_GRID_CHARGE), (2.3, EXECUTION_INTENT_NET_EXPORT)],
    ids=["charge", "admitted_export"],
)
async def test_charge_and_admitted_export_send_the_beta64_service_calls(
    hass: HomeAssistant, power_kw, intent
):
    steps = _arm(power_kw)
    # Reference: the unchanged send site called directly, as beta.64 did.
    reference = _record_services(hass)
    await async_execute(hass, steps, intent=intent)
    expected = list(reference)
    reference.clear()

    result, calls, errors = await _actuate_through_send_site(hass, steps, intent)

    assert errors == []
    assert result.status == "verified"
    assert calls == expected
    assert [c[:3] for c in calls] == [c[:3] for c in expected]
    assert len(expected) == len(steps)


async def test_a_wrong_way_dispatch_is_refused_at_the_send_site(hass: HomeAssistant):
    """A positive power under the charge intent never reaches a service."""
    result, calls, errors = await _actuate_through_send_site(
        hass, _arm(2.3), EXECUTION_INTENT_GRID_CHARGE
    )
    assert len(errors) == 1
    assert calls == []
    assert result.status == "fallback" and not result.wrote


@pytest.mark.parametrize("owner", ["external", "manual"])
@pytest.mark.parametrize("mode", ["active", "trial", "off"])
async def test_foreign_manual_trial_and_off_reach_no_service(
    hass: HomeAssistant, owner, mode
):
    result, calls, errors = await _actuate_through_send_site(
        hass, _arm(-2.3), EXECUTION_INTENT_GRID_CHARGE, mode=mode, owner=owner
    )
    assert result.status == "denied"
    assert calls == [] and errors == []


@pytest.mark.parametrize("mode", ["trial", "off"])
async def test_trial_and_off_reach_no_service_for_an_owned_dispatch(
    hass: HomeAssistant, mode
):
    result, calls, _ = await _actuate_through_send_site(
        hass, _arm(-2.3), EXECUTION_INTENT_GRID_CHARGE, mode=mode
    )
    assert result.status == "denied" and calls == []


# -- option serialize_control_writes (#4780) ------------------------------------


class _BlockingServices:
    """Register every permitted service; each call blocks until released."""

    def __init__(self, hass, *, fail: bool = False):
        self.release = asyncio.Event()
        self.started: list[str] = []
        self.active: dict[str, int] = {}
        self.max_active: dict[str, int] = {}
        self.fail = fail
        hass.states.async_set(
            DISPATCH_MODE_SELECT,
            STANDARD_OPTIONS[1],
            {"options": list(STANDARD_OPTIONS)},
        )
        for domain, service in PERMITTED_SERVICES:
            hass.services.async_register(domain, service, self._handle)

    async def _handle(self, call) -> None:
        entity = call.data["entity_id"]
        self.started.append(entity)
        self.active[entity] = self.active.get(entity, 0) + 1
        self.max_active[entity] = max(
            self.max_active.get(entity, 0), self.active[entity]
        )
        try:
            if self.fail:
                raise RuntimeError("boom")
            await self.release.wait()
        finally:
            self.active[entity] -= 1


async def _until(predicate) -> None:
    for _ in range(200):
        if predicate():
            return
        await asyncio.sleep(0)
    raise AssertionError("condition not reached")


async def test_overlapping_write_to_the_same_entity_is_skipped_and_counted(
    hass: HomeAssistant,
):
    from custom_components.alpha_ems_manager.alphaess_adapter import ControlWriteGuard

    services = _BlockingServices(hass)
    guard = ControlWriteGuard()
    steps = _arm(-2.3)
    first = asyncio.create_task(
        async_execute(
            hass, steps, intent=EXECUTION_INTENT_GRID_CHARGE, write_guard=guard
        )
    )
    await _until(lambda: len(services.started) == 1)
    second = asyncio.create_task(
        async_execute(
            hass, steps, intent=EXECUTION_INTENT_GRID_CHARGE, write_guard=guard
        )
    )
    # AC-5: the second run is not blocked: its next (other) entity is issued.
    await _until(lambda: len(services.started) == 2)
    assert services.started[0] != services.started[1]
    services.release.set()
    sent_first = await first
    sent_second = await second
    assert max(services.max_active.values()) == 1
    assert guard.skipped >= 1
    assert sent_first + sent_second + guard.skipped == 2 * len(steps)
    assert guard.in_flight == set()


async def test_without_the_guard_the_same_overlap_doubles_the_write(
    hass: HomeAssistant,
):
    """Mutation check: the option-off path is the unguarded loop."""
    services = _BlockingServices(hass)
    steps = _arm(-2.3)
    tasks = [
        asyncio.create_task(
            async_execute(hass, steps, intent=EXECUTION_INTENT_GRID_CHARGE)
        )
        for _ in range(2)
    ]
    await _until(lambda: len(services.started) == 2)
    assert max(services.max_active.values()) == 2
    services.release.set()
    await asyncio.gather(*tasks)


async def test_a_failing_write_releases_the_entity(hass: HomeAssistant):
    from custom_components.alpha_ems_manager.alphaess_adapter import ControlWriteGuard

    _BlockingServices(hass, fail=True)
    guard = ControlWriteGuard()
    with pytest.raises(RuntimeError):
        await async_execute(
            hass, _arm(-2.3), intent=EXECUTION_INTENT_GRID_CHARGE, write_guard=guard
        )
    assert guard.in_flight == set()
    assert guard.skipped == 0


async def test_a_cancelled_write_releases_the_entity(hass: HomeAssistant):
    from custom_components.alpha_ems_manager.alphaess_adapter import ControlWriteGuard

    services = _BlockingServices(hass)
    guard = ControlWriteGuard()
    task = asyncio.create_task(
        async_execute(
            hass, _arm(-2.3), intent=EXECUTION_INTENT_GRID_CHARGE, write_guard=guard
        )
    )
    await _until(lambda: len(services.started) == 1)
    assert len(guard.in_flight) == 1
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert guard.in_flight == set()


async def test_option_absent_default_and_sequential_guard_give_the_same_writes(
    hass: HomeAssistant,
):
    from custom_components.alpha_ems_manager.alphaess_adapter import ControlWriteGuard

    steps = _arm(-2.3)
    calls = _record_services(hass)
    await async_execute(hass, steps, intent=EXECUTION_INTENT_GRID_CHARGE)
    absent = list(calls)
    calls.clear()
    await async_execute(
        hass, steps, intent=EXECUTION_INTENT_GRID_CHARGE, write_guard=None
    )
    default = list(calls)
    calls.clear()
    guard = ControlWriteGuard()
    await async_execute(
        hass, steps, intent=EXECUTION_INTENT_GRID_CHARGE, write_guard=guard
    )
    assert absent == default == calls
    assert guard.skipped == 0


def test_the_coordinator_passes_a_guard_only_when_the_option_is_on():
    from custom_components.alpha_ems_manager.alphaess_adapter import ControlWriteGuard
    from custom_components.alpha_ems_manager.coordinator import (
        AlphaEmsCoordinator,
    )

    coordinator = SimpleNamespace(
        config=SimpleNamespace(serialize_control_writes=False),
        control_write_guard=ControlWriteGuard(),
    )
    pick = AlphaEmsCoordinator._control_write_guard
    # AC-C: on by default (missing key), an explicit False is off.
    assert (
        SourceConfig.__dataclass_fields__["serialize_control_writes"].default is True
    )
    absent = SourceConfig.from_entry(SimpleNamespace(data={}, options={}))
    explicit_off = SourceConfig.from_entry(
        SimpleNamespace(data={}, options={"serialize_control_writes": False})
    )
    explicit_on = SourceConfig.from_entry(
        SimpleNamespace(data={}, options={"serialize_control_writes": True})
    )
    assert absent.serialize_control_writes is True
    assert explicit_on.serialize_control_writes is True
    assert explicit_off.serialize_control_writes is False
    assert pick(coordinator) is None
    coordinator.config = absent
    assert pick(coordinator) is coordinator.control_write_guard
    coordinator.config = explicit_off
    assert pick(coordinator) is None


async def test_writes_to_different_entities_do_not_block_each_other(
    hass: HomeAssistant,
):
    """AC-5: with the guard on, an in-flight write holds only its own entity."""
    from custom_components.alpha_ems_manager.alphaess_adapter import ControlWriteGuard

    services = _BlockingServices(hass)
    guard = ControlWriteGuard()
    steps = _arm(-2.3)
    first = asyncio.create_task(
        async_execute(
            hass, steps[:1], intent=EXECUTION_INTENT_GRID_CHARGE, write_guard=guard
        )
    )
    await _until(lambda: len(services.started) == 1)
    second = asyncio.create_task(
        async_execute(
            hass, steps[1:2], intent=EXECUTION_INTENT_GRID_CHARGE, write_guard=guard
        )
    )
    # Both entities are in flight at the same time; nothing is skipped.
    await _until(lambda: len(services.started) == 2)
    assert guard.in_flight == {steps[0].entity_id, steps[1].entity_id}
    services.release.set()
    assert await first == 1 and await second == 1
    assert guard.skipped == 0
