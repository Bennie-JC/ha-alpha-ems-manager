"""The own floor hold is marked as ours and renewed below the reserve (#2113).

Synthetic values only: a plan floor of 22 % rounds to a 23 % write floor, the SoC
is 21 %, the inverter cutoff reads 4 %. The FakeAlphaEss registers and its owner
marker are the evidence; the real ownership rule runs wherever it is read.

Two gaps, one per section:

A. Every write of the own floor hold claims the owner marker (stage one) and its
   hold record before the first step, exactly like an own arm. A hold with the
   marker off read as ``foreign`` once the in-memory hold was gone, and a hold
   left behind by a run's row end (marker on, record cleared) read as
   ``unproven``: either way the next planned run refused to start
   (``ownership_not_owned`` / an inhibited decision).
B. While the SoC is below the floor and no run record exists, the hold is renewed
   before its dead-man expires and written again after an expiry or a reset,
   never below the rounded floor, also while a recovery run is carried with its
   quarter open but commands nothing.
"""

from __future__ import annotations

from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from homeassistant.core import HomeAssistant

from custom_components.alpha_ems_manager import const
from custom_components.alpha_ems_manager.alphaess_device import (
    BOOLEAN_EXECUTION_OWNER,
    DISPATCH_CUTOFF_SOC,
    DISPATCH_DURATION,
    DISPATCH_ENABLE,
    DISPATCH_POWER,
    plan_dispatch_arm,
    plan_marker_claim,
)
from custom_components.alpha_ems_manager.execution import (
    EXECUTION_STATE_INHIBITED,
    decide,
    measure_progress,
)

from .test_floor_enforcement_own_mode import NOW, _coordinator, _fake, _reserve
from .test_floor_enforcement_own_mode import _snapshot as _snap
from .test_floor_hold_gap import FLOOR, OPENS, SOC, _run, _tick_ready

RENEW = timedelta(minutes=const.FLOOR_HOLD_RENEW_MINUTES)


def _coord(hass: HomeAssistant):
    coord = _coordinator(hass, _reserve(10, 22))
    coord.entry = SimpleNamespace(data={}, options={})
    coord._explicit_hold_row_now = False
    coord._read_soc_percent = lambda: SOC
    return coord


def _real_ownership(coord) -> None:
    """Drop the harness override so the real ownership rule runs."""
    if "_ownership_now" in vars(coord):
        del coord._ownership_now
    coord._plan = None
    coord._release_receipt = None


def _decide(coord, hass, now):
    return decide(
        mode_executes=True,
        mode_off=False,
        targets=(),
        now=now,
        evidence=coord._evidence_for(_snap(hass), now),
        progress=measure_progress(accumulated_kwh=None, soc_delta_kwh=None),
    )


def _claims_at_marker(coord, fake) -> list:
    """Record the hold claim in force each time the marker is written."""
    seen: list = []
    write = fake.write

    def recording(entity_id, value):
        if entity_id == BOOLEAN_EXECUTION_OWNER:
            seen.append(coord._floor_hold)
        write(entity_id, value)

    fake.write = recording
    return seen


async def _clear_marker(hass: HomeAssistant) -> None:
    """Somebody (a reset, the stale-marker release) turns the marker off."""
    await hass.services.async_call(
        "input_boolean",
        "turn_off",
        {"entity_id": BOOLEAN_EXECUTION_OWNER},
        blocking=True,
    )


async def _send(hass: HomeAssistant, steps) -> None:
    for step in steps:
        data = {"entity_id": step.entity_id}
        if step.option is not None:
            data["option"] = step.option
        elif step.value is not None:
            data["value"] = step.value
        await hass.services.async_call(step.domain, step.service, data, blocking=True)


# --- the write sites --------------------------------------------------------


async def _site_enforce(hass, coord, fake):
    seen = _claims_at_marker(coord, fake)
    assert (
        await coord._async_enforce_floor_hold(NOW, _snap(hass))
        == const.FLOOR_ENFORCE_WRITTEN
    )
    return NOW, seen


