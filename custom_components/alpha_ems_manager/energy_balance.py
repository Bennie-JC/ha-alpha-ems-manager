"""Optional energy-balance sanity check.

After sign normalisation the instantaneous flows should roughly satisfy::

    PV + grid import + battery discharge  ~=  house load + battery charge + grid export

This is a *data-quality signal*, not a metering settlement. It never rejects a
learning interval; it only feeds the confidence score and diagnostics.

Why a single sample is not enough
---------------------------------

The four sources do not share a clock. A house-load template sensor can publish
a fresh 1197 W the instant a kettle switches on, while the battery and grid
meters still report the pre-kettle world for a few seconds. The identity then
reads ``supply 9 W vs demand 1197 W`` -- a 99 % error produced entirely by
timing, with nothing whatsoever wrong with the configuration.

Two mechanisms separate that from a real fault:

**Coherence gating** rejects samples whose sources are too far apart in time, or
where one has stopped reporting altogether. Such samples are *skipped*: not
counted as a pass, not counted as a failure, and never warned about. This
catches a dead or badly lagging source.

One source is exempt from that gate, under a condition narrow enough to state
exactly: see :func:`measure_coherence` and ``quiescent_entity_ids``.

**Sustained-failure debounce** is what actually filters transients. A load step
resolves within seconds, so it can produce at most one failing sample at the
one-minute sampling cadence. A wrong sign convention or a mis-selected entity
fails *every* sample. Requiring several consecutive coherent failures before
warning therefore keeps the check sensitive to real faults while silent about
timing noise.

Why the identity cannot close exactly
-------------------------------------

Once the timing artefacts are gone, a residual remains, and it is physical. The
six flows are not all measured at the same electrical boundary: on a hybrid
inverter PV and battery power are DC-side quantities, while house load and grid
are AC-side ones. Energy crossing that boundary is reduced by the conversion
stage, and the inverter's own auxiliary draw is supplied from one of the sources
without ever appearing as house load. The grid and house-load figures may also
come from two different instruments.

:func:`evaluate_balance` therefore compares the residual against an allowance
built from those three causes rather than against a flat percentage.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime

from .const import (
    BALANCE_ABSOLUTE_FLOOR_W,
    BALANCE_BASE_ALLOWANCE_W,
    BALANCE_CONVERSION_LOSS_FRACTION,
    BALANCE_GROSS_FAULT_FLOOR_W,
    BALANCE_GROSS_FAULT_MULTIPLE,
    BALANCE_LOAD_STEP_W,
    BALANCE_MAX_SOURCE_AGE_SECONDS,
    BALANCE_MAX_SOURCE_SKEW_SECONDS,
    BALANCE_METERING_TOLERANCE,
    BALANCE_MODE_ACTIVE_W,
    BALANCE_REGIME_COMMAND_TRANSITION,
    BALANCE_REGIME_LOAD_TRANSITION,
    BALANCE_REGIME_STEADY_STATE,
    BALANCE_SUSTAINED_FAILURES,
    BALANCE_TRANSITION_SECONDS,
    COHERENCE_ACTION_HOLD,
    COHERENCE_ACTION_NONE,
    COHERENCE_ACTION_STOP,
    COHERENCE_EXPIRED,
    COHERENCE_HOLDING,
    COHERENCE_OK,
    CONTROL_COHERENCE_GRACE_TICKS,
    CONTROL_MAX_SOURCE_AGE_SECONDS,
    DISPATCH_POWER_DEADBAND_KW,
    SAFETY_SAMPLE_SECONDS,
)
from .normalization import PowerFlows

#: Outcome of one attempted balance evaluation.
OUTCOME_PASSED = "passed"
OUTCOME_FAILED = "failed"
OUTCOME_SKIPPED_INCOHERENT = "skipped_incoherent"
OUTCOME_UNAVAILABLE = "unavailable"

#: Which term of the allowance is the largest, for diagnostics.
REASON_BASE = "base_allowance"
REASON_CONVERSION = "conversion_loss"
REASON_METERING = "metering"

#: Why a sample was skipped instead of judged. Reported so a high skip rate can
#: be attributed to the right cause: sources that disagree about *when* they are
#: describing, versus a single source that has stopped publishing altogether.
SKIP_SOURCE_SKEW = "source_skew"
SKIP_STALE_SOURCE = "stale_source"

#: Mode label for a system with nothing meaningful flowing.
MODE_IDLE = "idle"

#: Upper edges of the AC-power bands failures are attributed to, in watts.
#:
#: Bounded, like the mode labels, so the tallies cannot grow with runtime. The
#: point is not the bands themselves but what comparing them reveals: a residual
#: caused by a fixed offset between two instruments shrinks as a share of the
#: allowance when power rises, while one caused by a mis-selected or mis-signed
#: source grows with it. A pass rate cannot tell those apart. This can.
BALANCE_POWER_BAND_EDGES_W: tuple[float, ...] = (500.0, 2000.0, 5000.0)

#: How many recent eligible samples the windowed failure count looks back over.
#:
#: The consecutive-failure counter that drives the warning has a known blind
#: spot: a fault that alternates with a pass never reaches three in a row, so it
#: never warns, while still halving the pass rate. This is the statistic that
#: would see it. Reporting only -- it changes no verdict and raises no warning.
BALANCE_FAILURE_WINDOW = 20


@dataclass(frozen=True, slots=True)
class SourceCoherence:
    """How well aligned in time the participating sources are."""

    #: Spread between the newest and oldest source report, in seconds.
    skew_seconds: float
    #: Age of the oldest source report, in seconds.
    oldest_age_seconds: float
    #: Number of sources that contributed a timestamp.
    source_count: int
    #: Entity that reported least recently, when the caller supplied names. This
    #: is the single most useful field for diagnosing a high skip rate: it names
    #: the source that is holding the comparison back instead of leaving the user
    #: to guess which of four sources publishes too slowly.
    oldest_entity_id: str | None = None
    #: Sources deliberately left out of the timing comparison because they
    #: contribute exactly zero to the identity. Recorded rather than silently
    #: dropped: an exemption that does not appear in diagnostics is
    #: indistinguishable from a source nobody noticed was missing.
    quiescent_entity_ids: tuple[str, ...] = ()

    @property
    def coherent(self) -> bool:
        """Return whether the sources are aligned enough to compare."""
        if self.source_count < 2:
            # With a single timestamped source there is nothing to be skewed
            # against, so the sample is accepted on its age alone.
            return self.oldest_age_seconds <= BALANCE_MAX_SOURCE_AGE_SECONDS
        return (
            self.skew_seconds <= BALANCE_MAX_SOURCE_SKEW_SECONDS
            and self.oldest_age_seconds <= BALANCE_MAX_SOURCE_AGE_SECONDS
        )

    @property
    def skip_reason(self) -> str | None:
        """Return why this sample cannot be judged, or ``None`` when it can.

        Age is tested first because it is the stronger statement: a source that
        has not published for five minutes has stopped reporting, whereas skew
        alone only means the sources are describing different instants.
        """
        if self.coherent:
            return None
        if self.oldest_age_seconds > BALANCE_MAX_SOURCE_AGE_SECONDS:
            return SKIP_STALE_SOURCE
        return SKIP_SOURCE_SKEW

    def as_dict(self) -> dict[str, object]:
        """Return a plain mapping for the diagnostics payload."""
        return {
            "skew_seconds": round(self.skew_seconds, 1),
            "oldest_age_seconds": round(self.oldest_age_seconds, 1),
            "source_count": self.source_count,
            "coherent": self.coherent,
            "skip_reason": self.skip_reason,
            "oldest_entity_id": self.oldest_entity_id,
            "quiescent_entity_ids": list(self.quiescent_entity_ids),
        }


def measure_coherence(
    reported_at: list[datetime],
    now: datetime,
    entity_ids: list[str] | None = None,
    quiescent_entity_ids: tuple[str, ...] = (),
) -> SourceCoherence:
    """Return the timing spread of the sources that produced a reading.

    ``entity_ids`` is optional and, when given, is positionally parallel to
    ``reported_at`` so the laggard can be named. It stays optional because the
    timing arithmetic is worth testing without a state machine in the way.

    ``quiescent_entity_ids`` names sources the caller has already left out of
    ``reported_at`` because they contribute exactly zero to the identity. They
    are recorded on the result and take no part in the arithmetic.

    Why a source may be left out at all
    -----------------------------------

    The age gate answers one question: *may this source's value have changed
    since it was last published?* For a source whose current, readable value is
    exactly ``0``, that question cannot change the verdict, because the term it
    contributes to the identity is exactly zero however old the publication is.
    Nothing is fabricated by including it, and its timestamp is therefore not
    evidence about the snapshot.

    The residual risk is that the source's *true* value is no longer zero while
    it has stopped saying so. That case is self-announcing rather than hidden:
    substituting ``0`` for a true generation ``P`` makes ``supply`` short by
    exactly ``P``, so the sample fails by ``P``. It can never spuriously pass.
    Below the physical allowance the substitution is by definition not
    diagnostic; above it, the check reports a failure. Either way the safe
    direction is preserved.

    That argument holds only for a value of *exactly* zero. A stale ``5 W``
    injects five fabricated watts of supply, and any band drawn around zero
    would be a threshold with no physical quantity behind it. A stale positive
    reading is worse still: it contributes a real term that can cancel a genuine
    fault in either direction, which is precisely the failure this check exists
    to catch. Hence: exactly zero, or no exemption.

    A source that is *unreadable* -- ``unavailable``, ``unknown``, a bad unit --
    is not a zero. It never reaches this function, because a snapshot missing a
    component yields no verdict at all.
    """
    if not reported_at:
        return SourceCoherence(
            skew_seconds=0.0,
            oldest_age_seconds=0.0,
            source_count=0,
            quiescent_entity_ids=quiescent_entity_ids,
        )
    newest = max(reported_at)
    oldest = min(reported_at)
    oldest_entity_id: str | None = None
    if entity_ids is not None and len(entity_ids) == len(reported_at):
        oldest_entity_id = entity_ids[reported_at.index(oldest)]
    return SourceCoherence(
        skew_seconds=max(0.0, (newest - oldest).total_seconds()),
        oldest_age_seconds=max(0.0, (now - oldest).total_seconds()),
        source_count=len(reported_at),
        oldest_entity_id=oldest_entity_id,
        quiescent_entity_ids=quiescent_entity_ids,
    )


def infer_balance_mode(flows: PowerFlows) -> str:
    """Return a short label for what the system is currently doing.

    Diagnostics only -- no entity, no decision depends on this. It exists so a
    residual can be attributed to an operating mode: a mismatch that appears
    only while the battery is converting points somewhere quite different from
    one that is present on plain grid import.

    The label reads ``sources->sinks``, for example ``pv+battery->house`` or
    ``grid->house+battery``. Direction disambiguates the shared names.
    """

    def active(candidates: tuple[tuple[str, float | None], ...]) -> list[str]:
        """Return the names of the flows carrying meaningful power."""
        return [
            name
            for name, value in candidates
            if value is not None and value >= BALANCE_MODE_ACTIVE_W
        ]

    active_sources = active(
        (
            ("pv", flows.pv_w),
            ("grid", flows.grid_import_w),
            ("battery", flows.battery_discharge_w),
        )
    )
    active_sinks = active(
        (
            ("house", flows.house_load_w),
            ("battery", flows.battery_charge_w),
            ("grid", flows.grid_export_w),
        )
    )
    if not active_sources and not active_sinks:
        return MODE_IDLE
    return f"{'+'.join(active_sources) or 'none'}->{'+'.join(active_sinks) or 'none'}"


@dataclass(frozen=True, slots=True)
class ControlCoherence:
    """Whether live measurements are fit to **actuate** on, and for how long not.

    **A second, tighter question than :attr:`SourceCoherence.coherent`, and it
    needs to be.** ``BALANCE_MAX_SOURCE_AGE_SECONDS`` is 300 and was calibrated
    for *diagnostics* -- comparing accumulated energy over a quarter. Reused as an
    actuator threshold it would accept a five-minute-old photovoltaic reading as
    the basis for a live setpoint, which is not a bound at all on a controller
    that corrects every sixty seconds.

    **Counted in physical ticks, never in economic refreshes.** Two economic
    refreshes is about thirty minutes -- longer than the twenty-minute device
    dead-man it is supposed to sit inside, so the device would end the run before
    the controller decided to. Three sixty-second ticks is 180 seconds: fifteen
    percent of the dead-man and twenty percent of one quarter, so the economic
    cadence is not in the loop at all.
    """

    state: str
    #: When the current run of unusable samples began. ``None`` while healthy.
    bad_since: datetime | None
    #: How many consecutive physical ticks have been unusable.
    bad_ticks: int
    #: The bound, in seconds, so a reader never has to multiply it out.
    grace_seconds: float
    #: What the controller did about it this tick.
    action: str
    #: The last tick whose measurements were fit to actuate on.
    last_coherent_tick: datetime | None
    #: Which condition failed, for diagnosis. ``None`` while healthy.
    reason: str | None = None

    @property
    def usable(self) -> bool:
        """Return whether a new setpoint may be calculated this tick."""
        return self.state == COHERENCE_OK

    @property
    def expired(self) -> bool:
        """Return whether the grace period is spent and the run must stop."""
        return self.state == COHERENCE_EXPIRED

    @property
    def may_rearm_deadman(self) -> bool:
        """Return whether the device dead-man may be re-armed.

        **Only while coherent, and this is deterministic rather than a judgement
        call.** Re-arming on measurements the controller does not trust is exactly
        "keep the run alive indefinitely while blind", which is the thing the
        grace period exists to prevent. So a scheduled re-arm falling due during a
        hold is refused and the run is stopped on that tick, without waiting out
        the remaining grace.

        The two timers cannot race: at 180 seconds against about twenty minutes
        the deliberate stop always comes first, and this covers the case where a
        re-arm happens to land inside the window.
        """
        return self.state == COHERENCE_OK

    def as_dict(self) -> dict[str, object]:
        """Return the bounded diagnostics form."""
        return {
            "coherence_state": self.state,
            "coherence_bad_since": (
                None if self.bad_since is None else self.bad_since.isoformat()
            ),
            "coherence_bad_ticks": self.bad_ticks,
            "coherence_grace_seconds": self.grace_seconds,
            "coherence_action": self.action,
            "last_coherent_physical_tick": (
                None
                if self.last_coherent_tick is None
                else self.last_coherent_tick.isoformat()
            ),
            "coherence_reason": self.reason,
            "coherence_rule": (
                "counted in sixty-second physical ticks, not economic refreshes: "
                "the bound must be materially shorter than the device dead-man, "
                "and the economic cadence must not decide how long an unreliable "
                "measurement is tolerated"
            ),
        }


#: The resting value, for a controller that has not yet ticked.
COHERENCE_UNKNOWN = ControlCoherence(
    state=COHERENCE_OK,
    bad_since=None,
    bad_ticks=0,
    grace_seconds=CONTROL_COHERENCE_GRACE_TICKS * SAFETY_SAMPLE_SECONDS,
    action=COHERENCE_ACTION_NONE,
    last_coherent_tick=None,
)


def control_coherence(
    *,
    previous: ControlCoherence | None,
    now: datetime,
    coherence: SourceCoherence | None,
    sources_available: bool,
    identity_ok: bool = True,
) -> ControlCoherence:
    """Return the control-grade coherence state for this physical tick.

    Pure and total. Given the previous state and this tick's readings it decides
    hold, resume or stop -- and nothing else. In particular it **never invents a
    fallback** photovoltaic, house or grid figure: an unusable reading produces a
    hold, not a guess.

    Four ways a tick can be unusable, and a gross identity contradiction takes the
    **same** path as a stale one: hold, then stop if it persists. It is tempting to
    treat a provably wrong reading more harshly than a merely late one, but the
    energy identity has its own tolerance and a single blip is not evidence that
    control has been lost -- and the grace period is already only 180 seconds.
    """
    grace = CONTROL_COHERENCE_GRACE_TICKS * SAFETY_SAMPLE_SECONDS
    last_ok = None if previous is None else previous.last_coherent_tick

    reason: str | None = None
    if not sources_available:
        reason = "source_unavailable"
    elif not identity_ok:
        reason = "energy_identity"
    elif coherence is None:
        reason = "no_reading"
    elif coherence.oldest_age_seconds > CONTROL_MAX_SOURCE_AGE_SECONDS:
        reason = "stale_beyond_control_age"
    elif (
        coherence.source_count >= 2
        and coherence.skew_seconds > BALANCE_MAX_SOURCE_SKEW_SECONDS
    ):
        reason = "skew"

    if reason is None:
        return ControlCoherence(
            state=COHERENCE_OK,
            bad_since=None,
            bad_ticks=0,
            grace_seconds=grace,
            action=COHERENCE_ACTION_NONE,
            last_coherent_tick=now,
        )

    bad_ticks = 1 if previous is None else previous.bad_ticks + 1
    bad_since = (
        now if previous is None or previous.bad_since is None else previous.bad_since
    )
    # **At the third bad tick, not after it.** Three ticks of untrusted control is
    # the bound; spending a fourth would be tolerating 240 seconds while claiming
    # 180. The stricter reading is the one a safety bound should take.
    if bad_ticks >= CONTROL_COHERENCE_GRACE_TICKS:
        return ControlCoherence(
            state=COHERENCE_EXPIRED,
            bad_since=bad_since,
            bad_ticks=bad_ticks,
            grace_seconds=grace,
            action=COHERENCE_ACTION_STOP,
            last_coherent_tick=last_ok,
            reason=reason,
        )
    return ControlCoherence(
        state=COHERENCE_HOLDING,
        bad_since=bad_since,
        bad_ticks=bad_ticks,
        grace_seconds=grace,
        action=COHERENCE_ACTION_HOLD,
        last_coherent_tick=last_ok,
        reason=reason,
    )


@dataclass(frozen=True, slots=True)
class BalanceSample:
    """One evaluation of the energy-balance identity."""

    supply_w: float
    demand_w: float
    residual_w: float
    relative_error: float
    within_tolerance: bool
    #: Largest residual the physics permits for these flows, in watts.
    allowed_residual_w: float = 0.0
    #: Gross DC-side power, the quantity the conversion-loss term scales with.
    dc_power_w: float = 0.0
    #: AC-side power scale, the quantity the metering term scales with.
    ac_power_w: float = 0.0
    #: Which allowance term dominates, one of the ``REASON_*`` constants.
    tolerance_reason: str = REASON_BASE
    #: Operating-mode label from :func:`infer_balance_mode`.
    mode: str = MODE_IDLE
    #: The normalised flows this verdict was reached from.
    flows: PowerFlows | None = None
    coherence: SourceCoherence | None = None
    #: How long ago the battery setpoint was last written, in seconds, or ``None``
    #: when this integration has never written one this session.
    seconds_since_dispatch_write: float | None = None
    #: How far the setpoint moved at that write, signed, in kW. ``None`` for the
    #: same reason.
    setpoint_delta_kw_since_previous: float | None = None
    #: How far the house load moved since the previous sample, signed, in watts.
    #: ``None`` when there is no previous reading.
    house_load_delta_w_since_previous: float | None = None

    @property
    def regime(self) -> str:
        """Return which population this sample belongs to.

        **beta.34, and it attributes rather than excuses.** The residuals on the
        reference installation are two distinct populations and neither is a
        fault: one is the meters catching a kilowatt-scale ramp mid-flight, the
        other is a proportional DC/AC boundary term that grows with power --
        41 W of excess per failed sample in the 500-2000 W band against 412 W in
        the 2000-5000 W band. Reported as one number they look like one problem
        with a tolerance that is slightly too tight, which is exactly the reading
        that leads to widening it.

        A transition either way: recently written, **or** moved by more than the
        dispatch deadband. The second clause catches the sample immediately after
        a large step even if the write is already outside the window, and the
        first catches the settling that follows a small one.

        A house-load step larger than ``BALANCE_LOAD_STEP_W`` is checked first
        and wins over both: the grid meter and the inverter register refresh a
        few seconds apart, so the step leaves a skew residual whatever the
        battery did.
        """
        load_delta = self.house_load_delta_w_since_previous
        if load_delta is not None and abs(load_delta) > BALANCE_LOAD_STEP_W:
            return BALANCE_REGIME_LOAD_TRANSITION
        elapsed = self.seconds_since_dispatch_write
        if elapsed is not None and elapsed <= BALANCE_TRANSITION_SECONDS:
            return BALANCE_REGIME_COMMAND_TRANSITION
        delta = self.setpoint_delta_kw_since_previous
        if delta is not None and abs(delta) > DISPATCH_POWER_DEADBAND_KW:
            return BALANCE_REGIME_COMMAND_TRANSITION
        return BALANCE_REGIME_STEADY_STATE

    @property
    def outcome(self) -> str:
        """Return whether this sample passed, failed, or was skipped."""
        if self.coherence is not None and not self.coherence.coherent:
            return OUTCOME_SKIPPED_INCOHERENT
        return OUTCOME_PASSED if self.within_tolerance else OUTCOME_FAILED

    @property
    def eligible(self) -> bool:
        """Return whether this sample counts toward the pass rate."""
        return self.outcome in (OUTCOME_PASSED, OUTCOME_FAILED)

    @property
    def excess_w(self) -> float:
        """Return how far the residual overshoots its allowance, in watts."""
        return max(0.0, abs(self.residual_w) - self.allowed_residual_w)

    @property
    def gross_fault_suspected(self) -> bool:
        """Return whether the residual is too large to be a boundary effect.

        A wrong entity or an inverted sign convention does not shade a residual
        by a few percent, it doubles or deletes a kilowatt-scale term. Requiring
        both a large multiple of the allowance *and* a large absolute overshoot
        keeps the stronger wording for those, so a moderate residual -- the kind
        that mixed AC-side and DC-side measurement genuinely produces -- is
        reported without implying the configuration is wrong.
        """
        if self.allowed_residual_w <= 0:
            return abs(self.residual_w) >= BALANCE_GROSS_FAULT_FLOOR_W
        return (
            abs(self.residual_w)
            >= self.allowed_residual_w * BALANCE_GROSS_FAULT_MULTIPLE
            and abs(self.residual_w) >= BALANCE_GROSS_FAULT_FLOOR_W
        )

    def as_dict(self) -> dict[str, object]:
        """Return a plain mapping for the diagnostics payload."""
        payload: dict[str, object] = {
            "supply_w": round(self.supply_w, 1),
            "demand_w": round(self.demand_w, 1),
            "residual_w": round(self.residual_w, 1),
            "allowed_residual_w": round(self.allowed_residual_w, 1),
            "relative_error": round(self.relative_error, 4),
            "within_tolerance": self.within_tolerance,
            "outcome": self.outcome,
            "mode": self.mode,
            "tolerance_reason": self.tolerance_reason,
            "dc_power_w": round(self.dc_power_w, 1),
            "ac_power_w": round(self.ac_power_w, 1),
            "gross_fault_suspected": self.gross_fault_suspected,
            # beta.34. Attribution, not a verdict: ``within_tolerance`` above is
            # computed from the same three allowance terms it always was.
            "regime": self.regime,
            "seconds_since_dispatch_write": (
                None
                if self.seconds_since_dispatch_write is None
                else round(self.seconds_since_dispatch_write, 1)
            ),
            "setpoint_delta_kw_since_previous": (
                None
                if self.setpoint_delta_kw_since_previous is None
                else round(self.setpoint_delta_kw_since_previous, 3)
            ),
            "house_load_delta_w_since_previous": (
                None
                if self.house_load_delta_w_since_previous is None
                else round(self.house_load_delta_w_since_previous, 1)
            ),
        }
        if self.flows is not None:
            payload["flows_w"] = {
                "house_load": _rounded(self.flows.house_load_w),
                "pv": _rounded(self.flows.pv_w),
                "battery_charge": _rounded(self.flows.battery_charge_w),
                "battery_discharge": _rounded(self.flows.battery_discharge_w),
                "grid_import": _rounded(self.flows.grid_import_w),
                "grid_export": _rounded(self.flows.grid_export_w),
            }
        if self.coherence is not None:
            payload["coherence"] = self.coherence.as_dict()
        return payload


def _rounded(value: float | None) -> float | None:
    """Return ``value`` rounded for diagnostics, preserving ``None``."""
    return None if value is None else round(value, 1)


def power_band(ac_power_w: float) -> str:
    """Return the bounded band label an AC power figure falls in."""
    lower = 0.0
    for edge in BALANCE_POWER_BAND_EDGES_W:
        if ac_power_w < edge:
            return f"{lower:.0f}-{edge:.0f}W"
        lower = edge
    return f"{lower:.0f}W+"


def _tally(counts: dict[str, int], key: str) -> None:
    """Increment ``key`` in a bounded counter mapping."""
    counts[key] = counts.get(key, 0) + 1


def evaluate_balance(
    flows: PowerFlows,
    coherence: SourceCoherence | None = None,
    *,
    seconds_since_dispatch_write: float | None = None,
    setpoint_delta_kw_since_previous: float | None = None,
    house_load_delta_w_since_previous: float | None = None,
) -> BalanceSample | None:
    """Evaluate the balance identity, or return ``None`` if it cannot be.

    Every component must be present. A partial snapshot would produce a large
    apparent residual that says nothing about data quality.

    The verdict is an absolute allowance built from three terms, each standing
    for a physically distinct reason the identity cannot close exactly::

        dc_power = pv + battery_charge + battery_discharge
        ac_power = max(supply, demand)

        allowed  = BALANCE_BASE_ALLOWANCE_W
                 + BALANCE_CONVERSION_LOSS_FRACTION * dc_power
                 + BALANCE_METERING_TOLERANCE       * ac_power

        pass     = abs(residual) <= allowed

    ``dc_power`` is the *gross* DC-side flow, not the net. On a hybrid inverter
    PV and battery power are DC quantities while house load and grid are AC
    ones, so every DC watt is taxed by a conversion stage on its way across the
    boundary -- and PV charging a battery is taxed twice, by the MPPT stage and
    the battery DC-DC stage, which is why the two terms are summed rather than
    netted.

    Charging while discharging is impossible, so at most one battery term is
    ever non-zero and the sum is not double-counting the battery itself.

    The previous rule was a flat 15 % of ``max(supply, demand, 250 W)``. This one
    is deliberately *tighter* everywhere above about 700 W -- 15 % of 10 kW is a
    1.5 kW allowance, large enough to hide a mis-selected entity -- while being
    correctly *looser* in the low-power conversion modes where a real inverter's
    efficiency curve genuinely falls away. Below the old 250 W floor the two
    agree to within a couple of watts, so known-good overnight behaviour is
    unchanged.

    ``relative_error`` is still computed and reported, but only as a
    human-readable figure for logs and diagnostics. It is not the gate.
    """
    components = (
        flows.house_load_w,
        flows.pv_w,
        flows.battery_charge_w,
        flows.battery_discharge_w,
        flows.grid_import_w,
        flows.grid_export_w,
    )
    if any(component is None for component in components):
        return None

    house, pv, charge, discharge, imported, exported = components
    supply = pv + imported + discharge  # type: ignore[operator]
    demand = house + charge + exported  # type: ignore[operator]
    residual = supply - demand

    dc_power = pv + charge + discharge  # type: ignore[operator]
    ac_power = max(supply, demand)

    conversion_term = BALANCE_CONVERSION_LOSS_FRACTION * dc_power
    metering_term = BALANCE_METERING_TOLERANCE * ac_power
    allowed = BALANCE_BASE_ALLOWANCE_W + conversion_term + metering_term

    reason = REASON_BASE
    largest = BALANCE_BASE_ALLOWANCE_W
    if conversion_term > largest:
        reason, largest = REASON_CONVERSION, conversion_term
    if metering_term > largest:
        reason = REASON_METERING

    return BalanceSample(
        supply_w=supply,
        demand_w=demand,
        residual_w=residual,
        relative_error=abs(residual) / max(supply, demand, BALANCE_ABSOLUTE_FLOOR_W),
        within_tolerance=abs(residual) <= allowed,
        allowed_residual_w=allowed,
        dc_power_w=dc_power,
        ac_power_w=ac_power,
        tolerance_reason=reason,
        mode=infer_balance_mode(flows),
        flows=flows,
        coherence=coherence,
        seconds_since_dispatch_write=seconds_since_dispatch_write,
        setpoint_delta_kw_since_previous=setpoint_delta_kw_since_previous,
        house_load_delta_w_since_previous=house_load_delta_w_since_previous,
    )


@dataclass(slots=True)
class BalanceMonitor:
    """In-memory tally and debounce state for the balance check.

    Deliberately not persisted. Consecutive-failure state describes what is
    happening *right now*; carrying it across a restart could warn about a
    condition that has long since been fixed, and a freshly started integration
    should always begin from a clean slate.
    """

    eligible_samples: int = 0
    passed_samples: int = 0
    failed_samples: int = 0
    skipped_incoherent_samples: int = 0
    unavailable_samples: int = 0
    consecutive_failures: int = 0
    #: Highest consecutive-failure run seen this session, for diagnostics.
    worst_consecutive_failures: int = 0
    last_sample: BalanceSample | None = None
    last_coherent_sample: BalanceSample | None = None
    last_warning: str | None = None

    # -- failure attribution ---------------------------------------------
    #
    # A pass rate alone cannot distinguish the two explanations for a handful of
    # failures on an otherwise healthy system. A residual that appears only while
    # the battery is converting points at the DC/AC boundary; one that appears
    # only at low power points at a roughly constant offset between two
    # instruments; one spread evenly across every mode points at a real
    # configuration error. Without per-mode counts that question can only be
    # answered by guesswork, so these record it as it happens.
    #
    # Mode labels come from :func:`infer_balance_mode`, so the key space is
    # bounded by the subsets of three sources and three sinks and cannot grow
    # with runtime. Counters only -- no per-sample history is retained.

    #: Eligible passes per operating-mode label.
    passed_by_mode: dict[str, int] = field(default_factory=dict)
    #: Eligible failures per operating-mode label.
    failed_by_mode: dict[str, int] = field(default_factory=dict)
    #: Skips attributed to sources describing different instants.
    skipped_due_to_skew: int = 0
    #: Skips attributed to a source that had stopped publishing.
    skipped_due_to_stale_source: int = 0
    #: How often each entity was unreadable on a sample that got no verdict.
    unavailable_source_counts: dict[str, int] = field(default_factory=dict)
    #: How often each entity was the least recently reported on a skipped sample.
    stale_source_counts: dict[str, int] = field(default_factory=dict)
    #: How often each entity was exempted from the timing comparison for
    #: contributing exactly zero. Counted on every sample, coherent or not, so
    #: the exemption is auditable from diagnostics alone -- a relaxation that
    #: leaves no trace is one nobody can check.
    quiescent_source_counts: dict[str, int] = field(default_factory=dict)
    #: Largest source skew seen this session, in seconds, skipped or not.
    worst_skew_seconds: float = 0.0
    #: Largest absolute residual over *eligible* samples, in watts.
    worst_residual_w: float = 0.0
    #: Largest reported relative error over eligible samples.
    worst_relative_error: float = 0.0
    #: The eligible failure that overshot its allowance by the most. Kept in
    #: preference to a plain maximum residual because the residual alone is not
    #: comparable across modes -- 300 W is healthy at 10 kW and a fault at 300 W.
    worst_excess_sample: BalanceSample | None = None
    #: The most recent eligible failure, whether or not it warned.
    last_failed_sample: BalanceSample | None = None

    # -- residual shape, added so the residual can eventually be explained ----
    #
    # None of this changes a verdict, raises a warning or gates anything. It
    # exists because the aggregate residual turned out to be a poor witness: on
    # an installation whose house-load figure is derived from the inverter's own
    # grid register while this check reads a separate meter, the residual reduces
    # to the difference between those two meters. Every other term cancels. So
    # its *magnitude* proves very little, and the features that would actually
    # distinguish a benign measurement boundary from a broken source -- the sign,
    # and how the overshoot scales with power -- were being discarded.

    #: Eligible failures where measured supply exceeded accounted demand, and the
    #: reverse. The sign is the informative part: a positive residual is what
    #: unmeasured conversion loss, auxiliary draw, or a load sitting between two
    #: meters looks like, while a negative one means energy arriving from nowhere.
    positive_failures: int = 0
    negative_failures: int = 0
    #: Running sum of *signed* residuals over eligible samples, in watts. A
    #: systematic offset shows up here as a mean that does not approach zero;
    #: symmetric noise does the opposite. Every existing statistic takes an
    #: absolute value first and so cannot see either.
    signed_residual_sum_w: float = 0.0
    #: Eligible passes and failures per regime, so the two populations that make
    #: up the overall rate can be read apart. beta.34.
    passed_by_regime: dict[str, int] = field(default_factory=dict)
    failed_by_regime: dict[str, int] = field(default_factory=dict)
    #: Failed samples taken right after a house-load step. Non-gross ones do not
    #: advance ``consecutive_failures``; they are counted here instead.
    load_transition_failures: int = 0
    #: Eligible failures per AC-power band, and the overshoot accumulated in each.
    failed_by_power_band: dict[str, int] = field(default_factory=dict)
    excess_sum_by_power_band: dict[str, float] = field(default_factory=dict)
    #: Whether each of the most recent eligible samples passed, newest first.
    #: Bounded by ``BALANCE_FAILURE_WINDOW``.
    recent_outcomes: list[bool] = field(default_factory=list)

    _warned_for_current_run: bool = field(default=False, repr=False)

    @property
    def pass_rate(self) -> float | None:
        """Return passes over *eligible* samples, or ``None`` when there are none.

        Samples skipped for temporal incoherence are excluded from both the
        numerator and the denominator. Counting them as failures would blame the
        configuration for an integration's polling schedule; counting them as
        passes would hide a genuinely dead source.
        """
        if self.eligible_samples <= 0:
            return None
        return self.passed_samples / self.eligible_samples

    @property
    def pass_rate_steady_state(self) -> float | None:
        """Return the pass rate over samples taken away from a command change.

        Published **beside** :attr:`pass_rate`, never instead of it. The overall
        rate stays exactly what it was so the recorded series remains comparable
        across releases; this one answers the different question of how well the
        identity closes when nothing is in flight, which is the number that says
        something about the installation's measurement boundary.
        """
        passed = self.passed_by_regime.get(BALANCE_REGIME_STEADY_STATE, 0)
        failed = self.failed_by_regime.get(BALANCE_REGIME_STEADY_STATE, 0)
        eligible = passed + failed
        if eligible <= 0:
            return None
        return passed / eligible

    def record_unavailable(self, entity_ids: tuple[str, ...] = ()) -> None:
        """Record that not every source produced a reading.

        ``entity_ids`` names the sources that could not be read. A bare count
        was a dead end: a battery entity that goes unavailable produces no log
        line of its own -- unlike house load, which is on the learning path --
        so ``unavailable_samples: 500`` said only that *something* was missing,
        and the reader had to compare four source reports by hand to find out
        which.
        """
        self.unavailable_samples += 1
        for entity_id in entity_ids:
            _tally(self.unavailable_source_counts, entity_id)

    def record(self, sample: BalanceSample) -> str:
        """Record one evaluated sample and return its outcome."""
        self.last_sample = sample
        outcome = sample.outcome

        if sample.coherence is not None:
            self.worst_skew_seconds = max(
                self.worst_skew_seconds, sample.coherence.skew_seconds
            )
            for entity_id in sample.coherence.quiescent_entity_ids:
                _tally(self.quiescent_source_counts, entity_id)

        if outcome == OUTCOME_SKIPPED_INCOHERENT:
            self.skipped_incoherent_samples += 1
            coherence = sample.coherence
            if coherence is not None:
                if coherence.skip_reason == SKIP_STALE_SOURCE:
                    self.skipped_due_to_stale_source += 1
                else:
                    self.skipped_due_to_skew += 1
                if coherence.oldest_entity_id is not None:
                    _tally(self.stale_source_counts, coherence.oldest_entity_id)
            # A skipped sample is neither evidence of health nor of a fault, so
            # it leaves the debounce counter exactly as it was.
            return outcome

        self.eligible_samples += 1
        self.last_coherent_sample = sample
        self.worst_residual_w = max(self.worst_residual_w, abs(sample.residual_w))
        self.worst_relative_error = max(
            self.worst_relative_error, sample.relative_error
        )
        self.signed_residual_sum_w += sample.residual_w
        self.recent_outcomes.insert(0, sample.within_tolerance)
        del self.recent_outcomes[BALANCE_FAILURE_WINDOW:]

        if sample.within_tolerance:
            self.passed_samples += 1
            _tally(self.passed_by_mode, sample.mode)
            _tally(self.passed_by_regime, sample.regime)
            self.consecutive_failures = 0
            self._warned_for_current_run = False
        else:
            self.failed_samples += 1
            _tally(self.failed_by_mode, sample.mode)
            _tally(self.failed_by_regime, sample.regime)
            if sample.residual_w >= 0.0:
                self.positive_failures += 1
            else:
                self.negative_failures += 1
            band = power_band(sample.ac_power_w)
            _tally(self.failed_by_power_band, band)
            self.excess_sum_by_power_band[band] = (
                self.excess_sum_by_power_band.get(band, 0.0) + sample.excess_w
            )
            self.last_failed_sample = sample
            if (
                self.worst_excess_sample is None
                or sample.excess_w > self.worst_excess_sample.excess_w
            ):
                self.worst_excess_sample = sample
            if sample.regime == BALANCE_REGIME_LOAD_TRANSITION:
                self.load_transition_failures += 1
                if not sample.gross_fault_suspected:
                    # Meter skew after a load step: like a skipped sample, it
                    # neither advances nor resets the debounce counter. A gross
                    # residual still counts, so it is never hidden by a step.
                    return outcome
            self.consecutive_failures += 1
            self.worst_consecutive_failures = max(
                self.worst_consecutive_failures, self.consecutive_failures
            )
        return outcome

    @property
    def windowed_failures(self) -> int:
        """Return failures among the most recent eligible samples.

        Distinct from ``consecutive_failures``, which resets on any pass. An
        intermittent fault that alternates with a pass never advances that
        counter past one and therefore never warns; it shows up here.
        """
        return sum(1 for passed in self.recent_outcomes if not passed)

    @property
    def mean_signed_residual_w(self) -> float | None:
        """Return the mean signed residual over eligible samples."""
        if self.eligible_samples <= 0:
            return None
        return self.signed_residual_sum_w / self.eligible_samples

    @property
    def sustained_failure(self) -> bool:
        """Return whether the imbalance has persisted long enough to report."""
        return self.consecutive_failures >= BALANCE_SUSTAINED_FAILURES

    def should_warn(self) -> bool:
        """Return whether a warning is due for the current failure run.

        True once per sustained run. The run must be broken by a passing
        coherent sample before another warning can be raised, which -- together
        with the caller's rate limiting -- keeps a persistent fault from
        producing a warning per sample.
        """
        if not self.sustained_failure or self._warned_for_current_run:
            return False
        self._warned_for_current_run = True
        return True

    def as_dict(self) -> dict[str, object]:
        """Return a compact mapping for the diagnostics payload."""
        return {
            "eligible_samples": self.eligible_samples,
            "passed_samples": self.passed_samples,
            "failed_samples": self.failed_samples,
            "skipped_incoherent_samples": self.skipped_incoherent_samples,
            "unavailable_samples": self.unavailable_samples,
            # Which entity was unreadable, not merely that one was. The balance
            # check never affects learning, so a dead battery or grid source is
            # otherwise easy to miss entirely.
            "unavailable_source_counts": dict(self.unavailable_source_counts),
            "pass_rate": (None if self.pass_rate is None else round(self.pass_rate, 4)),
            "pass_rate_basis": "passed / eligible (incoherent samples excluded)",
            "consecutive_failures": self.consecutive_failures,
            "worst_consecutive_failures": self.worst_consecutive_failures,
            "sustained_failure_threshold": BALANCE_SUSTAINED_FAILURES,
            "max_allowed_skew_seconds": BALANCE_MAX_SOURCE_SKEW_SECONDS,
            "max_allowed_age_seconds": BALANCE_MAX_SOURCE_AGE_SECONDS,
            # Failure attribution. Comparing these two mappings is what turns a
            # bare pass rate into a diagnosis: failures confined to converting
            # modes, or to low-power modes, mean something quite different from
            # failures spread across every mode the system enters.
            "passed_samples_by_mode": dict(self.passed_by_mode),
            "failed_samples_by_mode": dict(self.failed_by_mode),
            # beta.34. The two populations, and the rate over the quiet one. The
            # overall rate above is unchanged and stays the comparable series.
            "failed_samples_by_regime": dict(self.failed_by_regime),
            "load_transition_failures": self.load_transition_failures,
            "passed_samples_by_regime": dict(self.passed_by_regime),
            "pass_rate_steady_state": (
                None
                if self.pass_rate_steady_state is None
                else round(self.pass_rate_steady_state, 4)
            ),
            "regime_basis": (
                "command_transition when the battery setpoint was written within "
                f"{BALANCE_TRANSITION_SECONDS:.0f}s or moved by more than "
                f"{DISPATCH_POWER_DEADBAND_KW:.2f} kW; load_transition when the "
                f"house load moved by more than {BALANCE_LOAD_STEP_W:.0f} W since "
                "the previous sample (checked first); steady_state otherwise"
            ),
            # Residual shape. Reporting only: nothing here gates control, and
            # the reason it does not is worth stating plainly. Where house load
            # is derived from one grid meter and this check reads another, the
            # residual is the difference between those two meters -- the battery
            # term cancels and the state of charge never enters it -- so its
            # magnitude is not evidence about the readings a command depends on.
            "positive_failures": self.positive_failures,
            "negative_failures": self.negative_failures,
            "mean_signed_residual_w": (
                None
                if self.mean_signed_residual_w is None
                else round(self.mean_signed_residual_w, 1)
            ),
            "failed_samples_by_power_band": dict(self.failed_by_power_band),
            "excess_sum_by_power_band": {
                band: round(total, 1)
                for band, total in self.excess_sum_by_power_band.items()
            },
            "windowed_failures": self.windowed_failures,
            "failure_window": BALANCE_FAILURE_WINDOW,
            "residual_shape_basis": (
                "sign and power-band attribution, collected so a measurement "
                "boundary can eventually be told from a broken source: a fixed "
                "offset shrinks against the allowance as power rises, a wrong "
                "source or sign grows with it"
            ),
            "skipped_due_to_skew": self.skipped_due_to_skew,
            "skipped_due_to_stale_source": self.skipped_due_to_stale_source,
            "least_recently_reported_source_counts": dict(self.stale_source_counts),
            # Sources excluded from the timing comparison for reading exactly
            # zero, and the rule that governs the exclusion. Reported so the
            # exemption can be audited without reading the source.
            "quiescent_zero_source_counts": dict(self.quiescent_source_counts),
            "quiescent_zero_rule": (
                "a PV source reading exactly 0 W contributes exactly 0 W to the "
                "identity, so its report age cannot change the verdict; any "
                "non-zero or unreadable value is judged under the normal "
                "freshness rules"
            ),
            "worst_skew_seconds": round(self.worst_skew_seconds, 1),
            "worst_residual_w": round(self.worst_residual_w, 1),
            "worst_relative_error": round(self.worst_relative_error, 4),
            "worst_excess_sample": (
                None
                if self.worst_excess_sample is None
                else self.worst_excess_sample.as_dict()
            ),
            "last_failed_sample": (
                None
                if self.last_failed_sample is None
                else self.last_failed_sample.as_dict()
            ),
            "tolerance_model": (
                f"allowed_w = {BALANCE_BASE_ALLOWANCE_W:.0f}"
                f" + {BALANCE_CONVERSION_LOSS_FRACTION} * dc_power_w"
                f" + {BALANCE_METERING_TOLERANCE} * ac_power_w"
            ),
            "last_sample": None
            if self.last_sample is None
            else self.last_sample.as_dict(),
            "last_coherent_sample": (
                None
                if self.last_coherent_sample is None
                else self.last_coherent_sample.as_dict()
            ),
            "last_warning": self.last_warning,
        }
