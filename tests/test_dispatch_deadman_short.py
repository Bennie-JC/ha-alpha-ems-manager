"""Hotfix beta.77.1: the dispatch dead-man is 180 s, renewed every 60 s.

Every discharge-limiting dispatch must expire at most 180 s after its last write,
so a hold cannot outlive Home Assistant by twenty-odd minutes when a grid outage
takes both down. The dead-man goes through the duration helper; the single
guarded raw path for the dispatch time register is covered by the refusal tests
below. Nothing may ever write registers 0x0712 or 0x084F, and 0x0850 is written
only by the managed backup reserve writer (D-0380).

Test map (issue #2946, as amended by its comments):

* AC-1  ``test_every_dispatch_writer_writes_at_most_180_seconds``
* AC-2  ``test_the_hold_is_renewed_every_60_seconds``,
        ``test_a_tick_delayed_by_120_seconds_does_not_lapse_the_hold``
* AC-3  ``test_the_last_dispatch_expires_within_180_seconds_of_the_last_write``
* AC-4  ``test_legacy_20_and_25_minutes_are_recognised_as_own``,
        ``test_a_legacy_dispatch_is_still_our_floor_hold_after_an_upgrade``
* AC-5  ``test_no_renewal_and_no_write_during_a_detected_outage``
* AC-6  ``test_the_next_renewal_sensor_follows_the_per_minute_renewal``,
        ``test_the_diagnostics_key_shows_the_current_deadman_values``
* AC-7  ``test_dispatch_paths_never_write_a_reserve_register``,
        ``test_only_the_managed_writer_writes_0x0850_with_an_allowed_level``
* raw time register guard: bounds, no hold, outage, any other register.
"""

from __future__ import annotations

import dataclasses
from datetime import timedelta
from itertools import pairwise
from pathlib import Path
from types import SimpleNamespace

import pytest
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager import alphaess_adapter, const
from custom_components.alpha_ems_manager.alphaess_device import (
    BACKUP_RESERVE_MAX,
    BACKUP_RESERVE_MIN,
    BACKUP_RESERVE_SCALE,
    BACKUP_RESERVE_WRITE_REGISTER,
    DISPATCH_DEADMAN_MAX_SECONDS,
    DISPATCH_DEADMAN_MINUTES,
    DISPATCH_DURATION,
    DISPATCH_MODE_SELECT,
    DISPATCH_MODE_SOC_CONTROL,
    DISPATCH_TIME_MIN_SECONDS,
    DISPATCH_TIME_REGISTER,
    LEGACY_DISPATCH_DEADMAN_MINUTES,
    NEVER_WRITE_REGISTERS,
    SENSOR_DISPATCH_TIME,
    dispatch_time_write_refusal,
    is_own_deadman_minutes,
    plan_dispatch_arm,
    plan_dispatch_cleanup,
    plan_dispatch_floor_hold,
    plan_dispatch_power,
    plan_dispatch_rearm,
    plan_dispatch_stop,
)
from custom_components.alpha_ems_manager.backup_reserve import (
    BackupReserveWriteDisabled,
    async_write_backup_reserve,
)
from custom_components.alpha_ems_manager.const import (
    CONTROL_REFUSE_OUTAGE_ACTIVE,
    CONTROL_REFUSE_RAW_DISPATCH_WRITE,
    FLOOR_HOLD_RENEW_MINUTES,
)
from custom_components.alpha_ems_manager.dispatch import deadman_minutes

from .dispatch_labels import STANDARD_MODE_LABELS, STANDARD_OPTIONS
from .test_beta23_lifecycle_reporting import report_at, stage_b_coordinator
from .test_floor_enforcement_own_mode import (
    _DISPATCH_ENTITIES,
    _STATES,
    NOW,
    _coordinator,
    _fake,
    _snapshot,
)

_PACKAGE = Path(const.__file__).parent
_ALLOWED_HOLD = {"hold_active": True, "outage_suspected": False}


# ---------------------------------------------------------------------------
# The guarded raw path for the dispatch time register (D-0368)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("seconds", "allowed"),
    [(59, False), (60, True), (180, True), (300, True), (301, False)],
)
def test_time_register_bounds_are_60_to_300_seconds_inclusive(seconds, allowed) -> None:
    refusal = dispatch_time_write_refusal(
        DISPATCH_TIME_REGISTER, seconds, **_ALLOWED_HOLD
    )
    assert (refusal is None) is allowed
    if not allowed:
        assert refusal == CONTROL_REFUSE_RAW_DISPATCH_WRITE


