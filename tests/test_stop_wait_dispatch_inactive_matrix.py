"""Stop-reason matrix for the two-phase own stop (#4681).

Mode: test only, no production change. Every own-stop path that reaches
``_async_stop_dispatch`` (quarter expired, quarter decision hold, live hold,
campaign end, outage stop, abort scope) records the full written step list with
``execution_stop_wait_dispatch_inactive`` off and on, for a Dispatch Start
register that is already 0, lags for 2 polls, or never reads 0. The emergency
self-stop does not go through that method and has its own case. Synthetic values.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import timedelta
from unittest.mock import AsyncMock

import pytest

from custom_components.alpha_ems_manager import coordinator as coord_mod
from custom_components.alpha_ems_manager.alphaess_adapter import read_snapshot
from custom_components.alpha_ems_manager.alphaess_device import (
    DISPATCH_CUTOFF_SOC,
    DISPATCH_MODE_SELECT,
    DISPATCH_POWER,
    SENSOR_DISPATCH_START,
    plan_dispatch_cleanup,
    plan_dispatch_stop,
)
from custom_components.alpha_ems_manager.const import (
    DEFAULT_EXECUTION_STOP_ON_LIVE_HOLD,
    EXECUTION_STOP_CAMPAIGN_COMPLETE,
    EXECUTION_STOP_QUARTER_DECISION_HOLD,
    EXECUTION_STOP_QUARTER_EXPIRED,
    STOP_SCOPE_CAMPAIGN,
    STOP_SCOPE_ROW,
    STOP_WAIT_DISPATCH_INACTIVE_POLLS,
    STOP_WAIT_POLL_SECONDS,
)
from custom_components.alpha_ems_manager.ems.execution.decision import QuarterDecision
from custom_components.alpha_ems_manager.ems.execution.translate import ACTION_HOLD
from tests.tariff_fixtures import confirmed_tariffs  # noqa: F401

from .test_beta24_live_charge import LiveSurface
from .test_stop_wait_dispatch_inactive import (
    CUTOFF,
    FULL_CLEANUP,
    PAST,
    REDUCED,
    STOP,
    _flat,
    _register,
    _rig,
)

pytestmark = pytest.mark.usefixtures("control_surface", "confirmed_tariffs")

INVERTER_CUTOFF = 10
SOC = 79.2
POLL = timedelta(seconds=STOP_WAIT_POLL_SECONDS)
DEADLINE_POLLS = STOP_WAIT_DISPATCH_INACTIVE_POLLS


@pytest.fixture
def live_surface(hass, control_surface) -> LiveSurface:
    """Return a control surface that responds to writes."""
    return LiveSurface(hass)


async def _via_stop(coordinator, hass, reason, scope):
    return await coordinator._async_stop_dispatch(
        PAST, read_snapshot(hass), reason, scope=scope
    )


async def _quarter_expired(coordinator, hass):
    return await _via_stop(
        coordinator, hass, EXECUTION_STOP_QUARTER_EXPIRED, STOP_SCOPE_ROW
    )


async def _decision_hold(coordinator, hass):
    return await _via_stop(
        coordinator, hass, EXECUTION_STOP_QUARTER_DECISION_HOLD, STOP_SCOPE_ROW
    )


async def _live_hold(coordinator, hass):
    # The default stays off and gates the route; with the option on in the test
    # the live hold reads as a stopping hold and ends the quarter as a decision hold.
    assert DEFAULT_EXECUTION_STOP_ON_LIVE_HOLD is False
    assert coordinator._live_hold_stops(PAST) is False
    coordinator.config = replace(coordinator.config, execution_stop_on_live_hold=True)
    coordinator.current_quarter_decision = lambda now: QuarterDecision(
        start=now,
        action=ACTION_HOLD,
        power_kw=0.0,
        reason=None,
        purchase_class=None,
        floor_kwh=1.0,
        plan_id="x",
    )
    assert coordinator._live_hold_stops(PAST) is True
    return await _via_stop(
        coordinator, hass, EXECUTION_STOP_QUARTER_DECISION_HOLD, STOP_SCOPE_ROW
    )


async def _campaign_end(coordinator, hass):
    return await _via_stop(
        coordinator, hass, EXECUTION_STOP_CAMPAIGN_COMPLETE, STOP_SCOPE_CAMPAIGN
    )


async def _outage_stop(coordinator, hass):
    coordinator._outage_active = True
    # Ownership of the battery is the gate, not the subject: the stop is the subject.
    coordinator._run_owns_battery = lambda *_: True
    return await coordinator._async_outage_stop(PAST, read_snapshot(hass))


async def _abort_deadman(coordinator, hass):
    coordinator._run_owns_battery = lambda *_: True
    coordinator._deadman_confirmed_short = lambda *_: False
    return await coordinator._async_stop_unconfirmed_deadman(PAST, read_snapshot(hass))


DRIVERS = {
    "quarter_expired": _quarter_expired,
    "quarter_decision_hold": _decision_hold,
    "live_hold": _live_hold,
    "campaign_end": _campaign_end,
    "outage_stop": _outage_stop,
    "abort_deadman_not_short": _abort_deadman,
}


async def _case(hass, config_data, frank, live_surface, *, option):
    coordinator, sent = await _rig(
        hass, config_data, frank, live_surface, option=option
    )
    hass.states.async_set("sensor.alphaess_battery_soc", str(SOC))
    # Each send also records the register state it was written under.
    inner = coordinator._async_send_locked
    under: list[str] = []

    async def record(steps, *, now, verify, intent=None):
        under.append(hass.states.get(SENSOR_DISPATCH_START).state)
        return await inner(steps, now=now, verify=verify, intent=intent)

    coordinator._async_send_locked = record
    return coordinator, sent, under


def _assert_safe(steps, under_register) -> None:
    """AC-6: no positive power, no mode write, no cutoff under the inverter cutoff
    or under the SoC while the register still shows the dispatch active."""
    for step, register in zip(steps, under_register, strict=True):
        assert step.entity_id != DISPATCH_MODE_SELECT
        if step.entity_id == DISPATCH_POWER:
            assert not step.value
        if step.entity_id == DISPATCH_CUTOFF_SOC:
            assert step.value >= INVERTER_CUTOFF
            assert register == "0" or step.value >= SOC


def _per_write(sent, under):
    return [s for steps in sent for s in steps], [
        r for steps, r in zip(sent, under, strict=True) for _ in steps
    ]


async def _poll(coordinator, hass, polls):
    for n in range(1, polls + 1):
        await coordinator._async_pending_stop_cleanup(
            PAST + POLL * n, read_snapshot(hass)
        )


@pytest.mark.parametrize("name", DRIVERS)
@pytest.mark.parametrize("option", [False, True])
async def test_register_already_zero_writes_stop_then_full_cleanup(
    hass, config_data, source_entities, frank, live_surface, name, option
) -> None:
    coordinator, sent, under = await _case(
        hass, config_data, frank, live_surface, option=option
    )
    _register(hass, "0")

    assert await DRIVERS[name](coordinator, hass)

    assert sent == [STOP, plan_dispatch_cleanup(CUTOFF)]
    assert sent == [STOP, FULL_CLEANUP]
    assert coordinator._pending_cleanup is None
    _assert_safe(*_per_write(sent, under))


@pytest.mark.parametrize("name", DRIVERS)
async def test_option_off_ignores_a_lagging_register(
    hass, config_data, source_entities, frank, live_surface, name
) -> None:
    coordinator, sent, _under = await _case(
        hass, config_data, frank, live_surface, option=False
    )
    _register(hass, "40500")

    assert await DRIVERS[name](coordinator, hass)
    await _poll(coordinator, hass, DEADLINE_POLLS)

    # Unchanged default: the cleanup goes out at once, the register is not read.
    assert sent == [STOP, FULL_CLEANUP]
    assert coordinator._pending_cleanup is None


@pytest.mark.parametrize("name", DRIVERS)
async def test_lagging_register_defers_cleanup_until_it_reads_zero(
    hass, config_data, source_entities, frank, live_surface, name
) -> None:
    coordinator, sent, under = await _case(
        hass, config_data, frank, live_surface, option=True
    )
    _register(hass, "40500")

    assert await DRIVERS[name](coordinator, hass)
    assert sent == [STOP]
    assert coordinator._pending_cleanup is not None
    await _poll(coordinator, hass, DEADLINE_POLLS - 1)
    assert sent == [STOP]
    written = [s.entity_id for s in _flat(sent)]
    assert DISPATCH_POWER not in written and DISPATCH_CUTOFF_SOC not in written

    _register(hass, "0")
    await coordinator._async_pending_stop_cleanup(
        PAST + POLL * DEADLINE_POLLS, read_snapshot(hass)
    )

    assert sent == [STOP, FULL_CLEANUP]
    assert coordinator._pending_cleanup is None
    _assert_safe(*_per_write(sent, under))


@pytest.mark.parametrize("name", DRIVERS)
async def test_register_never_zero_ends_in_reduced_cleanup_after_the_deadline(
    hass, config_data, source_entities, frank, live_surface, name
) -> None:
    coordinator, sent, under = await _case(
        hass, config_data, frank, live_surface, option=True
    )
    _register(hass, "40500")

    assert await DRIVERS[name](coordinator, hass)
    await _poll(coordinator, hass, DEADLINE_POLLS - 1)
    assert sent == [STOP]
    await _poll(coordinator, hass, DEADLINE_POLLS)

    assert sent == [STOP, REDUCED]
    written = [s.entity_id for s in _flat(sent)]
    assert DISPATCH_POWER not in written and DISPATCH_CUTOFF_SOC not in written
    assert coordinator._pending_cleanup is None
    _assert_safe(*_per_write(sent, under))


@pytest.mark.parametrize("register", ["0", "40500"])
@pytest.mark.parametrize("option", [False, True])
async def test_emergency_self_stop_writes_only_the_stop_and_no_pending_record(
    monkeypatch,
    hass,
    config_data,
    source_entities,
    frank,
    live_surface,
    option,
    register,
) -> None:
    coordinator, _sent = await _rig(
        hass, config_data, frank, live_surface, option=option
    )
    _register(hass, register)
    coordinator._async_send_locked = AsyncMock(return_value=True)
    monkeypatch.setattr(coord_mod, "emergency_self_stop_authorized", lambda **_: True)

    await coordinator._async_emergency_self_stop(PAST, read_snapshot(hass))
    await _poll(coordinator, hass, DEADLINE_POLLS)

    steps = [c.args[0] for c in coordinator._async_send_locked.await_args_list]
    assert steps == [plan_dispatch_stop()]
    assert coordinator._pending_cleanup is None
