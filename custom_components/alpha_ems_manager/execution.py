"""Stage B: how to physically achieve a Stage-A target, and nothing more.

Stage A decides *what* should happen, *how much*, *when* and *why*. This module
decides *how* -- what power to ask the inverter for right now so the energy Stage A
asked for arrives inside the window Stage A chose. It is the whole of Stage B's
judgement, and it is deliberately small.

**This module cannot do economics, and that is enforced rather than intended.** It
imports no price module, names no price, and has no access to one. A structural
test asserts it, in the same shape as the test that keeps the realised-economics
layer out of every decision path. The reason is not tidiness: a controller that
could see a price would eventually be asked to use one, and the second economic
optimizer would arrive by increments rather than by decision.

What Stage B is allowed to know
-------------------------------

Physics and published constraints. It reads measured production, house load, grid
flow, battery flow, state of charge and headroom -- because measuring whether
reality matches Stage A's published assumptions is not the same act as deciding a
plan. It reads the target's own fields, including the headroom Stage A calculated.

What it may never do
--------------------

Raise a target. Buy more than Stage A approved. Choose a different window. Decide
what counts as a valuable export opportunity. Compute an economically desirable
headroom of its own. If honouring a Stage-A constraint would need a *different
economic decision* rather than merely less execution, Stage B reduces or stops and
waits for a fresh revision. There is deliberately no branch that could re-plan.

Two kinds of "only reduce", which are not the same rule
------------------------------------------------------

This distinction caused a real design error before it was written down, so it is
stated plainly:

* The **rolling controller** may raise power. Being behind schedule on an
  already-approved target inside its own window is exactly what it exists to
  correct, and refusing to catch up would silently under-deliver a plan Stage A
  chose. It may never raise the *target*, only the rate at which the same target
  is met.
* The **PV/headroom ceiling** may only ever lower what the rolling controller
  asked for. It is a cap, applied afterwards, and it can reach zero -- which means
  stop.

So `required_kw` can go up when the run is late, and the headroom cap can only
bring it down. Both are true at once, and neither is the other.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta
from enum import StrEnum
from typing import Any, Final

from .battery import INTERVAL_HOURS
from .const import (
    ACTION_CHARGE,
    ACTION_DISCHARGE,
    CAP_FORWARD,
    CAP_FROZEN,
    CONTROL_GATED_DISPATCH_SIGNS,
    CONTROL_LIVE_DISPATCH_INTENTS,
    ECONOMIC_BUCKET_KWH,
    ECONOMIC_FINGERPRINT_CHARS,
    EXECUTION_BASIS_ACCUMULATED,
    EXECUTION_BASIS_BOTH,
    EXECUTION_BASIS_SOC_DELTA,
    EXECUTION_BASIS_UNAVAILABLE,
    EXECUTION_INTENT_ACTIONS,
    EXECUTION_INTENT_GRID_CHARGE,
    EXECUTION_INTENT_HOLD,
    EXECUTION_INTENT_NET_EXPORT,
    EXECUTION_QUALITY_MEASURED,
    EXECUTION_QUALITY_PARTIAL,
    EXECUTION_QUALITY_RECONSTRUCTED,
    EXECUTION_QUALITY_UNAVAILABLE,
    EXECUTION_REDUCTION_BATTERY_CEILING,
    EXECUTION_REDUCTION_BUDGET,
    EXECUTION_REDUCTION_HEADROOM,
    EXECUTION_REDUCTION_NONE,
    EXECUTION_REDUCTION_PV_AHEAD,
    EXECUTION_REDUCTION_TARGET_MET,
    EXECUTION_STATE_ARMED,
    EXECUTION_STATE_IDLE,
    EXECUTION_STATE_INHIBITED,
    EXECUTION_STATE_PREPARED,
    EXECUTION_STATE_RUNNING,
    EXECUTION_STATE_STOPPING,
    EXECUTION_STATE_UNPROVEN,
    EXECUTION_STOP_BATTERY_CEILING,
    EXECUTION_STOP_GRID_CEILING,
    EXECUTION_STOP_HEADROOM_REACHED,
    EXECUTION_STOP_OWNERSHIP_CONFLICT,
    EXECUTION_STOP_PLAN_REPLACED,
    EXECUTION_STOP_STAGE_A_HOLD,
    EXECUTION_STOP_STALE_PLAN,
    EXECUTION_STOP_SWITCHED_OFF,
    EXECUTION_STOP_SWITCHED_TO_SHADOW,
    EXECUTION_STOP_TARGET_REACHED,
    EXECUTION_STOP_TIMER_NOT_REFRESHED,
    EXECUTION_STOP_WINDOW_ENDED,
    EXECUTION_TARGET_STALE_MINUTES,
    EXECUTION_TARGET_TOLERANCE_KWH,
    INHIBIT_OWN_DISPATCH_RELEASING,
    MIN_SAFETY_BUY_KWH,
    NO_CHARGE,
    OTHER_INTENT,
    OWNERSHIP_DEGRADED,
    OWNERSHIP_FACTOR_CLAIM,
    OWNERSHIP_FACTOR_CUTOFF,
    OWNERSHIP_FACTOR_DISPATCH,
    OWNERSHIP_FACTOR_DURATION,
    OWNERSHIP_FACTOR_MARKER,
    OWNERSHIP_FACTOR_MODE,
    OWNERSHIP_FACTOR_NONE,
    OWNERSHIP_FACTOR_PLAN,
    OWNERSHIP_FACTOR_RUN,
    OWNERSHIP_FOREIGN,
    OWNERSHIP_NONE,
    OWNERSHIP_OWN_HOLD,
    OWNERSHIP_OWNED,
    OWNERSHIP_PROVENANCE_EXACT,
    OWNERSHIP_PROVENANCE_PARAMETERS,
    OWNERSHIP_PROVENANCE_SETTLING,
    OWNERSHIP_RELEASING,
    OWNERSHIP_UNPROVEN,
    PLAN_ADMISSION_LOOKBACK_SECONDS,
    PurchaseClass,
)
from .control import ControlIntent

#: How close to the target counts as reaching it, in kWh.
#:
#: One state-space bucket. Chasing the last fraction of a bucket would keep a
#: dispatch armed for energy the lattice cannot express, and the plan was quantised
#: on that grid in the first place.
TARGET_TOLERANCE_KWH: float = EXECUTION_TARGET_TOLERANCE_KWH

#: How far ahead a run may start and still be worth arming for, in minutes.
#:
#: One planning interval. The economic horizon begins at the next interval
#: boundary, so at any refresh the earliest run starts one interval from now -- and
#: a dispatch armed now runs through that interval. Asking "does the window contain
#: this instant?" would therefore never be true of anything, and the controller
#: would sit idle beside a perfectly good target.
#:
#: The same figure and the same reasoning as ``ECONOMIC_ANNOUNCE_LEAD_MINUTES`` on
#: the Activity surface, which announces a run in the last refresh before it
#: starts.
ACTIONABLE_LEAD_MINUTES: float = 15.0

#: How far the causal record's observed dispatch start may sit from the live one
#: and still be the same dispatch, in seconds.
#:
#: The inverter reports a start instant with its own resolution and settling
#: behaviour, so an exact match is not available. Kept tight: this is a
#: corroborating condition, and a loose one would corroborate anything.
OWNERSHIP_START_TOLERANCE_SECONDS: float = 120.0

#: How long after our write a dispatch may *begin* and still be ours.
#:
#: **The narrowest weakening of the two-factor rule that makes a Live charge
#: stoppable, and it is a weakening, so it is bounded and named.** The causal
#: record is written *before* the writes -- deliberately, so a mid-sequence
#: failure cannot leave a dispatch nothing can prove -- which means the device
#: reports no ``dispatch_start`` yet and the record stores ``None``. Requiring an
#: exact match from that state is unsatisfiable: ownership would stay ``unproven``
#: for the life of the run, ``reset_required`` is gated on ``owned``, and Alpha
#: EMS would arm a charge it could never stop.
#:
#: So a record of ours, naming the run being executed, is accepted when the
#: dispatch the device reports **began at the moment we wrote** -- within this
#: window of it. That is a genuine causal chain, not the parameter matching this
#: project rejects: the dispatch started because we wrote, and the device's own
#: start instant says so.
#:
#: **Measured against the dispatch start, not against how long ago we wrote**, and
#: that distinction was a real error caught in testing. An earlier version compared
#: ``now - written_at`` against this window, which can never succeed: the record is
#: written on one refresh and the dispatch is first observed on the *next*, a
#: quarter of an hour later, so a three-minute window closed before the evidence
#: arrived and ownership never left ``unproven``. Comparing the two instants that
#: are actually causally linked works regardless of the refresh interval, and stays
#: tight.
#:
#: **The residual, stated rather than buried:** a dispatch a person started by hand
#: within this window of one of our writes, with our marker already on, would be
#: adopted. Three minutes, and the marker lives outside the vendor namespace.
OWNERSHIP_CLAIM_WINDOW_SECONDS: float = 180.0

#: Characters of the run identity. Same width as a publication id, so the two are
#: visually comparable in a diagnostics download without being confusable.
RUN_ID_CHARS: int = ECONOMIC_FINGERPRINT_CHARS

#: Fallback freshness, in minutes, when a publication carries no deadline.
STALE_MINUTES: float = float(EXECUTION_TARGET_STALE_MINUTES)

#: What counts as a material move in an executable figure, in kWh. One
#: state-space bucket -- the same deadband the publication layer uses.
BUCKET_KWH: float = ECONOMIC_BUCKET_KWH


def _finite(value: Any) -> float | None:
    """Return ``value`` as a float when it is a usable number, else ``None``."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    if number != number or number in (float("inf"), float("-inf")):
        return None
    return number


def instant_of(value: Any) -> datetime | None:
    """Return an ISO-8601 string as a datetime, or ``None`` if it is not one.

    Public since beta.24 because the device adapter has the same job -- reading a
    timer's ``finishes_at`` -- and two parsers would eventually disagree about
    what a timestamp is.
    """
    if isinstance(value, datetime):
        return value
    if not isinstance(value, str):
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


# ===========================================================================
# Ownership
# ===========================================================================


@dataclass(frozen=True, slots=True)
class OwnershipEvidence:
    """What is known about who armed the dispatch that is running.

    Two independent facts, and both are required. The marker is positive evidence
    that Alpha EMS armed something; the record is what ties that claim to *this*
    dispatch. Neither is sufficient alone, and the reason is asymmetric:

    * A marker left on by a crash would otherwise claim a dispatch armed by hand
      afterwards.
    * A record alone is parameter matching, which the control surface makes
      actively misleading -- the person watching Shadow is exactly the person who
      would arm those same figures by hand, so a match is most confident precisely
      when it is most likely to be wrong.
    """

    dispatch_active: bool
    marker_on: bool
    record: dict[str, Any] | None = None
    dispatch_start: datetime | None = None
    #: Which **run** the caller is currently trying to execute, if any. A record
    #: for a different run is contradictory rather than merely old.
    #:
    #: The run identity rather than the publication identity, and that is the
    #: whole of the difference: ``plan_id`` churns every refresh as the horizon
    #: rolls, so keying ownership on it would have dropped the record to
    #: "contradictory" every fifteen minutes and lost ownership of a run nothing
    #: had replaced.
    run_id: str | None = None
    #: Whether the device readback still matches the expected mode **and sign**.
    #:
    #: **New in beta.25, and it is what makes a degraded state distinguishable
    #: from a foreign one.** On the raw Dispatch surface direction is a signed
    #: number, so "is this ours" cannot be answered by which entity is on. A
    #: caller with no readback passes ``False`` and gets the conservative answer.
    readback_compatible: bool = False
    #: The admitted plan Stage B is executing right now, when the caller knows it.
    #: ``None`` leaves ``record_names_this_plan`` permissive -- see there.
    executing_plan_id: str | None = None
    #: The helper values Alpha EMS itself wrote, read back. Signed power, whole
    #: percent, whole minutes. ``None`` for anything unreadable, which fails closed.
    readback_power_kw: float | None = None
    readback_cutoff_percent: float | None = None
    readback_duration_minutes: float | None = None
    #: Whether the live duration is one Alpha EMS is willing to command. Supplied by
    #: the coordinator, which owns the permitted dead-man set; ``None`` means not
    #: supplied, and then the duration is reported rather than judged.
    readback_duration_permitted: bool | None = None
    #: The coordinator's own in-memory floor hold is what the read-back shows.
    #: Supplied only when the hold record exists, no run record exists, and the
    #: read-back matches the held floor exactly. Yields ``own_hold`` with the
    #: marker on (as every hold write claims it) or off (a hold written before
    #: the marker was claimed). Grants nothing.
    own_floor_hold: bool = False
    #: What was observed when Alpha EMS released its own dispatch. **beta.43.**
    #: ``None`` -- the default, and what every existing caller passes -- leaves the
    #: verdict exactly as it was.
    release_receipt: dict[str, Any] | None = None
    #: The vendor dead-man deadline the register reports right now, compared against
    #: the receipt's so a *new* dispatch cannot inherit our release. **beta.43.**
    dispatch_timer_finishes_at: datetime | None = None

    @property
    def record_present(self) -> bool:
        """Return whether a causal record exists at all."""
        return isinstance(self.record, dict) and bool(self.record)

    #: When this evidence was read, so a record can be aged. ``None`` disables
    #: the settle path entirely, which is the conservative direction.
    now: datetime | None = None

    @property
    def record_names_this_run(self) -> bool:
        """Return whether the record names the run being executed."""
        if not self.record_present:
            return False
        recorded_run = (self.record or {}).get("run_id")
        if not isinstance(recorded_run, str) or not recorded_run:
            return False
        return self.run_id is None or recorded_run == self.run_id

    @property
    def record_names_this_plan(self) -> bool:
        """Return whether the claim records which plan armed the dispatch.

        **Reported, and deliberately not a gate.** An earlier draft compared this
        against the plan Stage B is *currently* executing, and that conflates two
        different questions: what we intend to do next, and what is physically
        running now. They legitimately differ -- a run ends, a fresh plan is
        admitted, and the dispatch from the previous plan still has to be stopped.
        Gating on it made the stop unprovable at exactly the moment the stop was
        needed, which is the opposite of what an ownership check is for.

        There is no observable that says which plan a *running* dispatch belongs to,
        other than the claim itself; a check that pretends otherwise is inferring
        from evidence that does not exist. What actually keeps a claim untransferable
        is that arming writes a **fresh** claim: a stale one can authorise nothing,
        because the act of arming replaces it.

        Kept as a published field because a reader tracing a dispatch needs to know
        which plan armed it.
        """
        if not self.record_present:
            return False
        # A claim written before beta.30 records no plan. Reported, not refused:
        # see the docstring -- this is not a gate.
        recorded = (self.record or {}).get("admitted_plan_id")
        return isinstance(recorded, str) and bool(recorded)

    @property
    def readback_reflects_claim(self) -> bool:
        """Return whether the device reflects the parameters this claim wrote.

        **The third factor, and the one that needs no vendor register.** Alpha EMS
        wrote these helpers itself, so reading them back is reading its own
        handwriting -- not the parameter matching this project rejects, because that
        was *parameters alone*. Here they are the third of three conjoined factors:
        a foreign dispatch would have to be running while our marker is on -- which
        we only leave on while we hold a live claim -- **and** match the exact power,
        cutoff and duration a claim written before the write recorded.

        Power is compared within one helper step, because that is the resolution it
        was written at. The cutoff and duration are whole numbers written and read
        back as whole numbers, so any difference is a different command.

        Fails closed on anything unreadable: no evidence is not agreement.
        """
        return self.readback_factor_failure is None

    @property
    def readback_factor_failure(self) -> str | None:
        """Return the first readback factor that failed, or ``None``.

        Split from the boolean so a refusal can name the factor. Ordered so the
        most fundamental disagreement is the one reported.
        """
        if not self.readback_compatible:
            # Mode and sign, from the shared helper. Kept as one factor because the
            # caller computes them together and a split here could disagree with it.
            return OWNERSHIP_FACTOR_MODE
        record = self.record or {}
        # **The power is reported, never judged**, and the reason is the same one
        # that disqualified the dead-man duration: it is a value Alpha EMS
        # deliberately varies. The sixty-second controller rewrites it whenever the
        # world moves -- that is the entire purpose of the controller -- so a factor
        # comparing the live power against the power the claim recorded at the arm
        # would deny ownership the moment the first correction landed. Measured:
        # claim 4.3 kW, live -5.5 kW, one minute later.
        #
        # A factor may only test something invariant under our *own* control. What
        # remains is still a conjunction a foreign dispatch cannot satisfy by
        # accident: our marker on, our claim naming this admitted plan, mode 2, the
        # sign this intent permits, the cutoff we wrote, and a duration we are
        # willing to command.
        claimed_cutoff = _finite(record.get("cutoff_soc_percent"))
        if claimed_cutoff is not None:
            if self.readback_cutoff_percent is None:
                return OWNERSHIP_FACTOR_CUTOFF
            if round(self.readback_cutoff_percent) != round(claimed_cutoff):
                return OWNERSHIP_FACTOR_CUTOFF
        # **The duration is checked against the permitted dead-man values, not
        # against the claim.** The dead-man deliberately alternates 20/25 minutes so
        # the vendor automation fires at all, so the live duration legitimately
        # differs from the one the claim recorded the moment the first re-arm lands.
        # Comparing the two would make ownership fail every fifteen minutes -- the
        # exact class of periodic failure beta.30 exists to end.
        #
        # So the factor asks the question that is actually invariant: is the running
        # dispatch on *a duration Alpha EMS is willing to command*. A foreign
        # dispatch on some other duration still fails it. The verdict is supplied by
        # the caller, which owns the device layer's permitted set; ``None`` means the
        # caller did not say, and then duration is reported rather than judged.
        if self.readback_duration_permitted is False:
            return OWNERSHIP_FACTOR_DURATION
        return None

    @property
    def failed_factor(self) -> str:
        """Return the single factor that denied ownership, or ``none``.

        **The field that would have ended the beta.29 investigation in one look.**
        Sixteen consecutive ticks reported ``ownership_not_owned`` and nothing said
        which of six conditions had failed.
        """
        if not self.dispatch_active:
            return OWNERSHIP_FACTOR_DISPATCH
        if not self.marker_on:
            return OWNERSHIP_FACTOR_MARKER
        if not self.record_present:
            return OWNERSHIP_FACTOR_CLAIM
        if not self.record_names_this_run:
            return OWNERSHIP_FACTOR_RUN
        readback = self.readback_factor_failure
        if readback is not None:
            return readback
        return OWNERSHIP_FACTOR_NONE

    def factor_results(self) -> dict[str, Any]:
        """Return every factor's own verdict, for diagnostics.

        Published whole rather than as a single reason, so a reader can see which
        factors held as well as which one failed.
        """
        return {
            OWNERSHIP_FACTOR_DISPATCH: self.dispatch_active,
            OWNERSHIP_FACTOR_MARKER: self.marker_on,
            OWNERSHIP_FACTOR_CLAIM: self.record_present,
            OWNERSHIP_FACTOR_RUN: self.record_names_this_run,
            OWNERSHIP_FACTOR_PLAN: self.record_names_this_plan,
            OWNERSHIP_FACTOR_MODE: self.readback_compatible,
            "readback_power_kw": self.readback_power_kw,
            "claimed_power_kw": _finite((self.record or {}).get("power_kw")),
            OWNERSHIP_FACTOR_CUTOFF: self.readback_factor_failure
            != OWNERSHIP_FACTOR_CUTOFF,
            OWNERSHIP_FACTOR_DURATION: self.readback_duration_permitted,
            "readback_duration_minutes": self.readback_duration_minutes,
            "claimed_duration_minutes": _finite(
                (self.record or {}).get("duration_minutes")
            ),
            "failed_factor": self.failed_factor,
            "provenance": self.record_provenance,
        }

    @property
    def record_provenance(self) -> str | None:
        """Return *how* ownership was established, or ``None`` if it was not.

        Published so a reader can tell an exact match from a settling one rather
        than having to infer which of the two granted control.

        ``exact`` -- the dispatch the inverter reports is the one the record says
        was armed. The steady state, and the only one that survives a device
        restart or a register reset.

        ``settling`` -- our own record, naming this run, and a dispatch that *began
        when we wrote it*. Covers the refresh after an arm or a sustaining re-arm, in
        which the recorded start is absent or has legitimately moved because we moved
        it. Bounded by :data:`OWNERSHIP_CLAIM_WINDOW_SECONDS`, measured between the
        write and the dispatch start rather than between the write and now.
        """
        # Both factors, before either kind of match is considered. A property that
        # reported a match without the marker would be a misleading property, and
        # this one is published in diagnostics.
        if not self.marker_on:
            return None
        return self._causal_provenance

    @property
    def _causal_provenance(self) -> str | None:
        """Return the provenance the record alone supports, marker set aside.

        **The marker is one of two factors; this is the other one on its own.**
        Extracted so the degraded state can ask "does causation still hold?"
        without either weakening :attr:`record_provenance` -- which is published
        and must keep meaning both factors -- or growing a second copy of the
        window arithmetic that could drift away from it.

        Never a substitute for ownership. Its only caller is the degraded branch
        of :func:`ownership_of`, which authorises one write and nothing else.
        """
        if not self.dispatch_active:
            return None
        if not self.record_names_this_run:
            return None
        # **The factor that grants causation, and it needs no vendor register.**
        # See ``readback_reflects_claim``. Until beta.30 this function required the
        # dispatch-start register, whose meaning has never been measured on the
        # hardware -- and on the real installation neither branch below could ever
        # be satisfied, so ownership was permanently ``unproven``: no correction
        # landed on a thirty-minute run, the EMS could not stop its own dispatch at
        # the target or at the quarter end, and the dead-man had to finish the job.
        if not self.readback_reflects_claim:
            return None

        record = self.record or {}
        # **The register is corroborating from here on.** It may *upgrade* the label
        # a reader sees; it can no longer withhold ownership. Everything below is
        # diagnostics-grade provenance strength.
        observed = instant_of(record.get("dispatch_start"))
        if observed is not None and self.dispatch_start is not None:
            delta = abs((self.dispatch_start - observed).total_seconds())
            if delta <= OWNERSHIP_START_TOLERANCE_SECONDS:
                return OWNERSHIP_PROVENANCE_EXACT
        written = instant_of(record.get("written_at"))
        if written is not None and self.dispatch_start is not None:
            lag = (self.dispatch_start - written).total_seconds()
            if (
                -OWNERSHIP_START_TOLERANCE_SECONDS
                <= lag
                <= OWNERSHIP_CLAIM_WINDOW_SECONDS
            ):
                return OWNERSHIP_PROVENANCE_SETTLING
        return OWNERSHIP_PROVENANCE_PARAMETERS

    @property
    def own_release_draining(self) -> bool:
        """Return whether this is our own dispatch, stopped, still winding down.

        **The narrowest possible claim, and every clause is a refusal.** It answers
        one question -- *is the thing the register still reports the very run we
        released, inside the deadline the register itself gave us?* -- and answers
        ``False`` to everything it cannot prove:

        * the marker is on, or nothing is running: not this situation at all;
        * no receipt: we never released anything this session, or the release
          happened before a restart. Foreign, correctly;
        * the receipt carries no deadline: we could not read one at release time,
          so there is nothing to expire against and **no grace is invented**;
        * the register reports a *different* deadline: somebody armed a dispatch
          after our release, and that run is genuinely foreign. This is the clause
          that stops a receipt from excusing a real takeover;
        * the deadline has passed: the tail is over and whatever is still running is
          no longer explained by our release.

        Grants nothing. :func:`ownership_of` maps it to a state that authorises no
        write, and every gate that refuses on "not owned" refuses on it unchanged.
        """
        if not self.dispatch_active or self.marker_on:
            return False
        receipt = self.release_receipt
        if not isinstance(receipt, dict):
            return False
        claimed = instant_of(receipt.get("timer_finishes_at"))
        if claimed is None:
            return False
        live = self.dispatch_timer_finishes_at
        if live is None:
            return False
        if abs((live - claimed).total_seconds()) > OWNERSHIP_START_TOLERANCE_SECONDS:
            return False
        if self.now is None:
            return False
        return self.now < claimed

    @property
    def record_causation_holds(self) -> bool:
        """Return whether the record still ties Alpha EMS to the running dispatch.

        Marker aside, which is the whole point: this is the question the degraded
        state turns on, and asking it through :attr:`record_matches` would be
        circular because that requires the marker the degraded state has lost.
        """
        return self._causal_provenance is not None

    @property
    def record_matches(self) -> bool:
        """Return whether the record can be tied to the live dispatch.

        Requires the record to name a run, that run to be the one being executed,
        and either an exact agreement about which dispatch is running or a
        bounded settle window after our own write. See
        :attr:`record_provenance`, which is where the two are separated, and
        :data:`OWNERSHIP_CLAIM_WINDOW_SECONDS` for why the second exists at all.

        A missing ``dispatch_start`` is still never read as agreement on its own.
        The settle path does not read it: it reads *our own record's age*, which is
        evidence of a different kind.
        """
        return self.record_provenance is not None


