"""The Dispatch surface: what may be written to it, and what may never be.

**Two surfaces, two sign conventions, and they must never meet.** The helper
families take a positive magnitude and carry direction in *which family* was
written. Raw Dispatch takes a **signed** power: negative charges, positive
discharges. Mixing them would command a charge as a discharge, so the tests here
assert the separation structurally as well as behaviourally.

The interlock is two-part on purpose. Direction on this surface is a *value*, not
a choice of entity, so the entity subset test that keeps a discharge off the
helper families cannot see a wrong-way dispatch at all -- and the value check
cannot see an unknown entity. Both run, and neither is a substitute for the other.
"""

from __future__ import annotations

import inspect
import types
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.core import HomeAssistant

from custom_components.alpha_ems_manager import coordinator as coord_mod
from custom_components.alpha_ems_manager import ems_runner
from custom_components.alpha_ems_manager.alphaess_adapter import (
    ControlActionNotPermitted,
    async_execute,
    steps_outside_capability,
)
from custom_components.alpha_ems_manager.alphaess_device import (
    BOOLEAN_EXECUTION_OWNER,
    CHARGE_FAMILY,
    CONFLICTING_FAMILIES,
    DISCHARGE_FAMILY,
    DISPATCH_CUTOFF_SOC,
    DISPATCH_DURATION,
    DISPATCH_ENABLE,
    DISPATCH_ENTITIES,
    DISPATCH_MODE_LABELS,
    DISPATCH_MODE_SELECT,
    DISPATCH_POWER,
    DISPATCH_PV_SWITCH,
    DISPATCH_TIMER,
    PERMITTED_SERVICES,
    SERVICE_SELECT_OPTION,
    CommandStep,
    dispatch_mode_step,
    dispatch_refusal,
    plan_dispatch_arm,
    plan_dispatch_cleanup,
    plan_dispatch_cutoff,
    plan_dispatch_power,
    plan_dispatch_rearm,
    plan_dispatch_stop,
)
from custom_components.alpha_ems_manager.const import (
    CONTROL_EXECUTABLE_DISPATCH_MODES,
    CONTROL_EXECUTABLE_DISPATCH_SIGNS,
    CONTROL_REFUSE_DISPATCH_MODE,
    CONTROL_REFUSE_DISPATCH_SIGN,
    EXECUTION_INTENT_GRID_CHARGE,
    EXECUTION_INTENT_NET_EXPORT,
    EXECUTION_VERIFY_DISPATCH_INACTIVE,
    LIFECYCLE_CLEANUP_COMPLETE,
    LIFECYCLE_STOPPED,
    STEERING_EMS_LP,
    STOP_SCOPE_ABORT,
)
from custom_components.alpha_ems_manager.ems.planner import fallback as fallback_mod
from custom_components.alpha_ems_manager.ems.planner.fallback import (
    RECOVERY_CYCLES,
    choose,
)
from custom_components.alpha_ems_manager.ems.planner.loop import PlannerOutcome
from tests.dispatch_labels import STANDARD_MODE_LABELS
from tests.tariff_fixtures import confirmed_tariffs  # noqa: F401

from .test_ems_live_steering import CHARGING

pytestmark = pytest.mark.usefixtures("confirmed_tariffs")


def arm(power_kw: float = -2.3, mode: int = 2) -> tuple[CommandStep, ...]:
    """Return a healthy mode-2 charge arm."""
    return plan_dispatch_arm(
        mode=mode,
        power_kw=power_kw,
        cutoff_soc_percent=95,
        duration_minutes=20,
        mode_labels=STANDARD_MODE_LABELS,
    )


def entities(steps: tuple[CommandStep, ...]) -> list[str]:
    """Return the entities a step list touches, in order."""
    return [step.entity_id for step in steps]


# -- 1. the surface is the real one ------------------------------------------


def test_every_dispatch_entity_is_a_helper_and_not_a_readback_sensor() -> None:
    """**The read-only sensors are not a write surface**, and never were.

    ``sensor.alphaess_dispatch_*`` is the device's own readback. Designing against
    it would mean writing to something that only reports.
    """
    for entity in DISPATCH_ENTITIES:
        assert not entity.startswith("sensor."), entity
        domain = entity.split(".", 1)[0]
        assert domain in {"input_boolean", "input_number", "input_select"}
    assert DISPATCH_TIMER.startswith("timer."), DISPATCH_TIMER


