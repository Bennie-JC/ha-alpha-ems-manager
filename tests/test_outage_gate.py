"""The outage gate: one signal that stops every dispatch write (synthetic values).

The gate classifies by step shape, so a hold, a run or a mode write is refused
while an outage is active or suspected, and only the stop set and the cleanup
set pass. Floors are synthetic and deliberately different from one another: the
policy floor, the write floor and the read-back inverter cutoff.
"""

from __future__ import annotations

import ast
import inspect
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.core import HomeAssistant

from custom_components.alpha_ems_manager import const
from custom_components.alpha_ems_manager import coordinator as coord_mod
from custom_components.alpha_ems_manager.alphaess_adapter import (
    ControlActionNotPermitted,
    async_execute,
)
from custom_components.alpha_ems_manager.alphaess_device import (
    DISPATCH_CUTOFF_SOC,
    DISPATCH_ENABLE,
    DISPATCH_MODE_SOC_CONTROL,
    PERMITTED_SERVICES,
    CommandStep,
    is_stop_or_cleanup_steps,
    plan_dispatch_arm,
    plan_dispatch_cleanup,
    plan_dispatch_cutoff,
    plan_dispatch_power,
    plan_dispatch_rearm,
    plan_dispatch_stop,
    plan_marker_claim,
)
from custom_components.alpha_ems_manager.ems.execution.hold_execution import (
    decide_hold_execution,
)
from custom_components.alpha_ems_manager.ems.outage.state import OutageState
from tests.dispatch_labels import STANDARD_MODE_LABELS

from .test_floor_enforcement_own_mode import (
    _STATES,
    NOW,
)

# Synthetic: policy floor (_reserve configured) 10, write floors 11 / 31, and a
# read-back inverter cutoff that differs from both.
READBACK = 7
ACTIVE_STATES = (
    OutageState.SUSPECTED,
    OutageState.PARTIAL,
    OutageState.CONFIRMED,
    OutageState.RECOVERING,
)


def _calls(hass: HomeAssistant) -> list:
    calls: list = []

    async def record(call):
        calls.append(call)

    for domain, service in PERMITTED_SERVICES:
        hass.services.async_register(domain, service, record)
    return calls


def _hold(floor: int):
    # The steps a power-0 hold would write: the guard must still refuse them.
    return plan_marker_claim() + plan_dispatch_arm(
        mode=DISPATCH_MODE_SOC_CONTROL,
        mode_labels=STANDARD_MODE_LABELS,
        power_kw=0.0,
        cutoff_soc_percent=floor,
        duration_minutes=20,
    )


# -- the step classifier -------------------------------------------------------


def test_the_classifier_accepts_stop_and_cleanup_only() -> None:
    assert is_stop_or_cleanup_steps(plan_dispatch_stop())
    assert is_stop_or_cleanup_steps(plan_dispatch_cleanup(READBACK))
    assert is_stop_or_cleanup_steps(plan_dispatch_cleanup(None))
    assert not is_stop_or_cleanup_steps(())
    assert not is_stop_or_cleanup_steps(_hold(11))
    # A stop plus a hold step is not a stop set.
    assert not is_stop_or_cleanup_steps((*plan_dispatch_stop(), *_hold(11)))
    # A turn-on of the enable is an arm, not a stop.
    assert not is_stop_or_cleanup_steps(
        (CommandStep("switch", "turn_on", DISPATCH_ENABLE),)
    )


def _partial_writes():
    return {
        "power-nonzero": plan_dispatch_power(3.0),
        "power-zero": plan_dispatch_power(0.0),
        "cutoff": plan_dispatch_cutoff(READBACK),
        "rearm": plan_dispatch_rearm(20),
        "renewal": (
            *plan_dispatch_power(0.0),
            *plan_dispatch_cutoff(31),
            *plan_dispatch_rearm(20),
        ),
        "cleanup-with-power": (
            *plan_dispatch_power(3.0),
            *plan_dispatch_cleanup(READBACK)[1:],
        ),
        "cleanup-with-long-duration": (
            plan_dispatch_cleanup(READBACK)[0],
            *plan_dispatch_rearm(20),
            *plan_dispatch_cleanup(READBACK)[2:],
        ),
        "cleanup-without-marker": plan_dispatch_cleanup(READBACK)[:-1],
        "cleanup-doubled": (
            *plan_dispatch_cleanup(READBACK),
            *plan_dispatch_cleanup(READBACK),
        ),
    }


@pytest.mark.parametrize("name", list(_partial_writes()))
async def test_partial_writes_are_not_cleanup_and_are_refused(
    hass: HomeAssistant, name
) -> None:
    steps = _partial_writes()[name]
    assert not is_stop_or_cleanup_steps(steps)
    calls = _calls(hass)
    with pytest.raises(ControlActionNotPermitted) as caught:
        await async_execute(hass, steps, outage_active=True)
    assert const.CONTROL_REFUSE_OUTAGE_ACTIVE in str(caught.value)
    assert calls == []


# -- AC-1 / AC-2 / AC-3: the write gate ---------------------------------------


