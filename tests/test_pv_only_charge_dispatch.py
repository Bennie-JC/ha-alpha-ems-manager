"""PV-only charge (dispatch mode 1) through the adapter, behind the extended gate."""

from __future__ import annotations

import types
from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from custom_components.alpha_ems_manager import coordinator as coord_mod
from custom_components.alpha_ems_manager.alphaess_adapter import (
    ControlActionNotPermitted,
    async_execute,
)
from custom_components.alpha_ems_manager.alphaess_device import (
    DISPATCH_ENABLE,
    DISPATCH_MODE_LABELS,
    DISPATCH_MODE_SELECT,
    DISPATCH_PV_SWITCH,
    GATED_DISPATCH_MODE_LABELS,
    dispatch_refusal,
    plan_dispatch_arm,
)
from custom_components.alpha_ems_manager.const import (
    CONTROL_EXECUTABLE_DISPATCH_MODES,
    CONTROL_GATED_DISPATCH_MODES,
    CONTROL_MODE_ACTIVE,
    CONTROL_REFUSE_DISPATCH_MODE,
    CONTROL_REFUSE_DISPATCH_SIGN,
    CONTROL_REFUSE_PV_SWITCH,
    EXECUTION_INTENT_GRID_CHARGE,
    EXECUTION_INTENT_PV_ONLY_CHARGE,
    REFUSE_OWNER_NOT_AUTOMATIC,
)
from custom_components.alpha_ems_manager.ems.execution.translate import (
    ALLOWED_DIRECT_TRANSITIONS,
    BATTERY_STATE_DISCHARGE,
    BATTERY_STATE_HOLD,
    BATTERY_STATE_PV_ONLY_CHARGE,
    battery_transition_issues,
)
from custom_components.alpha_ems_manager.safety import (
    ControlContext,
    SafetyVerdict,
    authorize_start,
)
from tests.dispatch_labels import STANDARD_MODE_LABELS, STANDARD_OPTIONS

PV = EXECUTION_INTENT_PV_ONLY_CHARGE


def arm1(power_kw: float = -2.0, mode: int = 1):
    return plan_dispatch_arm(
        mode=mode,
        power_kw=power_kw,
        cutoff_soc_percent=95,
        duration_minutes=20,
        mode_labels=STANDARD_MODE_LABELS,
    )


def fake_hass() -> MagicMock:
    hass = MagicMock()
    hass.services.async_call = AsyncMock()
    hass.states.get.return_value = MagicMock(
        attributes={"options": list(STANDARD_OPTIONS)}
    )
    return hass


def test_static_executable_set_is_unchanged() -> None:
    assert frozenset({2}) == CONTROL_EXECUTABLE_DISPATCH_MODES
    assert frozenset({1}) == CONTROL_GATED_DISPATCH_MODES


def test_gate_closed_refuses_with_a_reason() -> None:
    assert (
        dispatch_refusal(PV, arm1(), mode_labels=STANDARD_MODE_LABELS)
        == CONTROL_REFUSE_DISPATCH_MODE
    )
    # A mode-2 arm under the gated intent is refused too while closed.
    assert (
        dispatch_refusal(PV, arm1(mode=2), mode_labels=STANDARD_MODE_LABELS)
        == CONTROL_REFUSE_DISPATCH_MODE
    )
    # Other intents cannot use mode 1 even with the gate open.
    for intent in (EXECUTION_INTENT_GRID_CHARGE, None):
        assert (
            dispatch_refusal(
                intent, arm1(), extended_open=True, mode_labels=STANDARD_MODE_LABELS
            )
            == CONTROL_REFUSE_DISPATCH_MODE
        )


def test_gate_open_accepts_mode_one_negative_only() -> None:
    assert (
        dispatch_refusal(
            PV, arm1(), extended_open=True, mode_labels=STANDARD_MODE_LABELS
        )
        is None
    )
    assert (
        dispatch_refusal(
            PV, arm1(power_kw=1.0), extended_open=True, mode_labels=STANDARD_MODE_LABELS
        )
        == CONTROL_REFUSE_DISPATCH_SIGN
    )
    # Mode 2 is not the PV-only mode.
    assert (
        dispatch_refusal(
            PV, arm1(mode=2), extended_open=True, mode_labels=STANDARD_MODE_LABELS
        )
        == CONTROL_REFUSE_DISPATCH_MODE
    )