def test_the_six_conflicting_families_are_all_declared() -> None:
    """All six the vendor automation disables, not the four modelled before."""
    names = [name for name, _ in CONFLICTING_FAMILIES]

    assert names == [
        "force_charging",
        "force_discharging",
        "force_import",
        "force_export",
        "excess_export",
        "peak_shaving",
    ]
    assert len({entity for _, entity in CONFLICTING_FAMILIES}) == 6


def test_selecting_a_mode_uses_the_exact_package_label() -> None:
    """The package parses the number out of the label, so near enough is wrong."""
    step = dispatch_mode_step(2, STANDARD_MODE_LABELS)

    assert (step.domain, step.service) == SERVICE_SELECT_OPTION
    assert step.entity_id == DISPATCH_MODE_SELECT
    assert step.option == "State of Charge Control (2)"
    assert step.value is None, "a label is not a number"


def test_an_unknown_mode_fails_loudly_rather_than_selecting_nothing() -> None:
    """A select that silently sends nothing is worse than one that raises."""
    with pytest.raises(KeyError):
        dispatch_mode_step(19, STANDARD_MODE_LABELS)


def test_the_select_service_is_permitted_and_is_the_only_addition() -> None:
    """One new service, and it is the one the label needs."""
    assert SERVICE_SELECT_OPTION in PERMITTED_SERVICES
    assert len(PERMITTED_SERVICES) == 4
    assert ("input_button", "press") not in PERMITTED_SERVICES


# -- 2. the sequences --------------------------------------------------------


def test_the_arm_settles_every_parameter_before_enabling() -> None:
    """**Enable last**, because it is edge-triggered: it is what makes the
    settled values take effect.

    The happy consequence is that an interrupted sequence is inert rather than
    dangerous -- the numbers mean nothing until the boolean changes, so a partial
    run commands nothing at all.
    """
    steps = arm()

    assert entities(steps) == [
        DISPATCH_MODE_SELECT,
        DISPATCH_POWER,
        DISPATCH_CUTOFF_SOC,
        DISPATCH_DURATION,
        DISPATCH_PV_SWITCH,
        DISPATCH_ENABLE,
    ]
    assert steps[-1].entity_id == DISPATCH_ENABLE
    assert steps[-1].service == "turn_on"


def test_the_arm_asserts_the_pv_switch_rather_than_assuming_it() -> None:
    """Its fail-safe state is on, and a previous run of ours may have left it off."""
    on = arm()
    pv = next(step for step in on if step.entity_id == DISPATCH_PV_SWITCH)

    assert pv.service == "turn_on"

    curtailing = plan_dispatch_arm(
        mode=2,
        power_kw=-1.0,
        cutoff_soc_percent=95,
        duration_minutes=20,
        pv_enabled=False,
        mode_labels=STANDARD_MODE_LABELS,
    )
    pv_off = next(step for step in curtailing if step.entity_id == DISPATCH_PV_SWITCH)
    assert pv_off.service == "turn_off"


def test_a_power_correction_is_exactly_one_write() -> None:
    """**One entity, one write.**

    A correction does not touch the duration -- that would re-arm the dead-man on
    a cadence the economics never chose -- and does not touch the enable, because
    the dispatch stays on for the whole run.
    """
    steps = plan_dispatch_power(-3.4)

    assert entities(steps) == [DISPATCH_POWER]
    assert steps[0].value == pytest.approx(-3.4)


def test_a_rearm_is_exactly_one_write_and_it_is_the_duration() -> None:
    """Writing the duration rewrites the register and restarts the vendor timer."""
    assert entities(plan_dispatch_rearm(25)) == [DISPATCH_DURATION]
    assert plan_dispatch_rearm(25)[0].value == pytest.approx(25.0)


def test_a_cutoff_change_is_exactly_one_write() -> None:
    """Live in mode 2 only, and asserted as its own operation."""
    assert entities(plan_dispatch_cutoff(90)) == [DISPATCH_CUTOFF_SOC]


def test_the_stop_is_the_enable_alone() -> None:
    """**And it is also the whole of the emergency self-stop.**

    That authority grants exactly one operation, so it is exactly this function
    and there is no second definition of "the narrow stop" to drift away from.
    Turning the enable off triggers the package's own reset, which writes Dispatch
    Start = 0, so no reset button is needed.
    """
    steps = plan_dispatch_stop()

    assert entities(steps) == [DISPATCH_ENABLE]
    assert steps[0].service == "turn_off"
    assert len(steps) == 1