@pytest.mark.parametrize(("reserve", "floor"), _STATES)
async def test_the_gate_refuses_a_hold_and_makes_no_service_call(
    hass: HomeAssistant, reserve, floor
) -> None:
    calls = _calls(hass)
    steps = _hold(floor)
    assert floor not in (READBACK, reserve.effective_min_soc_percent)
    with pytest.raises(ControlActionNotPermitted) as caught:
        await async_execute(hass, steps, outage_active=True)
    assert const.CONTROL_REFUSE_OUTAGE_ACTIVE in str(caught.value)
    assert calls == []


@pytest.mark.parametrize("cutoff", [READBACK, None])
async def test_the_gate_still_sends_the_stop_and_cleanup_sets(
    hass: HomeAssistant, cutoff
) -> None:
    calls = _calls(hass)
    await async_execute(hass, plan_dispatch_stop(), outage_active=True)
    assert len(calls) == 1
    await async_execute(hass, plan_dispatch_cleanup(cutoff), outage_active=True)
    cutoff_writes = [
        c.data["value"] for c in calls if c.data["entity_id"] == DISPATCH_CUTOFF_SOC
    ]
    assert cutoff_writes == ([] if cutoff is None else [float(cutoff)])


async def _refusal(hass, steps, **kw) -> str | None:
    try:
        await async_execute(hass, steps, **kw)
    except ControlActionNotPermitted as exc:
        return str(exc)
    return None


@pytest.mark.parametrize(("reserve", "floor"), _STATES)
async def test_a_closed_gate_leaves_the_writes_unchanged(
    hass: HomeAssistant, reserve, floor
) -> None:
    _calls(hass)
    default = await _refusal(hass, _hold(floor))
    closed = await _refusal(hass, _hold(floor), outage_active=False)
    assert default == closed
    assert const.CONTROL_REFUSE_OUTAGE_ACTIVE not in (closed or "")


async def test_the_gate_does_not_depend_on_the_executor_wiring() -> None:
    from custom_components.alpha_ems_manager.ems.outage import const as outage_const

    assert outage_const.OUTAGE_EXECUTOR_WIRED is False
    src = inspect.getsource(async_execute)
    assert "OUTAGE_EXECUTOR_WIRED" not in src


# -- AC-4: the hold decision --------------------------------------------------


@pytest.mark.parametrize(("reserve", "floor"), _STATES)
@pytest.mark.parametrize("control_mode_active", [True, False])
@pytest.mark.parametrize("readback_fresh", [True, False])
@pytest.mark.parametrize("run_in_progress", [True, False])
@pytest.mark.parametrize("dispatch_foreign", [True, False])
def test_an_active_outage_models_self_consume_whatever_else(
    reserve,
    floor,
    control_mode_active,
    readback_fresh,
    run_in_progress,
    dispatch_foreign,
) -> None:
    decision = decide_hold_execution(
        row_is_hold=True,
        control_mode_active=control_mode_active,
        readback_fresh=readback_fresh,
        inverter_cutoff_known=True,
        run_in_progress=run_in_progress,
        dispatch_foreign=dispatch_foreign,
        floor_percent=floor,
        outage_active=True,
    )
    assert not decision.write
    assert decision.decision == "model_self_consume"
    assert decision.reason == const.FLOOR_ENFORCE_OUTAGE


def test_a_non_hold_row_is_still_not_applicable_during_an_outage() -> None:
    decision = decide_hold_execution(
        row_is_hold=False,
        control_mode_active=True,
        readback_fresh=True,
        inverter_cutoff_known=True,
        run_in_progress=False,
        dispatch_foreign=False,
        floor_percent=20,
        outage_active=True,
    )
    assert decision.reason == "not_a_hold"


# -- the signal ---------------------------------------------------------------


@pytest.mark.parametrize("state", list(OutageState))
def test_publish_outage_sets_the_signal_per_state(state) -> None:
    coord = object.__new__(coord_mod.AlphaEmsCoordinator)
    coord._detect_outage = lambda now: {"state": state.value}
    coord._publish_outage(NOW)
    assert coord._outage_active is (state in ACTIVE_STATES)


def test_publish_outage_without_a_status_is_inactive() -> None:
    coord = object.__new__(coord_mod.AlphaEmsCoordinator)
    coord._detect_outage = lambda now: None
    coord._publish_outage(NOW)
    assert coord._outage_active is False


# -- AC-5 / AC-6 / AC-8: the stop ---------------------------------------------


# -- AC-7: every async_execute call site passes the flag ------------------------


async def test_the_single_stage_send_passes_the_flag(hass: HomeAssistant) -> None:
    coord = object.__new__(coord_mod.AlphaEmsCoordinator)
    coord.hass = hass
    coord.config = SimpleNamespace(dry_run=False)
    coord.own_contexts = None
    coord._executing_intent = lambda: None
    coord._pv_restore_pending = False
    coord._note_pv_on_sent = lambda: None
    for flag in (True, False):
        coord._outage_active = flag
        with patch.object(coord_mod, "async_execute", AsyncMock()) as execute:
            await coord._async_send_locked(plan_dispatch_stop(), now=NOW, verify=None)
        assert execute.await_args.kwargs["outage_active"] is flag


def test_all_three_call_sites_pass_the_flag() -> None:
    tree = ast.parse(inspect.getsource(coord_mod))
    sites = [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "async_execute"
    ]
    assert len(sites) == 3
    for site in sites:
        assert "outage_active" in {kw.arg for kw in site.keywords}
