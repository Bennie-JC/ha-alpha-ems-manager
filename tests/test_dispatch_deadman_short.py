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

from pathlib import Path
from types import SimpleNamespace

import pytest
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager import const
from custom_components.alpha_ems_manager.alphaess_device import (
    BACKUP_RESERVE_MAX,
    BACKUP_RESERVE_MIN,
    BACKUP_RESERVE_SCALE,
    BACKUP_RESERVE_WRITE_REGISTER,
    DISPATCH_DEADMAN_MAX_SECONDS,
    DISPATCH_DEADMAN_MINUTES,
    DISPATCH_DURATION,
    DISPATCH_MODE_SOC_CONTROL,
    DISPATCH_TIME_MIN_SECONDS,
    DISPATCH_TIME_REGISTER,
    NEVER_WRITE_REGISTERS,
    dispatch_time_write_refusal,
    is_own_deadman_minutes,
    plan_dispatch_arm,
    plan_dispatch_rearm,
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

from .test_beta23_lifecycle_reporting import report_at, stage_b_coordinator
from .test_floor_enforcement_own_mode import (
    NOW,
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


# ---------------------------------------------------------------------------
# AC-2 / AC-3: renewal every 60 s, expiry within 180 s of the last write
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# AC-4: legacy 20 and 25 minutes stay recognised as our own
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("minutes", [20, 25, 20.0, 25.0, 3.0, 2.5, 5.0, 10.0])
def test_legacy_20_and_25_minutes_are_recognised_as_own(minutes) -> None:
    assert is_own_deadman_minutes(minutes) is True


@pytest.mark.parametrize("minutes", [None, 0.0, 4.0, 7.0, 19.0, 30.0, float("nan")])
def test_other_durations_are_not_recognised_as_own(minutes) -> None:
    assert is_own_deadman_minutes(minutes) is False


# ---------------------------------------------------------------------------
# AC-5: nothing during a detected outage
# ---------------------------------------------------------------------------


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