def test_the_cleanup_leaves_nothing_a_later_run_could_inherit() -> None:
    """Setting power to zero is not a stop, and this deliberately does more.

    A dispatch left armed at zero still holds a duration, a cutoff and a timer,
    so a short run following a long one would silently acquire the long one's
    dead-man.
    """
    steps = plan_dispatch_cleanup(4.0)
    touched = entities(steps)

    assert DISPATCH_POWER in touched
    assert DISPATCH_DURATION in touched
    assert DISPATCH_CUTOFF_SOC in touched
    assert DISPATCH_PV_SWITCH in touched
    # The marker last: until it is off the dispatch is still owned, and releasing
    # ownership early would leave Alpha EMS unable to finish its own cleanup.
    assert touched[-1] == BOOLEAN_EXECUTION_OWNER
    # And the PV switch goes back to its fail-safe state.
    pv = next(step for step in steps if step.entity_id == DISPATCH_PV_SWITCH)
    assert pv.service == "turn_on"


def test_the_stop_and_the_cleanup_never_share_a_step() -> None:
    """Whatever is withheld pending verification must actually be withheld."""
    stop = set(entities(plan_dispatch_stop()))
    cleanup = set(entities(plan_dispatch_cleanup(4.0)))

    assert not stop & cleanup


# -- 3. the value half of the interlock --------------------------------------


def test_a_healthy_mode_two_charge_is_permitted_at_both_boundaries() -> None:
    """The one combination beta.25 may command."""
    steps = arm()

    assert steps_outside_capability(steps) == ()
    assert (
        dispatch_refusal(
            EXECUTION_INTENT_GRID_CHARGE, steps, mode_labels=STANDARD_MODE_LABELS
        )
        is None
    )


@pytest.mark.parametrize("power_kw", [0.1, 1.0, 2.3, 20.0])
def test_a_positive_dispatch_power_is_refused(power_kw: float) -> None:
    """**The sign is part of the barrier, not a downstream check.**

    Direction on this surface is a signed number, so the entity subset test
    cannot see a wrong-way dispatch at all. This is the check that can.
    """
    steps = plan_dispatch_power(power_kw)

    assert steps_outside_capability(steps) == (), "the entity itself is permitted"
    assert (
        dispatch_refusal(
            EXECUTION_INTENT_GRID_CHARGE, steps, mode_labels=STANDARD_MODE_LABELS
        )
        == CONTROL_REFUSE_DISPATCH_SIGN
    )


@pytest.mark.parametrize("power_kw", [0.0, -0.1, -2.3, -10.0])
def test_zero_and_negative_powers_are_permitted(power_kw: float) -> None:
    """Zero has to be permitted, and that is not a loophole.

    It is what the direction gate produces when the grid target would require a
    discharge, and what the cleanup writes. Holding the battery still is the
    physical meaning of "do not discharge"; refusing to write it would leave the
    previous charge running into the reversal it was told to stop.
    """
    assert (
        dispatch_refusal(
            EXECUTION_INTENT_GRID_CHARGE,
            plan_dispatch_power(power_kw),
            mode_labels=STANDARD_MODE_LABELS,
        )
        is None
    )


@pytest.mark.parametrize("mode", [6, 7])
def test_a_gated_mode_is_refused_even_though_it_is_modelled(mode: int) -> None:
    """Modes 6 and 7 are planned, labelled and tested -- and not commandable.

    Neither is a controllable kW primitive in any case: the package writes the
    power register as a bare 32000 for anything outside modes 1, 2, 3 and 5, so a
    kW figure in mode 7 commands nothing at all.
    """
    assert mode in DISPATCH_MODE_LABELS
    assert mode not in CONTROL_EXECUTABLE_DISPATCH_MODES
    assert (
        dispatch_refusal(
            EXECUTION_INTENT_GRID_CHARGE,
            (dispatch_mode_step(mode, STANDARD_MODE_LABELS),),
            mode_labels=STANDARD_MODE_LABELS,
        )
        == CONTROL_REFUSE_DISPATCH_MODE
    )


def test_an_arm_in_a_gated_mode_is_refused_whole() -> None:
    """The refusal is on the list, so there are no partial writes."""
    assert (
        dispatch_refusal(
            EXECUTION_INTENT_GRID_CHARGE, arm(mode=7), mode_labels=STANDARD_MODE_LABELS
        )
        == CONTROL_REFUSE_DISPATCH_MODE
    )


def test_an_unlabelled_mode_string_is_refused() -> None:
    """A near-miss label selects a different mode or none, so it is refused."""
    step = CommandStep(
        *SERVICE_SELECT_OPTION, DISPATCH_MODE_SELECT, option="State of Charge Control"
    )

    assert (
        dispatch_refusal(
            EXECUTION_INTENT_GRID_CHARGE, (step,), mode_labels=STANDARD_MODE_LABELS
        )
        == CONTROL_REFUSE_DISPATCH_MODE
    )