async def _site_renew_after_expiry(hass, coord, fake):
    await coord._async_enforce_floor_hold(NOW, _snap(hass))
    fake.expire()
    await _clear_marker(hass)  # the stale-marker release after the expiry
    assert fake.inverter_mode() != "dispatch"
    later = NOW + timedelta(minutes=21)
    seen = _claims_at_marker(coord, fake)
    await coord._async_renew_floor_hold(later, _snap(hass))
    return later, seen


async def _site_renew_while_active(hass, coord, fake):
    await coord._async_enforce_floor_hold(NOW, _snap(hass))
    fake.advance(const.FLOOR_HOLD_RENEW_MINUTES, soc=SOC)
    await _clear_marker(hass)  # a reset cleared the marker, the dispatch runs on
    assert fake.inverter_mode() == "dispatch"
    later = NOW + RENEW
    seen = _claims_at_marker(coord, fake)
    await coord._async_renew_floor_hold(later, _snap(hass))
    return later, seen


async def _site_row_end_stop(hass, coord, fake):
    # A run's charge is running, with its marker and its record.
    await _send(
        hass,
        plan_marker_claim()
        + plan_dispatch_arm(
            mode=2, power_kw=-3.0, cutoff_soc_percent=FLOOR, duration_minutes=20
        ),
    )
    coord.store.execution_record = {"run_id": "run-1"}

    def clear_record():
        coord.store.execution_record = None

    coord._clear_execution_record = clear_record
    for name in (
        "_note_lifecycle",
        "_note_release_receipt",
        "_lifecycle_stopped",
        "_close_campaign",
        "_reset_quarter_progress",
        "_abandon_execution",
    ):
        setattr(coord, name, MagicMock())
    seen = _claims_at_marker(coord, fake)
    assert await coord._async_stop_dispatch(
        NOW, _snap(hass), "row", scope=const.STOP_SCOPE_ROW
    )
    return NOW, seen


SITES = [
    pytest.param(_site_enforce, id="enforcement"),
    pytest.param(_site_renew_after_expiry, id="renewal-after-expiry"),
    pytest.param(_site_renew_while_active, id="renewal-while-active"),
    pytest.param(_site_row_end_stop, id="row-end-stop"),
]


# --- A. the hold is marked and claimed, so the next own run can start --------


@pytest.mark.parametrize("site", SITES)
async def test_every_hold_write_claims_the_marker_and_the_hold_record_first(
    hass: HomeAssistant, site
) -> None:
    fake = _fake(hass)
    coord = _coord(hass)
    at, seen = await site(hass, coord, fake)
    # The marker is on, and the claim naming this write was recorded before it.
    assert fake.owner_marker is True
    assert seen and seen[0] == (FLOOR, at)
    assert coord._floor_hold == (FLOOR, at)
    assert coord.store.floor_hold == {
        "floor_percent": FLOOR,
        "written_at": at.isoformat(),
    }
    assert fake.inverter_mode() == "dispatch"
    assert fake.read_back()[DISPATCH_CUTOFF_SOC] == float(FLOOR)
    assert fake.read_back()[DISPATCH_POWER] == 0.0


@pytest.mark.parametrize("site", SITES)
async def test_the_marked_hold_is_own_hold_and_the_next_run_is_not_inhibited(
    hass: HomeAssistant, site
) -> None:
    fake = _fake(hass)
    coord = _coord(hass)
    at, _ = await site(hass, coord, fake)
    _real_ownership(coord)
    coord._carried = _run(opens=at)  # the next planned charge run is admitted
    snapshot = _snap(hass)
    assert snapshot.owner_marker is True
    assert coord._ownership_now(snapshot, at) == const.OWNERSHIP_OWN_HOLD
    decision = _decide(coord, hass, at)
    assert decision.ownership == const.OWNERSHIP_OWN_HOLD
    assert decision.state != EXECUTION_STATE_INHIBITED
    assert decision.inhibit_reason is None