@pytest.mark.parametrize("seconds", [float("nan"), float("inf"), -1, True, None, "180"])
def test_time_register_refuses_a_value_that_is_not_a_plain_finite_number(
    seconds,
) -> None:
    assert dispatch_time_write_refusal(DISPATCH_TIME_REGISTER, seconds, **_ALLOWED_HOLD)


@pytest.mark.parametrize("hold_active", [False, None])
def test_no_time_register_write_without_an_active_hold(hold_active) -> None:
    assert (
        dispatch_time_write_refusal(
            DISPATCH_TIME_REGISTER,
            180,
            hold_active=hold_active,
            outage_suspected=False,
        )
        == CONTROL_REFUSE_RAW_DISPATCH_WRITE
    )


@pytest.mark.parametrize("outage_suspected", [True, None])
def test_no_time_register_write_during_an_outage(outage_suspected) -> None:
    # Fail closed: an unknown outage state is treated as an outage.
    assert (
        dispatch_time_write_refusal(
            DISPATCH_TIME_REGISTER,
            180,
            hold_active=True,
            outage_suspected=outage_suspected,
        )
        == CONTROL_REFUSE_OUTAGE_ACTIVE
    )


@pytest.mark.parametrize(
    "register", [0x0880, 0x0881, 0x0886, 0x0888, 0x0000, 0x0850, 0x0712, 0x084F]
)
def test_any_other_register_is_refused(register) -> None:
    assert (
        dispatch_time_write_refusal(register, 180, **_ALLOWED_HOLD)
        == CONTROL_REFUSE_RAW_DISPATCH_WRITE
    )


# ---------------------------------------------------------------------------
# Registers 0x0712 and 0x084F are never written; 0x0850 only by the managed
# backup reserve writer (D-0370 as lifted by D-0380, [96e321a8])
# ---------------------------------------------------------------------------

_FORBIDDEN = (0x0850, 0x0712, 0x084F)
_FORBIDDEN_TEXT = ("0x0850", "0x0712", "0x084f")