def test_the_executable_envelope_is_stated_in_one_place() -> None:
    """The barrier itself says mode 2 and which sign each intent may command.

    beta.27 executes two directions, so a single scalar can no longer express the
    envelope. The map is the stronger statement: it pins both permitted signs
    *and*, by omission, refuses every other intent -- which is how ``serve_load``
    and the negative-price modes stay blocked without being enumerated.
    """
    assert frozenset({2}) == CONTROL_EXECUTABLE_DISPATCH_MODES
    assert CONTROL_EXECUTABLE_DISPATCH_SIGNS == {
        EXECUTION_INTENT_GRID_CHARGE: -1,
        EXECUTION_INTENT_NET_EXPORT: +1,
    }


def test_the_discharge_family_is_still_refused_on_the_other_surface() -> None:
    """Widening the Dispatch surface must not have widened the helper one."""
    step = CommandStep("input_boolean", "turn_on", DISCHARGE_FAMILY.activate)

    assert steps_outside_capability((step,)) == (DISCHARGE_FAMILY.activate,)


def test_the_charge_family_and_the_dispatch_surface_are_disjoint() -> None:
    """Two surfaces, and no entity belongs to both."""
    assert not set(CHARGE_FAMILY.entities) & set(DISPATCH_ENTITIES)
    assert not set(DISCHARGE_FAMILY.entities) & set(DISPATCH_ENTITIES)


# -- 4. the send site refuses, not just the planner --------------------------


async def test_the_send_site_refuses_a_positive_power(hass: HomeAssistant) -> None:
    """Asserted at the wire, because that is the interlock that has to hold."""
    with pytest.raises(ControlActionNotPermitted) as caught:
        await async_execute(
            hass, plan_dispatch_power(2.3), intent=EXECUTION_INTENT_GRID_CHARGE
        )

    assert CONTROL_REFUSE_DISPATCH_SIGN in str(caught.value)


async def test_the_send_site_refuses_a_gated_mode(hass: HomeAssistant) -> None:
    """Same boundary, other half of the value check."""
    with pytest.raises(ControlActionNotPermitted) as caught:
        await async_execute(
            hass,
            (dispatch_mode_step(7, STANDARD_MODE_LABELS),),
            intent=EXECUTION_INTENT_GRID_CHARGE,
        )

    assert CONTROL_REFUSE_DISPATCH_MODE in str(caught.value)


async def test_a_refused_list_reaches_no_service(hass: HomeAssistant) -> None:
    """**No partial writes.** The refusal is on the list, before the first call."""
    calls: list = []

    async def record(call) -> None:
        calls.append(call)

    for domain, service in PERMITTED_SERVICES:
        hass.services.async_register(domain, service, record)

    with pytest.raises(ControlActionNotPermitted):
        await async_execute(hass, arm(mode=7), intent=EXECUTION_INTENT_GRID_CHARGE)

    assert calls == []


# -- 6. the LP -> native fallback, as a table ---------------------------------
#
# Current chain (after the DP removal): LP, then the inverter's own mode. The
# table runs ``trigger -> chosen steering -> command list -> final state``. The
# stop is driven through the real ``_async_stop_dispatch`` and the real send
# site (``_async_send_locked``); only the service call and the readback are
# stubbed, so the command list is exactly what would reach the adapter.

_NOW = datetime(2027, 1, 5, 10, 7, tzinfo=UTC)
_STOP = entities(plan_dispatch_stop())
_CLEANUP = entities(plan_dispatch_cleanup(4.0))
_TIMEOUT = PlannerOutcome(None, "timeout", 1.0, "quarter")
_ERROR = PlannerOutcome(None, "error", 1.0, "quarter")
_OWN = "alphaess_own"


def _stop_rig(readback_ok: bool, dry_run: bool = False):
    """Return a coordinator stand-in wired to the real stop and send site."""
    me = MagicMock()
    me._async_send_locked = types.MethodType(
        coord_mod.AlphaEmsCoordinator._async_send_locked, me
    )
    me._staged_write_landed = MagicMock(return_value=readback_ok)
    me._executing_intent = MagicMock(return_value=EXECUTION_INTENT_GRID_CHARGE)
    me.config.dry_run = dry_run
    me._dry_run_commands = 0
    me._last_control_write = None
    return me


