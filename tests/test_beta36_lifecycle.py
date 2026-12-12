"""beta.36: a row ending is not a run ending, and neither is a campaign ending.

**Gate 1 of the release.** Two Live charge campaigns were destroyed on consecutive
days by two different endings taking the same door: a row *reaching its objective*
on 2026-08-30, and a row *resting because production covered it* on 2026-08-31.
Both reached ``_abandon_execution``, which latched the campaign identity for the
session -- and because ``campaign_identity`` is a digest of the campaign's end, that
identity is byte-identical across every republication of one live campaign. So one
teardown barred the campaign from ever admitting a plan again.

See ``beta36_trace`` for both measured sequences.

Every test below names a **published witness** before asserting the fix, so none can
pass on a branch it never reached, and each is red at ``276b931``.
"""

from __future__ import annotations

from datetime import timedelta

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util

from custom_components.alpha_ems_manager.const import (
    CONTROL_INHIBIT_REASONS,
    EXECUTION_ABORT_STOP_REASONS,
    EXECUTION_COMPLETION_STOP_REASONS,
    EXECUTION_INTENT_GRID_CHARGE,
    EXECUTION_STOP_CAMPAIGN_COMPLETE,
    EXECUTION_STOP_NO_BATTERY_PLAN,
    EXECUTION_STOP_QUARTER_EXPIRED,
    EXECUTION_STOP_QUARTER_TARGET_REACHED,
    EXECUTION_STOP_REASON_CLASSES,
    EXECUTION_STOP_SAFETY,
    EXECUTION_STOP_STAGE_A_HOLD,
    EXECUTION_WITHDRAWAL_STOP_REASONS,
    INHIBIT_HAZARD_REASONS,
    INHIBIT_NO_BATTERY_PLAN,
    INHIBIT_NO_COMMAND_REASONS,
    INHIBIT_NOTHING_TO_COMMAND,
    INHIBIT_POWER_BELOW_DEVICE_MINIMUM,
    INHIBIT_REASON_CLASSES,
    INHIBIT_WITHDRAWAL_REASONS,
    MIN_EXECUTABLE_QUARTER_KWH,
    OWNERSHIP_OWNED,
)
from custom_components.alpha_ems_manager.economic import (
    campaign_identity,
)
from custom_components.alpha_ems_manager.execution import (
    CARRY_REFUSED_ADMISSION_ABANDONED,
    admit,
    carry_forward,
    parse_target,
)

from .beta36_trace import (
    CAMPAIGN_DIRECTION,
    CAMPAIGN_ID,
    PLAN_A,
    campaign_end,
    charging_site,
    opens_at,
    published_target,
    publishing,
    step_clock,
)
from .forecast_helpers import NORMAL as NORMAL_DAY
from .test_beta24_live_charge import (
    LiveSurface,
    charge_now_price,
    live_coordinator,
    step_once,
)

pytestmark = pytest.mark.usefixtures("control_surface")

QUARTER = timedelta(minutes=15)


@pytest.fixture
def live_surface(hass: HomeAssistant, control_surface: None) -> LiveSurface:
    """Return a control surface that responds to writes."""
    return LiveSurface(hass)