def ownership_of(evidence: OwnershipEvidence) -> str:
    """Return the ownership state, refusing to guess.

    Four outcomes, and the two that look alike are kept apart on purpose:

    * no dispatch, no marker -> ``none``. Nothing to own.
    * a dispatch with the marker off -> ``foreign``. Somebody else's. Never
      touched, never reset, never claimed.
    * a dispatch with the marker on but no matching record -> ``unproven``. It
      might be ours. Still never touched -- but this is a fault worth reporting
      rather than an ordinary condition, which is why it is not ``foreign``.
    * a dispatch with both -> ``owned``. Controllable.

    A marker on with no dispatch running is ``none``: the marker is stale and the
    caller clears it. Clearing a stale marker is not an ownership claim, and it is
    the one write that is safe without one.
    """
    if not evidence.dispatch_active:
        return OWNERSHIP_NONE
    if not evidence.marker_on:
        # **Marker gone, causation still provable: degraded, never owned.**
        #
        # The definition above is not weakened to make a stop reachable -- what
        # this state grants is one write, through a separate authority in
        # ``safety``. It is named ``degraded`` precisely so nothing downstream can
        # mistake it for control.
        #
        # Its requirements are the same proof the foreign invariant demands, which
        # is why this does not weaken that either: a dispatch whose Alpha-EMS
        # causation cannot *still* be shown stays untouchable.
        if evidence.record_causation_holds and evidence.readback_compatible:
            return OWNERSHIP_DEGRADED
        # **Our own tail, named. beta.43, and it is strictly additive**: the branch
        # above is untouched, so nothing that reads ``degraded`` today changes, and
        # this can only ever be reached from what used to be ``foreign``. It
        # authorises no write -- see ``own_release_draining`` -- and exists so a
        # healthy campaign stops reporting a takeover at every quarter boundary,
        # and so ``_decide`` stops naming an ``ownership_conflict`` that can carry a
        # false ``canceled`` into a campaign terminal.
        if evidence.own_release_draining:
            return OWNERSHIP_RELEASING
        # Our own floor hold, proven by the in-memory hold record AND an exact
        # read-back match (the coordinator decides that: mode 2, power 0, cutoff
        # within 0.5 pp of the hold, permitted duration). Authorises no write.
        # ``readback_compatible`` is deliberately not required: it needs the sign of
        # an executing intent, which a hold step or a restored hold does not have,
        # and the exact match already covers mode and (zero) power.
        if evidence.own_floor_hold:
            return OWNERSHIP_OWN_HOLD
        return OWNERSHIP_FOREIGN
    # Our own floor hold with the marker on, as every hold write claims it
    # (#2113). ``own_floor_hold`` already requires that no run record exists, so
    # a run's dispatch never reaches this branch; without the exact in-memory
    # hold match the marker alone stays ``unproven`` below.
    if evidence.own_floor_hold:
        return OWNERSHIP_OWN_HOLD
    if not evidence.record_matches:
        return OWNERSHIP_UNPROVEN
    return OWNERSHIP_OWNED


def stale_marker(evidence: OwnershipEvidence) -> bool:
    """Return whether the marker is on with nothing running behind it."""
    return evidence.marker_on and not evidence.dispatch_active


# ===========================================================================
# Progress
# ===========================================================================


@dataclass(frozen=True, slots=True)
class Progress:
    """How much of the target has actually been delivered, and how well it is known.

    Measured, never inferred from the setpoint. ``power x elapsed`` is what the
    inverter was *asked* for; a clamp, a limit, a cloud or a full pack all make it
    a different number from what arrived, and a controller trusting it would
    compound its own error every quarter.

    Two bases, published together rather than reconciled. Where they disagree the
    disagreement is the information, and picking one silently would hide it.
    """

    realized_kwh: float
    basis: str
    quality: str
    #: The in-flight quarter, from the accumulator. Absent between quarters.
    current_quarter_kwh: float | None = None
    accumulated_kwh: float | None = None
    soc_delta_kwh: float | None = None

    @property
    def available(self) -> bool:
        """Return whether any figure could be established."""
        return self.basis != EXECUTION_BASIS_UNAVAILABLE


def measure_progress(
    *,
    accumulated_kwh: float | None,
    soc_delta_kwh: float | None,
    current_quarter_kwh: float | None = None,
    coverage: float | None = None,
    minimum_coverage: float = 0.8,
    reconstructed: bool = False,
) -> Progress:
    """Return delivered battery energy from whichever evidence exists.

    Prefers the integral where its coverage is good, because integrating measured
    power is the better answer within a quarter. Falls back to the state-of-charge
    difference, which is the only basis that survives a restart -- and says so, so
    a reader is not left to assume the figure was watched rather than inferred.

    Reports ``partial`` honestly. The coverage threshold measures against the whole
    quarter, so the first quarter after a restart can never reach it: dressing that
    gap as a reading is exactly the kind of small lie that makes a controller
    untrustworthy at the moment it matters.
    """
    accumulated = _finite(accumulated_kwh)
    soc_delta = _finite(soc_delta_kwh)
    covered = coverage is None or coverage >= minimum_coverage

    if accumulated is not None and soc_delta is not None:
        return Progress(
            realized_kwh=max(0.0, accumulated if covered else soc_delta),
            basis=EXECUTION_BASIS_BOTH,
            quality=(
                EXECUTION_QUALITY_MEASURED
                if covered and not reconstructed
                else EXECUTION_QUALITY_PARTIAL
            ),
            current_quarter_kwh=_finite(current_quarter_kwh),
            accumulated_kwh=accumulated,
            soc_delta_kwh=soc_delta,
        )
    if accumulated is not None:
        return Progress(
            realized_kwh=max(0.0, accumulated),
            basis=EXECUTION_BASIS_ACCUMULATED,
            quality=(
                EXECUTION_QUALITY_MEASURED if covered else EXECUTION_QUALITY_PARTIAL
            ),
            current_quarter_kwh=_finite(current_quarter_kwh),
            accumulated_kwh=accumulated,
        )
    if soc_delta is not None:
        return Progress(
            realized_kwh=max(0.0, soc_delta),
            basis=EXECUTION_BASIS_SOC_DELTA,
            quality=(
                EXECUTION_QUALITY_RECONSTRUCTED
                if reconstructed
                else EXECUTION_QUALITY_MEASURED
            ),
            current_quarter_kwh=_finite(current_quarter_kwh),
            soc_delta_kwh=soc_delta,
        )
    return Progress(
        realized_kwh=0.0,
        basis=EXECUTION_BASIS_UNAVAILABLE,
        quality=EXECUTION_QUALITY_UNAVAILABLE,
        current_quarter_kwh=_finite(current_quarter_kwh),
    )


# ===========================================================================
# The target, read rather than interpreted
# ===========================================================================


@dataclass(frozen=True, slots=True)
class QuarterRow:
    """One solved quarter of a run, as Stage A published it.

    Read straight off ``EconomicInterval``; no figure here is computed by Stage B.
    The two grid fields are **different quantities** and are named so they cannot be
    confused:

    * :attr:`grid_authorised_kwh` is the *marginal* import the charge causes -- a
      **ceiling** on how much of the battery target may be bought.
    * :attr:`grid_export_target_kwh` is the **actual** meter export the plan aims
      at, which is the *objective* for an export. It reproduces the run-level
      ``grid_target_kwh``, which is built as the sum of the interval actuals; the
      marginal figure is summed separately and is attribution only.
    """

    start: datetime
    end: datetime
    battery_kwh: float
    grid_authorised_kwh: float
    grid_export_target_kwh: float
    grid_export_caused_kwh: float
    desired_grid_kw: float
    #: Why this row cannot be physically executed, or ``None`` if it can.
    #:
    #: **Stage A's answer, carried rather than recomputed.** A row whose objective is
    #: below what one quarter can deliver at the 0.1 kW helper step is economically
    #: real and physically meaningless: beta.29 published meter targets of 0.01 kWh
    #: against a 0.025 kWh minimum delivery. Such a row stays visible in the
    #: economics and is never armed.
    not_executable: str | None = None
    #: Whether Stage A's tariff comparison authorised **keeping** free production
    #: this interval rather than exporting it. beta.40.
    #:
    #: A verdict and not a magnitude, because the magnitude is a question about
    #: inverter power and pack headroom and Stage B already bounds every charge by
    #: both. Authorising it lets the controller raise the battery **up to the
    #: measured production surplus and no further**, so it can never cause a watt
    #: of grid import.
    #:
    #: ``False`` is the inert value and is what every pre-beta.40 publication
    #: reads back as, which is what makes a plan carrying no verdict behave
    #: exactly as beta.39 did.
    retention_authorised: bool = False
    #: Why, from :data:`RETENTION_GATES`. Diagnostics only -- the authority is the
    #: flag above, frozen onto the row with everything else.
    retention_gate: str | None = None
    #: Stored energy, DC, above which keeping stops paying on this interval's own
    #: price. beta.40 corrective, and the bound the flag above cannot express: the
    #: verdict answers for the level the pack stands at, and one quarter at full
    #: power moves it several levels while the optimiser's dual falls.
    #:
    #: ``None`` is **unbounded**, never zero -- a row with a verdict and no ceiling
    #: is bounded by the physical clamps alone, which is what a site with no value
    #: curve gets.
    retention_until_dc_kwh: float | None = None

    def objective_kwh(self, intent: str) -> float:
        """Return the figure this row is trying to realise, per intent.

        The asymmetry the contract states: a charge aims at the battery figure and
        an export at the actual meter figure. The other one is a ceiling.
        """
        if intent == EXECUTION_INTENT_NET_EXPORT:
            return max(0.0, self.grid_export_target_kwh)
        return max(0.0, self.battery_kwh)

    @property
    def executable(self) -> bool:
        """Return whether Stage B may arm this row."""
        return self.not_executable is None

    def covers(self, moment: datetime) -> bool:
        """Return whether ``moment`` falls inside this quarter. End exclusive."""
        return self.start <= moment < self.end

    def as_dict(self) -> dict[str, Any]:
        """Return the publishable form, instants as ISO-8601 strings."""
        return {
            "start": self.start.isoformat(),
            "end": self.end.isoformat(),
            "battery_kwh": round(self.battery_kwh, 3),
            "grid_authorised_kwh": round(self.grid_authorised_kwh, 3),
            "grid_export_target_kwh": round(self.grid_export_target_kwh, 3),
            "grid_export_caused_kwh": round(self.grid_export_caused_kwh, 3),
            "desired_grid_kw": round(self.desired_grid_kw, 3),
            "executable": self.executable,
            "not_executable": self.not_executable,
            # **Part of the round trip, not decoration.** ``target_as_published``
            # feeds this dict into the persisted claim record, and its own
            # docstring asserts ``parse_target(target_as_published(t)) == t`` -- a
            # serialiser that dropped the verdict would restore a row that had
            # lost its authority to keep free production across a restart.
            "retention_authorised": self.retention_authorised,
            "retention_gate": self.retention_gate,
            "retention_until_dc_kwh": self.retention_until_dc_kwh,
        }


def _quarter_rows(raw: Any) -> tuple[QuarterRow, ...]:
    """Return the schedule a publication carries, skipping anything unreadable.

    Total: an unparseable row is dropped rather than raised on, and a missing
    schedule is an empty tuple. A publication Stage B cannot fully read must still
    be usable for everything it *can* read.
    """
    if not isinstance(raw, list):
        return ()
    rows: list[QuarterRow] = []
    for entry in raw:
        if not isinstance(entry, dict):
            continue
        start = instant_of(entry.get("start"))
        end = instant_of(entry.get("end"))
        if start is None or end is None or end <= start:
            continue
        rows.append(
            QuarterRow(
                start=start,
                end=end,
                battery_kwh=max(0.0, _finite(entry.get("battery_kwh")) or 0.0),
                grid_authorised_kwh=max(
                    0.0, _finite(entry.get("grid_authorised_kwh")) or 0.0
                ),
                grid_export_target_kwh=max(
                    0.0, _finite(entry.get("grid_export_target_kwh")) or 0.0
                ),
                grid_export_caused_kwh=max(
                    0.0, _finite(entry.get("grid_export_caused_kwh")) or 0.0
                ),
                desired_grid_kw=_finite(entry.get("desired_grid_kw")) or 0.0,
                # Stage A's own verdict, carried rather than recomputed here: what
                # is executable is a property of the actuator, and the actuator's
                # resolution is not a fact this parser should own.
                not_executable=(
                    reason
                    if isinstance(reason := entry.get("not_executable"), str) and reason
                    else None
                ),
                # **Absent means unauthorised, which is beta.39 behaviour.** A
                # beta.39 publication and a beta.39 claim record both lack the
                # key, and both must read back as a refusal rather than as a
                # grant -- the conservative direction, and the only one that
                # keeps an upgrade from changing what a stored row authorises.
                retention_authorised=entry.get("retention_authorised") is True,
                retention_gate=(
                    gate
                    if isinstance(gate := entry.get("retention_gate"), str) and gate
                    else None
                ),
                # Absent is unbounded, and a malformed figure is too -- the
                # physical clamps still apply either way. Never read as zero,
                # which would forbid what the verdict just permitted.
                retention_until_dc_kwh=_finite(entry.get("retention_until_dc_kwh")),
            )
        )
    # **Not sorted, and deliberately.** ``quarter_schedule_for`` emits one row
    # per solved interval in interval order, so the published schedule is already
    # chronological; re-sorting would be redundant. It would also be the only
    # ordering operation in this module, and this module is asserted to contain
    # none -- the structural way of saying Stage B never ranks windows. Row
    # selection is a minimum over a *time* instead; see ``next_quarter_row``.
    return tuple(rows)


@dataclass(frozen=True, slots=True)
class CarriedQuarter:
    """One quarter of execution authority, frozen before it opens.

    **Why this exists at all.** ``carry_forward`` holds a single run, and an empty
    slot can only be filled from a target whose window *contains now*. Stage A's
    horizon head is the next boundary, so a run ending at a boundary cannot be
    replaced until the following one -- and the quarter in between had no carrier,
    nothing armed, and every tick reporting "no owned run" through an economically
    active period. That was the measured beta.26 fault.

    So the quarter is carried in its own right. It is **subordinate to the run for
    authority** -- its allowance is snapshotted from the run-level caps at admission
    -- and **independent of it for continuation**, which is the entire fix: a parent
    run ending or rolling has no effect on a quarter already open.

    **Economically immutable once open.** After :attr:`quarter_start` the allowance
    is never re-evaluated from a later publication, because no later publication can
    describe this quarter: the horizon starts after it. Any rule claiming to detect
    a mid-quarter withdrawal would be inferring from evidence that structurally
    cannot exist. The contract has no cancellation signal -- ``affirms`` says so of
    runs already: *"This is an inference, not a cancellation signal, and the
    contract cannot do better."* Exactly four things end a quarter: its target is
    reached, its end arrives, safety invalidates it, or a future explicit
    quarter-addressed signal that does not exist in beta.27.

    Stage B keeps full freedom to throttle or stop for physical safety throughout,
    so "immutable" bounds the *authorisation* and never the safety response. The
    exposure is bounded by construction: one quarter, fifteen minutes, and the
    energy admitted before it opened.
    """

    quarter_start: datetime
    quarter_end: datetime
    intent: str
    #: Battery-side AC energy. **Objective** for a charge, **ceiling** for an export.
    battery_target_kwh: float
    #: Marginal grid import. **Ceiling** for a charge; unused for an export.
    grid_authorised_kwh: float
    #: Actual meter export. **Objective** for an export; unused for a charge.
    grid_export_target_kwh: float
    #: What Stage A published as the opening rate. Diagnostics only -- the live rate
    #: is derived from the remaining energy and the remaining time.
    initial_desired_grid_kw: float
    # --- provenance, frozen at admission ---------------------------------------
    #: The run this quarter was admitted under. It is the **execution identity**
    #: while the run slot is empty, so the causal record still matches.
    run_id: str
    plan_id: str
    revision: int
    admitted_at: datetime
    #: The run-level frozen **battery** remainder at the instant of admission --
    #: the admitted run's own battery target less what that same run has already
    #: delivered. Captured rather than consulted live, so a run that later vanishes
    #: can neither enlarge this quarter nor reach back into it.
    #:
    #: **Battery-side AC energy, never a grid figure.** See
    #: :meth:`battery_allowance_kwh` for what happened when it was one. The name is
    #: kept from beta.25 because it is a published diagnostics key; the domain is
    #: stated here and enforced by its producer.
    frozen_remaining_at_admission_kwh: float | None = None
    #: How much of this row's objective physical reachability compelled. beta.54.
    #:
    #: **Frozen at admission, like every other authority on this row.** It is the
    #: run's compulsory energy apportioned to this row in proportion to its share of
    #: the run's objective, so the rows of one run can never together claim more
    #: compulsory authority than the run was granted. ``0.0`` on a purely
    #: discretionary run and wherever the attribution was unavailable -- absent is
    #: not zero, and both read as no compulsory authority, which is the only
    #: direction that cannot over-buy.
    compelled_kwh: float = 0.0
    #: The campaign this quarter belongs to, frozen at admission with everything
    #: else. ``None`` on a pre-beta.32 record; absent means run-level behaviour.
    campaign_id: str | None = None
    #: Whether Stage A authorised keeping free production in this quarter rather
    #: than exporting it, frozen at admission with everything else. beta.40.
    retention_authorised: bool = False
    #: Stage A's frozen reason. Diagnostics only.
    retention_gate: str | None = None
    #: Stored energy, DC, above which keeping stops paying. Frozen with the rest.
    #: ``None`` is unbounded.
    retention_until_dc_kwh: float | None = None
    #: Why this quarter may buy (``financial`` or ``reserve_recovery_buy``), frozen
    #: at admission from the published target. ``None``: no reason, no buy.
    purchase_reason: str | None = None

    def covers(self, moment: datetime) -> bool:
        """Return whether this quarter is the one in progress at ``moment``."""
        return self.quarter_start <= moment < self.quarter_end

    def open_at(self, moment: datetime) -> bool:
        """Return whether the quarter has started and not yet finished."""
        return self.covers(moment)

    def seconds_remaining(self, moment: datetime) -> float:
        """Return the seconds left in this quarter, never negative."""
        return max(0.0, (self.quarter_end - moment).total_seconds())

    def objective_kwh(self) -> float:
        """Return the figure this quarter is trying to realise, per intent.

        The contract's asymmetry in one place: a charge aims at the battery figure
        and an export at the actual meter figure; the other one is a ceiling.
        """
        if self.intent == EXECUTION_INTENT_NET_EXPORT:
            return max(0.0, self.grid_export_target_kwh)
        return max(0.0, self.battery_allowance_kwh())

    def battery_allowance_kwh(self) -> float:
        """Return the battery energy this quarter may move.

        Bounded by the run-level frozen remainder as it stood at admission, which is
        how a run-level reduction reaches a quarter that has not yet opened without
        being able to reach one that has.

        **Both figures are battery-side AC energy, and that is load-bearing.**
        Through beta.57 the remainder handed in here was the run's remaining *grid
        purchase* -- ``grid_cap_kwh - grid_charged_kwh`` -- and a grid figure
        bounding a battery objective is not a reduction, it is a category error.
        On 2026-09-11 a run admitted while the previous one's budget was 85 Wh from
        spent inherited that 85 Wh, and every row of an 11.71 kWh twenty-one-row
        campaign was capped at ``min(row, 0.085)``: 1.79 kWh deliverable against a
        target of 11.71, decided before a single row opened.

        beta.40 removed the same confusion one layer lower, where the run's grid
        budget was capping battery *power* as a flat pace. This is that defect's
        last instance. Grid purchase is still capped, in its own domain, by the
        row's own ``grid_authorised_kwh`` and by ``ChargeLimits.remaining_grid_kw``
        -- neither of which this method may duplicate.
        """
        return battery_allowance_of(
            self.battery_target_kwh, self.frozen_remaining_at_admission_kwh
        )

    def absorption_authorised(self) -> bool:
        """Return whether this quarter may keep free production. **beta.40.**

        **Stage A's frozen verdict, bounded by nothing else here** -- and the
        second half is the decision, not an omission.

        :attr:`frozen_remaining_at_admission_kwh` and the run-level forward
        allowance both exist to bound **grid purchase**: to stop a later
        publication growing a buy, and to let a replan shrink one that has not
        happened yet. Neither applies to this. The authority granted here is over
        production that is free by measurement, and the controller bounds it by the
        measured surplus, so it provably causes no import -- there is nothing to
        bound, reducing it cannot save a cent, and it can only throw away energy
        the tariff already said was worth keeping.

        Applying that machinery would also break the beta.38 invariant outright: an
        ordinary rolling replan carrying a slightly different production forecast
        would silently revoke an open row's authority, which is the class of defect
        beta.38 was released to close. So an opened row keeps the verdict it opened
        with.

        **And once any row has opened, so does every other row of the plan.** The
        schedule is admitted whole and :func:`carry_plan_verbose` returns an opened
        plan unchanged, so a later publication reaches none of its rows -- not the
        open one and not the unopened ones behind it. The beta.27 wording that said
        otherwise described the single-row carrier this class replaced.

        **How much** is not asked here and never was: inverter power and pack
        headroom are physical bounds, they are applied to every charge Stage B
        commands by the one clamp that owns them, and a second copy would be a
        second thing to keep in step.
        """
        return self.retention_authorised

    def as_dict(self) -> dict[str, Any]:
        """Return the bounded diagnostics form."""
        return {
            "quarter_start": self.quarter_start.isoformat(),
            "quarter_end": self.quarter_end.isoformat(),
            "intent": self.intent,
            "battery_target_kwh": round(self.battery_target_kwh, 3),
            "grid_authorised_kwh": round(self.grid_authorised_kwh, 3),
            "grid_export_target_kwh": round(self.grid_export_target_kwh, 3),
            "initial_desired_grid_kw": round(self.initial_desired_grid_kw, 3),
            "run_id": self.run_id,
            "plan_id": self.plan_id,
            "revision": self.revision,
            "admitted_at": self.admitted_at.isoformat(),
            "frozen_remaining_at_admission_kwh": self.frozen_remaining_at_admission_kwh,
            "retention_authorised": self.retention_authorised,
            "retention_gate": self.retention_gate,
            "retention_until_dc_kwh": self.retention_until_dc_kwh,
            "authority_rule": (
                "frozen before the quarter opens and economically immutable once "
                "it has. a parent run ending or rolling does not cancel it; only "
                "target reached, quarter end or a safety condition does. "
                "withdrawal is never inferred from a horizon that structurally "
                "cannot describe this quarter"
            ),
        }