async def _stop_after_fallback(readback_ok: bool, dry_run: bool = False):
    """Stop an armed dispatch the way the fallback path does; return what happened."""
    me = _stop_rig(readback_ok, dry_run)
    execute = AsyncMock()
    with patch.object(coord_mod, "async_execute", execute):
        await coord_mod.AlphaEmsCoordinator._async_stop_dispatch(
            me, _NOW, MagicMock(), "lp_timeout", scope=STOP_SCOPE_ABORT
        )
    sent = [entities(call.args[1]) for call in execute.call_args_list]
    notes = [call.args[0] for call in me._note_lifecycle.call_args_list]
    return sent, notes, me


def _drive(selector, outcomes):
    """Run one selector cycle per outcome; return the (chosen, reason) per cycle."""
    seen = []
    for outcome in outcomes:
        targets = selector.select(STEERING_EMS_LP, outcome, _NOW)
        assert targets == () or selector.chosen == "lp"
        seen.append((selector.chosen, selector.reason))
    return seen


FALLBACK_TABLE = [
    pytest.param(
        [CHARGING, _TIMEOUT],
        (_OWN, "lp_timeout"),
        True,
        [_STOP + _CLEANUP],
        [LIFECYCLE_STOPPED, LIFECYCLE_CLEANUP_COMPLETE],
        True,
        id="armed-dispatch-lp-timeout-stop-then-cleanup",
    ),
    pytest.param(
        [CHARGING, _TIMEOUT],
        (_OWN, "lp_timeout"),
        False,
        [_STOP],
        [],
        False,
        id="failed-readback-stop-only-cleanup-withheld",
    ),
]


@pytest.mark.parametrize(
    ("lp_cycles", "choice", "readback_ok", "commands", "notes", "abandoned"),
    FALLBACK_TABLE,
)
async def test_fallback_table_armed_dispatch_and_failed_readback(
    lp_cycles, choice, readback_ok, commands, notes, abandoned
) -> None:
    """Trigger -> native steering -> exact commands -> final state."""
    selector = ems_runner.LiveSelector()
    assert _drive(selector, lp_cycles)[-1] == choice
    assert selector.own_mode_active

    sent, lifecycle, me = await _stop_after_fallback(readback_ok)
    # The stop is one send, the cleanup a second one; flatten what was sent.
    assert [e for batch in sent for e in batch] == [e for c in commands for e in c]
    assert lifecycle == notes
    assert me._abandon_execution.called is abandoned
    # Degraded stop: the evidence stays so the next refresh retries; the
    # dead-man (not a cleanup) is the backstop meanwhile.
    assert me._clear_execution_record.called is False
    if not readback_ok:
        assert _CLEANUP[-1] not in [e for batch in sent for e in batch]
        assert me._staged_write_landed.call_args.args == (
            EXECUTION_VERIFY_DISPATCH_INACTIVE,
        )


def test_fallback_table_recovery_after_three_ok_cycles() -> None:
    """The LP steers again only on the third consecutive ok cycle; nothing is sent."""
    selector = ems_runner.LiveSelector()
    seen = _drive(selector, [CHARGING, _TIMEOUT, CHARGING, CHARGING, CHARGING])
    assert seen == [
        ("lp", "lp_ok"),
        (_OWN, "lp_timeout"),
        (_OWN, "lp_recovering"),
        (_OWN, "lp_recovering"),
        ("lp", "lp_ok"),
    ]
    assert RECOVERY_CYCLES == 3
    assert selector.chain.ok_streak == RECOVERY_CYCLES


def test_fallback_table_native_at_negative_prices_is_documented_behaviour() -> None:
    """Native is the supplier's own mode, not price-optimised (documented).

    With an LP failure the chain never looks at a price: a negative price slot
    does not change the choice, and no target is admitted.
    """
    params = inspect.signature(choose).parameters
    assert list(params) == ["steering", "lp", "ok_streak", "deadline_passed"]
    selector = ems_runner.LiveSelector()
    negative_price_plan = CHARGING  # grid charge quarters, i.e. cheap or negative
    assert selector.select(STEERING_EMS_LP, _ERROR, _NOW) == ()
    assert (selector.chosen, selector.reason) == (_OWN, "lp_error")
    assert selector.own_mode_active
    # The same plan with a healthy LP is what would have steered.
    healthy = ems_runner.LiveSelector()
    assert healthy.select(STEERING_EMS_LP, negative_price_plan, _NOW)


def test_the_fallback_paths_write_no_flash_backed_helper() -> None:
    """Stop, cleanup and the chooser never name a persistent inverter setting."""
    from .test_phase_four_boundaries import FLASH_BACKED_HELPERS

    for step in plan_dispatch_stop() + plan_dispatch_cleanup(4.0):
        assert not any(h in step.entity_id for h in FLASH_BACKED_HELPERS)
    for module in (ems_runner, fallback_mod):
        text = Path(module.__file__).read_text(encoding="utf-8")
        assert not any(h in text for h in FLASH_BACKED_HELPERS)
    start = inspect.getsource(coord_mod.AlphaEmsCoordinator._async_stop_dispatch)
    assert not any(h in start for h in FLASH_BACKED_HELPERS)