async def start_the_charge_campaign(
    hass, config_data, frank, live_surface, monkeypatch
):
    """Arm row 0 of the campaign through production, and return the coordinator.

    **Nothing here writes an ownership claim by hand.** Ownership has to be *proven*
    against the running dispatch, and a synthetic record proves nothing -- so the
    frozen schedule is installed on a clean Live coordinator, the first row is
    derived from it, and two real refreshes arm and then sustain exactly as the
    hardware did.

    Every vacuity gate is asserted **inside the fixture**, because
    ``_close_campaign`` files nothing at all for a campaign that never started: a
    fixture that failed to start one would make every terminal assertion downstream
    pass trivially, which is the shape of green test this release exists to distrust.
    """
    from .forecast_helpers import history_before, seed
    from .frank_capture import synthetic_day
    from .test_economic_published import allow_trading

    coordinator = await live_coordinator(hass, config_data)
    seed(coordinator, history_before(NORMAL_DAY))
    frank.publish(
        today=synthetic_day(NORMAL_DAY, price_at=charge_now_price), tomorrow=None
    )
    allow_trading(coordinator, allow_grid_charging=True, allow_battery_export=True)
    publishing(coordinator, monkeypatch)
    charging_site(hass)

    # **Nothing is installed by hand. beta.36.** The rolling publication is the only
    # input, so ``carry_forward`` mints the run, ``carry_plan`` admits the schedule
    # and the arm claims under the run the schedule adopted -- which is the identity
    # a boundary sustain depends on, and the one a pre-installed plan cannot have,
    # because the run id does not exist until production mints it.
    armed = await step_once(hass, coordinator, live_surface, **step_clock(0))
    assert coordinator._plan is not None, armed
    assert boundary_of(armed).get("sequence") == "arm", boundary_of(armed)
    sustained = await step_once(hass, coordinator, live_surface, **step_clock(0))
    execution = sustained.get("execution") or {}
    assert (execution.get("ownership") or {}).get("state") == OWNERSHIP_OWNED, execution

    # --- the vacuity gates ------------------------------------------------
    #
    # **The identity is checked against production's own function, not against the
    # fixture's constant.** ``_campaign_id == CAMPAIGN_ID`` alone is satisfied by any
    # string the fixture invents, so it proves the coordinator copies a field and
    # nothing more -- and the whole 2026-08-30 failure turns on the coordinator and
    # the optimiser agreeing about what a campaign *is*.
    assert (
        campaign_identity(CAMPAIGN_DIRECTION, dt_util.as_utc(campaign_end()))
        == CAMPAIGN_ID
    ), "the fixture's campaign id is not the one production would derive"
    assert coordinator._campaign_id == CAMPAIGN_ID
    assert coordinator._campaign_started_at is not None, "the campaign must Start"
    assert coordinator._campaign_instance_id is not None
    assert coordinator._campaign_opened_at is not None
    frozen = coordinator._campaign_frozen_target_kwh
    assert frozen is not None and frozen > 1.0, frozen
    # **Read from the plan production is holding, not the one the test installed.**
    # ``carry_plan`` re-admits from the rolling publication and the plan then adopts
    # the carried run's identity, so a fixture asserting against its own object would
    # be checking a schedule the coordinator has already replaced.
    live = coordinator._plan
    assert live is not None
    assert live.plan_id == PLAN_A[0]
    executable = [row for row in live.rows if row.executable]
    assert len(executable) >= 3, "a boundary must be crossable"
    assert all(
        row.objective_kwh(live.intent) >= 10 * MIN_EXECUTABLE_QUARTER_KWH
        for row in executable
    )
    # The coordinator derived the identity; the test did not hand it over.
    assert coordinator._quarter.campaign_id == CAMPAIGN_ID == live.campaign_id
    record = coordinator.store.execution_record or {}
    assert record.get("run_id") == live.run_id
    live_surface.calls.clear()
    return coordinator


#: Why every refresh below sits on a quarter boundary.
#:
#: ``deadman_minutes`` alternates ``(20, 25)`` off the duration the device is
#: currently holding, and ``_deadman_is_stale`` requires each sustain's deadline to
#: be strictly later than the last one's. Fifteen minutes apart that always holds --
#: which is the production cadence, and the invariant the alternation was designed
#: for. Two refreshes five minutes apart do **not**: ``10:50 + 20`` lands on the same
#: instant as ``10:45 + 25``, and the run is correctly judged to have stalled. So a
#: test that needs a refresh mid-campaign takes it at the next boundary rather than
#: inventing an extra one, and the sixty-second cadence is driven by ``tick_at``.
_REFRESH_CADENCE = "one refresh per quarter boundary"


def boundary_of(report) -> dict:
    """Return the write boundary of one control report."""
    return ((report.get("execution") or {}).get("write_boundary")) or {}