def battery_allowance_of(
    battery_target_kwh: float, frozen_remaining_kwh: float | None
) -> float:
    """Return the battery energy one row may move. **The single copy of the rule.**

    Both arguments are battery-side AC energy. Extracted so the executing row and
    the reachability walk cannot drift apart: a second transcription of ``min`` is
    a second place for a domain to be confused, which is exactly the fault beta.58
    was released to close.
    """
    allowance = max(0.0, battery_target_kwh)
    if frozen_remaining_kwh is not None:
        allowance = min(allowance, max(0.0, frozen_remaining_kwh))
    return allowance


@dataclass(frozen=True, slots=True)
class AdmittedPlan:
    """The whole solved quarter schedule of one run, frozen at admission.

    **The object that replaces the single carried quarter, and the reason the
    skipped-boundary defect becomes unrepresentable.**

    beta.27 carried one ``CarriedQuarter`` at a time and admitted "the quarter
    opening next". Those two rules cannot both hold with one slot: while a quarter is
    open the slot is occupied, so nothing is admitted for the boundary after it --
    and when the slot frees, the selection rule looks strictly forward and picks the
    quarter *after* the one that just opened. Measured on the real installation: the
    executing quarter jumped from ``22:15-22:30Z`` to ``22:45-23:00Z`` and the
    quarter between them was never executed at all. That is the same fault beta.27
    diagnosed on ``CarriedRun``; adding a second single slot moved it rather than
    removing it.

    Here the *schedule* is the carried object and the executing quarter is
    **derived** -- :meth:`row_covering`. Crossing a boundary is an ordinary lookup,
    not a hand-off, so there is no slot to occupy and no race to lose.

    Immutability is stronger than before rather than weaker: the whole schedule is
    frozen at admission, so no later publication can alter any row. Withdrawal is
    still never inferred from a horizon that structurally cannot describe an open
    quarter.
    """

    plan_id: str
    revision: int
    run_id: str
    intent: str
    purpose: str
    admitted_at: datetime
    rows: tuple[QuarterRow, ...]
    #: Stage-A physical limits Stage B must honour, frozen with the schedule.
    reserve_floor_kwh: float = 0.0
    max_end_energy_kwh: float | None = None
    headroom_until: datetime | None = None
    #: The run-level frozen **battery** remainder at the instant of admission.
    #: Captured rather than consulted live, so a run that later vanishes can neither
    #: enlarge this plan nor reach back into a row already open.
    #:
    #: Battery-side AC energy. It is in memory only -- no store writes it and no
    #: restore reads it -- so a plan is always rebuilt from the live publication and
    #: a figure captured by an older release can never reach a later one.
    frozen_remaining_at_admission_kwh: float | None = None
    #: The run's compulsory energy, carried so each row can take its share. beta.54.
    compelled_kwh: float | None = None
    #: The publication this plan was admitted from, kept whole.
    #:
    #: **beta.34, and it exists so a quarter-authority arm can write an ownership
    #: claim.** Since beta.29 an open row may arm the dispatch after its parent run
    #: has ended -- that is the fault beta.29 was written to fix -- and the claim
    #: path still required a ``CarriedRun``, so exactly those arms produced no
    #: causal record. On 2026-08-29 at 13:30 that combination put a real dispatch
    #: on the inverter that ownership could never prove was ours; Stage B declined
    #: to touch it for twenty minutes and the vendor dead-man ended it.
    #:
    #: A round trip rather than a summary, for the same reason the record itself
    #: is: ``parse_target(target_as_published(t))`` must give back ``t``, or a
    #: restart would restore a run with a different ceiling than the one armed.
    #: In memory only -- ``as_dict`` is diagnostics and does not carry it.
    target: Target | None = None
    #: The economic campaign this plan belongs to, frozen at admission with
    #: everything else. ``None`` on a pre-beta.32 publication.
    campaign_id: str | None = None
    #: The publication's purchase reason, frozen at admission (see
    #: :attr:`CarriedQuarter.purchase_reason`).
    purchase_reason: str | None = None
    #: The instant Stage A means this campaign to finish, frozen at admission.
    #:
    #: **beta.36 gives this field its first consumer.** It has been published since
    #: beta.32 (``economic.execution_target``) and read by nothing, so the
    #: coordinator had no way to know a campaign extended past the rows of the one
    #: admitted plan in front of it -- and closed a thirty-three-row campaign after
    #: three. The observed high-water mark it used instead only ever moves
    #: *backwards* relative to the truth, because it is built from rows already seen.
    #:
    #: **Safe to freeze, for a non-obvious reason:** ``campaign_identity`` is a
    #: digest *of this instant*, so a campaign whose end moves is a campaign whose
    #: id changes -- a different campaign. For as long as one id is in force this
    #: value cannot legitimately change.
    #:
    #: ``None`` on any record written before beta.36, and absent degrades to the
    #: other two finality signals rather than failing.
    campaign_end: datetime | None = None
    #: Whether this plan was re-anchored to the next quarter boundary because its
    #: publication's first row had already been open too long to be admitted as it
    #: stood. See :func:`reanchored_target`.
    reanchored: bool = False
    #: Whether this plan resumes the open quarter after a restart or reload, for
    #: the rest of that quarter only. See :func:`resumed_rest_of_quarter`.
    resumed: bool = False

    @property
    def admission_key(self) -> str:
        """Return this admission's immutable identity. See :func:`admission_key`."""
        return admission_key_of(self.plan_id, self.admitted_at)

    @property
    def starts_at(self) -> datetime:
        """Return the first row's start."""
        return self.rows[0].start

    @property
    def ends_at(self) -> datetime:
        """Return the last row's end."""
        return self.rows[-1].end

    def has_opened(self, moment: datetime) -> bool:
        """Return whether the first row has begun.

        The line between *revisable* and *immutable*. Before it, a fresher
        publication may replace this plan -- nothing physical has happened. After
        it, the plan is economically frozen for the rest of its span.
        """
        return moment >= self.starts_at

    def spans(self, moment: datetime) -> bool:
        """Return whether ``moment`` falls anywhere inside this plan."""
        return self.starts_at <= moment < self.ends_at

    def row_covering(self, moment: datetime) -> QuarterRow | None:
        """Return the row containing ``moment``, or ``None``.

        The whole of the boundary fix. No ordering operation and no "next" lookup:
        the row that contains this instant either exists or does not.
        """
        for row in self.rows:
            if row.covers(moment):
                return row
        return None

    def executing_quarter(self, moment: datetime) -> CarriedQuarter | None:
        """Return the executable envelope for ``moment``, or ``None``.

        ``None`` for three different situations, and the caller can tell them apart
        through :meth:`row_covering`: the plan has not opened, the plan has finished,
        or the row covering now is not executable at this actuator's resolution.
        """
        row = self.row_covering(moment)
        if row is None or not row.executable:
            return None
        return CarriedQuarter(
            quarter_start=row.start,
            quarter_end=row.end,
            intent=self.intent,
            battery_target_kwh=row.battery_kwh,
            grid_authorised_kwh=row.grid_authorised_kwh,
            grid_export_target_kwh=row.grid_export_target_kwh,
            initial_desired_grid_kw=row.desired_grid_kw,
            run_id=self.run_id,
            plan_id=self.plan_id,
            revision=self.revision,
            admitted_at=self.admitted_at,
            frozen_remaining_at_admission_kwh=(self.frozen_remaining_at_admission_kwh),
            campaign_id=self.campaign_id,
            retention_authorised=row.retention_authorised,
            retention_gate=row.retention_gate,
            retention_until_dc_kwh=row.retention_until_dc_kwh,
            compelled_kwh=self._compelled_share(row),
            purchase_reason=self.purchase_reason,
        )

    def remaining_battery_authority_kwh(
        self, moment: datetime, *, delivered_in_open_row_kwh: float = 0.0
    ) -> float:
        """Return the battery objective this schedule can still authorise. beta.58.

        **The honest ceiling on what is left, and diagnostics only.** It reads the
        frozen rows and nothing else: no row is enlarged, no deficit is moved, and
        nothing here reaches a command. A campaign whose target exceeds this figure
        is one whose earlier rows under-delivered, and under *no cross-row
        catch-up* that energy is gone -- which is a fact worth publishing, not an
        authority to recover it.

        Rows already closed contribute nothing, because their authority expired
        with them. The row in flight contributes what it has left, so the figure
        falls as the quarter is delivered rather than stepping at the boundary.
        Rows at or past ``campaign_end`` are excluded on the same test
        ``_campaign_objective_kwh`` uses, so the ceiling and the target it is
        compared against are summed over one set of rows.
        """
        horizon = self.campaign_end
        total = 0.0
        for row in self.rows:
            if not row.executable or row.end <= moment:
                continue
            if horizon is not None and row.start >= horizon:
                continue
            allowance = battery_allowance_of(
                row.battery_kwh, self.frozen_remaining_at_admission_kwh
            )
            if row.covers(moment):
                allowance -= max(0.0, delivered_in_open_row_kwh)
            total += max(0.0, allowance)
        return total

    def _compelled_share(self, row: QuarterRow) -> float:
        """Return ``row``'s share of the run's compulsory energy. beta.54.

        **Apportioned, never repeated.** The attribution is a run-level figure and a
        run has many rows, so granting each row the whole of it would let one run's
        rows together claim several times the compulsory energy reachability
        actually demanded. The share is this row's objective as a fraction of the
        run's, which sums to the run's compelled total exactly and degrades to the
        whole row on a run that is compulsory throughout.

        ``0.0`` where the attribution is absent or the run promised nothing, so an
        unavailable figure grants no authority rather than all of it.
        """
        compelled = self.compelled_kwh
        if compelled is None or compelled <= 0.0:
            return 0.0
        promised = self.target.battery_target_kwh
        if promised <= 0.0:
            return 0.0
        share = min(1.0, compelled / promised)
        return max(0.0, row.battery_kwh * share)

    def as_dict(self) -> dict[str, Any]:
        """Return the bounded diagnostics form."""
        return {
            "plan_id": self.plan_id,
            "revision": self.revision,
            "run_id": self.run_id,
            "intent": self.intent,
            "purpose": self.purpose,
            "admitted_at": self.admitted_at.isoformat(),
            "starts_at": self.starts_at.isoformat(),
            "ends_at": self.ends_at.isoformat(),
            "reanchored": self.reanchored,
            "row_count": len(self.rows),
            "executable_row_count": sum(1 for row in self.rows if row.executable),
            "reserve_floor_kwh": round(self.reserve_floor_kwh, 3),
            "max_end_energy_kwh": self.max_end_energy_kwh,
            "headroom_until": (
                None if self.headroom_until is None else self.headroom_until.isoformat()
            ),
            "frozen_remaining_at_admission_kwh": (
                self.frozen_remaining_at_admission_kwh
            ),
            "rows": [row.as_dict() for row in self.rows],
            # **Fields the dataclass has carried since beta.32 and ``as_dict``
            # did not publish. beta.43.** Without them the admitted plan could not
            # be joined to the campaign it belongs to from the payload alone.
            "campaign_id": self.campaign_id,
            "campaign_end": (
                None if self.campaign_end is None else self.campaign_end.isoformat()
            ),
            "authority_rule": (
                "the whole schedule is frozen at admission and the executing "
                "quarter is derived from it, so a boundary is a lookup rather than "
                "a hand-off and no quarter can be skipped. the plan is replaceable "
                "until its FIRST row opens and atomically immutable afterwards -- "
                "no later publication reaches any row of it, opened or not. "
                "withdrawal is never inferred from a horizon that cannot describe "
                "an open quarter"
            ),
        }


def admit_plan(
    target: Target,
    *,
    run: CarriedRun | None,
    now: datetime,
    frozen_remaining_kwh: float | None = None,
) -> AdmittedPlan | None:
    """Return the plan a publication supports, or ``None`` if it supports none."""
    if not target.quarter_schedule:
        return None
    return AdmittedPlan(
        plan_id=target.plan_id,
        revision=target.revision,
        run_id=run.run_id if run is not None else target.plan_id,
        intent=target.intent,
        purpose=target.purpose,
        campaign_id=target.campaign_id,
        campaign_end=target.campaign_end,
        admitted_at=now,
        rows=target.quarter_schedule,
        reserve_floor_kwh=target.reserve_floor_kwh,
        max_end_energy_kwh=target.max_end_energy_kwh,
        headroom_until=target.headroom_until,
        frozen_remaining_at_admission_kwh=frozen_remaining_kwh,
        compelled_kwh=target.compelled_kwh,
        target=target,
        purchase_reason=target.purchase_reason,
    )


def reanchored_target(target: Target, now: datetime) -> Target | None:
    """Return ``target`` re-anchored to the next quarter boundary, or ``None``.

    **One rule for a run refused only because its window opened too long ago.**
    After a takeover in the middle of a quarter the first charge row can be the
    current quarter, whose elapsed delivery was never measured. Admitting it
    pro-rata would be a guess, and refusing it left the run unadmitted for as long
    as it was carried. The rows that already opened are dropped; the rest keep
    their intent and their per-quarter energy exactly, so the plan opens at the
    next boundary, one interval ahead like any normal publication.

    ``None`` when no later row opens at the very next boundary: a schedule with a
    gap is not silently stretched across it.
    """
    later = [row for row in target.quarter_schedule if row.start > now]
    opened = [row for row in target.quarter_schedule if row.start <= now]
    if not later or not opened:
        return None
    first = min(later, key=lambda row: row.start)
    if first.start > max(row.end for row in opened):
        return None
    return replace(target, quarter_schedule=tuple(later), window_start=first.start)


def resumed_rest_of_quarter(plan: AdmittedPlan, now: datetime) -> AdmittedPlan | None:
    """Return ``plan`` cut down to the rest of the quarter open at ``now``.

    **Only for a restart or reload over our own run.** The delivery inside the
    open quarter before the restart was never persisted, so it is unknown and is
    not caught up. The open row keeps its power: every energy figure of that row
    is scaled by the share of the quarter still ahead, so the rest of the quarter
    delivers at most the plan power times the remaining time -- never more than
    the row's own energy, whatever was delivered before. Rows that already ended
    are dropped; later rows stay exactly as published.

    ``None`` when no executable row covers ``now``: nothing is resumed then.
    """
    row = plan.row_covering(now)
    if row is None or not row.executable:
        return None
    span = (row.end - row.start).total_seconds()
    left = (row.end - now).total_seconds()
    if span <= 0.0 or left <= 0.0:
        return None
    share = min(1.0, left / span)
    rest = replace(
        row,
        battery_kwh=row.battery_kwh * share,
        grid_authorised_kwh=row.grid_authorised_kwh * share,
        grid_export_target_kwh=row.grid_export_target_kwh * share,
        grid_export_caused_kwh=row.grid_export_caused_kwh * share,
    )
    later = tuple(other for other in plan.rows if other.start >= row.end)
    return replace(plan, rows=(rest, *later), resumed=True)


def first_executable_start(rows: Any) -> datetime:
    """Return the start of the first executable row, else of the first row.

    #4410: the lookback of an admission is about the row that is meant to open. A
    publication lists the rows from its window start, and those before the first
    executable one (``lp_other_intent``, 0 kWh) deliver nothing, so they must not
    make the row that opens *now* look as if it opened too long ago.
    """
    return min(
        (row.start for row in rows if getattr(row, "executable", True)),
        default=min(row.start for row in rows),
    )


def run_opened_too_long_ago(run: CarriedRun) -> bool:
    """Return whether ``run`` was admitted after its first row had been open too long.

    Read from instants frozen on the run (and persisted with it), so a restart
    answers it the same way. A run admitted one interval ahead has its first row
    open at or after ``admitted_at``, so it is never such a run.
    """
    rows = run.target.quarter_schedule
    if not rows:
        return False
    first = first_executable_start(rows)
    return (run.admitted_at - first).total_seconds() > PLAN_ADMISSION_LOOKBACK_SECONDS


def admission_key_of(plan_id: str, admitted_at: datetime) -> str:
    """Return the immutable identity of one *admission* of one publication.

    **``revision`` is deliberately not in this key, and that is the whole point.**
    The obvious key is ``(plan_id, revision, admitted_at)`` -- and it is wrong,
    because :func:`affirm` writes ``revision=carried.revision + (1 if moved else 0)``
    whenever Stage A materially moves a figure. A key containing ``revision`` would
    therefore change *during* the life of a single physical attempt, which means an
    aborted admission could slip its latch by doing nothing more than being
    re-published with a different target figure. ``plan_id`` and ``admitted_at`` are
    both frozen at admission and both preserved by every affirmation, so this key is
    stable for exactly as long as the attempt it names.

    One admission of one publication is one physical attempt on the inverter. That
    is the thing an abort must kill and a re-admission must be free of.
    """
    return f"{plan_id}|{admitted_at.isoformat()}"


def carry_plan(
    current: AdmittedPlan | None,
    targets: tuple[dict[str, Any], ...] | list[dict[str, Any]],
    now: datetime,
    *,
    run: CarriedRun | None,
    frozen_remaining_kwh: float | None = None,
    executable_intents: frozenset[str] = frozenset({EXECUTION_INTENT_GRID_CHARGE}),
) -> AdmittedPlan | None:
    """Return the admitted plan after this refresh. Pure, and priority-ordered.

    **An opened plan is returned unchanged** -- not re-derived, not re-priced, not
    compared against the horizon, because Stage A's horizon head is ``elapsed + 1``
    and no publication issued after a row opened can describe it. That is the whole
    of the beta.27 authority rule, now applied to the schedule rather than to one
    row, which is what makes a skipped boundary unrepresentable.

    A plan that has not opened yet *may* be replaced: nothing physical has happened,
    so a fresher publication is simply better information.

    **The schedule comes from the run that was admitted**, never from a scan of the
    horizon. An earlier draft picked the earliest admissible publication and stamped
    the carried run's identity onto it -- so on a refresh where the horizon held a
    different run first, the plan and the run described different publications, the
    claim stopped matching, and the campaign stopped and restarted itself. Run
    admission already answers "which publication is Stage B executing"; asking it
    twice, differently, is how the two answers drift apart.
    """
    plan, _refusal = carry_plan_verbose(
        current,
        targets,
        now,
        run=run,
        frozen_remaining_kwh=frozen_remaining_kwh,
        executable_intents=executable_intents,
    )
    return plan