async def test_the_next_planned_charge_run_starts_over_the_marked_hold(
    hass: HomeAssistant, monkeypatch
) -> None:
    fake = _fake(hass)
    coord = _coord(hass)
    await _site_enforce(hass, coord, fake)
    _real_ownership(coord)
    ticks = _tick_ready(coord, monkeypatch, fake)
    # The recovery run is admitted and its window opens; it has not armed.
    coord._carried = _run(opens=OPENS)
    await coord._async_correct_setpoint(OPENS)
    assert ticks == [const.TICK_SKIPPED_NO_QUARTER]
    assert const.TICK_SKIPPED_OWNERSHIP not in ticks
    assert coord._ownership_now(_snap(hass), OPENS) == const.OWNERSHIP_OWN_HOLD
    # The start: stage one reads the marker back, stage two arms over the hold.
    await _send(hass, plan_marker_claim())
    assert coord._staged_write_landed(const.EXECUTION_VERIFY_MARKER_ON)
    coord.store.execution_record = {"run_id": "run-1"}
    await _send(
        hass,
        plan_dispatch_arm(
            mode=2, power_kw=-3.0, cutoff_soc_percent=FLOOR, duration_minutes=20
        ),
    )
    assert fake.read_back()[DISPATCH_POWER] == -3.0
    # The run owns the battery now: the hold is released, and nothing is written.
    writes = fake.total_writes
    await coord._async_renew_floor_hold(OPENS, _snap(hass))
    assert coord._floor_hold is None
    assert fake.total_writes == writes
    assert fake.read_back()[DISPATCH_POWER] == -3.0


async def test_a_hold_that_does_not_land_withdraws_its_claim(
    hass: HomeAssistant,
) -> None:
    fake = _fake(hass)
    coord = _coord(hass)
    fake.ignore_writes = True
    assert (
        await coord._async_enforce_floor_hold(NOW, _snap(hass))
        == const.FLOOR_ENFORCE_FAILED
    )
    assert coord._floor_hold is None
    assert coord.store.floor_hold is None


async def test_a_renewal_that_does_not_land_keeps_the_previous_claim(
    hass: HomeAssistant,
) -> None:
    fake = _fake(hass)
    coord = _coord(hass)
    await coord._async_enforce_floor_hold(NOW, _snap(hass))
    fake.ignore_writes = True
    await coord._async_renew_floor_hold(NOW + RENEW, _snap(hass))
    assert coord._floor_hold == (FLOOR, NOW)
    assert coord.store.floor_hold["written_at"] == NOW.isoformat()


# --- B. the hold is renewed below the floor while a run commands nothing ----


async def test_the_hold_lives_through_a_carried_run_that_commands_nothing(
    hass: HomeAssistant, monkeypatch
) -> None:
    """The live shape: a recovery run carried, its quarter open, no record."""
    fake = _fake(hass)
    coord = _coord(hass)
    _real_ownership(coord)
    ticks = _tick_ready(coord, monkeypatch, fake)
    coord._carried = _run(opens=NOW)
    coord._quarter = SimpleNamespace(intent=const.EXECUTION_INTENT_GRID_CHARGE)
    cutoffs: list[float] = []
    for minute in range(0, 61):
        now = NOW + timedelta(minutes=minute)
        await coord._async_correct_setpoint(now)
        snapshot = _snap(hass)
        assert fake.inverter_mode() == "dispatch", minute
        assert snapshot.owner_marker is True, minute
        assert coord._ownership_now(snapshot, now) == const.OWNERSHIP_OWN_HOLD
        cutoffs.append(fake.read_back()[DISPATCH_CUTOFF_SOC])
        fake.advance(1, soc=SOC)
    assert set(ticks) == {const.TICK_SKIPPED_NO_QUARTER}
    # Renewed before every dead-man, never below the rounded floor.
    assert min(cutoffs) >= coord._floor_hold_percent() == FLOOR
    assert fake.writes(DISPATCH_DURATION) >= 6