class _RecordingServices:
    """A fake service bus: records every call the real write path makes."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, str, dict]] = []

    async def async_call(self, domain, service, data=None, **kwargs):
        self.calls.append((domain, service, dict(data or {})))


def _mentions_forbidden_register(write) -> bool:
    """Return whether a recorded ``(entity, value)`` write names a forbidden one."""
    text = repr(write).lower()
    if any(token in text for token in _FORBIDDEN_TEXT):
        return True
    return write[1] in _FORBIDDEN


async def test_dispatch_paths_never_write_a_reserve_register(
    hass: HomeAssistant,
) -> None:
    """Fails on any dispatch-path write to 0x0850, 0x0712 or 0x084F.

    The renamed AC-7 test: the managed writer is the only allowed 0x0850 write and
    has its own test below; every other path must stay clear of all three.

    Drives every dispatch plan through the real send path
    (:func:`alphaess_adapter.async_execute`) with a recording fake service bus,
    then drives a real coordinator hold start and renewal through the fake
    inverter. A write that names one of the three registers, by entity, option
    or value, fails the test.
    """
    fake = _fake(hass)
    plans = (
        plan_dispatch_rearm(deadman_minutes(3.0)),
        plan_dispatch_power(-1.0),
        plan_dispatch_stop(),
        plan_dispatch_cleanup(10.0),
    )
    for steps in plans:
        sent = await alphaess_adapter.async_execute(
            hass, steps, intent=const.EXECUTION_INTENT_GRID_CHARGE
        )
        assert sent == len(steps)
    assert fake.write_log
    assert not [w for w in fake.write_log if _mentions_forbidden_register(w)]
    plan_writes = len(fake.write_log)

    # The real coordinator write path, through the same fake inverter.
    coord = _coordinator(hass, _STATES[0].values[0])
    del coord._async_send_locked  # the real send path, not the test stub

    def offer_modes() -> None:
        # The fake select drops its attributes on a write; the send site reads
        # the offered labels from them every time.
        select = hass.states.get(DISPATCH_MODE_SELECT)
        hass.states.async_set(
            DISPATCH_MODE_SELECT,
            select.state if select else STANDARD_OPTIONS[0],
            {"options": list(STANDARD_OPTIONS)},
        )

    coord._planning_mode_labels = lambda: STANDARD_MODE_LABELS
    offer_modes()
    await coord._async_enforce_floor_hold(NOW, _snapshot(hass))
    offer_modes()
    await coord._async_renew_floor_hold(
        NOW + timedelta(minutes=FLOOR_HOLD_RENEW_MINUTES), _snapshot(hass)
    )
    assert len(fake.write_log) > plan_writes
    for entity, value in fake.write_log:
        assert entity in _DISPATCH_ENTITIES, entity
        assert not _mentions_forbidden_register((entity, value))
    assert SENSOR_DISPATCH_TIME not in {entity for entity, _ in fake.write_log}


def test_the_forbidden_registers_are_listed_and_never_a_write_target() -> None:
    assert NEVER_WRITE_REGISTERS | {BACKUP_RESERVE_WRITE_REGISTER} == frozenset(
        _FORBIDDEN
    )
    assert BACKUP_RESERVE_WRITE_REGISTER not in NEVER_WRITE_REGISTERS
    for register in _FORBIDDEN:
        assert (
            dispatch_time_write_refusal(register, 180, **_ALLOWED_HOLD)
            == CONTROL_REFUSE_RAW_DISPATCH_WRITE
        )


def test_no_module_of_the_package_names_the_forbidden_registers_as_a_target() -> None:
    """Only ``alphaess_device.py`` may spell the three register numbers."""
    offenders = []
    for path in sorted(_PACKAGE.rglob("*.py")):
        for number, line in enumerate(path.read_text("utf-8").splitlines(), 1):
            if any(token in line.lower() for token in _FORBIDDEN_TEXT):
                offenders.append((path.name, number))
    assert offenders
    assert {name for name, _ in offenders} == {"alphaess_device.py"}, offenders


async def test_only_the_managed_writer_writes_0x0850_with_an_allowed_level() -> None:
    """The one write: 0x0850 with an allowed level, from ``backup_reserve.py``."""
    services = _RecordingServices()
    hass = SimpleNamespace(services=services)
    allowed = (BACKUP_RESERVE_MIN, 30, 45, 99, BACKUP_RESERVE_MAX)
    for level in allowed:
        await async_write_backup_reserve(hass, "hub", 1, 0x0850, level)
    assert [c[:2] for c in services.calls] == [("modbus", "write_register")] * len(
        allowed
    )
    assert [c[2]["address"] for c in services.calls] == [0x0850] * len(allowed)
    assert [c[2]["value"] for c in services.calls] == [
        [level * BACKUP_RESERVE_SCALE] for level in allowed
    ]
    before = len(services.calls)
    refused = [
        (0x0712, 40),
        (0x084F, 40),
        (0x084F, 2),
        (0x0850, 9),
        (0x0850, 45.5),
        (0x0850, 0),
        (0x0850, 101),
        (0x0887, 180),
        (None, 40),
    ]
    for register, value in refused:
        with pytest.raises(BackupReserveWriteDisabled):
            await async_write_backup_reserve(hass, "hub", 1, register, value)
    assert len(services.calls) == before


def test_no_other_module_names_the_modbus_write_service() -> None:
    """``write_register`` is spelled only in ``backup_reserve.py``."""
    offenders = sorted(
        path.name
        for path in _PACKAGE.rglob("*.py")
        if "write_register" in path.read_text("utf-8")
        and path.name not in ("backup_reserve.py", "alphaess_device.py")
    )
    assert offenders == [], offenders


# ---------------------------------------------------------------------------
# AC-1: every dispatch writer writes at most 180 s
# ---------------------------------------------------------------------------


def _durations(steps) -> list[float]:
    return [step.value for step in steps if step.entity_id == DISPATCH_DURATION]


_PLAN_WRITERS = {
    "arm": lambda previous: plan_dispatch_arm(
        mode=DISPATCH_MODE_SOC_CONTROL,
        power_kw=-1.0,
        cutoff_soc_percent=21,
        duration_minutes=deadman_minutes(previous),
    ),
    "rearm": lambda previous: plan_dispatch_rearm(deadman_minutes(previous)),
    "floor_hold": lambda previous: plan_dispatch_floor_hold(
        21, deadman_minutes(previous)
    ),
}


@pytest.mark.parametrize("previous", [None, 3.0, 2.5, 5.0, 20.0, 25.0])
@pytest.mark.parametrize("writer", sorted(_PLAN_WRITERS))
def test_every_dispatch_plan_writes_at_most_180_seconds(writer, previous) -> None:
    written = _durations(_PLAN_WRITERS[writer](previous))
    assert len(written) == 1
    assert 60 <= written[0] * 60 <= DISPATCH_DEADMAN_MAX_SECONDS <= 180


@pytest.mark.parametrize("power_kw", [2.0, -2.0], ids=["charge", "discharge"])
@pytest.mark.parametrize("previous", [None, 3.0, 2.5])
def test_a_financial_start_writes_a_duration_that_expires_on_its_own(
    power_kw, previous
) -> None:
    """A charge and a discharge start both carry the self-expiring dead-man."""
    steps = plan_dispatch_arm(
        mode=DISPATCH_MODE_SOC_CONTROL,
        power_kw=power_kw,
        cutoff_soc_percent=21,
        duration_minutes=deadman_minutes(previous),
    )
    written = _durations(steps)
    assert len(written) == 1
    seconds = written[0] * 60
    assert DISPATCH_TIME_MIN_SECONDS <= seconds <= DISPATCH_DEADMAN_MAX_SECONDS
    # The duration is settled before the enable, so the run never starts unbounded.
    entities = [step.entity_id for step in steps]
    assert entities.index(DISPATCH_DURATION) < len(entities) - 1


@pytest.mark.parametrize("path", ["start", "renewal", "pv_off_hold"])
async def test_every_dispatch_writer_writes_at_most_180_seconds(
    hass: HomeAssistant, path
) -> None:
    """The coordinator writers, through the real send path and the fake inverter."""
    fake = _fake(hass)
    coord = _coordinator(hass, _STATES[0].values[0])
    if path == "pv_off_hold":
        coord._held_floor_percent = lambda snapshot=None: 21
        coord._planning_mode_labels = lambda: {2: "Mode (2)"}
        await coord._async_enforce_floor_hold(NOW, _snapshot(hass))
    else:
        await coord._async_enforce_floor_hold(NOW, _snapshot(hass))
        if path == "renewal":
            await coord._async_renew_floor_hold(
                NOW + timedelta(minutes=FLOOR_HOLD_RENEW_MINUTES), _snapshot(hass)
            )
    written = [v for entity, v in fake.write_log if entity == DISPATCH_DURATION]
    assert written, path
    assert all(value * 60 <= 180 for value in written), written
    # The legacy figures are never written again.
    assert not set(written) & set(LEGACY_DISPATCH_DEADMAN_MINUTES)


# ---------------------------------------------------------------------------
# AC-2 / AC-3: renewal every 60 s, expiry within 180 s of the last write
# ---------------------------------------------------------------------------


async def test_the_hold_is_renewed_every_60_seconds(hass: HomeAssistant) -> None:
    fake = _fake(hass)
    coord = _coordinator(hass, _STATES[0].values[0])
    await coord._async_enforce_floor_hold(NOW, _snapshot(hass))
    assert FLOOR_HOLD_RENEW_MINUTES == 1

    writes = len(fake.write_log)
    fake.advance(0.5)
    await coord._async_renew_floor_hold(NOW + timedelta(seconds=30), _snapshot(hass))
    assert len(fake.write_log) == writes, "not due after 30 s"

    seen = [fake.registers[DISPATCH_DURATION]]
    for minute in range(1, 6):
        fake.advance(0.5 if minute == 1 else 1.0)
        await coord._async_renew_floor_hold(
            NOW + timedelta(minutes=minute), _snapshot(hass)
        )
        assert len(fake.write_log) > writes, f"renewed at minute {minute}"
        writes = len(fake.write_log)
        assert fake.inverter_mode() == "dispatch"
        seen.append(fake.registers[DISPATCH_DURATION])
    # Every renewal changes the helper value, which is what re-arms the timer.
    assert all(a != b for a, b in pairwise(seen)), seen


@pytest.mark.parametrize("renewals_before", [0, 1])
async def test_a_tick_delayed_by_120_seconds_does_not_lapse_the_hold(
    hass: HomeAssistant, renewals_before
) -> None:
    fake = _fake(hass)
    coord = _coordinator(hass, _STATES[0].values[0])
    await coord._async_enforce_floor_hold(NOW, _snapshot(hass))
    now = NOW
    for _ in range(renewals_before):
        fake.advance(1)
        now += timedelta(minutes=1)
        await coord._async_renew_floor_hold(now, _snapshot(hass))
    # The next tick comes 120 s after the last write instead of 60 s.
    fake.advance(2)
    assert fake.inverter_mode() == "dispatch", "the timer lapsed"
    now += timedelta(minutes=2)
    await coord._async_renew_floor_hold(now, _snapshot(hass))
    assert fake.inverter_mode() == "dispatch"
    assert fake.elapsed_minutes == 0.0, "the renewal re-armed the timer"


async def test_the_last_dispatch_expires_within_180_seconds_of_the_last_write(
    hass: HomeAssistant,
) -> None:
    fake = _fake(hass)
    coord = _coordinator(hass, _STATES[0].values[0])
    await coord._async_enforce_floor_hold(NOW, _snapshot(hass))
    for minute in (1, 2):
        fake.advance(1)
        await coord._async_renew_floor_hold(
            NOW + timedelta(minutes=minute), _snapshot(hass)
        )
    # HA is gone: nobody renews. Whatever the last value was, it is <= 180 s.
    last = float(fake.registers[DISPATCH_DURATION])
    assert last * 60 <= 180
    fake.advance(last - 0.01)
    assert fake.inverter_mode() == "dispatch"
    fake.advance(0.02)
    assert fake.inverter_mode() != "dispatch", "expired at most 180 s after the write"


# ---------------------------------------------------------------------------
# AC-4: legacy 20 and 25 minutes stay recognised as our own
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("minutes", [20, 25, 20.0, 25.0, 3.0, 2.5, 5.0, 10.0])
def test_legacy_20_and_25_minutes_are_recognised_as_own(minutes) -> None:
    assert is_own_deadman_minutes(minutes) is True


@pytest.mark.parametrize("minutes", [None, 0.0, 4.0, 7.0, 19.0, 30.0, float("nan")])
def test_other_durations_are_not_recognised_as_own(minutes) -> None:
    assert is_own_deadman_minutes(minutes) is False


@pytest.mark.parametrize("legacy", LEGACY_DISPATCH_DEADMAN_MINUTES)
async def test_a_legacy_dispatch_is_still_our_floor_hold_after_an_upgrade(
    hass: HomeAssistant, legacy
) -> None:
    fake = _fake(hass)
    coord = _coordinator(hass, _STATES[0].values[0])
    await coord._async_enforce_floor_hold(NOW, _snapshot(hass))
    snapshot = _snapshot(hass)
    assert coord._holds_floor_hold_readback(snapshot) is True
    fake.registers[DISPATCH_DURATION] = float(legacy)
    legacy_snapshot = dataclasses.replace(
        snapshot, dispatch_duration_minutes=float(legacy)
    )
    assert coord._holds_floor_hold_readback(legacy_snapshot) is True
    foreign = dataclasses.replace(snapshot, dispatch_duration_minutes=7.0)
    assert coord._holds_floor_hold_readback(foreign) is False


# ---------------------------------------------------------------------------
# AC-5: nothing during a detected outage
# ---------------------------------------------------------------------------


async def test_no_renewal_and_no_write_during_a_detected_outage(
    hass: HomeAssistant,
) -> None:
    fake = _fake(hass)
    coord = _coordinator(hass, _STATES[0].values[0])
    await coord._async_enforce_floor_hold(NOW, _snapshot(hass))
    coord._outage_active = True
    writes = len(fake.write_log)
    for minute in (1, 2, 3):
        await coord._async_renew_floor_hold(
            NOW + timedelta(minutes=minute), _snapshot(hass)
        )
    assert len(fake.write_log) == writes
    # And the send site refuses any discharge-limiting step set during an outage.
    bus = _RecordingServices()
    fake_hass = SimpleNamespace(
        services=bus, states=SimpleNamespace(get=lambda e: None)
    )
    with pytest.raises(alphaess_adapter.ControlActionNotPermitted):
        await alphaess_adapter.async_execute(
            fake_hass,
            plan_dispatch_floor_hold(21, deadman_minutes(None)),
            intent="net_export",
            outage_active=True,
        )
    assert bus.calls == []


# ---------------------------------------------------------------------------
# AC-6: the renewal interval and the diagnostics key
# ---------------------------------------------------------------------------


def test_renewal_is_due_inside_the_shortest_deadman() -> None:
    # Renewal is due well inside the shortest dead-man this version writes.
    assert min(DISPATCH_DEADMAN_MINUTES) * 60 > FLOOR_HOLD_RENEW_MINUTES * 60


@pytest.mark.usefixtures("control_surface")
async def test_the_diagnostics_key_shows_the_current_deadman_values(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    coordinator = await stage_b_coordinator(hass, setup_integration)
    report = report_at(coordinator, NOW, [])
    found = _find_key(report, "deadman_alternation_minutes")
    assert found == list(DISPATCH_DEADMAN_MINUTES)
    assert all(value * 60 <= 180 for value in found)
    # Consistent with the renewal: every value outlives one tick delayed by 120 s.
    assert min(found) * 60 > FLOOR_HOLD_RENEW_MINUTES * 60 + 60


def _find_key(node, key):
    if isinstance(node, dict):
        if key in node:
            return node[key]
        for value in node.values():
            found = _find_key(value, key)
            if found is not None:
                return found
    elif isinstance(node, (list, tuple)):
        for value in node:
            found = _find_key(value, key)
            if found is not None:
                return found
    return None