async def test_closed_gate_sends_nothing() -> None:
    hass = fake_hass()
    with pytest.raises(ControlActionNotPermitted):
        await async_execute(hass, arm1(), intent=PV)
    hass.services.async_call.assert_not_called()


async def test_open_gate_sends_mode_one_with_enable_last() -> None:
    hass = fake_hass()
    sent = await async_execute(hass, arm1(), intent=PV, extended_open=True)
    calls = hass.services.async_call.await_args_list
    assert sent == len(calls) == len(arm1())
    entities = [c.args[2]["entity_id"] for c in calls]
    assert entities[0] == DISPATCH_MODE_SELECT
    assert calls[0].args[2]["option"] == GATED_DISPATCH_MODE_LABELS[1]
    assert entities[-1] == DISPATCH_ENABLE
    assert entities.count(DISPATCH_ENABLE) == 1


def test_transition_table_goes_via_hold_from_discharge() -> None:
    assert BATTERY_STATE_PV_ONLY_CHARGE in ALLOWED_DIRECT_TRANSITIONS
    direct = [BATTERY_STATE_DISCHARGE, BATTERY_STATE_PV_ONLY_CHARGE]
    assert battery_transition_issues(direct, min_dwell_steps=1)
    via_hold = [
        BATTERY_STATE_DISCHARGE,
        BATTERY_STATE_HOLD,
        BATTERY_STATE_PV_ONLY_CHARGE,
    ]
    assert battery_transition_issues(via_hold, min_dwell_steps=1) == []


# -- dry_run and a non-automatic battery owner suppress every new write -------

_NOW = datetime(2027, 1, 5, 10, 7, tzinfo=UTC)


def _send_rig(dry_run: bool, hass: MagicMock | None = None) -> MagicMock:
    """A coordinator stand-in wired to the real send site."""
    me = MagicMock()
    me._async_send_locked = types.MethodType(
        coord_mod.AlphaEmsCoordinator._async_send_locked, me
    )
    me._executing_intent = MagicMock(return_value=PV)
    me._mode1_open = False
    # The outage gate (#2809) reads this flag at the send site; a bare
    # MagicMock attribute would be truthy and refuse every write.
    me._outage_active = False
    me._staged_write_landed = MagicMock(return_value=True)
    me.config.dry_run = dry_run
    me._dry_run_commands = 0
    me._last_control_write = None
    if hass is not None:
        me.hass = hass
    return me


async def test_dry_run_sends_no_pv_only_charge_step() -> None:
    steps = arm1()
    execute = AsyncMock()
    # Control: with dry_run off the same steps do reach async_execute.
    live = _send_rig(False)
    with patch.object(coord_mod, "async_execute", execute):
        assert await live._async_send_locked(steps, now=_NOW, verify=None)
    assert execute.await_count == 1
    assert execute.await_args.kwargs["intent"] == PV

    execute.reset_mock()
    dry = _send_rig(True)
    with patch.object(coord_mod, "async_execute", execute):
        assert await dry._async_send_locked(steps, now=_NOW, verify=None)
    execute.assert_not_called()
    assert dry._dry_run_commands == len(steps)
    assert dry._last_control_write is None


async def test_dry_run_makes_no_service_call_on_the_real_adapter() -> None:
    hass = fake_hass()
    dry = _send_rig(True, hass)
    await dry._async_send_locked(arm1(), now=_NOW, verify=None)
    hass.services.async_call.assert_not_called()


async def test_the_real_send_site_cannot_open_the_gate() -> None:
    """With the coordinator's mode-1 flag closed, the send site refuses mode 1."""
    hass = fake_hass()
    live = _send_rig(False, hass)
    assert live._mode1_open is False
    assert not await live._async_send_locked(arm1(), now=_NOW, verify=None)
    hass.services.async_call.assert_not_called()


async def test_the_send_site_passes_the_open_flag_and_sends_mode_one() -> None:
    """The flag is the only switch: open, the same send site sends mode 1."""
    hass = fake_hass()
    live = _send_rig(False, hass)
    live._mode1_open = True
    assert await live._async_send_locked(arm1(), now=_NOW, verify=None)
    options = [
        c.args[2].get("option") for c in hass.services.async_call.await_args_list
    ]
    assert GATED_DISPATCH_MODE_LABELS[1] in options