def containing_quarter_start(moment: datetime) -> datetime:
    """Return the start of the quarter containing ``moment``."""
    return moment.replace(minute=moment.minute // 15 * 15, second=0, microsecond=0)


def supersede_schedule(
    plan: AdmittedPlan, now: datetime, *, through: datetime | None = None
) -> AdmittedPlan:
    """Return ``plan`` with no executable row from the current quarter on.

    A completed publication without a target for the quarter replaces the
    governing schedule (#4400): no row, so nothing starts, and a running dispatch
    ends at row scope (``quarter_expired``), never as an abort.
    """
    cut = containing_quarter_start(now)
    rows = tuple(
        replace(row, not_executable="superseded")
        if row.start >= cut
        and (through is None or row.start < through)
        and row.executable
        else row
        for row in plan.rows
    )
    return replace(plan, rows=rows)


def publication_covers_row(targets: list[Target], row: QuarterRow) -> bool:
    """Return whether any of ``targets`` has an executable row starting with ``row``."""
    return any(
        other.executable and other.start == row.start
        for target in targets
        for other in target.quarter_schedule
    )


def supersede_dropped_rows(
    plan: AdmittedPlan,
    targets: tuple[dict[str, Any], ...] | list[dict[str, Any]],
    now: datetime,
) -> AdmittedPlan:
    """Return ``plan`` without the rows a newer publication no longer names (#4400).

    The case :func:`supersede_schedule` leaves open: a completed cycle that does
    publish, but only *other, later* rows. Without a carried run nothing adopts
    that publication, so the opened schedule would keep its own later rows and
    start one the newest plan dropped.

    Only a publication of the schedule's own intent, issued after the schedule,
    counts. While the schedule's own publication is still among ``targets`` it
    keeps its rows. A row from the current quarter on that no such publication
    names as executable is marked ``superseded``; earlier rows and rows a newer
    publication still names stay as they are.
    """
    baseline = (
        plan.target.issued_at
        if plan.target is not None and plan.target.issued_at is not None
        else plan.admitted_at
    )
    newer: list[Target] = []
    for raw in targets:
        target = parse_target(raw)
        if target is None or target.intent != plan.intent:
            continue
        if target.plan_id == plan.plan_id:
            return plan
        issued = target.issued_at
        if (
            issued is not None
            # An instant without a zone cannot be compared, so it is not newer.
            and issued.tzinfo is not None
            and baseline.tzinfo is not None
            and issued > baseline
        ):
            newer.append(target)
    if not newer:
        return plan
    cut = containing_quarter_start(now)
    rows = tuple(
        replace(row, not_executable="superseded")
        if row.start >= cut
        and row.executable
        and not publication_covers_row(newer, row)
        else row
        for row in plan.rows
    )
    return replace(plan, rows=rows)


def is_boundary_refresh(now: datetime) -> bool:
    """Return whether ``now`` is within the admission lookback of a quarter start.

    Refreshes inside this window may set the schedule of the quarter (until a row
    of it has run, see the coordinator); a refresh that arrives later does not
    change the schedule of the quarter in progress.
    """
    return (
        now - containing_quarter_start(now)
    ).total_seconds() <= PLAN_ADMISSION_LOOKBACK_SECONDS


def recovery_row_open(plan: AdmittedPlan | None, now: datetime) -> bool:
    """Return whether ``plan`` has an executable reserve-recovery charge row at ``now``.

    The exception to "the newest publication governs": a recovery charge that is
    running keeps its schedule, because the newer plan moves its own recovery row
    one quarter ahead on every cycle and would otherwise stop it (#2113, #4400).
    """
    if plan is None:
        return False
    quarter = plan.executing_quarter(now)
    return (
        quarter is not None
        and quarter.intent == EXECUTION_INTENT_GRID_CHARGE
        and quarter.purchase_reason == str(PurchaseClass.RESERVE_RECOVERY)
    )


def graft_recovery_row(plan: AdmittedPlan, row: QuarterRow) -> AdmittedPlan:
    """Return ``plan`` with ``row`` (the previous schedule's recovery row) in force.

    The AC-11 exception of #4400: the newest publication governs, except that a
    running reserve-recovery row of the previous schedule finishes its quarter. The
    row replaces the same quarter of ``plan``, or is prepended when it directly
    precedes ``plan``'s first row; otherwise ``plan`` is returned unchanged.
    """
    rows = list(plan.rows)
    for index, existing in enumerate(rows):
        if existing.start == row.start:
            rows[index] = row
            return replace(plan, rows=tuple(rows))
    if rows and rows[0].start == row.end:
        return replace(plan, rows=(row, *rows))
    return plan


def adopt_newest_publication(
    run: CarriedRun,
    targets: tuple[dict[str, Any], ...] | list[dict[str, Any]],
    now: datetime,
) -> CarriedRun:
    """Return ``run`` re-pointed at the newest publication of the same intent.

    Only on a boundary refresh (:func:`is_boundary_refresh`). The run keeps its
    ``run_id`` and ``admitted_at``; it takes the new target, so its window, energy
    figures and persisted record follow the governing schedule. Without a newer
    publication of the same intent the run is returned unchanged: a failed cycle
    or another intent does not replace the current schedule.
    """
    if not is_boundary_refresh(now):
        return run
    newest: Target | None = None
    for raw in targets:
        target = parse_target(raw)
        if (
            target is None
            or target.intent != run.intent
            or target.plan_id == run.plan_id
            or now >= target.window_end
            or (
                target.campaign_id is not None
                and run.target.campaign_id is not None
                and target.campaign_id != run.target.campaign_id
            )
        ):
            continue
        key = (target.issued_at or now, target.revision)
        if newest is None or key > (newest.issued_at or now, newest.revision):
            newest = target
    if newest is None:
        return run
    if newest.campaign_id is None and run.target.campaign_id is not None:
        # The new schedule continues the running campaign: keep its identity.
        newest = replace(newest, campaign_id=run.target.campaign_id)
    return replace(
        run,
        plan_id=newest.plan_id,
        target=newest,
        revision=run.revision + 1,
        affirmed_at=now,
        stale_after=newest.stale_after or (now + timedelta(minutes=STALE_MINUTES)),
    )


def carry_plan_verbose(
    current: AdmittedPlan | None,
    targets: tuple[dict[str, Any], ...] | list[dict[str, Any]],
    now: datetime,
    *,
    run: CarriedRun | None,
    frozen_remaining_kwh: float | None = None,
    executable_intents: frozenset[str] = frozenset({EXECUTION_INTENT_GRID_CHARGE}),
    resume_open_row: bool = False,
    boundary_refresh: bool = False,
) -> tuple[AdmittedPlan | None, str | None]:
    """Return :func:`carry_plan`'s answer **and why**, when it declined.

    ``resume_open_row`` is set only on the refresh that adopted our own run after
    a restart or reload: the row open at ``now`` is then admitted for the rest of
    its quarter (:func:`resumed_rest_of_quarter`) instead of being re-anchored to
    the next boundary.

    **The one copy of the guard order lives here, and beta.36 added the second
    return value rather than a second copy of the logic.** ``carry_plan`` returned a
    bare ``AdmittedPlan | None`` with six distinct ways of meaning ``None`` and no
    channel to say which, so ``admitted_plan: null`` was the entire published
    evidence of the 2026-08-30 and 2026-08-31 incidents -- five hours and three hours
    respectively in which the payload could not distinguish "nothing was published"
    from "a plan was admitted and then destroyed".

    The refusal is ``None`` when a plan was returned, and also when the answer is a
    legitimate *keep* of the plan already admitted: neither is a refusal.
    """
    if current is not None:
        if current.has_opened(now) and now < current.ends_at:
            if not (
                run is not None
                and run.plan_id != current.plan_id
                and run.intent in executable_intents
                and boundary_refresh
            ):
                return current, None
            # **#4400: between quarters the newest publication governs.** The
            # boundary refresh re-derives the schedule from the run, which has
            # taken the newest publication (:func:`adopt_newest_publication`), so
            # the tick and the refresh steer from one plan. Inside a quarter the
            # opened schedule stays untouched (the branch above).
        elif now >= current.ends_at:
            current = None

    if run is None:
        return current, ADMISSION_REFUSED_NO_RUN
    if run.target.intent not in executable_intents:
        return current, ADMISSION_REFUSED_INTENT_NOT_EXECUTABLE
    candidate = admit_plan(
        run.target, run=run, now=now, frozen_remaining_kwh=frozen_remaining_kwh
    )
    if candidate is None:
        return current, ADMISSION_REFUSED_NO_SCHEDULE
    if now >= candidate.ends_at:
        return current, ADMISSION_REFUSED_SPENT
    # **Opening now or next, within the refresh jitter.** A strictly-future rule can
    # never admit the row that opens *at* this refresh, which is the second half of
    # the skipped-boundary defect: the refresh lands a few seconds after the boundary
    # it is meant to open. A row that opened minutes ago is refused, because its
    # elapsed delivery was never measured.
    first_start = first_executable_start(candidate.rows)
    resumed = (
        resume_open_row
        and (now - candidate.starts_at).total_seconds()
        > PLAN_ADMISSION_LOOKBACK_SECONDS
        and resumed_rest_of_quarter(candidate, now)
    )
    if resumed:
        # After a restart over our own run: the rest of the open quarter, at the
        # row's power and with no catch-up for the unknown part before it.
        candidate = resumed
    elif (now - first_start).total_seconds() > PLAN_ADMISSION_LOOKBACK_SECONDS:
        # **Re-anchored rather than refused.** Only this one clause is turned into
        # an admission; every other refusal above and below is unchanged.
        moved = reanchored_target(run.target, now)
        shifted = (
            None
            if moved is None
            else admit_plan(
                moved, run=run, now=now, frozen_remaining_kwh=frozen_remaining_kwh
            )
        )
        if shifted is None or not any(row.executable for row in shifted.rows):
            return current, ADMISSION_REFUSED_OPENED_TOO_LONG_AGO
        candidate = replace(shifted, reanchored=True)
    if not any(row.executable for row in candidate.rows):
        # Nothing in it Stage B could arm.
        return current, ADMISSION_REFUSED_NOTHING_ARMABLE
    if current is not None and candidate.plan_id == current.plan_id:
        # The same publication, re-derived. Keep the admitted instant.
        return current, None
    return candidate, None


def admit_published_open_row(
    current: AdmittedPlan | None,
    targets: Any,
    now: datetime,
    *,
    executable_intents: frozenset[str] = frozenset({EXECUTION_INTENT_GRID_CHARGE}),
    frozen_remaining_kwh: float | None = None,
) -> AdmittedPlan | None:
    """Return a plan built from the published executable grid_charge target for now.

    P-2528 (option ``open_row_for_published_grid_charge``): after the boundary
    refresh the frozen schedule can hold no row for the running quarter although a
    newer publication describes it (Stage A's head is ``elapsed + 1`` at the
    boundary, the describing publication arrives seconds later). When the frozen
    schedule has no executable row covering ``now``, admit one plan from that single
    published target, so the tick and the refresh steer from the same authority
    (lesson 83d28dd6). ``None`` keeps ``current``: a row already covering ``now``
    stays frozen, and only an executable ``grid_charge`` target is considered.
    """
    if current is not None:
        row = current.row_covering(now)
        if row is not None and row.executable:
            return None
    best: Target | None = None
    for raw in targets or ():
        target = raw if isinstance(raw, Target) else parse_target(raw)
        if (
            target is None
            or target.intent != EXECUTION_INTENT_GRID_CHARGE
            or target.intent not in executable_intents
        ):
            continue
        covering = next(
            (r for r in target.quarter_schedule or () if r.covers(now)), None
        )
        if covering is None or not covering.executable or covering.battery_kwh <= 0.0:
            continue
        if best is None or target.revision > best.revision:
            best = target
    if best is None:
        return None
    return admit_plan(
        best, run=None, now=now, frozen_remaining_kwh=frozen_remaining_kwh
    )


def admit_campaign_boundary_open_row(
    current: AdmittedPlan | None,
    previous_ends_at: datetime | None,
    campaign_end_at: datetime | None,
    lp_row: Any,
    targets: Any,
    now: datetime,
    *,
    executable_intents: frozenset[str] = frozenset({EXECUTION_INTENT_GRID_CHARGE}),
    frozen_remaining_kwh: float | None = None,
    max_gap_s: float = 75.0,
) -> AdmittedPlan | None:
    """Return one open grid_charge plan for a quarter a campaign just handed over.

    Option ``open_row_after_campaign_boundary``: a campaign that ended on this
    quarter boundary leaves the frozen schedule without a row for the running
    quarter, and the publication that describes it may not exist yet (Stage A's
    horizon starts one step ahead). Guards, all required:

    * the campaign ended within ``max_gap_s`` after this quarter's start;
    * the previous schedule (when there was one) ended exactly at this quarter's
      start;
    * no executable row of ``current`` covers ``now``.

    The source is the published executable grid_charge target when there is one,
    else ``lp_row`` (an LP plan row with a positive charge covering ``now``).
    ``None`` refuses. The SoC headroom check stays with the start path.
    """
    quarter_start = containing_quarter_start(now)
    if campaign_end_at is None:
        return None
    if not 0.0 <= (campaign_end_at - quarter_start).total_seconds() <= max_gap_s:
        return None
    if previous_ends_at is not None and previous_ends_at != quarter_start:
        return None
    if current is not None:
        covering_row = current.row_covering(now)
        if covering_row is not None and covering_row.executable:
            return None
    if EXECUTION_INTENT_GRID_CHARGE not in executable_intents:
        return None
    published = admit_published_open_row(
        None,
        targets,
        now,
        executable_intents=executable_intents,
        frozen_remaining_kwh=frozen_remaining_kwh,
    )
    if published is not None:
        return published
    if (
        lp_row is None
        or lp_row.action != ACTION_CHARGE
        or lp_row.not_executable is not None
        or not lp_row.start <= now < lp_row.end
        or lp_row.battery_kwh <= 0.0
    ):
        return None
    row = QuarterRow(
        start=lp_row.start,
        end=lp_row.end,
        battery_kwh=lp_row.battery_kwh,
        grid_authorised_kwh=lp_row.grid_authorised_kwh,
        grid_export_target_kwh=lp_row.grid_export_target_kwh,
        grid_export_caused_kwh=lp_row.grid_export_caused_kwh,
        desired_grid_kw=lp_row.desired_grid_kw,
    )
    plan_id = f"lp-boundary-{lp_row.start.isoformat()}"
    target = Target(
        plan_id=plan_id,
        revision=0,
        intent=EXECUTION_INTENT_GRID_CHARGE,
        purpose=EXECUTION_INTENT_GRID_CHARGE,
        compelled_kwh=None,
        window_start=row.start,
        window_end=row.end,
        issued_at=now,
        stale_after=None,
        battery_target_kwh=row.battery_kwh,
        grid_target_kwh=None,
        average_power_kw=row.desired_grid_kw,
        first_power_kw=row.desired_grid_kw,
        reserve_floor_kwh=0.0,
        desired_grid_kw=row.desired_grid_kw,
        quarter_schedule=(row,),
        # A charge row needs a purchase class to start; the LP marks a row that
        # restores the reserve, every other planned grid charge is a trade.
        purchase_reason=str(
            PurchaseClass.RESERVE_RECOVERY
            if getattr(lp_row, "recovery", False)
            else PurchaseClass.FINANCIAL
        ),
    )
    return admit_plan(
        target, run=None, now=now, frozen_remaining_kwh=frozen_remaining_kwh
    )


def admit_quarter(
    row: QuarterRow,
    *,
    intent: str,
    run_id: str,
    plan_id: str,
    revision: int,
    now: datetime,
    frozen_remaining_kwh: float | None,
    campaign_id: str | None = None,
    purchase_reason: str | None = None,
) -> CarriedQuarter:
    """Return the envelope for one published quarter row."""
    return CarriedQuarter(
        quarter_start=row.start,
        quarter_end=row.end,
        intent=intent,
        battery_target_kwh=row.battery_kwh,
        grid_authorised_kwh=row.grid_authorised_kwh,
        grid_export_target_kwh=row.grid_export_target_kwh,
        initial_desired_grid_kw=row.desired_grid_kw,
        run_id=run_id,
        plan_id=plan_id,
        revision=revision,
        admitted_at=now,
        frozen_remaining_at_admission_kwh=frozen_remaining_kwh,
        campaign_id=campaign_id,
        retention_authorised=row.retention_authorised,
        retention_gate=row.retention_gate,
        retention_until_dc_kwh=row.retention_until_dc_kwh,
        purchase_reason=purchase_reason,
    )


def next_quarter_row(target: Target, now: datetime) -> QuarterRow | None:
    """Return the row for the quarter that opens **next**, or ``None``.

    Admission happens one refresh ahead, exactly as runs are admitted and for the
    same reason: a quarter can only be executed from its first instant if it was
    accepted before that instant arrived. Looking for a row that *contains* now
    would reproduce the beta.26 fault, because Stage A's horizon never contains the
    current quarter.
    """
    # **A minimum over a time, not a sort.** Taking ``[0]`` would trust the
    # order the publication arrived in; taking the minimum does not, and it keeps
    # this module free of any ordering operation -- which is the structural way
    # this project says Stage B never ranks windows by worth.
    upcoming = [row for row in target.quarter_schedule if row.start > now]
    if not upcoming:
        return None
    return min(upcoming, key=lambda row: row.start)


def carry_quarter(
    current: CarriedQuarter | None,
    targets: tuple[dict[str, Any], ...] | list[dict[str, Any]],
    now: datetime,
    *,
    run: CarriedRun | None,
    frozen_remaining_kwh: float | None = None,
    executable_intents: frozenset[str] = frozenset({EXECUTION_INTENT_GRID_CHARGE}),
) -> CarriedQuarter | None:
    """Return the admitted quarter after this refresh. Pure, and priority-ordered.

    **An open quarter is returned unchanged.** Not re-derived, not re-priced, not
    compared against the horizon -- because the horizon cannot describe it. That is
    the whole of the beta.27 authority rule, and it is one branch.

    A finished quarter is dropped; the caller records its shortfall. A new quarter
    is admitted only from a publication that describes the quarter opening next, and
    only for an intent this release executes.
    """
    if current is not None and current.open_at(now):
        return current

    for raw in targets:
        target = parse_target(raw)
        if target is None or target.intent not in executable_intents:
            continue
        row = next_quarter_row(target, now)
        if row is None:
            continue
        if row.battery_kwh <= 0.0 and row.grid_export_target_kwh <= 0.0:
            # Nothing to execute in that quarter; admitting it would arm a
            # dispatch with no target and immediately stop it.
            continue
        return admit_quarter(
            row,
            intent=target.intent,
            run_id=run.run_id if run is not None else target.plan_id,
            plan_id=target.plan_id,
            revision=target.revision,
            now=now,
            frozen_remaining_kwh=frozen_remaining_kwh,
            campaign_id=target.campaign_id,
            purchase_reason=target.purchase_reason,
        )
    return None


def _next_quarter_boundary(now: datetime) -> datetime:
    """Return the first quarter boundary strictly after ``now``."""
    floor = now.replace(minute=now.minute - now.minute % 15, second=0, microsecond=0)
    return floor + timedelta(minutes=15)


def _hold_row(start: datetime, end: datetime) -> QuarterRow:
    """Return an explicit hold row: no energy and no charge or export to execute."""
    return QuarterRow(
        start=start,
        end=end,
        battery_kwh=0.0,
        grid_authorised_kwh=0.0,
        grid_export_target_kwh=0.0,
        grid_export_caused_kwh=0.0,
        desired_grid_kw=0.0,
        not_executable=NO_CHARGE,
    )


def splice_plan(
    carried: AdmittedPlan,
    published: AdmittedPlan | tuple[QuarterRow, ...] | list[QuarterRow],
    now: datetime,
) -> AdmittedPlan:
    """Return ``carried`` with every row from the next quarter boundary replaced.

    Pure; its one caller is ``splice_affirmed_plan``, behind the option
    ``execution_single_authority`` (default on per D-0513). The past and the
    currently open quarter (every carried row starting before the next boundary)
    stay frozen. Each later
    row comes from ``published``, whatever its plan id. ``run_id``, ``plan_id`` and
    ``admitted_at`` (so the admission key) are kept. A published row marked
    ``lp_other_intent`` and every quarter the publication does not cover before its
    last row becomes an explicit hold row. The plan end follows from the spliced
    rows. An empty publication, or one that ends before the boundary, leaves the
    carried plan unchanged.
    """
    rows = published.rows if isinstance(published, AdmittedPlan) else published
    boundary = _next_quarter_boundary(now)
    later = sorted((r for r in rows if r.start >= boundary), key=lambda r: r.start)
    if not later:
        return carried
    frozen = tuple(r for r in carried.rows if r.start < boundary)
    spliced: list[QuarterRow] = []
    cursor = boundary
    for row in later:
        if row.start < cursor:
            continue
        if row.start > cursor:
            spliced.append(_hold_row(cursor, row.start))
        if row.not_executable == OTHER_INTENT:
            row = _hold_row(row.start, row.end)
        spliced.append(row)
        cursor = row.end
    return replace(carried, rows=frozen + tuple(spliced))


#: Refusal reasons of :func:`refresh_open_row` (option ``execution_open_row_refresh``).
OPEN_ROW_POWER_WRITTEN = "power_written"
OPEN_ROW_NONE = "no_open_row"
OPEN_ROW_NO_LP_ROW = "no_lp_row"
OPEN_ROW_NOT_EXECUTABLE = "not_executable"
OPEN_ROW_INTENT_MISMATCH = "intent_mismatch"
OPEN_ROW_NOT_BETTER = "not_better"
OPEN_ROW_DECISION_HOLD = "quarter_decision_hold"
#: Option ``export_running_quarter_row`` only refreshes an open row with an export row.
OPEN_ROW_NOT_EXPORT = "not_export_row"


def refresh_open_row(
    plan: AdmittedPlan,
    lp_row: QuarterRow | None,
    now: datetime,
    *,
    power_written: bool,
    lp_intent: str | None = None,
    decision_hold: bool = False,
) -> tuple[AdmittedPlan, str | None]:
    """Return ``plan`` with its open quarter's row replaced by the LP view's row.

    Pure; used only behind the options ``execution_open_row_refresh`` and
    ``execution_single_authority``. Only the row covering ``now`` changes:
    ``run_id``, ``plan_id``, ``admitted_at`` (so the admission key) and every other
    row stay. Returns ``(plan, None)`` on a takeover, else ``(plan, reason)`` with
    the first refusal that applies: ``power_written`` (a dispatch wrote power in
    this quarter, so it is never touched), ``no_open_row``, ``no_lp_row``,
    ``not_executable`` (the LP row cannot be armed), ``intent_mismatch`` (the LP
    row's intent is not the plan's), ``quarter_decision_hold`` (the live decision
    is a hold) and ``not_better`` (the LP row's energy is not larger than the
    frozen row's, which also makes a second call a no-op).
    """
    if power_written:
        return plan, OPEN_ROW_POWER_WRITTEN
    open_row = plan.row_covering(now)
    if open_row is None:
        return plan, OPEN_ROW_NONE
    if lp_row is None or not lp_row.covers(now):
        return plan, OPEN_ROW_NO_LP_ROW
    if not lp_row.executable:
        return plan, OPEN_ROW_NOT_EXECUTABLE
    if lp_intent != plan.intent:
        return plan, OPEN_ROW_INTENT_MISMATCH
    if decision_hold:
        return plan, OPEN_ROW_DECISION_HOLD
    if lp_row.battery_kwh <= open_row.battery_kwh:
        return plan, OPEN_ROW_NOT_BETTER
    rows = tuple(lp_row if r is open_row else r for r in plan.rows)
    return replace(plan, rows=rows), None


def cross_intent_takeover_plan_id(
    plan: AdmittedPlan,
    run: CarriedRun,
    targets: tuple[dict[str, Any], ...] | list[dict[str, Any]],
    now: datetime,
    *,
    executable_intents: frozenset[str],
    dispatch_idle: bool,
) -> str | None:
    """Return the plan id of a newest publication that takes over a carried run.

    Used only behind ``execution_single_authority``, on a boundary refresh after a
    completed LP cycle (the caller checks those). The carried run keeps its rows,
    so a row of another intent stays ``lp_other_intent`` in it, although the newest
    publication authorises that quarter (28-12: frozen ``net_export``, then a newer
    ``grid_charge`` for the night). The newest publication takes over only when all
    of these hold: no dispatch is active (``dispatch_idle``); the plan has no open
    executable row now; the publication has an executable charge row that starts
    within ``ACTIONABLE_LEAD_MINUTES`` (or covers ``now``); and the plan has no
    executable row in that same quarter. Returns ``None`` otherwise.
    """
    if not dispatch_idle:
        return None
    open_row = plan.row_covering(now)
    if open_row is not None and open_row.executable:
        return None
    best: Target | None = None
    for raw in targets:
        target = parse_target(raw)
        if (
            target is None
            or target.intent == run.intent
            or target.intent not in executable_intents
            or target.plan_id == run.plan_id
            or now >= target.window_end
        ):
            continue
        for row in target.quarter_schedule:
            if (
                not row.executable
                or row.battery_kwh <= 0.0
                or row.end <= now
                or (row.start - now).total_seconds() / 60.0 > ACTIONABLE_LEAD_MINUTES
            ):
                continue
            own = plan.row_covering(max(row.start, now))
            if own is not None and own.executable:
                continue
            if best is None or target.revision > best.revision:
                best = target
            break
    return None if best is None else best.plan_id


def splice_affirmed_plan(
    plan: AdmittedPlan, published: Target, now: datetime
) -> tuple[AdmittedPlan, bool]:
    """Return ``plan`` with the rows of an affirming publication spliced in.

    Used only behind ``execution_single_authority``. A thin guard around
    :func:`splice_plan`: the publication must carry a schedule, share the plan's
    intent (so the row semantics the plan executes stay valid) and be a different
    publication from the one the plan was admitted from. ``run_id``, ``plan_id``,
    ``admitted_at`` and the accepted figures stay those of ``plan``; rows before
    the next quarter boundary, the open quarter included, are never touched.

    The boolean says whether any row changed.
    """
    if not published.quarter_schedule or published.intent != plan.intent:
        return plan, False
    if published.plan_id == plan.plan_id and published.revision == plan.revision:
        return plan, False
    spliced = splice_plan(plan, published.quarter_schedule, now)
    return spliced, spliced.rows != plan.rows


@dataclass(frozen=True, slots=True)
class Target:
    """One Stage-A execution target, parsed and nothing more.

    A thin reading of the published dict. Every economic quantity arrives here as
    data and leaves unchanged: this class has no method that computes a value, a
    price or a preference, and it must not acquire one.
    """

    plan_id: str
    revision: int
    intent: str
    purpose: str
    #: How much of ``battery_target_kwh`` physical reachability compelled. beta.54.
    #:
    #: Safety plus coverage energy, which the planner attributes separately from the
    #: discretionary remainder. ``None`` on a pre-beta.54 record and wherever the
    #: attribution could not be formed -- and ``None`` grants no compulsory
    #: authority, so an absent figure can only ever under-buy.
    compelled_kwh: float | None
    window_start: datetime
    window_end: datetime
    issued_at: datetime | None
    stale_after: datetime | None
    battery_target_kwh: float
    grid_target_kwh: float | None
    average_power_kw: float
    first_power_kw: float
    reserve_floor_kwh: float
    #: The signed grid target for the current quarter, in kW. ``> 0`` intended net
    #: import, ``< 0`` intended net export.
    #:
    #: **The beta.25 contract, and deliberately not merged with**
    #: :attr:`grid_target_kwh`. That field is an export *energy*, published only
    #: for a net-export intent so a consumer cannot mistake one boundary for the
    #: other by reading whichever is non-zero. This one is a *rate*, published for
    #: any intent, and the two are never defaulted from each other.
    #:
    #: ``None`` means Stage A published no meter target, and Stage B must then
    #: physically control nothing rather than assume zero.
    desired_grid_kw: float | None = None
    #: The charge-window balance. Absent for anything but a charge.
    expected_pv_production_kwh: float | None = None
    expected_house_load_kwh: float | None = None
    expected_pv_to_battery_kwh: float | None = None
    expected_grid_to_battery_kwh: float | None = None
    charge_source: str | None = None
    #: The headroom constraint. ``None`` means **unconstrained**, never zero.
    required_headroom_kwh: float | None = None
    max_end_energy_kwh: float | None = None
    headroom_until: datetime | None = None
    #: The published purchase class when it names a reason to buy
    #: (``financial`` or ``reserve_recovery_buy``), else ``None``.
    purchase_reason: str | None = None
    #: Why the three figures above read as they do. **beta.56.** They are null
    #: together or populated together, so a null triple was one silence over three
    #: facts -- no ceiling known, the plan absorbs nothing later, or the plan does
    #: cap this run -- and only the last is not a refusal. Carried through Stage B
    #: rather than dropped at the boundary, because the report that publishes the
    #: triple is exactly where a reader meets the silence.
    headroom_reason: str | None = None
    #: The per-quarter execution rows Stage A already solved, in order.
    #:
    #: **Empty is a valid answer** and must degrade to run-level behaviour rather
    #: than fail: a record persisted before beta.27 carries no schedule, and a
    #: publication that could not be parsed must not take the control layer down.
    quarter_schedule: tuple[QuarterRow, ...] = ()
    #: Which economic campaign this target belongs to, when the publisher could
    #: say. **Optional with a ``None`` default**, the beta.27 ``quarter_schedule``
    #: precedent: a beta.31 record carries none, and absent must degrade to
    #: run-level behaviour rather than fail. Stage B never reads it -- it exists so
    #: one lifecycle can span the several windows Stage B necessarily sees as
    #: separate.
    campaign_id: str | None = None
    #: The instant Stage A means this campaign to finish, frozen at admission.
    #:
    #: **beta.36 gives this field its first consumer.** It has been published since
    #: beta.32 (``economic.execution_target``) and read by nothing, so the
    #: coordinator had no way to know a campaign extended past the rows of the one
    #: admitted plan in front of it -- and closed a thirty-three-row campaign after
    #: three. The observed high-water mark it used instead only ever moves
    #: *backwards* relative to the truth, because it is built from rows already seen.
    #:
    #: **Safe to freeze, for a non-obvious reason:** ``campaign_identity`` is a
    #: digest *of this instant*, so a campaign whose end moves is a campaign whose
    #: id changes -- a different campaign. For as long as one id is in force this
    #: value cannot legitimately change.
    #:
    #: ``None`` on any record written before beta.36, and absent degrades to the
    #: other two finality signals rather than failing.
    campaign_end: datetime | None = None

    @property
    def constrained(self) -> bool:
        """Return whether Stage A published a headroom cap for this run."""
        return self.max_end_energy_kwh is not None

    def covers(self, moment: datetime) -> bool:
        """Return whether ``moment`` falls strictly inside the window.

        End exclusive. Used where the question really is containment; selection
        uses :meth:`actionable_at`, which is a different and looser question.
        """
        return self.window_start <= moment < self.window_end

    def actionable_at(
        self, moment: datetime, lead_minutes: float = ACTIONABLE_LEAD_MINUTES
    ) -> bool:
        """Return whether this run is the one to be *preparing* for at ``moment``.

        **Selection only.** The window has not ended, and it starts now or within
        one planning interval. The lead is what makes selection work at all -- the
        economic horizon begins at the *next* boundary, so a run planned at 09:00
        opens at 09:15 and strict containment would select nothing, ever.

        It emphatically does **not** authorise activation. On this hardware arming
        *is* delivering -- measured -- so beta.19 reaching a live power request
        fifteen minutes early would have begun charging before the window. See
        :meth:`activatable_at`.
        """
        if moment >= self.window_end:
            return False
        ahead = (self.window_start - moment).total_seconds() / 60.0
        return ahead <= lead_minutes

    def activatable_at(self, moment: datetime) -> bool:
        """Return whether the window is actually open at ``moment``.

        The whole of the timing fix. Strict containment, no lead, no tolerance: a
        refresh landing a few seconds after the boundary starts a few seconds
        late, which is correct and unavoidable, while a refresh a minute before it
        starts nothing at all.
        """
        return self.covers(moment)

    def stale_at(self, moment: datetime) -> bool:
        """Return whether this target is too old to be believed.

        Against ``stale_after``, which is anchored to the issue instant. Anchoring
        it to the window -- as beta.18 did -- measured the wrong thing entirely: a
        run eighteen hours out carried a deadline eighteen and a half hours out, so
        nothing was ever stale until long after it mattered.
        """
        return self.stale_after is not None and moment >= self.stale_after


#: The only classes that justify buying from the grid.
PURCHASE_REASONS: Final = (
    str(PurchaseClass.FINANCIAL),
    str(PurchaseClass.RESERVE_RECOVERY),
)


def _purchase_reason(value: Any) -> str | None:
    """Return ``value`` when it names a reason to buy, else ``None``."""
    return value if isinstance(value, str) and value in PURCHASE_REASONS else None


def parse_target(raw: dict[str, Any]) -> Target | None:
    """Return a :class:`Target` from a published dict, or ``None`` if unusable.

    Total and forgiving of absence, strict about nonsense. A field that cannot be
    read is absent, and absent is never silently zero -- the headroom constraint
    especially, where zero would forbid the pack from filling at all.
    """
    plan_id = raw.get("plan_id")
    intent = raw.get("intent")
    opens = instant_of(raw.get("window_start"))
    closes = instant_of(raw.get("window_end"))
    battery = _finite(raw.get("battery_target_kwh"))
    if not isinstance(plan_id, str) or not isinstance(intent, str):
        return None
    if opens is None or closes is None or battery is None:
        return None
    revision = raw.get("revision")
    mean_kw = _finite(raw.get("average_power_kw"))
    if mean_kw is None:
        mean_kw = _finite(raw.get("initial_average_power_kw")) or 0.0
    first_kw = _finite(raw.get("first_power_kw"))
    return Target(
        plan_id=plan_id,
        revision=int(revision) if isinstance(revision, int) else 1,
        intent=intent,
        purpose=str(raw.get("purpose") or intent),
        compelled_kwh=_finite(raw.get("compelled_kwh")),
        window_start=opens,
        window_end=closes,
        issued_at=instant_of(raw.get("issued_at")),
        stale_after=instant_of(raw.get("stale_after")),
        battery_target_kwh=max(0.0, battery),
        grid_target_kwh=_finite(raw.get("grid_target_kwh")),
        quarter_schedule=_quarter_rows(raw.get("quarter_schedule")),
        desired_grid_kw=_finite(raw.get("desired_grid_kw")),
        average_power_kw=mean_kw,
        # Falls back to the mean rather than to zero: a controller with no first
        # figure should start at the run's average, not refuse to start.
        first_power_kw=mean_kw if first_kw is None else first_kw,
        reserve_floor_kwh=_finite(raw.get("reserve_floor_kwh")) or 0.0,
        expected_pv_production_kwh=_finite(raw.get("expected_pv_production_kwh")),
        expected_house_load_kwh=_finite(raw.get("expected_house_load_kwh")),
        expected_pv_to_battery_kwh=_finite(raw.get("expected_pv_to_battery_kwh")),
        expected_grid_to_battery_kwh=_finite(raw.get("expected_grid_to_battery_kwh")),
        charge_source=(
            raw.get("charge_source")
            if isinstance(raw.get("charge_source"), str)
            else None
        ),
        required_headroom_kwh=_finite(raw.get("required_headroom_kwh")),
        purchase_reason=_purchase_reason(raw.get("purchase_class")),
        max_end_energy_kwh=_finite(raw.get("max_end_energy_kwh")),
        headroom_until=instant_of(raw.get("headroom_until")),
        headroom_reason=(
            raw.get("headroom_reason")
            if isinstance(raw.get("headroom_reason"), str)
            else None
        ),
        campaign_id=(
            raw.get("campaign_id") if isinstance(raw.get("campaign_id"), str) else None
        ),
        campaign_end=instant_of(raw.get("campaign_end")),
    )


def target_by_plan_id(
    targets: tuple[dict[str, Any], ...] | list[dict[str, Any]], plan_id: str
) -> Target | None:
    """Return the published target for ``plan_id``, whatever its window says.

    Needed for exactly one thing: a run whose window has closed. ``actionable_target``
    filters on the window containing *now*, so once it closes the run vanishes from
    that view -- and an owned dispatch would then stop for "the plan was withdrawn"
    when in fact its time simply ran out. The two are different events and only one
    of them carries a shortfall worth reporting.
    """
    for raw in targets:
        if raw.get("plan_id") != plan_id:
            continue
        return parse_target(raw)
    return None


def actionable_target(
    targets: tuple[dict[str, Any], ...] | list[dict[str, Any]], now: datetime
) -> Target | None:
    """Return the one target that is executable right now, or ``None``.

    The window containing ``now``, and nothing else. Not the most valuable, not the
    nearest, not the largest -- Stage B does not rank targets, because ranking them
    is choosing between economic options and that is not its job. If two are both
    actionable the earlier window wins, and its later revision -- a tie-break on
    time and freshness, never on worth.
    """
    best: Target | None = None
    for raw in targets:
        target = parse_target(raw)
        if target is None or not target.actionable_at(now):
            continue
        if target.intent == EXECUTION_INTENT_HOLD:
            continue
        if best is None or (target.window_start, target.revision) > (
            best.window_start,
            best.revision,
        ):
            best = target
    return best


# ===========================================================================
# Carry-forward: keeping one accepted run across a rolling horizon
# ===========================================================================


def mint_run_id(intent: str, window_start: datetime, admitted_at: datetime) -> str:
    """Return a stable identity for one accepted execution run.

    Minted by Stage B, because Stage A has nothing stable to offer. Its
    ``plan_id`` is ``sha256(intent | window_start)`` and ``window_start`` advances
    every refresh as the horizon truncates from the front -- so a publication
    identity is a statement about the clock, not about the run.

    Same shape as ``_execution_plan_id``: deterministic, reproducible in a test,
    no random source. Over the *admitted* window start, which never moves, so the
    identity holds for the life of the run.
    """
    digest = hashlib.sha256(
        f"{intent}|{window_start.isoformat()}|{admitted_at.isoformat()}".encode()
    ).hexdigest()
    return digest[:RUN_ID_CHARS]


@dataclass(frozen=True, slots=True)
class CarriedRun:
    """One Stage-A target Stage B has accepted and is carrying forward.

    **Why this exists.** Every refresh rebuilds the horizon from the next interval
    boundary, so a freshly published target always opens fifteen minutes from now.
    Strict activation -- which the hardware requires, because arming delivers
    energy immediately -- can therefore never be satisfied by a *fresh*
    publication. The target whose window opens is the one accepted a refresh
    earlier. Carrying it is execution continuity, not a new decision.

    **The admitted target is immutable.** Its window never moves: that is
    precisely what makes activation reachable, because the accepted 10:30 start
    becomes past at the 10:30 refresh while the fresh 10:45 publication does not
    overwrite it. Its energy figures are immutable too, and for a subtler reason:
    a publication's ``battery_target_kwh`` shrinks as the horizon eats the run, so
    adopting the fresh figure *and* subtracting measured progress would count the
    same delivered kilowatt-hours twice.
    """

    run_id: str
    #: The publication that was admitted. Kept for traceability only -- it is
    #: stale by one refresh from the moment it is stored, by design.
    plan_id: str
    target: Target
    revision: int
    admitted_at: datetime
    affirmed_at: datetime
    #: Re-anchored on every affirmation, because an affirming publication is
    #: Stage A restating the intent.
    stale_after: datetime

    @property
    def admission_key(self) -> str:
        """Return this admission's immutable identity. See :func:`admission_key_of`.

        The run and the plan admitted from it answer the **same** key, which is what
        lets the run layer and the plan layer agree about which physical attempt is
        dead -- the disagreement that let a torn-down campaign be minted afresh every
        refresh while its plan was destroyed every refresh.
        """
        return admission_key_of(self.plan_id, self.admitted_at)

    @property
    def intent(self) -> str:
        """Return the accepted intent."""
        return self.target.intent

    @property
    def window_start(self) -> datetime:
        """Return the accepted window start. Never moves."""
        return self.target.window_start

    @property
    def window_end(self) -> datetime:
        """Return the accepted window end."""
        return self.target.window_end

    def actionable_at(self, moment: datetime) -> bool:
        """Return whether the accepted window is open at ``moment``."""
        return self.target.activatable_at(moment)

    def stale_at(self, moment: datetime) -> bool:
        """Return whether this run has outlived its last affirmation."""
        return moment >= self.stale_after

    def as_dict(self) -> dict[str, Any]:
        """Return the persistable form. Only what re-execution would need."""
        return {
            "run_id": self.run_id,
            "plan_id": self.plan_id,
            "revision": self.revision,
            "admitted_at": self.admitted_at.isoformat(),
            "affirmed_at": self.affirmed_at.isoformat(),
            "stale_after": self.stale_after.isoformat(),
            "intent": self.target.intent,
            "purpose": self.target.purpose,
            "window_start": self.target.window_start.isoformat(),
            "window_end": self.target.window_end.isoformat(),
            "battery_target_kwh": self.target.battery_target_kwh,
            "expected_grid_to_battery_kwh": self.target.expected_grid_to_battery_kwh,
            "expected_pv_to_battery_kwh": self.target.expected_pv_to_battery_kwh,
            "required_headroom_kwh": self.target.required_headroom_kwh,
            "max_end_energy_kwh": self.target.max_end_energy_kwh,
            "reserve_floor_kwh": self.target.reserve_floor_kwh,
        }


@dataclass(frozen=True, slots=True)
class ForwardAuthorisation:
    """The second authorisation cap: energy allowed from a boundary onward.

    **Why a second cap rather than a smaller first one.** A fresh publication
    reports remaining energy from the *next interval boundary*, while the frozen
    remainder is measured from the *admitted window start*. Both are "remaining",
    from origins up to fifteen minutes apart -- so taking one ``min`` across them
    ratchets a healthy run down by an interval every refresh. A steady 6.0 kWh run
    over 10:00-11:00 reads ``min(6.0, 4.5)`` then ``min(4.5, 3.0)`` and delivers
    about 4.5 of the 6.0 the plan actually wanted.

    So each cap is enforced over **its own domain with its own accumulator**, and
    no origin is ever reconciled arithmetically. No in-flight estimate is needed
    either, which is the other thing that would have had to be guessed.
    """

    #: What the latest affirming publication says is still wanted, from
    #: :attr:`forward_from` onward.
    authorised_kwh: float
    #: The boundary the allowance starts at -- the fresh publication window start.
    forward_from: datetime
    #: Measured battery delivery since that boundary, in the same domain as
    #: :attr:`authorised_kwh`.
    #:
    #: **Fed from the recorded rows since beta.58.** It was constructed ``0.0`` and
    #: never written, so ``forward_left`` was always the whole allowance and this
    #: cap could not bind however long a boundary went unrenewed -- a reduction
    #: instrument that could not reduce. Larger delivery can only shrink
    #: ``forward_left``, so feeding it is reduction-only by construction.
    delivered_since_kwh: float = 0.0

    def as_dict(self) -> dict[str, Any]:
        """Return the bounded diagnostics form."""
        return {
            "forward_authorised_kwh": round(self.authorised_kwh, 3),
            "forward_from": self.forward_from.isoformat(),
            "delivered_since_forward_kwh": round(self.delivered_since_kwh, 3),
        }


def forward_authorisation(
    published: Target, *, delivered_since_kwh: float = 0.0
) -> ForwardAuthorisation:
    """Return the forward cap an affirming publication sets.

    Read straight off the fresh publication, with no comparison to the frozen
    figure and no reconciliation: the cap is "this much, from there", which is
    exactly what the publication says.

    **The accumulator resets, and that is what stops the ratchet.** Every
    affirmation replaces the cap with a new allowance and a new boundary, so
    delivery is measured from *that* boundary rather than accumulated across
    boundaries. A healthy run is therefore never trimmed: while its boundary is
    still in the future the cap is inactive, and by the time it passes a fresh
    affirmation has moved it on again.

    The cap bites in exactly the case it exists for -- a publication that wants
    materially **less** than the frozen figure -- and in the case where refreshes
    have stopped arriving and the boundary has gone by unrenewed.
    """
    return ForwardAuthorisation(
        authorised_kwh=max(0.0, published.battery_target_kwh),
        forward_from=published.window_start,
        delivered_since_kwh=max(0.0, delivered_since_kwh),
    )


def remaining_authorised_kwh(
    *,
    now: datetime,
    frozen_remaining_kwh: float,
    forward: ForwardAuthorisation | None,
) -> tuple[float, str]:
    """Return how much energy may still be delivered, and which cap binds.

    **Strictly subtractive, and that is the invariant.** The result is never
    greater than ``frozen_remaining_kwh``, so a fresh publication can reduce an
    admitted run or leave it alone and can **never** expand it. Stage A wanting
    *more* energy has to go through normal fresh admission; carry-forward is not a
    path for growth.

    Before :attr:`ForwardAuthorisation.forward_from` only the frozen cap applies,
    and that is deliberate rather than a gap. The interval in flight is the one
    Stage A authorised *for now*, under the economics that held when it began --
    obsolescence starts at the boundary, which is exactly where the forward cap
    starts. Cutting the elapsing interval too would mean Stage B overriding an
    authorisation Stage A issued for an interval it had already solved.
    """
    frozen = max(0.0, frozen_remaining_kwh)
    if forward is None or now < forward.forward_from:
        return frozen, CAP_FROZEN
    # Past the boundary both figures are "remaining from now", so comparing them
    # is like with like and no origin is being mixed.
    forward_left = max(0.0, forward.authorised_kwh - forward.delivered_since_kwh)
    if forward_left < frozen:
        return forward_left, CAP_FORWARD
    return frozen, CAP_FROZEN


def affirms(carried: CarriedRun, published: Target) -> bool:
    """Return whether ``published`` re-affirms the carried run.

    **Same intent, and windows that overlap.** Rolling movement always overlaps:
    the new start is one interval later, deep inside the accepted window. A
    campaign that has genuinely moved elsewhere -- Stage A now wants to charge
    tonight -- starts after the accepted window ends, and does not.

    Purely temporal. No prices, no ranking, no judgement about which target is
    better. Stage B is only preserving the continuity of something Stage A chose.

    **This is an inference, not a cancellation signal**, and the contract cannot
    do better: a withdrawn run and a rolled-forward run are both simply absent
    from the next publication. Overlap is a good proxy and is deliberately not
    described as more than that.

    Overlap rather than a tighter key on ``window_end``, which for a
    price-driven campaign is genuinely stable. A reserve-driven safety buy is
    anchored to the head instead, so its end advances with its start -- and a
    tighter key would mint a new identity every refresh for exactly those runs,
    resetting their progress. The looser test is the one that preserves
    continuity.
    """
    if published.intent != carried.intent:
        return False
    if run_opened_too_long_ago(carried):
        # Its old window can never be admitted as it stands, so it is not kept
        # alive on that window: the next publication replaces it.
        return False
    return published.window_start <= carried.window_end


def action_for_intent(intent: str | None) -> str | None:
    """Return the battery action an intent becomes, or ``None`` if it has none.

    **Read at arm time, so a reset needs no inference at all.** The stop path has no
    command to look at -- that is what made the reset plan a marker release and
    nothing else -- so what it stops has to come from a record of what was armed.
    Deriving the action once, here, and persisting it means the reset reads a fact
    rather than reconstructing one.

    ``None`` for anything unmapped, and the caller must fail closed. ``serve_load``
    keeps the Phase-3 reserve-guard behaviour and is not something Alpha EMS can
    own -- or stop. ``net_export`` maps to the discharge action, which
    ``decide_export`` executes in Dispatch mode 2 with a positive power.
    """
    if not isinstance(intent, str):
        return None
    return EXECUTION_INTENT_ACTIONS.get(intent)


def target_as_published(target: Target) -> dict[str, Any]:
    """Return ``target`` in the shape Stage A published it, exactly.

    **A round trip, not a summary**, and it exists so a restart can reconstruct the
    run a live dispatch belongs to. ``parse_target(target_as_published(t))`` is
    ``t`` -- asserted rather than described, because a serialiser that quietly
    dropped the headroom cap would restore a run allowed to charge past a ceiling
    the user chose.

    Instants go out as ISO-8601 strings, which is what the persisted document holds
    and what ``parse_target`` reads back.
    """

    def moment(value: datetime | None) -> str | None:
        return None if value is None else value.isoformat()

    return {
        "plan_id": target.plan_id,
        "revision": target.revision,
        "intent": target.intent,
        "purpose": target.purpose,
        # **Round-tripped, so a restart cannot quietly revoke it. beta.54.** The
        # claim exists to preserve a row's frozen authority across a process
        # boundary, and the compulsory share is exactly that kind of authority.
        # Omitting it would degrade safely -- absent grants nothing -- but it would
        # silently return a compelled row to the forecast bound it was released
        # from, for as long as that row stayed open.
        "compelled_kwh": target.compelled_kwh,
        "window_start": moment(target.window_start),
        "window_end": moment(target.window_end),
        "issued_at": moment(target.issued_at),
        "stale_after": moment(target.stale_after),
        "battery_target_kwh": target.battery_target_kwh,
        "grid_target_kwh": target.grid_target_kwh,
        "quarter_schedule": [row.as_dict() for row in target.quarter_schedule],
        "desired_grid_kw": target.desired_grid_kw,
        "average_power_kw": target.average_power_kw,
        "first_power_kw": target.first_power_kw,
        "reserve_floor_kwh": target.reserve_floor_kwh,
        "expected_pv_production_kwh": target.expected_pv_production_kwh,
        "expected_house_load_kwh": target.expected_house_load_kwh,
        "expected_pv_to_battery_kwh": target.expected_pv_to_battery_kwh,
        "expected_grid_to_battery_kwh": target.expected_grid_to_battery_kwh,
        "charge_source": target.charge_source,
        "required_headroom_kwh": target.required_headroom_kwh,
        "purchase_class": target.purchase_reason,
        "max_end_energy_kwh": target.max_end_energy_kwh,
        "headroom_until": moment(target.headroom_until),
        # beta.56: round-tripped with the triple it explains, so a restart does
        # not turn a named absence back into a bare null.
        "headroom_reason": target.headroom_reason,
        # **beta.34, and its absence was a silent campaign break.** beta.32 added
        # the campaign identity to the published target and to ``parse_target``,
        # and never added it here -- so the round trip this function's own
        # docstring asserts was false for exactly the two fields the campaign
        # lifecycle is keyed on. A restart mid-campaign adopted a run whose
        # campaign was gone, the accumulator started again from zero and the
        # terminal named nothing. Found by asserting the round trip on a target
        # that production actually published, which no earlier test did.
        "campaign_id": target.campaign_id,
        # **The same debt beta.34 paid for ``campaign_id``, paid once.** This
        # function's docstring asserts a round trip that two tests check, and a new
        # parsed field that is not written back here makes it quietly false.
        "campaign_end": moment(target.campaign_end),
    }


def carried_from_record(record: dict[str, Any] | None) -> CarriedRun | None:
    """Return the run a persisted causal record describes, or ``None``.

    **Adoption after a restart, and ``None`` is a defined answer rather than a
    failure.** A restart discards the carried run but keeps the record, so without
    this a live dispatch of ours would be met by a freshly minted run with a
    different id -- ownership would read ``unproven`` for a contradiction rather
    than for a real doubt, and the run could be neither continued nor stopped.

    ``None`` means *this record cannot prove which run is running*: a record written
    before beta.24 carries no target to rebuild, and one whose payload no longer
    parses is not going to be guessed at. The caller must then write nothing at all
    while a dispatch is active -- see the restart rule in ``coordinator``. Returning
    a half-built run here so that something could be reset would be the same
    mistake as resetting a dispatch we cannot attribute.
    """
    if not isinstance(record, dict):
        return None
    run_id = record.get("run_id")
    if not isinstance(run_id, str) or not run_id:
        return None
    raw = record.get("target")
    if not isinstance(raw, dict):
        return None
    target = parse_target(raw)
    if target is None:
        return None
    admitted = instant_of(record.get("admitted_at"))
    affirmed = instant_of(record.get("affirmed_at")) or admitted
    stale = instant_of(record.get("stale_after"))
    if admitted is None or affirmed is None or stale is None:
        return None
    revision = record.get("revision")
    return CarriedRun(
        run_id=run_id,
        plan_id=str(record.get("plan_id") or target.plan_id),
        target=target,
        revision=revision if isinstance(revision, int) and revision > 0 else 1,
        admitted_at=admitted,
        affirmed_at=affirmed,
        stale_after=stale,
    )


def admit(target: Target, now: datetime, *, revision: int = 1) -> CarriedRun:
    """Return a new carried run for ``target``."""
    return CarriedRun(
        run_id=mint_run_id(target.intent, target.window_start, now),
        plan_id=target.plan_id,
        target=target,
        revision=revision,
        admitted_at=now,
        affirmed_at=now,
        stale_after=target.stale_after or (now + timedelta(minutes=STALE_MINUTES)),
    )


def affirm(carried: CarriedRun, published: Target, now: datetime) -> CarriedRun:
    """Return the carried run re-affirmed by ``published``.

    Refreshes the freshness deadline and records the affirmation. Bumps the
    revision when Stage A has materially moved an executable figure, which is
    informational: a reader should be able to see that the plan changed under a
    run that is still the same run.

    **The accepted figures are not overwritten.** They are what progress and the
    grid ceiling are measured against, and swapping them mid-run would rebase
    both. A change large enough to warrant abandoning the run is a supersession,
    which is decided by direction rather than by magnitude.
    """
    moved = _materially_moved(carried.target, published)
    return CarriedRun(
        run_id=carried.run_id,
        plan_id=carried.plan_id,
        target=carried.target,
        revision=carried.revision + (1 if moved else 0),
        admitted_at=carried.admitted_at,
        affirmed_at=now,
        stale_after=published.stale_after or (now + timedelta(minutes=STALE_MINUTES)),
    )


def _materially_moved(accepted: Target, published: Target) -> bool:
    """Return whether Stage A has moved an executable figure beyond its deadband.

    The same deadband the publication layer uses for its own revisions, so the
    two agree about what "material" means.

    **Both window bounds are excluded, and the second one is measured rather than
    assumed.** ``window_start`` advances every refresh because the horizon begins
    at the next boundary -- that is the rolling horizon, not news, and reading it
    as novelty is the mistake beta.19 made. ``window_end`` is subtler: for a
    price-driven campaign it is pinned to an absolute interval and genuinely
    stable, but a reserve-driven safety buy is anchored to the *head* of the run,
    so its end advances with its start. A day-long runtime probe showed a real
    campaign whose end moved every fifteen minutes, which turned the revision into
    a refresh counter -- meaningless in the opposite direction to beta.19's, where
    it never left 1.

    So a revision means Stage A moved an *energy* figure. Distinguishing a slid
    window end from a deliberately extended one would need a model of Stage A's
    own arithmetic, and building one here would be Stage B inferring economics.
    """
    if abs(published.battery_target_kwh - accepted.battery_target_kwh) > BUCKET_KWH:
        return True
    for left, right in (
        (accepted.expected_grid_to_battery_kwh, published.expected_grid_to_battery_kwh),
        (accepted.max_end_energy_kwh, published.max_end_energy_kwh),
    ):
        if left is None or right is None:
            if left is not right:
                return True
        elif abs(right - left) > BUCKET_KWH:
            return True
    return False


#: Why no plan was admitted. **beta.36**, and every one of these was previously
#: published as an indistinguishable ``admitted_plan: null``.
ADMISSION_REFUSED_NO_RUN: Final = "no_carried_run"
ADMISSION_REFUSED_INTENT_NOT_EXECUTABLE: Final = "intent_not_executable"
ADMISSION_REFUSED_NO_SCHEDULE: Final = "publication_carried_no_schedule"
ADMISSION_REFUSED_SPENT: Final = "schedule_already_spent"
ADMISSION_REFUSED_OPENED_TOO_LONG_AGO: Final = "opened_too_long_ago"
ADMISSION_REFUSED_NOTHING_ARMABLE: Final = "no_executable_row"
#: The plan was admitted and then destroyed, because its attempt is dead.
ADMISSION_REFUSED_ABANDONED: Final = "admission_abandoned"
#: An admission **outcome**, not a refusal, so it is deliberately absent from
#: :data:`ADMISSION_REFUSALS`: a run refused only for ``opened_too_long_ago`` was
#: admitted again from the next quarter boundary.
ADMISSION_REANCHORED_NEXT_QUARTER: Final = "reanchored_next_quarter"

ADMISSION_REFUSALS: Final = (
    ADMISSION_REFUSED_NO_RUN,
    ADMISSION_REFUSED_INTENT_NOT_EXECUTABLE,
    ADMISSION_REFUSED_NO_SCHEDULE,
    ADMISSION_REFUSED_SPENT,
    ADMISSION_REFUSED_OPENED_TOO_LONG_AGO,
    ADMISSION_REFUSED_NOTHING_ARMABLE,
    ADMISSION_REFUSED_ABANDONED,
)

#: Why ``carry_forward`` declined a publication rather than simply finding none.
CARRY_REFUSED_CAMPAIGN_FINAL: Final = "campaign_already_final"
CARRY_REFUSED_ADMISSION_ABANDONED: Final = "admission_abandoned"
CARRY_REFUSED_BELOW_MINIMUM: Final = "below_minimum_buy"


@dataclass(frozen=True, slots=True)
class CarryOutcome:
    """What the carry-forward machine concluded this refresh."""

    carried: CarriedRun | None
    #: Why the previous run ended, when one did. ``None`` while it continues.
    ended: str | None = None
    #: The run that ended, kept so a shortfall can be reported against the target
    #: it was actually trying to meet rather than against whatever is published
    #: now.
    ended_run: CarriedRun | None = None
    #: Whether this refresh's publication re-affirmed the carried run.
    affirmed: bool = False
    admitted: bool = False
    #: Why no run is carried, when a publication was declined rather than absent.
    #:
    #: **beta.36.** ``carried=None`` used to mean four different things -- nothing
    #: published, nothing executable, the run ended, or the run was declined -- and
    #: a reader had no way to tell them apart. The 2026-08-31 download shows the cost:
    #: five hours in which the only published evidence was ``admitted_plan: null``.
    refused: str | None = None


class ReserveBreach(StrEnum):
    """Whether the pack is at or below the reserve floor, as far as is known.

    Only ``YES`` grants the tiny-buy exemption; ``UNKNOWN`` (an unreadable SoC
    with a target waiting) is refused like ``NO``, but is reported as unknown.
    """

    NO = "no"
    YES = "yes"
    UNKNOWN = "unknown"


def within_soc_step_revision(
    carried: CarriedRun,
    targets: tuple[dict[str, Any], ...] | list[dict[str, Any]],
    soc_step_kwh: float,
) -> bool:
    """Return whether a published target is a revision of the run within one SoC step.

    Same intent, both energies positive (the same direction), the energies
    differing by strictly less than ``soc_step_kwh``, and the window no later than
    one quarter after the carried window's end (the head of Stage A's horizon
    advances one quarter per refresh). Never true for a withdrawn run (nothing is
    published) or for ``soc_step_kwh`` of zero.
    """
    if soc_step_kwh <= 0.0:
        return False
    accepted = carried.target.battery_target_kwh
    for raw in targets:
        entry = parse_target(raw)
        if entry is None or entry.intent != carried.intent:
            continue
        if run_opened_too_long_ago(carried):
            return False
        revised = entry.battery_target_kwh
        if accepted <= 0.0 or revised <= 0.0:
            continue
        if abs(revised - accepted) >= soc_step_kwh:
            continue
        if entry.window_start <= carried.window_end + timedelta(minutes=15):
            return True
    return False


def carry_forward(
    carried: CarriedRun | None,
    targets: tuple[dict[str, Any], ...] | list[dict[str, Any]],
    now: datetime,
    *,
    executable_intents: frozenset[str] = frozenset({EXECUTION_INTENT_GRID_CHARGE}),
    abandoned_admissions: frozenset[str] = frozenset(),
    final_campaigns: frozenset[str] = frozenset(),
    row_open: bool = False,
    reserve_breach: ReserveBreach = ReserveBreach.NO,
    restored: bool = False,
    keep_open_row: bool = False,
    yield_to_plan_id: str | None = None,
    soc_step_kwh: float = 0.0,
) -> CarryOutcome:
    """Return the carried run after this refresh's publication.

    The state machine, in one place and in priority order. Every transition is
    driven by an instant, an intent or a published figure -- never by a price and
    never by a preference between two targets.

    **The two lifecycle sets are the beta.36 addition, and they are the fix for one
    specific loop.** Through beta.35 this function knew nothing about abandonment,
    so after an abort it minted a *fresh* run from a target that still named the
    torn-down campaign, while ``_refresh_executing_quarter`` destroyed that run's
    plan on the very same refresh -- for ever. The run layer resurrected and the
    plan layer killed, once every fifteen minutes, and neither was wrong on its own
    terms. They now consult the same two facts:

    * ``abandoned_admissions`` -- *this physical attempt* is dead. Keyed on
      :func:`admission_key_of`, so it names an attempt and not a campaign, and a
      genuinely new attempt at the same campaign is untouched by it.
    * ``final_campaigns`` -- this *economic campaign* finished. Republication may
      never start it again, which is what stops a completed campaign looping
      through fresh instances for the rest of the day.

    **``row_open`` is the beta.38 addition, and it is passed in rather than
    derived.** This function knows the carried run's own window, but a window is not
    an authority: the thing that owns an instant is the *frozen schedule*, and only
    the caller can see it. Grounding the test there rather than in
    ``carried.window_start`` is what keeps a run from outliving the plan it was
    derived from -- a carried run surviving a torn-down schedule is the degraded
    run-level fallback that cost 9.889 kWh on 2026-08-30, and it must stay
    unreachable. ``False`` by default, so every existing caller and every direct
    unit test keeps the pre-beta.38 behaviour exactly.
    """
    published = [
        parsed
        for parsed in (parse_target(raw) for raw in targets)
        if parsed is not None and parsed.intent in executable_intents
    ]

    if carried is not None and yield_to_plan_id is not None:
        # Single authority, cross intent (#4821): the caller found that the newest
        # publication, of another intent, executes the coming quarter while the
        # carried run has nothing open. The run ends and that publication is
        # admitted in the same refresh; the ended run's own publication is not a
        # candidate again here.
        inner = carry_forward(
            None,
            [
                raw
                for raw in targets
                if (parsed := parse_target(raw)) is not None
                and parsed.plan_id == yield_to_plan_id
            ],
            now,
            executable_intents=executable_intents,
            abandoned_admissions=abandoned_admissions,
            final_campaigns=final_campaigns,
            reserve_breach=reserve_breach,
        )
        if inner.admitted:
            return replace(inner, ended=EXECUTION_STOP_PLAN_REPLACED, ended_run=carried)
        # Not admittable after all (final campaign, below minimum): nothing changes.

    if carried is None:
        candidate = actionable_target(targets, now)
        if candidate is None or candidate.intent not in executable_intents:
            return CarryOutcome(carried=None)
        if candidate.campaign_id is not None and (
            candidate.campaign_id in final_campaigns
        ):
            # The campaign already ran to its end. Stage A keeps publishing it
            # because its horizon still contains it, which is not a reason to
            # execute it twice.
            return CarryOutcome(carried=None, refused=CARRY_REFUSED_CAMPAIGN_FINAL)
        if (
            candidate.intent == EXECUTION_INTENT_GRID_CHARGE
            and candidate.battery_target_kwh < MIN_SAFETY_BUY_KWH
            and (candidate.compelled_kwh or 0.0) <= 0.0
            and reserve_breach is not ReserveBreach.YES
        ):
            # A tiny *new* buy is below the planner's resolution. Exempt when the
            # reserve is breached or the target is compelled, so no reserve
            # guarantee is lost. Only a new run is judged here: a carried run
            # never reaches this branch, so it is never ended by this guard.
            return CarryOutcome(carried=None, refused=CARRY_REFUSED_BELOW_MINIMUM)
        return CarryOutcome(carried=admit(candidate, now), admitted=True)

    # **A dead attempt is not carried, whatever is published.** Reached only if a
    # carried run survived an abort -- a restart reading a persisted record, or a
    # future caller reinstating one. No ``ended`` reason: the abort already filed
    # one, and a second terminal for one attempt is exactly what this release
    # exists to prevent.
    if carried.admission_key in abandoned_admissions:
        return CarryOutcome(carried=None, refused=CARRY_REFUSED_ADMISSION_ABANDONED)

    # A carried run outliving its own window ends regardless of what was
    # published: this is the bound that keeps a carried plan from becoming an
    # indefinite one.
    if now >= carried.window_end:
        return CarryOutcome(
            carried=None, ended=EXECUTION_STOP_WINDOW_ENDED, ended_run=carried
        )

    # **The publication is read before the deadline is judged. beta.35.**
    #
    # Staleness used to be tested first, and it made this refresh's own evidence
    # unreachable: a run whose deadline had passed a few seconds ago was declared
    # stale even when the very publication being processed re-anchored it. The
    # deadline exists to detect Stage A having *gone quiet* -- and a publication in
    # hand is proof it has not. Judging the run stale while holding the answer is
    # deciding on the older of two facts.
    #
    # Nothing is weakened: an affirmation must still be for the same intent and
    # must still overlap the carried window, and a run with no affirming
    # publication is still stale on exactly the same deadline, below.
    affirming = next((entry for entry in published if affirms(carried, entry)), None)
    if affirming is not None:
        return CarryOutcome(carried=affirm(carried, affirming, now), affirmed=True)

    # **An opened row is not withdrawn by absence. beta.38, and it is the whole
    # release.**
    #
    # Stage A's horizon head is ``elapsed + 1``, so a publication issued at or after
    # a row opened *structurally cannot describe that row*. Requiring an affirmation
    # from one is requiring the impossible, and the consequence is not an edge case:
    # for the **final row of every run** the head has already advanced past
    # ``window_end``, no publication can ever overlap, and withdrawal-by-absence is
    # therefore the normal state of every run's last quarter. What kept those runs
    # alive was the coordinator's suppression -- which on the refresh a row *opens*
    # cannot prove itself, because the proof it asked for is written later in the
    # same refresh. On 2026-09-01 a two-row Sell was filed as ``stage_a_hold`` at the
    # very refresh its first row opened, and the same refresh went on to arm 9.7 kW.
    #
    # So the test moves to where the fact lives. ``AdmittedPlan.authority_rule`` has
    # promised this since beta.29 -- *"withdrawal is never inferred from a horizon
    # that cannot describe an open quarter"* -- and ``CarriedQuarter`` repeats it;
    # neither was ever implemented here, in the one function that decides.
    #
    # **Bounded twice.** ``now >= carried.window_end`` has already returned, so this
    # can hold for at most the remainder of the run's own accepted window; and
    # ``row_open`` is the caller's reading of the *frozen schedule* -- opened, not
    # ended, a row covering this instant, and that row's run being this one -- so a
    # run whose schedule has gone is not kept alive by it. Half-open ``[start, end)``
    # on both sides, and ``>=`` at the start exactly as
    # :meth:`AdmittedPlan.has_opened` reads it, so the two layers cannot disagree
    # about which instant a row opens at.
    #
    # **It suppresses absence and nothing else.** Safety, a lost marker, a foreign
    # claim, a stalled dead-man, a failed write, the user's own switch, an unknown
    # quarter after a restart and a genuinely lost measurement all live in
    # ``EXECUTION_ABORT_STOP_REASONS``, reach the run by other paths, and are
    # untouched. Ordinary economic replanning is not a terminal condition for work
    # that has already begun.
    #
    # Placed *after* the affirmation search on purpose: an affirming publication
    # still re-anchors ``stale_after`` and still refreshes the forward allowance, and
    # keeping the run here must not cost it either.
    if row_open:
        return CarryOutcome(carried=carried)

    # **A restored run is kept through an empty first publication. #3082.** After a
    # restart the first refresh may publish nothing yet, and absence of a
    # publication is not a withdrawal. Kept only while the run's own frozen
    # schedule still has an executable row open at ``now`` (#4400: resumed for
    # its rest by the restart rules) or a planned charge row ahead of ``now`` and
    # at or before ``window_end`` (``now >= window_end`` has already returned
    # above), and only for an *empty* publication: a
    # complete publication that omits the run withdraws it.
    if (
        restored
        and not targets
        and carried.intent == EXECUTION_INTENT_GRID_CHARGE
        and not any(row.covers(now) for row in carried.target.quarter_schedule)
        and any(
            row.executable and now < row.start <= carried.window_end
            for row in carried.target.quarter_schedule
        )
    ):
        return CarryOutcome(carried=carried)

    # **#4400 AC-8.** When the persisted claim names a schedule that replaced the
    # run's first one (``keep_open_row``), the restored run is also kept through
    # an empty first publication while that schedule's own open row covers
    # ``now``: the restart rules then resume the row for its rest.
    if (
        restored
        and keep_open_row
        and not targets
        and carried.intent == EXECUTION_INTENT_GRID_CHARGE
        and any(
            row.executable and row.covers(now)
            for row in carried.target.quarter_schedule
        )
    ):
        return CarryOutcome(carried=carried)

    if carried.stale_at(now):
        return CarryOutcome(
            carried=None, ended=EXECUTION_STOP_STALE_PLAN, ended_run=carried
        )

    # **Option ``execution_carry_within_soc_step`` (P-2530), ``soc_step_kwh`` > 0.**
    # A same-direction revision that is smaller than one SoC step is below what the
    # battery sensor can resolve, so it is not a withdrawal: the run is kept as it
    # is (its accepted figures are not overwritten). Without it a flip such as
    # 0.387 -> 0.29 kWh ended a charge run with ``stage_a_hold`` here.
    if soc_step_kwh > 0.0 and within_soc_step_revision(carried, targets, soc_step_kwh):
        return CarryOutcome(carried=carried)

    # Nothing re-affirmed it, and its window has not opened. Either Stage A moved
    # this campaign elsewhere or dropped it; both are a withdrawal of work that has
    # not begun, and both are visible within one refresh.
    return CarryOutcome(
        carried=None, ended=EXECUTION_STOP_STAGE_A_HOLD, ended_run=carried
    )


# ===========================================================================
# The rolling controller
# ===========================================================================


@dataclass(frozen=True, slots=True)
class Demand:
    """What Stage B would ask the battery for, and why it is not more.

    ``rolling_kw`` is the honest rate needed to finish on time. ``ceiling_kw`` is
    the cap the Stage-A headroom constraint imposes, if any. ``required_kw`` is the
    lesser, which is what a command would be built from.
    """

    rolling_kw: float
    ceiling_kw: float | None
    required_kw: float
    reduction: str
    remaining_kwh: float
    remaining_minutes: float
    ahead_kwh: float
    projected_end_kwh: float | None = None
    #: The cumulative grid-energy cap for this run, and how much has been bought
    #: against it. ``None`` when nothing caps it.
    grid_cap_kwh: float | None = None
    grid_charged_kwh: float = 0.0
    #: Basis ``remaining_kwh`` and ``ahead_kwh`` are stated on, see
    #: ``DEMAND_BASIS_*``.
    basis: str = "unconverted"

    @property
    def reduced(self) -> bool:
        """Return whether the ceiling actually bit."""
        return self.reduction != EXECUTION_REDUCTION_NONE

    @property
    def finished(self) -> bool:
        """Return whether there is nothing left to ask for."""
        return self.required_kw <= 0.0


#: Realised DC energy was divided by the one-way charge efficiency, so it is
#: compared with the (AC) target on the AC basis.
DEMAND_BASIS_AC_FROM_DC = "ac_from_dc"
#: Realised energy compared with the target as measured (no efficiency, or an
#: export whose own meter objective applies).
DEMAND_BASIS_UNCONVERTED = "unconverted"


def rolling_power_kw(*, remaining_kwh: float, remaining_minutes: float) -> float:
    """Return the average power that finishes ``remaining_kwh`` in the time left.

    **This may be higher than what Stage A first suggested, and that is correct.**
    Stage A's figure is the mean over an undisturbed run; a run that lost ground to
    a cloud or a clamp needs more than the mean to deliver the same energy in the
    time that is left. Refusing to catch up would quietly under-deliver a plan
    Stage A chose, which is a different failure from over-delivering and not a
    safer one.

    What may never rise is the *target*. This raises the rate, not the amount.
    """
    if remaining_kwh <= 0.0 or remaining_minutes <= 0.0:
        return 0.0
    return remaining_kwh / (remaining_minutes / 60.0)


def headroom_ceiling_kw(
    target: Target,
    *,
    current_energy_kwh: float,
    remaining_minutes: float,
    charge_efficiency: float | None = None,
) -> float | None:
    """Return the cap the Stage-A headroom constraint puts on charging.

    ``None`` when Stage A published no constraint. **Absent means unconstrained**,
    which is not the same as a cap of zero -- reading it that way would forbid the
    pack from filling at all, which is the opposite of the intent.

    The arithmetic is deliberately dull, because every judgement in it was made by
    Stage A:

        allowance_dc = max_end_energy - current_energy
        cap          = to_ac(allowance_dc) / remaining_hours

    ``max_end_energy_kwh`` is the **optimizer's own projected stored energy** at
    the end of this run -- ``start_energy_dc_kwh + battery_delta_dc_kwh`` off the
    chosen trajectory -- so it already contains every kilowatt-hour the run
    charges, production and grid alike. The room left is therefore simply the gap
    between it and what the pack holds now.

    **Until beta.22 this also subtracted the production still expected inside the
    window, and that removed the same energy twice.** Stage A had already counted
    it when it chose the landing figure, so the cap targeted
    ``max_end - expected_pv`` and the pack finished short by exactly the
    production the plan meant to store. On a sunny capped run that is most of the
    target. The error was fail-safe -- it could only ever under-charge -- which is
    why it survived: nothing overfilled and nothing complained.

    The conversion is the second half of the same mistake. The allowance is a
    **DC** stored-energy figure and the cap is compared against an **AC** rolling
    power, so ``allowance_dc / hours`` was a DC quantity wearing AC units and
    under-allowed by the efficiency again. ``charge_efficiency`` is the pack's own
    one-way figure, threaded in rather than recomputed here.

    With no efficiency to hand the DC allowance is used unconverted, which
    under-allows: for a bound whose only job is to stop the pack overfilling, the
    conservative reading is the safe one.

    If production runs ahead of the forecast Stage A used, stored energy rises
    faster, the allowance shrinks and so does the cap -- reaching zero, which
    means stop. Nothing here consults a price, an export window, or what any of it
    is worth.
    """
    if target.max_end_energy_kwh is None:
        return None
    if remaining_minutes <= 0.0:
        return 0.0
    allowance = target.max_end_energy_kwh - current_energy_kwh
    if allowance <= 0.0:
        return 0.0
    if charge_efficiency is not None and charge_efficiency > 0.0:
        # Storing one kWh DC costs ``1 / efficiency`` kWh AC at the terminals.
        allowance = allowance / charge_efficiency
    return allowance / (remaining_minutes / 60.0)


def effective_grid_cap_kwh(
    stage_a_ceiling_kwh: float | None, configured_budget_kwh: float
) -> float | None:
    """Return the cumulative grid-energy cap for one run, or ``None`` if uncapped.

    Stage A's published figure is **always** the hard ceiling when it exists. The
    configured budget only ever tightens it further, and only above zero.

    The obvious formulation is wrong, and was caught in review: writing
    ``min(stage_a_ceiling, configured)`` with a default of ``0.0`` yields a cap of
    zero and forbids all charging. Zero means *the tightener is off*, not *buy
    nothing* -- the same "absent is not zero" rule the headroom constraint and the
    charge cutoff both follow.
    """
    ceiling = _finite(stage_a_ceiling_kwh)
    configured = _finite(configured_budget_kwh) or 0.0
    if configured > 0.0:
        return configured if ceiling is None else min(ceiling, configured)
    return ceiling


def demand_for(
    target: Target,
    *,
    now: datetime,
    progress: Progress,
    current_energy_kwh: float | None = None,
    remaining_expected_pv_kwh: float | None = None,
    grid_charged_kwh: float | None = None,
    configured_budget_kwh: float = 0.0,
    charge_efficiency: float | None = None,
) -> Demand:
    """Return what Stage B would ask for this refresh.

    Order matters and is contractual: the rolling controller first, honestly, then
    the headroom cap on top of it. Doing it the other way round would let a
    constraint that exists to *limit* charging decide how much charging to do.
    """
    # ``target.battery_target_kwh`` is AC (``translate.py``); both progress bases
    # are battery-side DC: the accumulator integrates the battery terminal power
    # and the SoC delta is stored pack energy. Subtracting one from the other left
    # a permanent false shortfall of about ``1 - efficiency``. Convert the
    # realised figure once, with the plan's own charge efficiency, so remaining,
    # expected-by-now and ahead all share the AC basis. Exports keep their own
    # meter objective and stay unconverted; so does a missing efficiency.
    realized_kwh = progress.realized_kwh
    basis = DEMAND_BASIS_UNCONVERTED
    if (
        target.intent != EXECUTION_INTENT_NET_EXPORT
        and progress.available
        and charge_efficiency is not None
        and charge_efficiency > 0.0
    ):
        realized_kwh = realized_kwh / charge_efficiency
        basis = DEMAND_BASIS_AC_FROM_DC
    remaining_kwh = max(0.0, target.battery_target_kwh - realized_kwh)
    # Measured from the window, not from ``now``. Before the window opens the two
    # differ, and using ``now`` spread the target over window + lead -- so a
    # 4 kWh / 60-minute target reported 3.2 kW, a rate that cannot deliver it, and
    # the next refresh then had to *raise* power into the cooldown gate.
    effective_now = max(now, target.window_start)
    remaining_minutes = max(
        0.0, (target.window_end - effective_now).total_seconds() / 60.0
    )
    elapsed = max(0.0, (now - target.window_start).total_seconds() / 60.0)
    total = max(1e-9, (target.window_end - target.window_start).total_seconds() / 60.0)
    # Positive when ahead of a straight-line delivery of the same target.
    expected_by_now = target.battery_target_kwh * min(1.0, elapsed / total)
    ahead_kwh = realized_kwh - expected_by_now

    rolling_kw = rolling_power_kw(
        remaining_kwh=remaining_kwh, remaining_minutes=remaining_minutes
    )

    # **For an export, this machine may not assert completion at all.**
    #
    # Every figure above is battery-side: ``target.battery_target_kwh`` against
    # ``progress.realized_kwh``. For a ``net_export`` run that pair is the
    # *ceiling*, not the objective -- the objective is meter export, and the
    # admitted quarter judges it against ``grid_remaining_kwh`` with its own
    # 0.01 kWh tolerance. Through beta.31 there was no branch here, so an export
    # run with a ceiling at or below ``TARGET_TOLERANCE_KWH`` satisfied
    # ``remaining <= tolerance`` on its first evaluation and was stopped and reset
    # as ``target_reached`` before delivering anything. The first real Live export
    # carried a 0.25 kWh ceiling, exactly on that boundary.
    #
    # So: a bound reached is its own reason, tested at ``<= 0.0`` because
    # forgiving a quarter of a kilowatt-hour of a *bound* would authorise energy
    # Stage A never approved.
    if target.intent == EXECUTION_INTENT_NET_EXPORT:
        if remaining_kwh <= 0.0:
            return Demand(
                rolling_kw=rolling_kw,
                ceiling_kw=None,
                required_kw=0.0,
                reduction=EXECUTION_REDUCTION_BATTERY_CEILING,
                remaining_kwh=remaining_kwh,
                remaining_minutes=remaining_minutes,
                ahead_kwh=ahead_kwh,
                basis=basis,
            )
    elif remaining_kwh <= TARGET_TOLERANCE_KWH:
        return Demand(
            rolling_kw=rolling_kw,
            ceiling_kw=None,
            required_kw=0.0,
            reduction=EXECUTION_REDUCTION_TARGET_MET,
            remaining_kwh=remaining_kwh,
            remaining_minutes=remaining_minutes,
            ahead_kwh=ahead_kwh,
            basis=basis,
        )

    ceiling_kw: float | None = None
    projected: float | None = None
    reduction = EXECUTION_REDUCTION_NONE
    stored = _finite(current_energy_kwh)
    if target.intent == EXECUTION_INTENT_GRID_CHARGE and stored is not None:
        ceiling_kw = headroom_ceiling_kw(
            target,
            current_energy_kwh=stored,
            remaining_minutes=remaining_minutes,
            charge_efficiency=charge_efficiency,
        )
        charge_kw = rolling_kw if ceiling_kw is None else min(rolling_kw, ceiling_kw)
        # **Projected stored energy, and nothing else.** What the pack will hold
        # at the end of the window if the intended power is held: the DC energy it
        # holds now plus the AC energy still to deliver, converted once.
        #
        # beta.21 added the production still expected inside the window on top,
        # and that production is already *inside* the remaining delivery --
        # ``battery_target_kwh == expected_pv_to_battery_kwh +
        # expected_grid_to_battery_kwh``, both built from the same run charge, so
        # the PV share is a component of the target rather than an addition to it.
        # A real snapshot published 31.946 kWh for a 22 kWh pack: 11.88 stored,
        # 11.038 still to deliver, and 9.028 of production counted a second time.
        #
        # Reported as unavailable rather than approximated when the conversion
        # cannot be made. A stored-energy figure that silently mixed AC into DC is
        # what produced the impossible number in the first place.
        delivery_ac = max(0.0, charge_kw) * (remaining_minutes / 60.0)
        if charge_efficiency is not None and charge_efficiency > 0.0:
            projected = stored + delivery_ac * charge_efficiency
        else:
            projected = None

    # The grid-energy ceiling, before the headroom cap so whichever binds harder
    # wins and the reason names the right one. This bounds *what was bought*; the
    # headroom cap bounds *what the pack holds*, and they are different questions:
    # when production disappoints the headroom ceiling correctly rises, and
    # without this the rolling controller would fill the extra room from the grid.
    grid_cap_kwh = effective_grid_cap_kwh(
        target.expected_grid_to_battery_kwh, configured_budget_kwh
    )
    bought = _finite(grid_charged_kwh) or 0.0
    grid_exhausted = grid_cap_kwh is not None and bought >= grid_cap_kwh - 1e-9
    if grid_exhausted:
        return Demand(
            rolling_kw=rolling_kw,
            ceiling_kw=ceiling_kw,
            required_kw=0.0,
            reduction=EXECUTION_REDUCTION_BUDGET,
            remaining_kwh=remaining_kwh,
            remaining_minutes=remaining_minutes,
            ahead_kwh=ahead_kwh,
            basis=basis,
            projected_end_kwh=projected,
            grid_cap_kwh=grid_cap_kwh,
            grid_charged_kwh=bought,
        )

    required_kw = rolling_kw
    if ceiling_kw is not None and ceiling_kw < rolling_kw:
        required_kw = max(0.0, ceiling_kw)
        # Which of the two it is matters to a reader: a cap that bit because
        # production overshot the forecast is a different event from one that bit
        # because the plan always meant to stop here.
        reduction = (
            EXECUTION_REDUCTION_PV_AHEAD
            if ahead_kwh > TARGET_TOLERANCE_KWH
            else EXECUTION_REDUCTION_HEADROOM
        )

    return Demand(
        rolling_kw=rolling_kw,
        ceiling_kw=ceiling_kw,
        required_kw=required_kw,
        reduction=reduction,
        remaining_kwh=remaining_kwh,
        remaining_minutes=remaining_minutes,
        ahead_kwh=ahead_kwh,
        basis=basis,
        projected_end_kwh=projected,
        grid_cap_kwh=grid_cap_kwh,
        grid_charged_kwh=bought,
    )


def withdrawal_basis(reason: str | None, intent: str | None) -> str | None:
    """Return what the lifecycle machine actually observed, in one token.

    Diagnostics only, and named so it cannot be mistaken for a signal Stage A
    sent. It reads nothing new: each value restates the branch that fired, so a
    reader of a later snapshot can tell *withdrawal by absence* from *the window
    running out* without reconstructing it from timestamps.

    ``None`` for reasons that are self-explanatory or that describe a mode change
    rather than an observation about a publication.
    """
    if reason == EXECUTION_STOP_STAGE_A_HOLD:
        # The specific thing that was missing, including which intent, because
        # "withdrawn" alone leaves a reader asking withdrawn from what.
        return f"no_affirming_{intent or 'executable'}_publication"
    if reason == EXECUTION_STOP_WINDOW_ENDED:
        return "admitted_window_end_passed"
    if reason == EXECUTION_STOP_STALE_PLAN:
        return "freshness_deadline_passed_without_affirmation"
    if reason == EXECUTION_STOP_PLAN_REPLACED:
        return "a_different_run_was_running"
    return None


# ===========================================================================
# The state machine
# ===========================================================================


@dataclass(frozen=True, slots=True)
class Decision:
    """What Stage B concluded this refresh.

    ``request_kw`` is what a command would be built from -- in Shadow and in Live
    alike, because there is one calculation. What differs is only whether the
    command is sent, and that is decided one layer further out.
    """

    state: str
    ownership: str
    target: Target | None = None
    demand: Demand | None = None
    progress: Progress | None = None
    request_kw: float = 0.0
    #: Why a run ended, whenever one did. **Reported regardless of ownership**,
    #: and that is a correction rather than a preference.
    #:
    #: Until beta.23 every branch read ``stop_reason=<reason> if owned else None``.
    #: Shadow never acquires ownership by design, and with the release barrier
    #: closed no mode can reach it at all -- so the field was always ``None`` in
    #: practice and the Activity surface could only ever print its fallback. On a
    #: real withdrawal the correct reason was computed one line above and thrown
    #: away by the ternary, while ``target`` on the adjacent line was kept: one
    #: decision contradicting itself, and the reason the observed line said
    #: nothing useful.
    #:
    #: It authorises nothing. Two readers exist -- the Activity wording and the
    #: diagnostics payload -- and a structural test pins that. The physical stop is
    #: driven by :attr:`reset_required`, which keeps its ownership gate and is
    #: re-checked at its only call site.
    stop_reason: str | None = None
    #: Whether an owned dispatch has to be physically stopped. **Still gated on
    #: ownership**, deliberately: there is nothing to reset when nothing is ours.
    reset_required: bool = False
    clear_stale_marker: bool = False
    inhibit_reason: str | None = None
    notes: tuple[str, ...] = field(default_factory=tuple)

    @property
    def wants_command(self) -> bool:
        """Return whether a physical request exists this refresh.

        ``prepared`` is deliberately absent from the list. A prepared decision has
        a computed power and a valid target and still wants no command, because its
        window has not opened -- and on this hardware sending one would move energy
        immediately.
        """
        return self.state in (EXECUTION_STATE_ARMED, EXECUTION_STATE_RUNNING) and (
            self.request_kw > 0.0
        )


def decide(
    *,
    mode_executes: bool,
    mode_off: bool,
    targets: tuple[dict[str, Any], ...] | list[dict[str, Any]],
    now: datetime,
    evidence: OwnershipEvidence,
    progress: Progress,
    current_energy_kwh: float | None = None,
    remaining_expected_pv_kwh: float | None = None,
    grid_charged_kwh: float | None = None,
    configured_budget_kwh: float = 0.0,
    charge_efficiency: float | None = None,
    running_run_id: str | None = None,
    carried: CarriedRun | None = None,
    carry_ended: str | None = None,
    ended_run: CarriedRun | None = None,
    inhibit_reason: str | None = None,
    deadman_stale: bool = False,
) -> Decision:
    """Return this refresh's Stage B decision, and say so when a run ended.

    **A thin shell over the state machine, and it exists because of one refresh.**
    The carry-forward machine *watched* the carried run end and named the reason,
    but the state machine reaches that reason only through the branch it takes when
    no target is selectable. ``execution_targets`` carries every run the plan
    contains -- a ``net_export`` recommendation included -- so on the refresh a
    charge campaign is withdrawn an unrelated publication can be actionable,
    another branch is taken, and the verdict is dropped. That is the same defect as
    the ownership gate wearing different clothes: the reason is computed, and then
    thrown away.

    Filled in here rather than in each branch, so a branch added later cannot
    forget it. **Only where the machine named no reason of its own**: a reason the
    machine reached describes the target it actually selected, and replacing it
    would trade one true statement for another. The withdrawal is not lost in that
    case either -- the coordinator records it from the carry outcome directly,
    before this function is called.

    It adds a reason and changes nothing else. ``reset_required``, ``state``,
    ``request_kw`` and the target are whatever the machine decided.
    """
    decision = _decide(
        mode_executes=mode_executes,
        mode_off=mode_off,
        targets=targets,
        now=now,
        evidence=evidence,
        progress=progress,
        current_energy_kwh=current_energy_kwh,
        remaining_expected_pv_kwh=remaining_expected_pv_kwh,
        grid_charged_kwh=grid_charged_kwh,
        configured_budget_kwh=configured_budget_kwh,
        charge_efficiency=charge_efficiency,
        running_run_id=running_run_id,
        carried=carried,
        carry_ended=carry_ended,
        ended_run=ended_run,
        inhibit_reason=inhibit_reason,
        deadman_stale=deadman_stale,
    )
    if carry_ended is not None and decision.stop_reason is None:
        return replace(decision, stop_reason=carry_ended)
    return decision


def _decide(
    *,
    mode_executes: bool,
    mode_off: bool,
    targets: tuple[dict[str, Any], ...] | list[dict[str, Any]],
    now: datetime,
    evidence: OwnershipEvidence,
    progress: Progress,
    current_energy_kwh: float | None = None,
    remaining_expected_pv_kwh: float | None = None,
    grid_charged_kwh: float | None = None,
    configured_budget_kwh: float = 0.0,
    charge_efficiency: float | None = None,
    running_run_id: str | None = None,
    carried: CarriedRun | None = None,
    carry_ended: str | None = None,
    ended_run: CarriedRun | None = None,
    inhibit_reason: str | None = None,
    deadman_stale: bool = False,
) -> Decision:
    """Return this refresh's Stage B decision.

    One function, used identically in Shadow and in Live. ``mode_executes`` is
    passed in so the *lifecycle* can differ -- Shadow never acquires ownership --
    but it deliberately does not reach the arithmetic: ``demand_for`` never sees it,
    so the power a Shadow refresh computes is the power a Live refresh would
    compute from the same inputs.

    Order of precedence, worst-first, because the cheapest way to be wrong here is
    to check the pleasant cases before the dangerous ones:

    0. our own floor hold (``own_hold``) -- not an inhibit: it falls through like
       ``none`` so a planned start can arm over it;
    1. a foreign dispatch -- never touched;
    2. ownership that cannot be proven -- also never touched, but reported;
    3. the mode says stop;
    4. the target is gone, replaced, or stale;
    5. the window has closed;
    6. the target is met;
    7. otherwise, run.

    **``carried`` is what makes activation reachable.** A freshly published target
    always opens one interval from now, so evaluating the publication could only
    ever produce ``prepared``. When a carried run is supplied it *is* the run under
    evaluation, and its window is the admitted one -- which the passage of time can
    actually open. With no carried run the behaviour is unchanged, so a published
    run of an intent Stage B does not execute is still observed and diagnosed.
    """
    ownership = ownership_of(evidence)
    owned = ownership == OWNERSHIP_OWNED
    clear_marker = stale_marker(evidence)

    # 1. Somebody else is driving. This is the one case with no discretion at all.
    if ownership == OWNERSHIP_FOREIGN:
        # **A run we were carrying and a dispatch we cannot prove is an ending**,
        # and beta.31 reported it as a standing condition. The claim was abandoned
        # with no ``stop_reason`` and no ``reset_required``, so the lifecycle
        # `Ownership Lost` existed in the Activity vocabulary and nothing could
        # ever produce it -- while the campaign's Planned line stayed standing as
        # though the plan were still under way.
        #
        # No write is authorised by this, and none is wanted: a foreign dispatch is
        # never touched. What changes is that the ending is *named*, so the campaign
        # terminates on its own realised figures instead of going quiet.
        lost = carried is not None or running_run_id is not None
        return Decision(
            state=EXECUTION_STATE_INHIBITED,
            ownership=ownership,
            progress=progress,
            stop_reason=EXECUTION_STOP_OWNERSHIP_CONFLICT if lost else None,
            inhibit_reason="foreign_dispatch",
            notes=(
                "a dispatch is running that Alpha EMS did not arm",
                *(
                    (
                        "a run we were carrying has been taken over; it is ended, "
                        "and nothing is written to the foreign dispatch",
                    )
                    if lost
                    else ()
                ),
            ),
        )

    # 1b. Our own dispatch, already stopped, still draining its dead-man. beta.43.
    #
    # **Identical restraint, and one deliberate difference.** No write is
    # authorised, nothing is touched, and the state is the same ``inhibited`` the
    # foreign branch returns -- so every safety property above is unchanged.
    #
    # What it must *not* do is set ``stop_reason``. ``ownership_conflict`` is in
    # neither :data:`EXECUTION_FAILED_STOP_REASONS` nor
    # :data:`EXECUTION_COMPLETION_STOP_REASONS`, so it falls through
    # ``_close_campaign``'s precedence to ``canceled`` -- and on 2026-09-05 that
    # reason was live in ``execution.result`` while a carried run existed, purely
    # because our own quarter-boundary stop had released the marker and the vendor
    # register had not caught up. A campaign closing on such a refresh would have
    # filed a false ``canceled`` for a run that ended normally.
    #
    # There is nothing to end here: we ended it ourselves, deliberately, and the
    # campaign's own verdict was decided at that stop.
    if ownership == OWNERSHIP_RELEASING:
        return Decision(
            state=EXECUTION_STATE_INHIBITED,
            ownership=ownership,
            progress=progress,
            stop_reason=None,
            inhibit_reason=INHIBIT_OWN_DISPATCH_RELEASING,
            notes=(
                "a dispatch Alpha EMS armed and has already stopped is still "
                "draining its vendor dead-man; nothing is written to it, and it "
                "is not a takeover",
            ),
        )

    # 2. It might be ours and we cannot show it. Same restraint, different report:
    #    this is a fault, and calling it foreign would hide that.
    if ownership == OWNERSHIP_UNPROVEN:
        return Decision(
            state=EXECUTION_STATE_UNPROVEN,
            ownership=ownership,
            progress=progress,
            inhibit_reason="ownership_unproven",
            notes=("ownership could not be established; nothing will be touched",),
        )

    if mode_off:
        return Decision(
            state=EXECUTION_STATE_STOPPING if owned else EXECUTION_STATE_IDLE,
            ownership=ownership,
            progress=progress,
            stop_reason=EXECUTION_STOP_SWITCHED_OFF,
            reset_required=owned,
            clear_stale_marker=clear_marker,
        )

    if not mode_executes and owned:
        # Live -> Shadow with a run under way. The run stops; the planning does not.
        return Decision(
            state=EXECUTION_STATE_STOPPING,
            ownership=ownership,
            progress=progress,
            stop_reason=EXECUTION_STOP_SWITCHED_TO_SHADOW,
            reset_required=True,
        )

    if owned and deadman_stale:
        # **The dead-man did not move when the run was re-armed.**
        #
        # A run continues only because each refresh re-arms it against a
        # twenty-minute device timer. Whether re-activating an already-active
        # dispatch refreshes that timer is a property of the control surface rather
        # than of this integration, so it is measured instead of assumed -- and when
        # the measurement says no, the run is about to end whatever this controller
        # believes. Ending it deliberately is the honest response: the alternative is
        # a controller reporting a charge that has already stopped.
        #
        # Checked high, above target selection, because a run whose dead-man is not
        # being refreshed should not have its next setpoint computed.
        return Decision(
            state=EXECUTION_STATE_STOPPING,
            ownership=ownership,
            progress=progress,
            stop_reason=EXECUTION_STOP_TIMER_NOT_REFRESHED,
            reset_required=True,
            notes=(
                "the device dead-man did not advance when the run was re-armed, "
                "so the dispatch is stopped rather than assumed to continue",
            ),
        )

    # The carried run wins selection. It is the same intent one refresh older,
    # and it is the only one whose window can be open.
    target = carried.target if carried is not None else actionable_target(targets, now)

    if target is None:
        # Distinguish a window that ran out from a plan that was withdrawn. Both
        # stop, and both reset -- but the first has a shortfall to report and the
        # second does not, and reporting the wrong one sends a reader looking for a
        # fault that is not there.
        # The carry-forward machine already knows why, so its verdict is
        # preferred: it watched the run end, whereas this branch can only infer a
        # reason from whatever happens to be published now.
        expired = None if ended_run is None else ended_run.target
        if expired is None:
            # No carried run was supplied, so fall back to matching the publication
            # directly. Only reachable on the direct path, where the identity the
            # caller holds is a publication id rather than a minted run id.
            expired = (
                None
                if running_run_id is None
                else target_by_plan_id(targets, running_run_id)
            )
        ended = carry_ended == EXECUTION_STOP_WINDOW_ENDED or (
            carry_ended is None and expired is not None and now >= expired.window_end
        )
        reason = carry_ended or (
            EXECUTION_STOP_WINDOW_ENDED if ended else EXECUTION_STOP_STAGE_A_HOLD
        )
        # **A reason exists when a run ended, not merely when there is no target.**
        # An idle controller with nothing carried, nothing running and no record of
        # a run never stopped anything, so it has nothing to report -- and saying
        # "the plan was withdrawn" there would invent a plan to have withdrawn.
        # Ownership used to hide this by accident; the honest test is whether
        # something ended: we own a live dispatch, the carry machine ended a run,
        # the ended run is identifiable, or a record names one that was running.
        #
        # Note the shape -- ``owned or ...``. The old condition was ``owned``
        # alone, so this can only ever *add* a reason where there was none. No
        # case that reported one before reports nothing now.
        stopped = (
            owned
            or carry_ended is not None
            or expired is not None
            or running_run_id is not None
        )
        return Decision(
            state=EXECUTION_STATE_STOPPING if owned else EXECUTION_STATE_IDLE,
            ownership=ownership,
            target=expired,
            progress=progress,
            stop_reason=reason if stopped else None,
            reset_required=owned,
            clear_stale_marker=clear_marker,
            notes=(("the window closed before the target was met",) if ended else ()),
        )

    known = carried.run_id if carried is not None else target.plan_id
    if owned and running_run_id is not None and running_run_id != known:
        # A different run. The old dispatch is ended before the new intent starts,
        # rather than being mutated into it -- a direction change especially must
        # not be expressed as a parameter edit.
        #
        # Against the **run** identity. Against the publication identity this fired
        # every fifteen minutes for the whole of any owned campaign, because
        # ``plan_id`` churns with the horizon -- stopping and resetting a run that
        # nothing had replaced. It was unreachable only because ownership was.
        #
        # **And the comparison is only meaningful between like identities.
        # beta.56.** ``running_run_id`` is a minted run id -- intent, window start
        # *and* admission instant -- while ``target.plan_id`` is a publication id
        # over the first two. When the carry machine has just ended the run,
        # ``carried`` is already ``None``, so ``known`` falls back to the
        # publication id and the two are compared across namespaces: structurally
        # unequal, every time, on every such refresh. The live 2026-09-10 charge
        # campaign ran to its own planned end at 16:30 and was filed
        # ``plan_replaced`` for exactly this reason, with a withdrawal basis
        # asserting "a different run was running" that nothing had established.
        #
        # The carry machine watched the run end and named why, and its verdict is
        # preferred here for the same reason the ``target is None`` branch above
        # already prefers it. Only the reported reason changes: the stop, the
        # reset and the selected target are exactly what they were, so a genuinely
        # displaced run -- one where a carried run's own minted id differs, or
        # where nothing ended and a foreign run really is running -- still reports
        # ``plan_replaced``.
        replaced = carried is not None or carry_ended is None
        return Decision(
            state=EXECUTION_STATE_STOPPING,
            ownership=ownership,
            target=target,
            progress=progress,
            stop_reason=(EXECUTION_STOP_PLAN_REPLACED if replaced else carry_ended),
            reset_required=True,
        )

    # The carried run's own deadline, which affirmation re-anchors, rather than
    # the admitted publication's -- that one is frozen at admission and would
    # expire under a run Stage A is still actively republishing. Carry-forward
    # already ends a genuinely stale run, so for a carried run this is a backstop.
    stale = carried.stale_at(now) if carried is not None else target.stale_at(now)
    if stale:
        return Decision(
            state=EXECUTION_STATE_STOPPING if owned else EXECUTION_STATE_INHIBITED,
            ownership=ownership,
            target=target,
            progress=progress,
            stop_reason=EXECUTION_STOP_STALE_PLAN,
            reset_required=owned,
            inhibit_reason=None if owned else "stale_target",
            clear_stale_marker=clear_marker,
            notes=("the target is older than its freshness deadline",),
        )

    if now >= target.window_end:
        return Decision(
            state=EXECUTION_STATE_STOPPING if owned else EXECUTION_STATE_IDLE,
            ownership=ownership,
            target=target,
            progress=progress,
            stop_reason=EXECUTION_STOP_WINDOW_ENDED,
            reset_required=owned,
        )

    demand = demand_for(
        target,
        now=now,
        progress=progress,
        current_energy_kwh=current_energy_kwh,
        remaining_expected_pv_kwh=remaining_expected_pv_kwh,
        grid_charged_kwh=grid_charged_kwh,
        configured_budget_kwh=configured_budget_kwh,
        charge_efficiency=charge_efficiency,
    )

    if demand.reduction == EXECUTION_REDUCTION_TARGET_MET:
        # Stop now, whatever the device's own timer still says. A dispatch left
        # armed because a countdown has not expired is how a target gets exceeded.
        return Decision(
            state=EXECUTION_STATE_STOPPING if owned else EXECUTION_STATE_IDLE,
            ownership=ownership,
            target=target,
            demand=demand,
            progress=progress,
            stop_reason=EXECUTION_STOP_TARGET_REACHED,
            reset_required=owned,
        )

    if demand.reduction == EXECUTION_REDUCTION_BATTERY_CEILING:
        # The export moved every kilowatt-hour its plan authorised the battery to
        # move. Stop -- but say which bound bound, because "complete" would claim
        # the meter objective was met and it was not.
        return Decision(
            state=EXECUTION_STATE_STOPPING if owned else EXECUTION_STATE_IDLE,
            ownership=ownership,
            target=target,
            demand=demand,
            progress=progress,
            stop_reason=EXECUTION_STOP_BATTERY_CEILING,
            reset_required=owned,
            notes=(
                "the authorised battery movement for this export is spent; the "
                "meter objective is judged by the admitted quarter, not here",
            ),
        )

    if demand.reduction == EXECUTION_REDUCTION_BUDGET:
        # All the grid energy this plan approved has been bought. Stop, and let
        # Stage A decide whether more is worth buying -- that is an economic
        # question and this layer does not answer them.
        return Decision(
            state=EXECUTION_STATE_STOPPING if owned else EXECUTION_STATE_IDLE,
            ownership=ownership,
            target=target,
            demand=demand,
            progress=progress,
            stop_reason=EXECUTION_STOP_GRID_CEILING,
            reset_required=owned,
            notes=(
                "the approved grid energy for this run has been bought; awaiting a "
                "fresh economic decision rather than making one",
            ),
        )

    if demand.finished:
        # Reduced all the way to nothing by the headroom cap: hold, and let Stage A
        # decide whether the remaining energy is still worth buying.
        #
        # Its own reason since beta.24. It reported ``target_reached``, which stops
        # and resets identically but tells a reader the plan was met when in fact
        # the pack ran out of room -- and on a sunny capped run that is the
        # difference between "bought what was asked" and "stopped short".
        return Decision(
            state=EXECUTION_STATE_STOPPING if owned else EXECUTION_STATE_IDLE,
            ownership=ownership,
            target=target,
            demand=demand,
            progress=progress,
            stop_reason=EXECUTION_STOP_HEADROOM_REACHED,
            reset_required=owned,
            notes=(
                "reduced to zero by the Stage-A headroom constraint; awaiting a "
                "fresh economic decision rather than making one",
            ),
        )

    if not target.activatable_at(now):
        # The window has not opened. Everything is computed and published, and
        # nothing may be sent -- because on this hardware activation delivers
        # energy immediately, so "ready" and "go" cannot be the same state.
        return Decision(
            state=EXECUTION_STATE_PREPARED,
            ownership=ownership,
            target=target,
            demand=demand,
            progress=progress,
            request_kw=0.0,
            inhibit_reason=inhibit_reason,
            clear_stale_marker=clear_marker,
            notes=("the window has not opened; prepared but not activated",),
        )

    return Decision(
        state=EXECUTION_STATE_RUNNING if owned else EXECUTION_STATE_ARMED,
        ownership=ownership,
        target=target,
        demand=demand,
        progress=progress,
        request_kw=demand.required_kw,
        inhibit_reason=inhibit_reason,
        clear_stale_marker=clear_marker,
    )


def recovered(decision: Decision) -> Decision:
    """Return ``decision`` marked as a post-restart reconstruction.

    A restart must never replay a target from the beginning. Progress is rebuilt
    from persisted evidence, so what is left is what is left -- but the fact that
    it was reconstructed rather than watched is worth carrying, because a reader
    weighing a deviation should know which it is.
    """
    return replace(
        decision, notes=(*decision.notes, "progress reconstructed after a restart")
    )


def control_intent_for(
    decision: Decision,
    *,
    floor_soc_percent: float,
    ceiling_soc_percent: float | None,
    horizon_minutes: int,
    target_day: date,
    start_index: int,
    built_at: datetime,
    max_charge_kw: float | None = None,
) -> ControlIntent | None:
    """Return the command Stage B wants, or ``None`` to leave the path alone.

    **This is the wire beta.19 was missing.** Stage B computed a power that reached
    no actuator: the command was built from the Phase-3 reserve-guard plan, which
    never charges, so flipping the barrier would have armed a discharge and ignored
    the economic plan entirely.

    Three properties make the direction guarantee structural rather than careful:

    * the only action this function can return is ``ACTION_CHARGE``. There is no
      branch that produces a discharge and no parameter that could select one;
    * ``None`` for everything else -- ``serve_load`` keeps the existing
      reserve-guard behaviour untouched, ``net_export`` is executed by
      ``decide_export`` instead (Dispatch mode 2, positive power), and a
      hold, a refusal or a prepared decision produce no command at all rather than
      the opposite one;
    * energy is expressed as an **unsigned** magnitude over the interval, which the
      device layer maps to ``CHARGE_FAMILY``. Direction is the family, never a
      sign. The raw dispatch surface takes signed power with the opposite
      convention and Alpha EMS never writes it.

    ``ceiling_soc_percent`` is carried through rather than derived here: a charge
    with no establishable ceiling must be refused, and the refusal belongs at the
    device boundary where the cutoff is actually computed.
    """
    if not decision.wants_command:
        return None
    target = decision.target
    if target is None or target.intent != EXECUTION_INTENT_GRID_CHARGE:
        return None
    if not target.activatable_at(built_at):
        # Belt and braces: ``wants_command`` already excludes ``prepared``, and
        # this says the same thing about the window a second time. A single guard
        # on the one path that can move energy early is a guard with a hole in it.
        return None
    power_kw = max(0.0, decision.request_kw)
    # ``0 <= x < inf`` is False for NaN and infinity, so only a finite limit applies.
    if max_charge_kw is not None and 0.0 <= max_charge_kw < float("inf"):
        # ``request_kw`` comes from the rolling rate, which is not bounded by the
        # inverter; no charge command may exceed the pack's maximum charge power.
        power_kw = min(power_kw, max_charge_kw)
    if power_kw <= 0.0:
        return None
    if target.purchase_reason not in PURCHASE_REASONS:
        return None
    return ControlIntent(
        action=ACTION_CHARGE,
        energy_ac_kwh=power_kw * INTERVAL_HOURS,
        average_power_kw=power_kw,
        interval_hours=INTERVAL_HOURS,
        floor_soc_percent=floor_soc_percent,
        energy_limit_bound=False,
        horizon_minutes=horizon_minutes,
        target_day=target_day,
        start_index=start_index,
        built_at=built_at,
        reason=target.purpose,
        policy="stage_b",
        policy_version=1,
        ceiling_soc_percent=ceiling_soc_percent,
    )


def quarter_intent_for(
    quarter: CarriedQuarter,
    *,
    battery_power_kw: float,
    floor_soc_percent: float,
    ceiling_soc_percent: float | None,
    horizon_minutes: int,
    target_day: date,
    start_index: int,
    built_at: datetime,
    holds_at_zero: bool = False,
    gated_open: bool = False,
) -> ControlIntent | None:
    """Return the command an **open quarter** wants, or ``None``.

    ``gated_open`` is the mode-1 flag. Only while it is true does a
    ``pv_only_charge`` quarter build a (charge) command; closed, it returns
    ``None`` exactly as before, so nothing is planned or sent for it.

    **The quarter is the execution object, and since beta.29 that is true of both
    intents.** beta.27 said so and implemented it for ``net_export`` only: a charge
    still went through :func:`control_intent_for`, which needs
    :attr:`Decision.wants_command` and therefore a carried run with an actionable
    window. So an open *charge* quarter whose parent run had ended produced no
    command at all -- the beta.26 skipped-quarter fault, still live, merely masked
    because charge runs usually span several quarters and get affirmed.

    A run ending is not an event this function knows about. That is the point: the
    quarter carries its own frozen intent, its own targets and its own provenance,
    so ``CarriedRun`` may end, roll or be ``None`` without stopping the quarter that
    is already open.

    Three properties, and they are what keep the direction interlock structural:

    * the action is chosen from the quarter's **frozen** intent and nothing else --
      ``net_export`` discharges, ``grid_charge`` charges, and every other intent
      returns ``None`` rather than a guess (``pv_only_charge`` included unless the
      mode-1 flag is open, see ``gated_open``). An intent carries a surface; an action
      carries only a direction, which is the distinction the beta.27 routing trap
      turned on;
    * it takes a :class:`CarriedQuarter` as its first positional argument, so
      "no quarter, no command" is true by construction rather than by a caller
      remembering to check;
    * :func:`control_intent_for` is **untouched** and still cannot return anything
      but ``ACTION_CHARGE``. It remains the path for a publication with no quarter
      schedule -- anything written before beta.27 -- and for the prepared and
      no-quarter cases.

    ``battery_power_kw`` arrives **already clamped** by :mod:`.dispatch`, in the
    documented order, as an unsigned magnitude. Nothing is recomputed here: this
    assembles a command, and a second copy of the clamp arithmetic is a second thing
    to keep in step.

    The two cutoffs are not interchangeable and are passed separately for that
    reason. Measured on the real installation: a **charge** cutoff is an *upper*
    state of charge, and a **discharge** cutoff is a *lower* one. Handing a charge
    the discharge floor would write "stop at 21 %" to a pack already at 61 %.
    """
    # The action map also names intents that only a stop reads (pv_only_charge), so
    # a command is built for the live-dispatch intents alone -- and for the gated
    # intent only while the mode-1 flag is open.
    gated = gated_open and quarter.intent in CONTROL_GATED_DISPATCH_SIGNS
    if quarter.intent not in CONTROL_LIVE_DISPATCH_INTENTS and not gated:
        return None
    action = EXECUTION_INTENT_ACTIONS.get(quarter.intent)
    if action not in (ACTION_CHARGE, ACTION_DISCHARGE):
        return None
    power_kw = max(0.0, battery_power_kw)
    # **The zero refusal is kept, and the hold is admitted beside it rather than
    # through it. beta.36.**
    #
    # Returning ``None`` for a zero power was right while zero meant "there is
    # nothing here": the caller then had no intent, ``evaluate`` reported unsafe
    # with ``nothing_to_command``, and on an *owned live* dispatch that unsafe
    # verdict was promoted to ``safety`` -- an unsuppressable total abort. On
    # 2026-08-31 that destroyed a charge campaign whose only fault was that
    # production had covered the row.
    #
    # So a caller that *knows* the row is resting says so, and gets a command it
    # can send. A caller that does not still gets ``None``, and the refusal keeps
    # its old meaning for every path that has not been taught the difference.
    if power_kw <= 0.0 and not holds_at_zero:
        return None
    if (
        action == ACTION_CHARGE
        and not holds_at_zero
        and not gated
        and quarter.purchase_reason not in PURCHASE_REASONS
    ):
        # A charge row needs a class or plan reason: ``stage_b_quarter`` alone
        # never justifies a buy. A PV-only charge buys nothing (mode 1 cannot
        # import for the battery), so it needs none.
        return None
    if holds_at_zero:
        power_kw = 0.0
    return ControlIntent(
        action=action,
        energy_ac_kwh=power_kw * INTERVAL_HOURS,
        average_power_kw=power_kw,
        interval_hours=INTERVAL_HOURS,
        floor_soc_percent=floor_soc_percent,
        energy_limit_bound=False,
        horizon_minutes=horizon_minutes,
        target_day=target_day,
        start_index=start_index,
        built_at=built_at,
        reason=quarter.intent,
        policy="stage_b_quarter",
        policy_version=1,
        # **Only a charge has a ceiling, and only a charge may.** A discharge's
        # device backstop is the floor above; a ceiling there would be the wrong
        # bound in the wrong direction. ``None`` for a charge is not a licence to
        # substitute anything either -- the device layer refuses a charge whose
        # ceiling cannot be established.
        ceiling_soc_percent=(ceiling_soc_percent if action == ACTION_CHARGE else None),
        holds_at_zero=holds_at_zero,
    )


def battery_power_for_export_kw(
    *, grid_target_kw: float, house_load_kw: float
) -> float:
    """Return the battery power a net export needs, given the load beneath it.

    Measured on the live installation: 1.3 kW of intended export against 0.9 kW of
    house load needs 2.2 kW of battery. Recomputed every refresh, because the load
    moves and a figure fixed at the start of the run stops being true immediately.

    Introduced shadow-only in beta.19, so the arithmetic was reviewable before
    anything could act on it. Since beta.27 export is executed by
    ``decide_export`` in Dispatch mode 2 with a positive power, gated by
    ``allow_battery_export`` and the export permission check.
    """
    return max(0.0, grid_target_kw) + max(0.0, house_load_kw)


def serve_load_power_kw(*, house_load_kw: float, remaining_kw: float) -> float:
    """Return the discharge that covers the house without exporting.

    Load avoidance is bounded by the load: discharging past it sends energy across
    the meter, which is a different intent with different economics and is not this
    one. The export-safety bound applies on top, downstream.
    """
    return max(0.0, min(max(0.0, house_load_kw), max(0.0, remaining_kw)))


def as_dict(
    decision: Decision,
    *,
    mode: str,
    executed: bool,
    objective: tuple[float, str] | None = None,
    running_row_kw: float | None = None,
) -> dict[str, Any]:
    """Return the diagnostics view of one decision.

    ``running_row_kw`` is the export power of the running quarter's open plan
    row (diagnostics only; the caller owns the plan), published beside
    ``rolling_required_kw`` so a reader sees which figure is the basis.

    Bounded scalars only, and every Stage-A expectation sits beside what actually
    happened -- a deviation should be readable rather than something a reader has
    to compute. ``applied_kw`` and ``executed`` are what the caller reports for
    *this* decision: zero and false when nothing was sent, which is every shadow
    refresh and every Live refresh that commanded nothing. They stopped being
    constants in beta.24 and this docstring described them as constants until
    beta.33.
    """
    target = decision.target
    demand = decision.demand
    progress = decision.progress
    return {
        "mode": mode,
        "state": decision.state,
        # **Everything from here to ``target`` is frozen at admission.** These are
        # read off the publication Stage B accepted, which a carried run holds by
        # reference for its whole life -- so ``revision`` is the revision that
        # publication carried when it was admitted and does not track the live one,
        # and ``stale_after`` is the admission-time deadline rather than the live
        # one. A real snapshot showed 13 here beside 2 in ``carried.run``: both
        # correct, counting different things.
        "admitted_publication_rule": (
            "plan_id, revision, intent, purpose, window_start, window_end, "
            "issued_at, stale_after and target are the Stage-A publication this "
            "run was admitted from, frozen at admission and never re-read. "
            "revision counts how many times Stage A had materially revised that "
            "publication before Stage B accepted it. for the live figures see "
            "carried.publication for what Stage A says now, and carried.run for "
            "the run Stage B is executing -- carried.run.revision counts material "
            "changes since admission and carried.run.stale_after is the deadline "
            "re-anchored by every affirmation"
        ),
        "plan_id": None if target is None else target.plan_id,
        "revision": None if target is None else target.revision,
        "intent": None if target is None else target.intent,
        "purpose": None if target is None else target.purpose,
        "window_start": None if target is None else target.window_start.isoformat(),
        "window_end": None if target is None else target.window_end.isoformat(),
        "issued_at": (
            None
            if target is None or target.issued_at is None
            else target.issued_at.isoformat()
        ),
        "stale_after": (
            None
            if target is None or target.stale_after is None
            else target.stale_after.isoformat()
        ),
        "target": (
            None
            if target is None
            else {
                "battery_target_kwh": round(target.battery_target_kwh, 3),
                "grid_target_kwh": (
                    None
                    if target.grid_target_kwh is None
                    else round(target.grid_target_kwh, 3)
                ),
                "average_power_kw": round(target.average_power_kw, 3),
                "first_power_kw": round(target.first_power_kw, 3),
                "expected_pv_production_kwh": target.expected_pv_production_kwh,
                "expected_house_load_kwh": target.expected_house_load_kwh,
                "expected_pv_to_battery_kwh": target.expected_pv_to_battery_kwh,
                "expected_grid_to_battery_kwh": target.expected_grid_to_battery_kwh,
                "charge_source": target.charge_source,
                "required_headroom_kwh": target.required_headroom_kwh,
                "max_end_energy_kwh": target.max_end_energy_kwh,
                "headroom_until": (
                    None
                    if target.headroom_until is None
                    else target.headroom_until.isoformat()
                ),
                "headroom_constrained": target.constrained,
                # beta.56: why the triple above is absent, when it is.
                "headroom_reason": target.headroom_reason,
            }
        ),
        "progress": (
            None
            if progress is None
            else {
                "battery_realized_kwh": round(progress.realized_kwh, 3),
                "battery_realized_basis": progress.basis,
                "battery_realized_quality": progress.quality,
                # **The objective, at the boundary the objective is stated at.**
                # beta.35, and the field above is why it is needed: that one is
                # battery-side whatever the run is for, so an export published its
                # meter objective's progress as a battery figure that a charge-only
                # accumulator had already reduced to zero. A charge and an export
                # are judged on different quantities and now say which.
                "objective_realized_kwh": (
                    None if objective is None else round(objective[0], 3)
                ),
                "objective_boundary": None if objective is None else objective[1],
                "current_quarter_energy_kwh": (
                    None
                    if progress.current_quarter_kwh is None
                    else round(progress.current_quarter_kwh, 3)
                ),
                "accumulated_kwh": (
                    None
                    if progress.accumulated_kwh is None
                    else round(progress.accumulated_kwh, 3)
                ),
                "soc_delta_kwh": (
                    None
                    if progress.soc_delta_kwh is None
                    else round(progress.soc_delta_kwh, 3)
                ),
                "remaining_battery_kwh": (
                    None if demand is None else round(demand.remaining_kwh, 3)
                ),
                "remaining_minutes": (
                    None if demand is None else round(demand.remaining_minutes, 1)
                ),
                "ahead_or_behind_kwh": (
                    None if demand is None else round(demand.ahead_kwh, 3)
                ),
                # The basis the figure above (and the remaining energy) is on.
                "ahead_or_behind_basis": None if demand is None else demand.basis,
            }
        ),
        "power": (
            None
            if demand is None
            else {
                "stage_a_mean_kw": None if target is None else target.average_power_kw,
                "stage_a_first_kw": None if target is None else target.first_power_kw,
                "rolling_required_kw": round(demand.rolling_kw, 3),
                # Which figure ``rolling_required_kw`` is, and what the running
                # quarter's open plan row asked, so the two can be compared.
                "basis": (
                    "campaign_window_rolling"
                    if target is not None
                    and target.intent == EXECUTION_INTENT_NET_EXPORT
                    else None
                ),
                "running_row_kw": (
                    0.0 if running_row_kw is None else round(running_row_kw, 3)
                ),
                "headroom_ceiling_kw": (
                    None if demand.ceiling_kw is None else round(demand.ceiling_kw, 3)
                ),
                "requested_kw": round(decision.request_kw, 3),
                "projected_end_energy_kwh": (
                    None
                    if demand.projected_end_kwh is None
                    else round(demand.projected_end_kwh, 3)
                ),
                "projected_end_energy_rule": (
                    "projected stored energy in the pack at the end of the "
                    "window, DC, if the requested power is held: stored energy "
                    "now plus the energy still to deliver, converted from AC "
                    "exactly once. the remaining delivery already includes the "
                    "production Stage A expects to store, so expected production "
                    "is not added again. null means the conversion could not be "
                    "made, never zero. above the pack ceiling means the target "
                    "does not fit, which is information rather than a fault"
                ),
                "reduction_reason": demand.reduction,
                # **An attribution estimate, and the name says so.** There is no
                # physical grid-to-battery channel to meter: the meter sees one net
                # figure and cannot say which electron reached the pack. Production
                # is credited first and the grid second, which is the order Stage A
                # published the ceiling in, so the two are in the same terms.
                "grid_charged_kwh_estimate": (
                    None
                    if demand.grid_charged_kwh is None
                    else round(demand.grid_charged_kwh, 3)
                ),
                "grid_cap_kwh": (
                    None
                    if demand.grid_cap_kwh is None
                    else round(demand.grid_cap_kwh, 3)
                ),
                "grid_remaining_kwh": (
                    None
                    if demand.grid_cap_kwh is None
                    else round(
                        max(
                            0.0,
                            demand.grid_cap_kwh - (demand.grid_charged_kwh or 0.0),
                        ),
                        3,
                    )
                ),
                "grid_attribution_rule": (
                    "an estimate from the measured balance, not a meter reading. "
                    "grid_share = max(0, battery_charge - max(0, pv - house_load)), "
                    "integrated and monotonic by construction. a cap of null means "
                    "unconstrained, never zero"
                ),
                # Zero in this release, and it says so: the barrier is closed and
                # no command is reachable.
                "applied_kw": 0.0,
                "executed": executed,
            }
        ),
        "ownership": {
            "state": decision.ownership,
            "clear_stale_marker": decision.clear_stale_marker,
        },
        "result": {
            "stop_reason": decision.stop_reason,
            "reset_required": decision.reset_required,
            "inhibit_reason": decision.inhibit_reason,
        },
        "notes": list(decision.notes),
        "execution_scope": (
            "since beta.24 this is the one path that can execute. beta.27 executes "
            "two intents: grid_charge, and net_export inside an admitted quarter. "
            "in shadow it computes the command a live run would send and sends "
            "none, so applied_kw is zero. in live either of those two may be sent "
            "on the dispatch mode 2 surface; serve_load, the reserve guard's "
            "discharge, curtailment and modes 6/7 are refused twice over. the "
            "field was called controls_nothing while that was true of every release"
        ),
    }