@pytest.mark.parametrize("reset", ["expiry", "enable-off"])
async def test_the_hold_is_written_again_after_an_expiry_or_a_reset(
    hass: HomeAssistant, monkeypatch, reset
) -> None:
    fake = _fake(hass)
    coord = _coord(hass)
    _real_ownership(coord)
    ticks = _tick_ready(coord, monkeypatch, fake)
    coord._carried = _run(opens=NOW)
    await coord._async_correct_setpoint(NOW)
    assert fake.inverter_mode() == "dispatch"
    if reset == "expiry":
        fake.expire()
    else:
        await hass.services.async_call(
            "input_boolean", "turn_off", {"entity_id": DISPATCH_ENABLE}, blocking=True
        )
    await _clear_marker(hass)
    assert fake.inverter_mode() != "dispatch"
    later = NOW + timedelta(minutes=3)
    await coord._async_correct_setpoint(later)
    assert fake.inverter_mode() == "dispatch"
    assert fake.owner_marker is True
    assert fake.read_back()[DISPATCH_CUTOFF_SOC] >= coord._floor_hold_percent()
    assert coord._floor_hold == (FLOOR, later)
    assert ticks == [const.TICK_SKIPPED_NO_QUARTER] * 2


async def test_a_running_run_record_still_blocks_the_hold(
    hass: HomeAssistant,
) -> None:
    fake = _fake(hass)
    coord = _coord(hass)
    await coord._async_enforce_floor_hold(NOW, _snap(hass))
    _real_ownership(coord)
    coord._carried = _run(opens=NOW)
    # The run armed over the hold and its charge runs.
    await _send(
        hass,
        plan_marker_claim()
        + plan_dispatch_arm(
            mode=2, power_kw=-3.0, cutoff_soc_percent=FLOOR, duration_minutes=20
        ),
    )
    coord.store.execution_record = {"run_id": "run-1"}
    writes, markers = fake.total_writes, list(fake.marker_log)
    later = NOW + timedelta(minutes=1)
    await coord._async_renew_floor_hold(later, _snap(hass))
    assert coord._floor_hold is None
    assert (
        await coord._async_enforce_floor_hold(later, _snap(hass))
        == const.FLOOR_ENFORCE_BUSY
    )
    assert fake.total_writes == writes
    assert fake.marker_log == markers
    assert fake.read_back()[DISPATCH_POWER] == -3.0
    assert coord.store.execution_record == {"run_id": "run-1"}


async def test_a_leftover_run_record_with_nothing_running_gets_the_hold(
    hass: HomeAssistant, monkeypatch
) -> None:
    """Path B: the start left its record, but its dispatch never ran."""
    fake = _fake(hass)
    coord = _coord(hass)
    await coord._async_enforce_floor_hold(NOW, _snap(hass))
    _real_ownership(coord)
    ticks = _tick_ready(coord, monkeypatch, fake)
    coord._carried = _run(opens=NOW)
    coord.store.execution_record = {"run_id": "run-1"}
    fake.expire()
    later = NOW + timedelta(minutes=21)
    await coord._async_correct_setpoint(later)
    assert coord.store.execution_record is None
    assert coord._floor_hold == (FLOOR, later)
    assert fake.inverter_mode() == "dispatch"
    assert fake.owner_marker is True
    assert fake.read_back()[DISPATCH_CUTOFF_SOC] == float(FLOOR)
    assert fake.read_back()[DISPATCH_POWER] == 0.0
    assert coord._ownership_now(_snap(hass), later) == const.OWNERSHIP_OWN_HOLD
    assert ticks == [const.TICK_SKIPPED_NO_QUARTER]