@pytest.mark.parametrize("owner", ["manual", "external", "returning", "bogus"])
def test_a_non_automatic_owner_refuses_the_pv_only_charge_start(owner: str) -> None:
    context = ControlContext(
        mode=CONTROL_MODE_ACTIVE, execution_enabled=True, seconds_since_last_write=None
    )
    kwargs = {
        "commands_planned": len(arm1()),
        "starts_or_increases": True,
        "action": "charge",
        "intent": PV,
    }
    safe = SafetyVerdict(True, None, ())
    # Control: an automatic owner is not refused for the owner.
    automatic = authorize_start(safe, context, owner_state="automatic", **kwargs)
    assert automatic.refusal != REFUSE_OWNER_NOT_AUTOMATIC
    decision = authorize_start(safe, context, owner_state=owner, **kwargs)
    assert decision.authorized is False
    assert decision.refusal == REFUSE_OWNER_NOT_AUTOMATIC


# -- PV switch off (curtail): a marker, behind the same gate ------------------


def pv_off_arm(power_kw: float = -2.0, mode: int = 2):
    return plan_dispatch_arm(
        mode=mode,
        power_kw=power_kw,
        cutoff_soc_percent=95,
        duration_minutes=20,
        pv_enabled=False,
        mode_labels=STANDARD_MODE_LABELS,
    )


def _pv_off_steps(steps):
    return [
        s
        for s in steps
        if s.entity_id == DISPATCH_PV_SWITCH and s.service == "turn_off"
    ]


def test_pv_off_arm_has_the_switch_before_the_enable() -> None:
    steps = pv_off_arm()
    assert len(_pv_off_steps(steps)) == 1
    entities = [s.entity_id for s in steps]
    assert entities.index(DISPATCH_PV_SWITCH) < entities.index(DISPATCH_ENABLE)
    assert entities[-1] == DISPATCH_ENABLE


@pytest.mark.parametrize("intent", [EXECUTION_INTENT_GRID_CHARGE, None])
def test_gate_closed_refuses_every_pv_off_step(intent) -> None:
    assert (
        dispatch_refusal(intent, pv_off_arm(), mode_labels=STANDARD_MODE_LABELS)
        == CONTROL_REFUSE_PV_SWITCH
    )
    # The gated intent is refused outright while closed.
    assert (
        dispatch_refusal(PV, pv_off_arm(), mode_labels=STANDARD_MODE_LABELS) is not None
    )


async def test_gate_closed_sends_no_pv_off_step() -> None:
    hass = fake_hass()
    with pytest.raises(ControlActionNotPermitted):
        await async_execute(hass, pv_off_arm(), intent=EXECUTION_INTENT_GRID_CHARGE)
    hass.services.async_call.assert_not_called()


async def test_gate_open_sends_pv_off_with_mode_two_and_enable_last() -> None:
    hass = fake_hass()
    steps = pv_off_arm()
    sent = await async_execute(
        hass, steps, intent=EXECUTION_INTENT_GRID_CHARGE, pv_switch_open=True
    )
    calls = hass.services.async_call.await_args_list
    assert sent == len(calls) == len(steps)
    entities = [c.args[2]["entity_id"] for c in calls]
    assert calls[0].args[2]["option"] == DISPATCH_MODE_LABELS[2]
    assert entities.index(DISPATCH_PV_SWITCH) < entities.index(DISPATCH_ENABLE)
    assert entities[-1] == DISPATCH_ENABLE


def test_pv_off_follows_the_pv_switch_flag_only() -> None:
    def refusal(**flags):
        return dispatch_refusal(
            EXECUTION_INTENT_GRID_CHARGE,
            pv_off_arm(),
            mode_labels=STANDARD_MODE_LABELS,
            **flags,
        )

    assert refusal(extended_open=True) == CONTROL_REFUSE_PV_SWITCH
    assert refusal(pv_switch_open=True) is None


def test_a_pv_off_after_the_enable_is_refused_even_with_the_gate_open() -> None:
    steps = pv_off_arm()
    reordered = tuple(s for s in steps if s.entity_id != DISPATCH_PV_SWITCH) + tuple(
        _pv_off_steps(steps)
    )
    assert (
        dispatch_refusal(
            EXECUTION_INTENT_GRID_CHARGE,
            reordered,
            extended_open=True,
            pv_switch_open=True,
            mode_labels=STANDARD_MODE_LABELS,
        )
        == CONTROL_REFUSE_PV_SWITCH
    )