# -- 7. dry run at the single send site ---------------------------------------
#
# Every send goes through ``_async_send_locked`` (arm, power update, stop,
# cleanup, emergency stop), so one switch there is the whole of dry run. Each
# kind of send is driven with the option on and off.

_SENDS = {
    "arm": plan_dispatch_power(-2.3),
    "stop": plan_dispatch_stop(),
    "cleanup": plan_dispatch_cleanup(4.0),
}


@pytest.mark.parametrize("kind", sorted(_SENDS))
async def test_dry_run_on_sends_nothing_and_counts_every_send_kind(
    kind: str, caplog: pytest.LogCaptureFixture
) -> None:
    """On: zero writes, success returned, marker untouched, no readback."""
    me = _stop_rig(True, dry_run=True)
    steps = _SENDS[kind]
    execute = AsyncMock()
    with (
        patch.object(coord_mod, "async_execute", execute),
        caplog.at_level("INFO", logger=coord_mod._LOGGER.name),
    ):
        landed = await me._async_send_locked(steps, now=_NOW, verify="x")

    assert landed is True
    execute.assert_not_called()
    me._staged_write_landed.assert_not_called()
    assert me._last_control_write is None
    assert me._dry_run_commands == len(steps)
    assert f"{len(steps)} command steps not sent" in caplog.text
    # Closed form: service names only, never an entity id.
    for step in steps:
        assert step.entity_id not in caplog.text


@pytest.mark.parametrize("kind", sorted(_SENDS))
async def test_dry_run_off_sends_exactly_as_before(kind: str) -> None:
    """Off (the default): the executor gets the steps and the marker moves."""
    me = _stop_rig(True, dry_run=False)
    steps = _SENDS[kind]
    execute = AsyncMock(return_value=len(steps))
    with patch.object(coord_mod, "async_execute", execute):
        landed = await me._async_send_locked(steps, now=_NOW, verify="x")

    assert landed is True
    assert execute.call_args.args[1] == steps
    me._staged_write_landed.assert_called_once_with("x")
    assert me._last_control_write == _NOW
    assert me._dry_run_commands == 0


@pytest.mark.parametrize("readback_ok", [True, False])
async def test_dry_run_on_stop_and_cleanup_never_write(readback_ok: bool) -> None:
    """The real stop path, dry run on: not even stop or cleanup reaches the wire."""
    me = _stop_rig(readback_ok, dry_run=True)
    execute = AsyncMock()
    with patch.object(coord_mod, "async_execute", execute):
        await coord_mod.AlphaEmsCoordinator._async_stop_dispatch(
            me, _NOW, MagicMock(), "lp_timeout", scope=STOP_SCOPE_ABORT
        )

    execute.assert_not_called()
    assert me._dry_run_commands == len(_STOP) + len(_CLEANUP)


async def test_dry_run_on_makes_zero_service_calls_through_the_real_executor(
    hass: HomeAssistant,
) -> None:
    """Acceptance: an arm with dry run on makes no ``async_call`` at all."""
    me = _stop_rig(True, dry_run=True)
    me.hass = hass
    seen: list[str] = []
    for domain, service in {(s.domain, s.service) for s in _SENDS["arm"]}:
        hass.services.async_register(
            domain, service, lambda call: seen.append(call.service)
        )

    await me._async_send_locked(_SENDS["arm"], now=_NOW, verify=None)

    assert seen == []


def test_dry_run_is_off_by_default() -> None:
    """The option defaults to off, in the constant and in the config dataclass."""
    from custom_components.alpha_ems_manager.const import DEFAULT_DRY_RUN

    assert DEFAULT_DRY_RUN is False
    assert coord_mod.SourceConfig.__dataclass_fields__["dry_run"].default is False


def test_dispatch_mode_map_covers_exactly_the_documented_modes() -> None:
    from custom_components.alpha_ems_manager.alphaess_device import (
        DISPATCH_MODE_MAP,
        DISPATCH_STATUS_PARTLY_CONFIRMED,
        DISPATCH_STATUS_UNCONFIRMED,
    )

    assert set(DISPATCH_MODE_MAP) == {1, 2, 3, 4, 5, 6, 7, 19}
    for mode, info in DISPATCH_MODE_MAP.items():
        assert info.mode == mode
        assert info.status in {
            DISPATCH_STATUS_PARTLY_CONFIRMED,
            DISPATCH_STATUS_UNCONFIRMED,
        }
    partly = {
        m
        for m, i in DISPATCH_MODE_MAP.items()
        if i.status == DISPATCH_STATUS_PARTLY_CONFIRMED
    }
    assert partly == {1, 2, 3}
    for mode, label in DISPATCH_MODE_LABELS.items():
        assert DISPATCH_MODE_MAP[mode].label == label