def admission_of(report) -> dict:
    """Return the admission block of one control report."""
    return ((report.get("execution") or {}).get("admission")) or {}


# ===========================================================================
# S8 / S16 -- the two partitions, which are pure and cost nothing to check
# ===========================================================================


def test_every_stop_reason_belongs_to_exactly_one_vocabulary() -> None:
    """**S8. Seven reasons belonged to none of the three, and four of them stop.**

    ``_decide`` sets ``reset_required=owned`` for ``target_reached``,
    ``battery_ceiling``, ``grid_ceiling`` and ``headroom_reached`` -- four ordinary
    *successful* endings -- and every one reached the total-teardown helper and
    latched its campaign, because the classification the teardown consulted did not
    contain them. ``EXECUTION_COMPLETION_STOP_REASONS`` existed and was read in one
    place: the outcome verdict, never the teardown path.

    A partition costs nothing to assert and would have caught this before hardware.
    """
    from custom_components.alpha_ems_manager.const import EXECUTION_STOP_REASONS

    classes = EXECUTION_STOP_REASON_CLASSES
    assert set(classes) == {"withdrawal", "completion", "abort"}

    seen: dict[str, list[str]] = {}
    for name, members in classes.items():
        for reason in members:
            seen.setdefault(reason, []).append(name)

    twice = {reason: where for reason, where in seen.items() if len(where) > 1}
    assert not twice, f"a stop reason in two vocabularies: {twice}"
    unclassified = set(EXECUTION_STOP_REASONS) - set(seen)
    assert not unclassified, f"a stop reason in no vocabulary: {unclassified}"
    # The four successes of the paragraph above, named so a regression is legible.
    for reason in (
        EXECUTION_STOP_QUARTER_TARGET_REACHED,
        EXECUTION_STOP_QUARTER_EXPIRED,
        EXECUTION_STOP_CAMPAIGN_COMPLETE,
    ):
        assert reason in EXECUTION_COMPLETION_STOP_REASONS
        assert reason not in EXECUTION_ABORT_STOP_REASONS


def test_every_inhibit_belongs_to_exactly_one_class() -> None:
    """**S16, and the hazard class is derived by subtraction on purpose.**

    ``unsafe_while_owned`` promoted *any* unsafe verdict on an owned live dispatch to
    ``EXECUTION_STOP_SAFETY``, and the specific ``inhibit_reason`` was then discarded
    -- the campaign terminal carries no verdict field. Two members of the vocabulary
    are not hazards at all, and one of them destroyed a working campaign.

    The partition is fail-closed: withdrawal and no-command are *enumerated*, hazard
    is everything else, so an inhibit added in a later release is a hazard until
    somebody argues otherwise in a diff. A default-permit here would be strictly
    worse than the bug.
    """
    classes = INHIBIT_REASON_CLASSES
    assert set(classes) == {"hazard", "withdrawal", "no_command"}

    seen: dict[str, list[str]] = {}
    for name, members in classes.items():
        for reason in members:
            seen.setdefault(reason, []).append(name)

    twice = {reason: where for reason, where in seen.items() if len(where) > 1}
    assert not twice, f"an inhibit in two classes: {twice}"
    assert set(seen) == set(CONTROL_INHIBIT_REASONS)

    assert INHIBIT_NO_BATTERY_PLAN in INHIBIT_WITHDRAWAL_REASONS
    assert INHIBIT_NOTHING_TO_COMMAND in INHIBIT_NO_COMMAND_REASONS
    # **The second member of the no-command class, and the 2026-08-31 one.** A rate
    # that quantises into ``(0, CONTROL_MIN_POWER_KW)`` is not a hazard: ``const.py``
    # has said since beta.24 that the undelivered energy is at most one step over one
    # interval and the inverter's own behaviour covers it. That reasoning sat beside
    # an abort family declared unsuppressable, and nothing ever read the two against
    # each other.
    assert INHIBIT_POWER_BELOW_DEVICE_MINIMUM in INHIBIT_NO_COMMAND_REASONS
    assert INHIBIT_POWER_BELOW_DEVICE_MINIMUM not in INHIBIT_HAZARD_REASONS
    # Nothing in the hazard list was weakened, and it is still the majority.
    assert len(INHIBIT_HAZARD_REASONS) > len(CONTROL_INHIBIT_REASONS) / 2
    for reason in ("soc_stale", "would_export", "dispatch_active"):
        assert reason in INHIBIT_HAZARD_REASONS