async def test_dry_run_sends_no_pv_off_step() -> None:
    steps = pv_off_arm()
    execute = AsyncMock()
    dry = _send_rig(True)
    with patch.object(coord_mod, "async_execute", execute):
        assert await dry._async_send_locked(steps, now=_NOW, verify=None)
    execute.assert_not_called()
    assert dry._dry_run_commands == len(steps)


def test_curtail_marker_is_a_row_flag_and_a_transition_state() -> None:
    from custom_components.alpha_ems_manager.const import BATTERY_STATE_PV_OFF

    assert BATTERY_STATE_PV_OFF in ALLOWED_DIRECT_TRANSITIONS
    assert (
        BATTERY_STATE_DISCHARGE not in ALLOWED_DIRECT_TRANSITIONS[BATTERY_STATE_PV_OFF]
    )
    direct = [BATTERY_STATE_DISCHARGE, BATTERY_STATE_PV_OFF]
    assert battery_transition_issues(direct, min_dwell_steps=1)
    via = [BATTERY_STATE_DISCHARGE, BATTERY_STATE_HOLD, BATTERY_STATE_PV_OFF]
    assert battery_transition_issues(via, min_dwell_steps=1) == []


@pytest.mark.parametrize("owner", ["manual", "external", "returning", "bogus"])
def test_a_non_automatic_owner_refuses_a_pv_off_arm(owner: str) -> None:
    """A PV-off arm is a mode-2 grid-charge start with the PV switch off."""
    steps = pv_off_arm()
    assert len(_pv_off_steps(steps)) == 1  # the situation really is a PV-off arm
    context = ControlContext(
        mode=CONTROL_MODE_ACTIVE, execution_enabled=True, seconds_since_last_write=None
    )
    kwargs = {
        "commands_planned": len(steps),
        "starts_or_increases": True,
        "action": "charge",
        "intent": EXECUTION_INTENT_GRID_CHARGE,
    }
    safe = SafetyVerdict(True, None, ())
    # Control: with an automatic owner the same start is not refused for the owner.
    automatic = authorize_start(safe, context, owner_state="automatic", **kwargs)
    assert automatic.refusal != REFUSE_OWNER_NOT_AUTOMATIC
    decision = authorize_start(safe, context, owner_state=owner, **kwargs)
    assert decision.authorized is False
    assert decision.refusal == REFUSE_OWNER_NOT_AUTOMATIC


# --- floor guard (every send and renewal) ------------------------------------

from custom_components.alpha_ems_manager.alphaess_device import (  # noqa: E402
    MODE1_REFUSE_AT_FLOOR,
    MODE1_REFUSE_CUTOFF_UNREADABLE,
    MODE1_REFUSE_FLOOR_UNKNOWN,
    MODE1_REFUSE_SOC_UNREADABLE,
    mode1_floor_percent,
    mode1_floor_refusal,
)

# Policy floor, write floor and cutoff are deliberately unequal. The reserve states
# are the three of lessons 9f4c9193 / 7f243f0f: off (write floor = protection),
# on-not-raised (same) and on-raised (higher write floor wins).
RESERVE_STATES = {
    "off": 12.0,
    "on_not_raised": 12.0,
    "on_raised": 33.0,
}


def _coordinator(write_floor: float, cutoff: float | None, monkeypatch):
    coord = object.__new__(coord_mod.AlphaEmsCoordinator)
    coord.hass = MagicMock()
    reserve = types.SimpleNamespace(
        rounded_write_floor_percent=write_floor,
        effective_min_soc_percent=17.0,  # policy floor: never the guard's input
    )
    coord.data = {"battery_plan": types.SimpleNamespace(reserve=reserve)}
    monkeypatch.setattr(coord_mod, "read_discharge_cutoff_percent", lambda hass: cutoff)
    return coord