def test_dispatch_mode_map_changes_no_behaviour() -> None:
    from custom_components.alpha_ems_manager.const import (
        CONTROL_CUTOFF_PERCENT_PER_BIT,
    )

    assert frozenset({2}) == CONTROL_EXECUTABLE_DISPATCH_MODES
    assert set(DISPATCH_MODE_LABELS) == {2, 6, 7}
    assert CONTROL_CUTOFF_PERCENT_PER_BIT == 0.392


# --- the extended dispatch gate (default off) --------------------------------


def _gate_snapshot(**over):
    from custom_components.alpha_ems_manager.alphaess_adapter import DeviceSnapshot

    base = {
        "dispatch_active": False,
        "dispatch_start": None,
        "dispatch_mode": None,
        "dispatch_power_w": None,
        "dispatch_soc_percent": None,
        "dispatch_time_s": None,
        "active_modes": (),
        "owner_marker": False,
        "dispatch_enabled": False,
        "dispatch_selected_mode": 2,
        "dispatch_pv_enabled": True,
        "inverter_model": "G3-T10",
        "inverter_firmware": "1.2.3",
    }
    base.update(over)
    return DeviceSnapshot(**base)


def _recognised(ok=True):
    from custom_components.alpha_ems_manager.alphaess_recognition import (
        CheckResult,
        RecognitionReport,
    )

    return RecognitionReport((CheckResult("x", ok, "d"),), ok)


def _mode1(snapshot, recognition="ok", shadow=True):
    """Call mode1_gate with injected conditions (recognised, shadow evidence)."""
    from custom_components.alpha_ems_manager.alphaess_adapter import mode1_gate

    if recognition == "ok":
        recognition = _recognised(True)
    return mode1_gate(recognition, snapshot, shadow)


def _open_gate():
    """An open mode-1 flag, every condition injected."""
    return _mode1(_gate_snapshot())


def _closed_gate():
    """The shipped closed flag: no shadow evidence."""
    return _mode1(_gate_snapshot(), shadow=False)


def test_gate_opens_only_when_every_condition_holds():
    assert _mode1(_gate_snapshot()).open is True


@pytest.mark.parametrize(
    ("over", "recognition", "shadow", "reason"),
    [
        ({}, None, True, "not_recognised"),
        ({}, _recognised(False), True, "not_recognised"),
        ({}, "ok", False, "shadow_evidence_missing"),
        ({"dispatch_pv_enabled": None}, "ok", True, "helper_entity_missing"),
        ({"dispatch_enabled": None}, "ok", True, "helper_entity_missing"),
        ({"dispatch_selected_mode": None}, "ok", True, "helper_entity_missing"),
        ({"owner_marker": None}, "ok", True, "helper_entity_missing"),
    ],
)
def test_gate_refuses_unknown_or_unreadable(over, recognition, shadow, reason):
    result = _mode1(_gate_snapshot(**over), recognition, shadow)
    assert (result.open, result.reason) == (False, reason)


def test_gate_refuses_without_a_snapshot():
    assert _mode1(None).reason == "snapshot_unavailable"


def test_gate_order_not_recognised_first_then_snapshot_then_helpers_then_shadow():
    assert _mode1(None, None, False).reason == "not_recognised"
    assert _mode1(None, "ok", False).reason == "snapshot_unavailable"
    missing = _gate_snapshot(owner_marker=None)
    assert _mode1(missing, "ok", False).reason == "helper_entity_missing"
    assert _mode1(_gate_snapshot(), "ok", False).reason == "shadow_evidence_missing"


def test_active_mode_opens_without_shadow_evidence():
    from custom_components.alpha_ems_manager.alphaess_adapter import mode1_gate

    result = mode1_gate(
        _recognised(True), _gate_snapshot(), False, require_shadow_evidence=False
    )
    assert (result.open, result.reason) == (True, "open")