def test_the_withdrawal_and_abort_families_still_do_not_overlap() -> None:
    """beta.35's own partition, re-asserted over the widened sets.

    Widening three vocabularies at once is exactly how two of them come to share a
    member, and a reason that could be both withheld *and* fatal would resolve by
    evaluation order.
    """
    withdrawal = set(EXECUTION_WITHDRAWAL_STOP_REASONS)
    abort = set(EXECUTION_ABORT_STOP_REASONS)
    completion = set(EXECUTION_COMPLETION_STOP_REASONS)

    assert not withdrawal & abort
    assert not withdrawal & completion
    assert not abort & completion
    assert EXECUTION_STOP_STAGE_A_HOLD in withdrawal
    assert EXECUTION_STOP_NO_BATTERY_PLAN in withdrawal
    assert EXECUTION_STOP_SAFETY in abort


# ===========================================================================
# S1 / S2 -- a quarter reaching its target is a success
# ===========================================================================


# ===========================================================================
# S3 / S4 / S9 -- the schedule survives, and so does the per-row rate
# ===========================================================================


# ===========================================================================
# S5 / S13 -- a withdrawal cannot reset a campaign still executing
# ===========================================================================


# ===========================================================================
# S10 / S11 / S12 -- resting because the rate collapsed, and recovering
# ===========================================================================


#: PV large enough to cover the 2.0 kW house and leave only a sliver of surplus.
SITE_COVERS_THE_HOUSE = 2050.0


# ===========================================================================
# S6 -- the terminal counts the quarter it closed on
# ===========================================================================


# ===========================================================================
# S7 -- a quarter that moved nothing says why
# ===========================================================================


# ===========================================================================
# S14 / S15 -- the instance is the lifecycle key, and it may not be silent
# ===========================================================================


def test_the_run_layer_refuses_an_admission_the_plan_layer_killed() -> None:
    """**D13. The one place the two layers have to agree.**

    ``carry_forward`` had no abandoned check at all, so with ``_carried`` cleared by an
    abort the next refresh minted a *fresh* run from a target still carrying the dead
    campaign, admitted 14.9 minutes early through ``ACTIONABLE_LEAD_MINUTES``. The run
    layer resurrected the attempt every fifteen minutes while the plan layer destroyed
    its plan on the same refresh -- self-sustaining until the session ended, and
    visible in the 2026-08-31 capture as ``abandoned_campaigns: 2`` beside an affirmed
    run whose progress was still accumulating.

    Asserted on the pure function, because that is where the guard lives and a
    coordinator-level test would prove it only for one arrangement of the two layers.

    *Mutation: drop the guard and this fails.*
    """
    target = parse_target(published_target(PLAN_A))
    assert target is not None
    carried = admit(target, opens_at(0) - QUARTER)
    assert carried is not None

    alive = carry_forward(
        carried,
        (published_target(PLAN_A),),
        opens_at(0) + timedelta(minutes=1),
        executable_intents=(EXECUTION_INTENT_GRID_CHARGE,),
    )
    assert alive.carried is not None, "the witness: it carries when nothing is dead"

    dead = carry_forward(
        carried,
        (published_target(PLAN_A),),
        opens_at(0) + timedelta(minutes=1),
        executable_intents=(EXECUTION_INTENT_GRID_CHARGE,),
        abandoned_admissions=frozenset({carried.admission_key}),
    )

    assert dead.carried is None, "a dead attempt is not carried, whatever is published"
    assert dead.refused == CARRY_REFUSED_ADMISSION_ABANDONED


# ===========================================================================
# the 2026-09-01 hardware contract: production feeds an unfinished row
# ===========================================================================