@pytest.mark.parametrize("state", RESERVE_STATES)
@pytest.mark.parametrize("cutoff", [8.2, 20.4, None])
def test_floor_is_the_higher_of_write_floor_and_read_cutoff(
    state, cutoff, monkeypatch
) -> None:
    write_floor = RESERVE_STATES[state]
    coord = _coordinator(write_floor, cutoff, monkeypatch)
    if cutoff is None:
        assert coord.mode1_floor_refusal(99.0) == MODE1_REFUSE_CUTOFF_UNREADABLE
        return
    floor = max(write_floor, float(-(-cutoff // 1)))
    assert mode1_floor_percent(write_floor, cutoff) == floor
    assert coord.mode1_floor_refusal(floor) == MODE1_REFUSE_AT_FLOOR
    assert coord.mode1_floor_refusal(floor - 0.5) == MODE1_REFUSE_AT_FLOOR
    assert coord.mode1_floor_refusal(floor + 0.5) is None
    # The policy floor (17) is not the guard's input.
    assert coord.mode1_floor_refusal(17.5) == (
        MODE1_REFUSE_AT_FLOOR if floor >= 17.5 else None
    )


def test_an_unreadable_soc_or_cutoff_refuses() -> None:
    assert mode1_floor_refusal(None, 12.0, 8.0) == MODE1_REFUSE_SOC_UNREADABLE
    assert mode1_floor_refusal(80.0, 12.0, None) == MODE1_REFUSE_CUTOFF_UNREADABLE
    assert mode1_floor_refusal(80.0, None, 8.0) == MODE1_REFUSE_FLOOR_UNKNOWN


def test_the_floor_is_the_same_after_a_restart_or_a_dead_man_expiry(
    monkeypatch,
) -> None:
    """The guard keeps no state: a fresh coordinator decides like a running one."""
    first = _coordinator(33.0, 20.4, monkeypatch)
    again = _coordinator(33.0, 20.4, monkeypatch)  # restart / expiry: rebuilt
    for soc in (20.0, 33.0, 33.1, 60.0):
        assert first.mode1_floor_refusal(soc) == again.mode1_floor_refusal(soc)
    assert again.mode1_floor_refusal(33.0) == MODE1_REFUSE_AT_FLOOR


# --- cleanup never undercuts the cutoff and never writes its entity -----------


def test_cleanup_is_at_or_above_the_cutoff_and_never_writes_the_cutoff_entity() -> None:
    from custom_components.alpha_ems_manager.alphaess_device import (
        DISPATCH_CUTOFF_SOC,
        NUMBER_DISCHARGE_CUTOFF_SOC,
        SENSOR_DISCHARGE_CUTOFF_SOC,
        plan_dispatch_cleanup,
    )

    inverter_cutoff = {NUMBER_DISCHARGE_CUTOFF_SOC, SENSOR_DISCHARGE_CUTOFF_SOC}
    for cutoff in (9, 21, 34):
        steps = plan_dispatch_cleanup(cutoff)
        written = [s for s in steps if s.entity_id == DISPATCH_CUTOFF_SOC]
        assert written, "cleanup must rewrite the volatile dispatch cutoff"
        assert all(s.value >= cutoff for s in written)
        assert not inverter_cutoff & {s.entity_id for s in steps}
    # Unreadable cutoff: no cutoff value of ours is written at all.
    assert not [
        s for s in plan_dispatch_cleanup(None) if s.entity_id == DISPATCH_CUTOFF_SOC
    ]


# --- a stop, cleanup or floor hold never depends on the flag ----------------


@pytest.mark.parametrize("extended_open", [False, True])
def test_a_stop_cleanup_or_floor_hold_is_sendable_under_the_gated_intent(
    extended_open: bool,
) -> None:
    from custom_components.alpha_ems_manager.alphaess_device import (
        plan_dispatch_cleanup,
        plan_dispatch_floor_hold,
        plan_dispatch_stop,
    )

    for steps in (
        plan_dispatch_stop(),
        plan_dispatch_cleanup(21),
        plan_dispatch_floor_hold(34, 20, STANDARD_MODE_LABELS),
    ):
        assert (
            dispatch_refusal(
                PV,
                steps,
                extended_open=extended_open,
                mode_labels=STANDARD_MODE_LABELS,
            )
            is None
        )


def test_a_zero_power_mode_one_list_is_still_refused_with_the_flag_closed() -> None:
    assert (
        dispatch_refusal(PV, arm1(power_kw=0.0), mode_labels=STANDARD_MODE_LABELS)
        == CONTROL_REFUSE_DISPATCH_MODE
    )
    # And a mode-2 list with a power is no hold: refused, flag open or closed.
    for extended_open in (False, True):
        assert (
            dispatch_refusal(
                PV,
                arm1(mode=2),
                extended_open=extended_open,
                mode_labels=STANDARD_MODE_LABELS,
            )
            == CONTROL_REFUSE_DISPATCH_MODE
        )