@pytest.mark.parametrize(
    ("over", "recognition", "snapshot_none", "reason"),
    [
        ({}, None, False, "not_recognised"),
        ({}, _recognised(False), False, "not_recognised"),
        ({}, "ok", True, "snapshot_unavailable"),
        ({"owner_marker": None}, "ok", False, "helper_entity_missing"),
        ({"dispatch_pv_enabled": None}, "ok", False, "helper_entity_missing"),
    ],
)
def test_active_mode_keeps_recognition_snapshot_and_helpers(
    over, recognition, snapshot_none, reason
):
    from custom_components.alpha_ems_manager.alphaess_adapter import mode1_gate

    snapshot = None if snapshot_none else _gate_snapshot(**over)
    if recognition == "ok":
        recognition = _recognised(True)
    result = mode1_gate(recognition, snapshot, True, require_shadow_evidence=False)
    assert (result.open, result.reason) == (False, reason)


def test_gate_default_shadow_evidence_is_closed():
    from custom_components.alpha_ems_manager.alphaess_adapter import mode1_gate

    result = mode1_gate(_recognised(True), _gate_snapshot())
    assert (result.open, result.reason) == (False, "shadow_evidence_missing")


def test_recognised_install_without_shadow_evidence_keeps_the_gate_closed():
    from custom_components.alpha_ems_manager.alphaess_adapter import mode1_gate
    from custom_components.alpha_ems_manager.alphaess_device import DISPATCH_ENTITIES
    from custom_components.alpha_ems_manager.alphaess_recognition import (
        RecognitionInputs,
        recognise,
    )

    inputs = RecognitionInputs(
        None,
        None,
        {},
        tuple(f"Mode ({n})" for n in (1, 2, 3, 4, 5, 6, 7, 19)),
        dict.fromkeys(DISPATCH_ENTITIES, True),
    )
    report = recognise(inputs)
    assert report.recognised is True
    for result in (
        mode1_gate(report, _gate_snapshot()),
        mode1_gate(report, _gate_snapshot(), False),
    ):
        assert (result.open, result.reason) == (False, "shadow_evidence_missing")


def test_gate_does_not_read_the_allowlist_or_last_pv_command():
    import inspect as _inspect

    from custom_components.alpha_ems_manager.alphaess_adapter import mode1_gate

    params = set(_inspect.signature(mode1_gate).parameters)
    assert params == {
        "recognition",
        "snapshot",
        "shadow_evidence_ok",
        "require_shadow_evidence",
    }
    body = _inspect.getsource(mode1_gate).split('"""')[2]
    assert "allowlist" not in body
    assert "last_pv" not in body
    assert "inverter_model" not in body


def test_gate_has_no_open_return_without_shadow_evidence():
    """Source-level: the one open return sits behind the (active-mode aware) refusal."""
    import inspect as _inspect

    from custom_components.alpha_ems_manager.alphaess_adapter import mode1_gate

    src = _inspect.getsource(mode1_gate)
    assert src.count("GateResult(True") == 1
    assert src.index(
        "if require_shadow_evidence and not shadow_evidence_ok"
    ) < src.index("GateResult(True")


def test_extended_dispatch_gate_function_is_gone():
    import ast
    import pathlib

    root = pathlib.Path(__file__).resolve().parents[1]
    for base in ("custom_components", "tests"):
        for path in (root / base).rglob("*.py"):
            for node in ast.walk(ast.parse(path.read_text())):
                names = []
                if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
                    names.append(node.name)
                elif isinstance(node, ast.Name):
                    names.append(node.id)
                elif isinstance(node, ast.Attribute):
                    names.append(node.attr)
                elif isinstance(node, ast.ImportFrom | ast.Import):
                    names.extend(a.name for a in node.names)
                assert "extended_dispatch_gate" not in names, path


def test_the_snapshot_dict_carries_model_and_firmware():
    out = _gate_snapshot().as_dict()
    assert out["inverter_model"] == "G3-T10"
    assert out["inverter_firmware"] == "1.2.3"


def test_the_coordinator_reads_the_option_and_keeps_eight_snapshot_reads():
    src = inspect.getsource(coord_mod)
    assert src.count("read_snapshot(self.hass, options=self._schedule_options)") == 8
    cfg = coord_mod.SourceConfig
    assert cfg.__dataclass_fields__["alphaess_extended_allowlist"].default == ""


def test_every_consumer_is_fed_the_mode1_flag():
    """The coordinator hands one mode-1 flag to dispatch_refusal and the runner."""
    src = inspect.getsource(coord_mod)
    assert "extended_open=mode1_open" in src
    assert "self.ems_shadow.extended_dispatch_open = mode1_open" in src
    # Curtail stays closed until the PV-switch flag exists.
    from custom_components.alpha_ems_manager import ems_runner

    assert "extended_dispatch_open" in inspect.getsource(
        ems_runner.snapshot_from_refresh
    )
