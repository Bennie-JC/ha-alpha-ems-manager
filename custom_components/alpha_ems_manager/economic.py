"""What the cheapest way through the known horizon is. **It commands nothing.**

Phase 8 answers one question: given the prices, the load, the production and the
reserve requirement that are *actually known*, what is the least-cost way to move
the battery? It publishes the answer. Since beta.25 the buying half of it
is executed; the selling half is still advisory.

The objective, and why it is lexicographic
------------------------------------------

    minimise ( reserve_violation , economic_cost )   compared lexicographically

Both terms are additive along a path and the order is monotone, so Bellman
optimality holds and this stays a plain backward induction. In the normal case the
achievable violation is zero for every feasible path, the first term ties, and the
order degenerates to pure cost minimisation -- so there is **no separate
"unreachable reserve" mode** to write or to test. "Unreachable" is simply the case
where the minimum achievable violation is greater than zero, and it can never
unlock a profitable export because exporting deepens the violation, which is
lexically dominant.

Safety Buy is therefore not a mechanism. It is what satisfying the reserve looks
like, and it is *labelled* by comparing against a solve with the reserve relaxed.

Why the physics is not here
---------------------------

Every energy in this module comes from :func:`battery.apply_request` and every
grid flow from :func:`battery.split_grid_energy`. The optimizer holds no battery
model: no power limit, no capacity bound, no efficiency, no interval duration, no
grid residual. One consequence is worth stating because it is easy to lose: the
transition table is built by calling the clamp, and the *inverse* conversion this
phase needs -- how much AC energy buys a given change in stored DC energy -- is
**measured from the clamp** rather than read off ``BatteryLimits``, so a change to
the conversion cannot silently disagree with the planner. ``test_phase_eight_
boundaries`` asserts the measured ratio against the model.

Prices never enter this module as a type. It receives :class:`IntervalPrice`
values -- two floats and a knownness flag -- so the price layer is not importable
from here and the whole optimizer is testable without it.

Two solves, and why neither is a degraded copy of the other
-----------------------------------------------------------

The **desired** solve runs over the full action space, including actions no
actuator in this release can perform. It is the economic intent, undistorted by
what the hardware happens to support.

The **capability** solve runs over the actions that do have a primitive. It is a
separately computed plan, not a downgraded one, which is what lets both hold at
once: the optimum is never bent to fit the actuator, and nothing is ever silently
substituted at execution time. Their difference is the value of the missing
primitives, and it is published.

**This module executes neither, and that is a fact about the module.** It reads
no entity, calls no service and names no helper -- checked at the syntax level in
``test_phase_eight_boundaries``. Whether anything downstream acts on the plan is a
separate question with a separate answer: since beta.24 a charge is executed and
since beta.27 an export is, so ``execution_blocked_reason`` reports the live
barrier -- the user's enable, the mode, then the action -- rather than the constant
``execution_unavailable`` it published through beta.32.

Two ratified refinements of the approved plan
---------------------------------------------

Both are stated here because either one read the other way makes the release
non-functional in its **default** configuration.

**``charge`` means buying.** ``ECONOMIC_ACTION_CHARGE`` and the grid-charging
opt-in refer to discretionary economic *grid purchase*, never to energy moving
into the pack. Absorbing production the house cannot use is ambient physical
behaviour -- the same thing :func:`simulation.simulate` models as
``absorb_surplus`` -- so it is permitted unconditionally, published as ``hold``,
earns no run, and pays no switching cost. The plan specified the permission in
terms of direction; read that way, a battery with the default opt-ins never
absorbed its own solar.

**The only physical floor is the reserve.** Since beta.18 ``terminal_floor_kwh``
is the user's configured minimum expressed on the solver's own bucketed grid, and
nothing more. It used to be the idle-with-absorption endpoint -- "end no lower than
doing nothing would have" -- which sounds like a rule against dumping the battery
and is not one: with no surplus production ahead the idle walk is flat, so it read
"end no lower than you are now" and forbade net discharge outright. Recomputed from
the current charge every refresh it also ratcheted upward as the pack filled.

What protects stored energy is the pointwise Phase-7 reserve, enforced at every
interval rather than only the last, and forecast further ahead than the prices
reach -- production is forecast for today and tomorrow while prices extend only as
far as they have published, so the requirement is at its largest exactly where the
prices stop. Energy above it is discretionary, and the objective may trade it.

``HoldPolicy`` remains the conceptual counterfactual every euro is measured
against. The floor is still expressed on the bucket grid, because a floor the state
space cannot represent would make an otherwise valid horizon artificially
infeasible; ``TERMINAL_BASIS`` records which quantity is being read.
"""

from __future__ import annotations

import hashlib
import math
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Any

from .battery import (
    INTERVAL_HOURS,
    BatteryLimits,
    BatteryRequest,
    apply_request,
    build_state,
    split_grid_energy,
    static_reserve,
)
from .const import (
    ADAPT_PROTECTION_CEILING,
    AMBIENT_CARRY_STEPS,
    CONTROL_LIVE_DISPATCH_INTENTS,
    COUNTERFACTUAL_AMBIENT_SELF_CONSUMPTION,
    COUNTERFACTUAL_IDLE_IMPORT,
    ECONOMIC_ACTION_CHARGE,
    ECONOMIC_ACTION_CURTAIL,
    ECONOMIC_ACTION_DISCHARGE,
    ECONOMIC_ACTION_EXPORT,
    ECONOMIC_ACTION_HOLD,
    ECONOMIC_BUCKET_BAND_KWH,
    ECONOMIC_BUCKET_KWH,
    ECONOMIC_BUCKET_MAX_DIVISOR,
    ECONOMIC_BUCKET_RULE_ALIGNED,
    ECONOMIC_BUCKET_RULE_CONSTANT,
    ECONOMIC_BUCKET_STATE_BUDGET,
    ECONOMIC_DIRECTION_CHARGE,
    ECONOMIC_DIRECTION_DISCHARGE,
    ECONOMIC_DIRECTION_IDLE,
    ECONOMIC_FINGERPRINT_CHARS,
    ECONOMIC_IMMATERIAL_BELOW_TRADE_GAIN,
    ECONOMIC_IMMATERIAL_NOT_EXECUTABLE,
    ECONOMIC_UNAVAILABLE_HORIZON_EMPTY,
    ECONOMIC_UNAVAILABLE_TERMINAL_UNREACHABLE,
    EXECUTION_INTENT_GRID_CHARGE,
    EXECUTION_INTENT_NET_EXPORT,
    MIN_EXECUTABLE_QUARTER_KWH,
    MODE_CHARGE,
    MODE_DISCHARGE,
    MODE_IDLE,
    SURVIVAL_WINDOW_ACTIONABLE_PREFIX,
    TERMINAL_LOOKAHEAD_INTERVALS,
    TERMINAL_VALUE_BASIS_FLAT_EDGE,
    TERMINAL_WINDOW_CLOCK_MATCHED,
    TERMINAL_WINDOW_EMPTY,
    TERMINAL_WINDOW_FORECAST_TAIL,
    TERMINAL_WINDOW_STOP_LOOKAHEAD,
    TERMINAL_WINDOW_STOP_NONE,
    TERMINAL_WINDOW_STOP_PV_BLIND,
    TERMINAL_WINDOW_STOP_SURPLUS,
    TERMINAL_WINDOW_STOP_UNFORECAST,
    TERMINAL_WINDOW_STOP_UNPRICED,
)
from .economic_snapshot import (
    _RUN_IDLE,
    _UNREACHABLE,
    IMPLEMENTED_ACTIONS,
    EconomicCampaign,
    EconomicHorizon,
    EconomicInterval,
    EconomicOutcome,
    EconomicPlan,
    EconomicRun,
    EconomicSegment,
    ForecastRisk,
    IntervalPrice,
    TerminalValue,
    _cash_eur,
    _day_block,
    _day_slice,
    anti_churn_buffer_kwh,
    err_for,
    intent_for_action,
    survival_window_end,
)
from .simulation import IntervalDemand

#: The battery-moving actions. ``export`` and ``curtail_pv`` are economic
#: identities rather than separate commands: an export is a discharge whose
#: surplus reaches the grid, and a curtailment is production declined.
ECONOMIC_ACTIONS: tuple[str, ...] = (
    ECONOMIC_ACTION_CHARGE,
    ECONOMIC_ACTION_DISCHARGE,
    ECONOMIC_ACTION_EXPORT,
    ECONOMIC_ACTION_CURTAIL,
)

#: Every action the physics allows, for callers that need a permission set but
#: whose answer cannot depend on it -- the ambient walk takes only idle and
#: absorption moves, and both are permitted unconditionally.
_ALL_ACTIONS: frozenset[str] = frozenset(
    {
        ECONOMIC_ACTION_CHARGE,
        ECONOMIC_ACTION_DISCHARGE,
        ECONOMIC_ACTION_EXPORT,
        ECONOMIC_ACTION_CURTAIL,
    }
)
_RUN_CHARGE = 1
_RUN_DISCHARGE = 2
_RUN_STATES = (_RUN_IDLE, _RUN_CHARGE, _RUN_DISCHARGE)

#: The run states, published for the one caller outside this module that needs to
#: name one: the coordinator, reporting which direction is physically executing.
#:
#: **beta.35.** Kept as thin aliases rather than by exporting the private names,
#: so the search space stays this module's business and the boundary stays a
#: vocabulary rather than an implementation detail.
RUN_STATE_IDLE = _RUN_IDLE
RUN_STATE_CHARGE = _RUN_CHARGE
RUN_STATE_DISCHARGE = _RUN_DISCHARGE


def run_state_for_intent(intent: str | None) -> int:
    """Return the run state an executing Stage-B intent corresponds to.

    A *fact* about the inverter, not a preference about the plan: the coordinator
    reads which direction is running and Stage A stops charging a run-start fee to
    go on doing it. Anything that is not one of the two executable intents --
    ``serve_load``, ``hold``, nothing at all -- is idle, because none of them is a
    run the switching fee was ever charged for.
    """
    if intent == EXECUTION_INTENT_GRID_CHARGE:
        return _RUN_CHARGE
    if intent == EXECUTION_INTENT_NET_EXPORT:
        return _RUN_DISCHARGE
    return _RUN_IDLE


#: The published name of each run state, so a campaign's direction and the
#: solver's own state are the same vocabulary rather than two that must be kept
#: in step.
_RUN_STATE_NAMES = {
    _RUN_IDLE: ECONOMIC_DIRECTION_IDLE,
    _RUN_CHARGE: ECONOMIC_DIRECTION_CHARGE,
    _RUN_DISCHARGE: ECONOMIC_DIRECTION_DISCHARGE,
}

#: A fourth *classification*, never a fourth dimension.
#:
#: An interval that stores production the house cannot use is ambient physical
#: behaviour, not a decision -- so it must be **transparent** to whatever run is
#: in progress: it neither starts one nor breaks one. Resolving it to the
#: incoming run state is what stops a sunny quarter in the middle of a paid
#: charging campaign splitting the campaign and charging
#: ``minimum_trade_gain_eur`` a second time.
#:
#: Deliberately outside ``_RUN_STATES``: it is resolved away before the value
#: table is indexed, so the search space stays three-deep and costs nothing.
#: A **true** idle interval -- one that moves no energy at all -- still breaks a
#: run, which is the documented and intended behaviour.
_RUN_ABSORB = 3


def _resolved_run_state(outcome_state: int, incoming: int) -> int:
    """Return the run state an outcome leaves behind, given the one it inherits.

    The single definition of the absorption rule, used by the search and by the
    forward walk so the fee the objective charged and the fee the plan reports
    cannot disagree.

    Absorption is transparent to a **charge** campaign and to nothing else. It is
    itself a charge, so it can continue one -- that is the whole point, and it is
    what stops a sunny quarter splitting a paid charging window in two and paying
    the fee again. Against a *discharge* run it is not transparent at all: the
    battery has reversed, and pretending the discharge continued would suppress a
    fee that a genuine direction change has to pay. There it behaves exactly as a
    true idle interval does, and breaks the run.
    """
    if outcome_state != _RUN_ABSORB:
        return outcome_state
    return _RUN_CHARGE if incoming == _RUN_CHARGE else _RUN_IDLE


_RUN_OF_MODE = {
    MODE_IDLE: _RUN_IDLE,
    MODE_CHARGE: _RUN_CHARGE,
    MODE_DISCHARGE: _RUN_DISCHARGE,
}


# -- the physics table -------------------------------------------------------


@dataclass(frozen=True, slots=True)
class _Move:
    """One candidate transition, with every energy the clamp produced.

    Built once per bucket and reused for every interval, which is possible
    because :func:`battery.apply_request` depends only on the state and the
    request -- never on the interval. So the clamp is called a few tens of
    thousands of times to build a table, and the table is the physics.
    """

    #: Target bucket. Equal to the source for an idle move.
    target: int
    mode: str
    power_kw: float
    delta_dc_kwh: float
    charge_ac_kwh: float
    discharge_ac_kwh: float
    constraints: tuple[str, ...]

    @property
    def run_state(self) -> int:
        """Return the run-state this move leaves behind."""
        return _RUN_OF_MODE[self.mode]


@dataclass(frozen=True, slots=True)
class PhysicsTable:
    """Every transition the battery can make, measured through the clamp.

    ``charge_dc_per_ac`` and ``discharge_dc_per_ac`` are **measured**, not read
    off :class:`~.battery.BatteryLimits`. This phase needs the inverse conversion
    -- how much AC energy buys a given change in stored DC energy -- which Phase 7
    never did, and measuring it from the clamp keeps one authority rather than
    two. A boundary test asserts the measured ratios against the model, so a
    divergence is a failure rather than a drift.
    """

    limits: BatteryLimits
    bucket_kwh: float
    buckets: int
    ceiling_kwh: float
    charge_dc_per_ac: float
    discharge_dc_per_ac: float
    moves: tuple[tuple[_Move, ...], ...]

    def _peak_power_kw(self, sign: int) -> float:
        """Return the largest AC power representable in one direction.

        Separately per direction, because the two are **not** the same figure and
        beta.16 published only their maximum. The state space is quantised in
        **DC** energy while the nameplate limit is an **AC** power, and the DC
        energy of a maximum-power quarter differs between charging and
        discharging by the round-trip efficiency -- so a lattice that expresses
        one exactly generally truncates the other. Reporting the larger of the
        two hid losses of up to thirty per cent on the smaller side.
        """
        best = 0.0
        for source, row in enumerate(self.moves):
            for move in row:
                delta = move.target - source
                if (delta > 0 and sign > 0) or (delta < 0 and sign < 0):
                    best = max(best, move.power_kw)
        return round(best, 4)

    @property
    def max_representable_charge_kw(self) -> float:
        """Return the largest AC charge power a single transition can express."""
        return self._peak_power_kw(1)

    @property
    def max_representable_discharge_kw(self) -> float:
        """Return the largest AC discharge power a single transition can express."""
        return self._peak_power_kw(-1)

    @property
    def max_representable_power_kw(self) -> float:
        """Return the larger of the two directional peaks.

        Kept because it is the figure beta.16 published, and because a single
        headline number is still the right thing for a summary line. Read the
        directional pair when the question is whether power binds: on the
        reference pack with the beta.16 lattice both were 9.4868 kW, but on a
        3 kW installation charging reached only 2.1082 kW -- **29.7 %** short --
        while discharging reached 2.8460 kW, and one number cannot say that.
        """
        return round(
            max(self.max_representable_charge_kw, self.max_representable_discharge_kw),
            4,
        )

    def energy(self, bucket: int) -> float:
        """Return the stored DC energy a bucket stands for."""
        return min(bucket * self.bucket_kwh, self.ceiling_kwh)

    def bucket_at_or_below(self, energy_kwh: float) -> int:
        """Return the highest bucket at or below an energy.

        Downwards, always. A measured state of charge that lands between buckets
        is modelled as slightly *less* energy than the pack holds, which is the
        conservative direction and the one that keeps every violation an exact
        multiple of the bucket.
        """
        if energy_kwh <= 0.0:
            return 0
        return min(self.buckets, math.floor(energy_kwh / self.bucket_kwh + 1e-9))

    def bucket_at_or_above(self, energy_kwh: float) -> int:
        """Return the lowest bucket at or above an energy.

        Upwards, and this is the one the reserve requirement uses: quantising a
        *requirement* up protects at most one bucket too much, where quantising it
        down would ignore up to one bucket of genuine shortfall.
        """
        if energy_kwh <= 0.0:
            return 0
        return min(self.buckets, math.ceil(energy_kwh / self.bucket_kwh - 1e-9))


def _directional_peaks(table: PhysicsTable) -> tuple[float, float]:
    """Return ``(charge, discharge)`` representable peak power for a table."""
    return table.max_representable_charge_kw, table.max_representable_discharge_kw


def select_bucket_kwh(
    limits: BatteryLimits,
    *,
    floor_energy_kwh: float,
) -> tuple[float, str]:
    """Return the state-space bucket to solve on, and the rule that chose it.

    **The bucket is a rounding, not a refinement, and that is the whole idea.**

    A maximum-power quarter is a fixed amount of DC energy. If the bucket divides
    it exactly, that power is representable; otherwise the lattice truncates and
    the clamp correctly discards the over-large move. On the reference pack the
    beta.16 constant bucket left 9.4868 kW of a configured 10 kW reachable --
    five per cent unusable in both directions, and on a 3 kW installation nearly
    thirty per cent unusable on the charge side.

    So this searches integer ``k`` for ``bucket = quarter_dc / k``. Because the
    bucket stays constant *within* a solve, every surviving move is still exactly
    linear in its delta -- the invariant the per-delta pricing table and the
    whole performance argument rest on is untouched. That is what makes this
    cheap where refining the grid was not: on the reference pack it produces
    **fewer** states and a **faster** solve than beta.16.

    Three constraints, all hard, and a candidate failing any of them is
    discarded rather than traded off:

    * **No regression, in either direction.** Both representable peaks must be
      greater than or equal to the ones the beta.16 bucket produced. A lattice
      that gained charge power by losing discharge power would be a different
      compromise, not an improvement -- measured on a 22 kWh / 5 kW pack a naive
      alignment did exactly that, taking discharge from 5.13 % short to 10.0 %.
    * **Energy resolution cannot collapse.** The bucket must stay inside
      ``ECONOMIC_BUCKET_BAND_KWH``. Left unconstrained the search happily
      proposed ten states for a 22 kWh pack: peak power exact, state of charge
      resolved to 2.4 kWh, and every reserve and energy figure ruined.
    * **Complexity must not grow for nothing.** The state count may exceed the
      beta.16 count by at most ``ECONOMIC_BUCKET_STATE_BUDGET``.

    When no candidate qualifies the beta.16 bucket is returned unchanged, so an
    installation can only ever be left as it was or improved. Both the bucket and
    the rule are published, because two installations may legitimately end up on
    different lattices and a support question is unanswerable without knowing
    which.
    """
    baseline = build_physics_table(
        limits, floor_energy_kwh=floor_energy_kwh, bucket_kwh=ECONOMIC_BUCKET_KWH
    )
    if baseline is None:
        return ECONOMIC_BUCKET_KWH, ECONOMIC_BUCKET_RULE_CONSTANT

    base_charge, base_discharge = _directional_peaks(baseline)
    budget = int(baseline.buckets * (1.0 + ECONOMIC_BUCKET_STATE_BUDGET)) + 1
    quarter_dc = limits.max_charge_kw * INTERVAL_HOURS * limits.charge_efficiency
    if quarter_dc <= 0.0:  # pragma: no cover - build_limits precludes it
        return ECONOMIC_BUCKET_KWH, ECONOMIC_BUCKET_RULE_CONSTANT

    low, high = ECONOMIC_BUCKET_BAND_KWH
    best: tuple[float, int, float] | None = None
    for k in range(1, ECONOMIC_BUCKET_MAX_DIVISOR + 1):
        bucket = quarter_dc / k
        if bucket < low - 1e-12 or bucket > high + 1e-12:
            continue
        candidate = build_physics_table(
            limits, floor_energy_kwh=floor_energy_kwh, bucket_kwh=bucket
        )
        if candidate is None or candidate.buckets > budget:
            continue
        charge, discharge = _directional_peaks(candidate)
        if charge < base_charge - 1e-9 or discharge < base_discharge - 1e-9:
            continue
        gain = (charge - base_charge) + (discharge - base_discharge)
        # Most power recovered, then fewest states. Never the reverse: a lattice
        # is chosen for what it can express, and only then for what it costs.
        if best is None or (-gain, candidate.buckets) < (-best[0], best[1]):
            best = (gain, candidate.buckets, bucket)

    if best is None or best[0] <= 1e-9:
        return ECONOMIC_BUCKET_KWH, ECONOMIC_BUCKET_RULE_CONSTANT
    return best[2], ECONOMIC_BUCKET_RULE_ALIGNED


def build_physics_table(
    limits: BatteryLimits,
    *,
    floor_energy_kwh: float,
    bucket_kwh: float = ECONOMIC_BUCKET_KWH,
) -> PhysicsTable | None:
    """Precompute every transition, by asking the clamp.

    The reserve handed to the probe states is the caller's **configured floor**,
    so the clamp enforces the real hard limit and buckets below it are simply
    unreachable by discharge. Nothing here re-implements that bound.
    """
    ceiling = limits.energy_for_soc(limits.max_soc_percent)
    if bucket_kwh <= 0.0 or ceiling <= 0.0:
        return None
    buckets = max(1, math.ceil(ceiling / bucket_kwh - 1e-9))
    floor_percent = limits.soc_for_energy(max(0.0, floor_energy_kwh))
    reserve = static_reserve(floor_percent)

    # **The probe sits inside the configured window, and it has to.** Until
    # beta.32 this calibrated at a hardcoded ``soc_percent=50.0``, which is a
    # perfectly good probe on the reference installation and silently fatal
    # elsewhere: with a configured minimum state of charge at or above 50 % the
    # probe state *is* the floor, so the clamp reduces the discharge reading to
    # zero, ``discharge_ratio`` is 0, and this function returns ``None`` -- taking
    # the whole optimiser with it, under a comment asserting ``build_limits``
    # precluded the case. It did not. Measured on the reference pack: a 49 % floor
    # built a table and a 50 % floor did not.
    #
    # The midpoint of floor and ceiling is the only probe that is unclamped for
    # every legal configuration, and the power is scaled to the window so a narrow
    # one still reads cleanly. The ratios are pure efficiency constants and are
    # therefore magnitude-independent -- verified identical at 0.948683 and
    # 1.054093 for every floor from 0 % to 99.5 % -- so scaling costs no accuracy.
    window_kwh = ceiling - max(0.0, floor_energy_kwh)
    if window_kwh <= 0.0:
        # A floor at or above the ceiling. No charge and no discharge is possible,
        # so there is genuinely no lattice to solve on. Named rather than reached
        # by accident.
        return None
    probe_kw = min(
        _CALIBRATION_PROBE_KW, window_kwh / INTERVAL_HOURS / _CALIBRATION_WINDOW_SHARE
    )
    calibration = build_state(
        soc_percent=limits.soc_for_energy(
            max(0.0, floor_energy_kwh) + window_kwh / 2.0
        ),
        limits=limits,
        reserve=reserve,
    )
    if calibration is None:
        return None
    charge_ratio, discharge_ratio = _calibrate(calibration, probe_kw)
    if charge_ratio <= 0.0 or discharge_ratio <= 0.0:
        return None

    def energy_of(bucket: int) -> float:
        return min(bucket * bucket_kwh, ceiling)

    rows: list[tuple[_Move, ...]] = []
    for source in range(buckets + 1):
        start = build_state(
            soc_percent=limits.soc_for_energy(energy_of(source)),
            limits=limits,
            reserve=reserve,
        )
        if start is None:  # pragma: no cover
            rows.append(())
            continue
        moves = [
            _Move(
                target=source,
                mode=MODE_IDLE,
                power_kw=0.0,
                delta_dc_kwh=0.0,
                charge_ac_kwh=0.0,
                discharge_ac_kwh=0.0,
                constraints=(),
            )
        ]
        for target in range(buckets + 1):
            if target == source:
                continue
            delta = energy_of(target) - energy_of(source)
            move = _move_to(start, delta, charge_ratio, discharge_ratio, target)
            if move is not None:
                moves.append(move)
        rows.append(tuple(moves))

    return PhysicsTable(
        limits=limits,
        bucket_kwh=bucket_kwh,
        buckets=buckets,
        ceiling_kwh=ceiling,
        charge_dc_per_ac=charge_ratio,
        discharge_dc_per_ac=discharge_ratio,
        moves=tuple(rows),
    )


#: The calibration probe's power, and how small a share of the usable window it
#: must fit inside.
#:
#: One kilowatt over a quarter is 0.25 kWh AC, so the probe needs roughly 0.53 kWh
#: of window to read cleanly in both directions. An eighth of the window is
#: comfortably inside that for every window the full-power probe can use, and
#: shrinks with the window when it cannot.
_CALIBRATION_PROBE_KW: float = 1.0
_CALIBRATION_WINDOW_SHARE: float = 8.0


def _calibrate(
    probe: Any, power_kw: float = _CALIBRATION_PROBE_KW
) -> tuple[float, float]:
    """Return the measured DC-per-AC ratio in each direction.

    One clamp call per direction, at a power well inside every limit, so neither
    reading is taken through a clamp that bound. The ratios are what the inverse
    conversion needs, and taking them from the clamp rather than from the limits
    means a change to the conversion cannot leave the planner behind.

    ``power_kw`` is scaled by the caller to the configured usable window. A
    reading taken through a clamp is not a ratio, it is the clamp -- which is
    exactly how a hardcoded probe silently disabled the optimiser for anyone with
    a minimum state of charge at or above 50 %.
    """
    charged = apply_request(probe, BatteryRequest.charge(power_kw))
    discharged = apply_request(probe, BatteryRequest.discharge(power_kw))
    charge_ratio = (
        (charged.end_energy_kwh - probe.energy_kwh) / charged.charge_ac_kwh
        if charged.charge_ac_kwh > 0.0
        else 0.0
    )
    discharge_ratio = (
        (probe.energy_kwh - discharged.end_energy_kwh) / discharged.discharge_ac_kwh
        if discharged.discharge_ac_kwh > 0.0
        else 0.0
    )
    return charge_ratio, discharge_ratio


def _move_to(
    start: Any,
    delta_dc_kwh: float,
    charge_ratio: float,
    discharge_ratio: float,
    target: int,
) -> _Move | None:
    """Return the move that lands exactly on a target, or ``None`` if it cannot.

    The AC energy is derived from the measured ratio and then handed to the clamp,
    which is what validates it: if the clamp reports a different DC delta, the
    move did not fit and is discarded rather than approximated.
    """
    if delta_dc_kwh > 0.0:
        power = (delta_dc_kwh / charge_ratio) / INTERVAL_HOURS
        request = BatteryRequest.charge(power)
    else:
        power = (-delta_dc_kwh / discharge_ratio) / INTERVAL_HOURS
        request = BatteryRequest.discharge(power)
    if power <= 0.0:
        return None
    outcome = apply_request(start, request)
    achieved = outcome.end_energy_kwh - start.energy_kwh
    # The clamp is the arbiter. A move it reduced is not the move that was asked
    # for, so it is dropped -- the reduced version is reachable as its own target.
    if abs(achieved - delta_dc_kwh) > 1e-6:
        return None
    return _Move(
        target=target,
        mode=outcome.mode,
        power_kw=request.power_kw,
        delta_dc_kwh=achieved,
        charge_ac_kwh=outcome.charge_ac_kwh,
        discharge_ac_kwh=outcome.discharge_ac_kwh,
        constraints=outcome.constraints,
    )


def build_horizon(
    *,
    demands: Sequence[IntervalDemand],
    prices: Sequence[IntervalPrice],
    required_reserve_kwh: Sequence[float | None],
    table: PhysicsTable,
) -> EconomicHorizon:
    """Return the contiguous prefix every input agrees on.

    The reserve requirement is quantised **up** to a bucket here, and capped at
    the physical ceiling. Up, because protecting at most one bucket too much is
    the safe error and ignoring up to one bucket of shortfall is not; and because
    a requirement on a bucket boundary makes every violation an exact multiple of
    the bucket, which is what stops the lexicographic objective paying real money
    to avoid an unrepresentable shortfall.
    """
    usable: list[IntervalDemand] = []
    priced: list[IntervalPrice] = []
    reserve: list[float] = []
    limited_by = "complete"

    for position, demand in enumerate(demands):
        if position >= len(prices) or not prices[position].known:
            limited_by = "prices"
            break
        if demand.net_demand_kwh is None:
            limited_by = "load_forecast"
            break
        if position >= len(required_reserve_kwh):
            limited_by = "reserve"
            break
        raw = required_reserve_kwh[position]
        if raw is None:
            limited_by = "reserve"
            break
        usable.append(demand)
        priced.append(prices[position])
        # **Capped one bucket below the ceiling, not at it.** A requirement the
        # pack cannot hold is not a requirement, it is an impossibility, and
        # beta.41 is where that stopped being merely questionable and became
        # unsatisfiable: household service is a state transition now, so a pack
        # that is serving the house is never quite full, and a reserve demanding a
        # *completely* full pack can never be met. Measured on a fixture whose
        # requirement exceeded a 10.0 kWh pack: the plan charged to the top and
        # still reported a 0.47 kWh violation across five intervals, which
        # suppressed the published economic value entirely.
        #
        # One bucket is the room the carry can occupy, so this is the highest
        # level a serving pack can actually reach. Where the requirement already
        # sits below it -- every production shape, where it is the floor plus a
        # margin against a pack four times larger -- this changes nothing.
        reachable = max(0, table.buckets - 1)
        reserve.append(table.energy(min(table.bucket_at_or_above(raw), reachable)))

    return EconomicHorizon(
        demands=tuple(usable),
        prices=tuple(priced),
        planning_reserve_kwh=tuple(reserve),
        limited_by=limited_by,
    )


def edge_creditable_energy_kwh(
    *,
    ceiling_kwh: float,
    forecast_surplus_kwh: float,
) -> float:
    """Return how much terminal inventory may be *valued*, given incoming sun.

    **Terminal value must not pay for displacing free energy.** A pack held full
    at the horizon edge has nowhere to put the surplus a forecast says is
    arriving, so its last kWh is not worth its replacement cost -- it is worth
    that cost *minus* the production it locks out, which for free production is
    the whole of it.

    So the credited energy is capped at the room the surplus needs. Above the cap
    the inventory is still physically there and still reported in
    ``edge_energy_kwh``; it simply earns nothing, which is the honest price of
    energy that is about to arrive for free.

    No PV accounting is duplicated: the surplus is the same quantity the reserve
    recursion already nets, and the ceiling is the battery's own.
    """
    return max(0.0, ceiling_kwh - max(0.0, forecast_surplus_kwh))


@dataclass(frozen=True, slots=True)
class PostHorizonWindow:
    """The household demand waiting just past the horizon, and what it costs.

    The two quantities :class:`TerminalValue` needs for its demand-bounded
    segment, plus the provenance of how they were obtained -- because the failure
    this class exists to prevent was **silent**. A zero-width window and a genuine
    forecast of darkness produced identical figures, so a collapse that ran every
    afternoon looked exactly like a quiet night.
    """

    demand_ac_kwh: float = 0.0
    displaced_price_eur_kwh: float = 0.0
    intervals: int = 0
    basis: str = TERMINAL_WINDOW_EMPTY
    stopped_by: str = TERMINAL_WINDOW_STOP_NONE


def post_horizon_window(
    demands: Sequence[IntervalDemand],
    prices: Sequence[IntervalPrice],
    *,
    horizon_intervals: int,
    today_interval_count: int,
    lookahead: int = TERMINAL_LOOKAHEAD_INTERVALS,
) -> PostHorizonWindow:
    """Return the demand the terminal inventory can still serve, and its price.

    **The window used to be the slice past the horizon and nothing else, and that
    slice is empty exactly when it matters most.** The priced horizon is the
    prefix where a known price *and* a demand both exist, and the price series is
    built one entry per demand -- so the moment tomorrow day-ahead publishes, the
    two series end at the same instant, the slice is empty, and the demand-bounded
    segment of the terminal value degenerates to a flat export rate. On the
    reference installation that fired every afternoon and pinned the worth of
    stored energy at ``eta_discharge * export_price``, putting the break-even
    import price below any quarter the market has ever offered.

    So when the real tail runs out, the window is replayed by **clock position**
    from the intervals the horizon already holds. The post-horizon night begins at
    the clock position tomorrow night began at, and tomorrow is inside the
    horizon, carrying its own production forecast at a price that is *known by
    construction*. Sourcing the estimator only from the priced prefix is therefore
    a guarantee rather than a hope: every price there passed
    :attr:`IntervalPrice.known`, so no unknown-price interval can reach a decision
    through this function.

    It is an estimator and it is bounded like one. Every stopping rule shortens
    the window, so a missing forecast can only *lower* the worth of stored energy.
    That asymmetry is deliberate: the terminal value lives in the cost term alone
    and can never cause a reserve violation, but overstating it licenses real
    money to be spent against a day nobody has published a price for, while
    understating it merely forgoes profit down to a floor the reserve protects
    independently.
    """

    def clock_slot(index: int) -> int:
        """Return the civil-day slot for an absolute interval index.

        The same arithmetic the price alignment uses, rather than a modulus: a
        daylight-saving day has 92 or 100 intervals, and a modulus against 96
        silently maps tomorrow evening onto today afternoon. ``-1`` is an
        unmatchable sentinel, so a missing interval count degrades to an empty
        window instead of raising.
        """
        if today_interval_count <= 0:
            return -1
        if index < today_interval_count:
            return index
        return index - today_interval_count

    head = max(0, min(horizon_intervals, len(demands), len(prices)))
    if head <= 0:
        return PostHorizonWindow()

    # The clock-indexed proxies, drawn from the priced prefix only. Later
    # positions overwrite earlier ones deliberately: today is a *partial* day
    # whose early slots have already elapsed and are absent from the series, so a
    # slot taken from tomorrow is both available and the better estimator of the
    # night after it.
    by_slot_demand: dict[int, IntervalDemand] = {}
    by_slot_import: dict[int, float] = {}
    for position in range(head):
        key = clock_slot(demands[position].index)
        if key < 0:
            continue
        by_slot_demand[key] = demands[position]
        import_price = prices[position].import_eur_kwh
        if import_price is not None:
            by_slot_import[key] = import_price

    tail = tuple(demands[head:][:lookahead])
    if tail:
        window: tuple[IntervalDemand, ...] = tail
        basis = TERMINAL_WINDOW_FORECAST_TAIL
        # **The pre-existing fallback, kept deliberately.** A real tail interval
        # whose clock position the horizon never covered still counts as demand,
        # priced at the mean of what *is* known rather than dropped -- dropping it
        # would understate the window, and this branch predates beta.41. It is
        # reached more often now only because the clock lookup it sits behind
        # stopped silently returning the *wrong* price: the slot was absolute
        # while the price array is head-relative, so a 14:00 head priced tomorrow
        # 02:00 at today 16:15. An honest mean beats a confident wrong number.
        known = [
            price.import_eur_kwh
            for price in prices[:head]
            if price.import_eur_kwh is not None
        ]
        fallback: float | None = sum(known) / len(known) if known else 0.0
    else:
        # Walk forward from the clock position the horizon ended on, stopping at
        # the first slot the horizon never covered. An explicit walk rather than a
        # comprehension that skips holes: a skipped hole shortens the window
        # without saying so, which is the class of silence this replaced.
        start = clock_slot(demands[head - 1].index) + 1
        span = max(1, today_interval_count)
        replay: list[IntervalDemand] = []
        for offset in range(lookahead):
            proxy = by_slot_demand.get((start + offset) % span)
            if proxy is None:
                break
            replay.append(proxy)
        window = tuple(replay)
        basis = TERMINAL_WINDOW_CLOCK_MATCHED
        # No fallback on the replay branch, and it needs none: every proxy was
        # drawn from a slot that carried a known price, so the lookup below cannot
        # miss. The ``None`` makes that a stopping rule rather than an assumption.
        fallback = None

    demand_kwh = 0.0
    weighted = 0.0
    counted = 0
    stopped = TERMINAL_WINDOW_STOP_LOOKAHEAD
    for interval in window:
        # The next free refill ends the window. Physical, price-blind, and the
        # bound that stops a full pack being credited for the morning sun.
        if (interval.surplus_kwh or 0.0) > 0.0:
            stopped = TERMINAL_WINDOW_STOP_SURPLUS
            break
        # PV-blind is not a forecast of darkness. Without a production forecast
        # the next free refill cannot be located at all, so a segment whose whole
        # definition is "before the next free refill" has no defensible width.
        if interval.pv_kwh is None:
            stopped = TERMINAL_WINDOW_STOP_PV_BLIND
            break
        net = interval.net_demand_kwh
        if net is None:
            stopped = TERMINAL_WINDOW_STOP_UNFORECAST
            break
        price = by_slot_import.get(clock_slot(interval.index))
        if price is None:
            price = fallback
        if price is None:
            stopped = TERMINAL_WINDOW_STOP_UNPRICED
            break
        demand_kwh += net
        weighted += net * price
        counted += 1

    if counted <= 0 or demand_kwh <= 0.0:
        return PostHorizonWindow(basis=TERMINAL_WINDOW_EMPTY, stopped_by=stopped)
    return PostHorizonWindow(
        demand_ac_kwh=demand_kwh,
        # Demand-weighted, because the energy is claimed by demand rather than by
        # time -- the rule ``survival_curves`` already applies to this quantity.
        displaced_price_eur_kwh=weighted / demand_kwh,
        intervals=counted,
        basis=basis,
        stopped_by=stopped,
    )


def solve(
    *,
    table: PhysicsTable,
    horizon: EconomicHorizon,
    start_energy_kwh: float,
    terminal_floor_kwh: float,
    minimum_trade_gain_eur: float,
    permitted: frozenset[str],
    grid_charge_margin_eur_per_kwh: float = 0.0,
    battery_throughput_cost_eur_per_kwh: float = 0.0,
    edge_value_eur_per_kwh: float = 0.0,
    edge_creditable_kwh: float = float("inf"),
    #: What terminal inventory is worth, as a *function* of the energy held rather
    #: than a rate on it. ``None`` falls back to the beta.34 flat credit built from
    #: the two fields above, so every legacy caller and every test that predates
    #: beta.35 solves exactly the problem it always did.
    terminal_value: TerminalValue | None = None,
    #: The run state the horizon's head *is already in*, as a fact reported by
    #: Stage B rather than a preference expressed by anyone.
    #:
    #: **beta.35, and it is a correction rather than a feature.** The recursion
    #: charges ``minimum_trade_gain_eur`` on every transition out of idle, and it
    #: began every solve at idle -- so an export physically in flight was priced as
    #: a *fresh run start* on each refresh, and the optimiser paid a fee it had
    #: already paid to go on doing what it was doing. On 2026-08-29 the plan moved
    #: its export from 20:00 to 21:00 under exactly that pressure. Continuing a
    #: campaign is now free; starting a new one still is not.
    head_run_state: int = _RUN_IDLE,
    #: The configured hard floor, in DC kWh. Read only to decide whether the pack
    #: can physically cover a residual load; defaults to the terminal floor, which
    #: every production caller passes as the same figure.
    floor_energy_kwh: float | None = None,
    #: Whether the inverter covers residual house load from the battery when
    #: nothing is dispatched. **Defaults to false, so behaviour is byte-identical
    #: to beta.31 unless a caller has evidence.** See ``_interval_outcomes``.
    ambient_self_consumption: bool = False,
    #: The export permission, per interval. ``export_floor`` is the DC energy the
    #: pack should still hold to reach the next refill it expects to use, and
    #: ``export_free`` says the export price already beats what that energy is
    #: worth to the house. Both ``None`` disables the gate entirely, which is what
    #: the ungated first pass and every legacy caller get.
    #:
    #: **This is a permission on a caused-export delta and nothing else.** It never
    #: enters ``violations``, never gates a hold, a charge or a load-serving
    #: discharge, and never changes the reserve curve -- so it cannot become a hard
    #: inventory bound, and the zero delta always remains available from every
    #: bucket.
    export_floor_kwh: Sequence[float] | None = None,
    export_free: Sequence[bool] | None = None,
) -> EconomicPlan:
    """Return the least-cost plan over the horizon. Pure, total, never raises.

    Backward induction over ``(interval, bucket, carry, run_state)`` -- the carry
    axis has been a dimension since beta.41 and this line omitted it. The value at
    each
    state is the pair ``(violation, cost)`` compared lexicographically, so reserve
    feasibility dominates economics without a second mechanism and without a mode
    switch: when no violation is achievable anywhere the first term ties and the
    order is pure cost.

    ``run_state`` is the third dimension and it exists for exactly one reason: a
    per-run switching cost needs to know whether this interval *starts* a run or
    continues one. Charging it per interval instead would suppress the long
    windows that are the profitable ones.
    """
    if not horizon.intervals:
        return _empty_plan(
            terminal_floor_kwh, permitted, ECONOMIC_UNAVAILABLE_HORIZON_EMPTY
        )

    count = horizon.intervals
    buckets = table.buckets
    start_bucket = table.bucket_at_or_below(start_energy_kwh)

    ac_by_delta = _ac_by_delta(table)
    hard_floor_kwh = (
        terminal_floor_kwh if floor_energy_kwh is None else floor_energy_kwh
    )
    # The most the pack can deliver to the house in one quarter. Read from the
    # limits the table was built from, so there is one authority for it.
    # The gate is on only when the caller supplied both halves for every
    # interval. A partial curve is a programming error, not a weaker gate.
    gated = (
        export_floor_kwh is not None
        and export_free is not None
        and len(export_floor_kwh) >= count
        and len(export_free) >= count
    )
    max_discharge_ac_kwh = table.limits.max_discharge_kw * INTERVAL_HOURS
    # The smallest discharge the state space can express, read from the table's own
    # moves rather than derived from the bucket -- the clamp is the authority for
    # what a delta actually delivers.
    discharges = [
        discharge_ac
        for delta, (_charge_ac, discharge_ac) in ac_by_delta.items()
        if delta < 0 and discharge_ac > 0.0
    ]
    smallest_discharge_ac_kwh = min(discharges) if discharges else 0.0
    # The carry axis resolution, needed here because household service is rounded
    # to it *before* its flows are split -- see ``_interval_outcomes``.
    carry_step_kwh = table.bucket_kwh / AMBIENT_CARRY_STEPS
    carry_states = AMBIENT_CARRY_STEPS
    outcomes_per_interval, drain_steps = _outcomes_with_carried_service(
        horizon=horizon,
        ac_by_delta=ac_by_delta,
        permitted=permitted,
        ambient_self_consumption=ambient_self_consumption,
        max_discharge_ac_kwh=max_discharge_ac_kwh,
        discharge_efficiency=table.limits.discharge_efficiency,
        smallest_discharge_ac_kwh=smallest_discharge_ac_kwh,
        carry_step_kwh=carry_step_kwh,
    )
    # ``terminal_floor_kwh`` is a **physical floor the plan must still hold at the
    # end of the horizon**, and since beta.18 its only production value is the
    # user's configured minimum. Down, so the plan never assumes more stored
    # energy than the pack holds, and then clamped to what the state space can
    # actually reach.
    #
    # The clamp stays because it is a *reachability guard*, not a policy: a floor
    # the lattice cannot express would make every state infeasible and refuse to
    # plan at all. What changed in beta.18 is what the caller supplies.
    #
    # Until beta.18 the coordinator passed the **hold trajectory's endpoint**,
    # meaning "end no lower than doing nothing would have". That reads like an
    # anti-dumping rule and is not one. On a horizon with no surplus production
    # ahead the idle walk is flat, so the requirement collapsed to "end no lower
    # than you are now" -- a prohibition on *net discharge*. Recomputed from the
    # current state each refresh it also ratcheted: a charge raised the floor, the
    # next refresh inherited it, and the pack was locked out of late-horizon value
    # for good. On a nineteen-quarter horizon ending in four quarters at
    # 1.20 EUR/kWh it sold nothing into the peak and *bought* 4.74 kWh at peak
    # prices.
    #
    # It was also a second, hidden reserve, and "doing nothing" is neither a
    # physical requirement nor an economic one. The authoritative requirement
    # already exists: the pointwise dynamic reserve, whose own forecast
    # legitimately outlives the price horizon -- 143 intervals against 47 on the
    # live installation -- so it is substantial exactly where the prices stop.
    # Energy above it is discretionary, and the objective is free to trade it.
    ambient = _ambient_walk(
        table=table,
        outcomes_per_interval=outcomes_per_interval,
        start_bucket=start_bucket,
    )
    terminal_bucket = min(
        table.bucket_at_or_below(terminal_floor_kwh),
        ambient[-1] if ambient else start_bucket,
    )
    # **Clamped to what doing nothing can physically reach, not to the lattice
    # level it lands on.** The reachability guard has always lowered this floor to
    # the endpoint of the do-nothing walk, because a floor no state can reach
    # makes every state infeasible and refuses to plan at all. Since beta.41 that
    # walk *drains*: its lattice endpoint overstates what the pack will be holding
    # by the household service taken along the way, so the bound has to be the
    # physical endpoint or the guard stops guarding.
    enforced_floor_kwh = min(
        table.energy(terminal_bucket),
        _ambient_walk_physical_end_kwh(
            table=table,
            outcomes_per_interval=outcomes_per_interval,
            ambient_walk=ambient,
            start_bucket=start_bucket,
            hard_floor_kwh=hard_floor_kwh,
            carry_step_kwh=carry_step_kwh,
            drain_steps=drain_steps,
        ),
    )

    # Value and policy tables. ``value[b][r]`` is the best (violation, cost) from
    # this interval onwards; ``choice`` remembers which move produced it so the
    # plan can be walked forward afterwards.
    value: list[list[list[tuple[float, float]]]] = [
        [[_UNREACHABLE for _ in _RUN_STATES] for _ in range(carry_states)]
        for _ in range(buckets + 1)
    ]
    # **Where the terminal value enters, and it is still one array.** The
    # terminal condition used to be a pure feasibility test carrying no price,
    # which is exactly what made energy above the floor worth nothing at the
    # horizon end. Seeding it with a credit gives terminal inventory an explicit
    # worth, so the backward induction trades it against today's prices at the
    # margin instead of against a wall. A *credit*, hence a negative cost.
    #
    # beta.35 replaces the flat rate with :class:`TerminalValue`, which is concave
    # and bounded by the demand it can actually serve. The seed is the same shape,
    # the same one array, and costs the search nothing: it is a function of the
    # state alone, which is the standing rule for anything that may enter this
    # recursion at all.
    #
    # **beta.41 widened "state" from the bucket to the bucket and its carry**, and
    # that is the whole of the correction. The rule was never about
    # one-dimensionality; it is about the seed not depending on how a state was
    # reached. Physical energy satisfies it and the lattice level does not, because
    # the lattice level is not what the pack will be holding.
    #
    # It cannot reintroduce "pay anything": it is finite, non-negative, bounded
    # above by the dearest price seen, and it lives in the second element of the
    # pair, so reserve feasibility still dominates it lexicographically.
    terminal = terminal_value or TerminalValue(
        edge_value_eur_per_kwh=edge_value_eur_per_kwh,
        edge_creditable_kwh=edge_creditable_kwh,
        basis=TERMINAL_VALUE_BASIS_FLAT_EDGE,
    )
    # **Priced on the energy the pack will actually hold, not on the lattice
    # level.** The lattice endpoint is the level the recursion decided; ambient
    # service has been taking energy out of the pack the whole way there without
    # moving it, so the two differ by the horizon's drain. On the live 2026-09-03
    # 20:45 horizon that was a 9.75 kWh lattice endpoint credited while the pack
    # ended at the 4.32 kWh floor -- and crediting inventory that will not be
    # there is what collapsed the marginal value of storage to the export price.
    #
    # Exact for a trajectory that holds, since ``max(0, E - drain)`` is precisely
    # what :func:`_walk_forward` reports for one, and an over-statement of the
    # drain for one that acts, which is the conservative direction: it
    # under-credits. Still a function of the bucket alone -- the drain is a single
    # scalar here -- so the standing rule for this recursion is intact.
    edge_credit = [
        [
            terminal.credit_eur(
                _physical_energy_kwh(table.energy(bucket), carry, carry_step_kwh),
                enforced_floor_kwh,
            )
            for carry in range(carry_states)
        ]
        for bucket in range(buckets + 1)
    ]
    energies = [table.energy(bucket) for bucket in range(buckets + 1)]
    physical = [
        [
            _physical_energy_kwh(energies[bucket], carry, carry_step_kwh)
            for carry in range(carry_states)
        ]
        for bucket in range(buckets + 1)
    ]
    for bucket in range(buckets + 1):
        for carry in range(carry_states):
            # **The terminal condition, on physical energy.** This is not the
            # hard floor -- that is a reserve, enforced through ``violations``
            # inside the horizon -- it is the requirement that the plan *end* at
            # or above the terminal floor, which is what stops the last interval
            # dumping the pack. Dropping it was measured to make an
            # eight-interval fixture discharge from 11.0 to 9.0 kWh against an
            # 11.0 floor while still reporting no violation.
            feasible = physical[bucket][carry] >= enforced_floor_kwh - 1e-9
            for run in _RUN_STATES:
                value[bucket][carry][run] = (
                    (0.0, -edge_credit[bucket][carry]) if feasible else _UNREACHABLE
                )

    choice: list[list[list[list[int]]]] = [
        [
            [[-1 for _ in _RUN_STATES] for _ in range(carry_states)]
            for _ in range(buckets + 1)
        ]
        for _ in range(count)
    ]

    for position in range(count - 1, -1, -1):
        reserve_kwh = horizon.planning_reserve_kwh[position]
        outcomes = outcomes_per_interval[position]
        following = value
        value = [
            [[_UNREACHABLE for _ in _RUN_STATES] for _ in range(carry_states)]
            for _ in range(buckets + 1)
        ]
        # Violation is a property of where the interval *lands*, and it lands on a
        # physical energy. Measuring it on the lattice level is what allowed a plan
        # to publish ``violation_kwh: 0.0`` while its own reconstructed trajectory
        # ended below zero.
        violations = [
            [max(0.0, reserve_kwh - level) for level in row] for row in physical
        ]
        steps = drain_steps[position]

        for bucket in range(buckets + 1):
            moves = table.moves[bucket]
            for carry in range(carry_states):
                if physical[bucket][carry] < -1e-9:
                    # **Only the impossible is excluded here, not the
                    # undesirable.** A pack below the configured floor is a state
                    # it can genuinely be in -- that is the whole survival case,
                    # and excluding it made every below-floor horizon report
                    # ``economic_terminal_unreachable`` and plan nothing, which is
                    # the beta.31 immobilisation wearing a different name. The
                    # floor is a *reserve*: it is enforced through ``violations``,
                    # lexicographically above cost, and negative energy is the
                    # only thing physics forbids outright.
                    continue
                for run in _RUN_STATES:
                    best = _UNREACHABLE
                    best_move = -1
                    for offset, move in enumerate(moves):
                        outcome = outcomes.get(move.target - bucket)
                        if outcome is None or not outcome.permitted:
                            continue
                        # **The export permission.** Refuse only a move that (a)
                        # pushes energy across the meter beyond what the site would
                        # have spilled anyway, (b) at a price that does not beat
                        # what that energy is worth to the house before the next
                        # refill, and (c) would leave the pack below what it needs
                        # to get there.
                        #
                        # All three, because any one alone would be wrong: (a)
                        # keeps self-consumption untouched, (b) keeps a genuinely
                        # good sale available, and (c) keeps the protection about
                        # *inventory* the plan actually needs rather than a blanket
                        # reluctance to sell.
                        if (
                            gated
                            and outcome.caused_export
                            and not export_free[position]
                        ):
                            # **(c), and beta.34 states when it is evidence at
                            # all.** ``energies[-1]`` is the pack's ceiling. A
                            # requirement at or above it is a test no reachable
                            # state can pass, so it carries no information about
                            # *this* sale -- it says the household will be short
                            # whatever happens here. The live installation
                            # published 23.09 kWh against a 21.6 kWh pack on
                            # 2026-08-29 and read that as "never export".
                            #
                            # Where the requirement is unsatisfiable the price test
                            # decides alone, and it is the right test: if the
                            # household must buy this energy back regardless, a
                            # sale below the buy-back cost is a loss and a sale
                            # above it is a gain, and (b) is exactly that
                            # comparison.
                            #
                            # **beta.41 measures (c) on physical energy**, which is
                            # the inventory the sale would actually leave behind.
                            unsatisfiable = export_floor_kwh[position] >= energies[-1]
                            if unsatisfiable:
                                continue
                        # **Household service is part of the transition now.** The
                        # inverter covers residual load from the pack whenever it
                        # physically can; it is not a choice the optimiser makes,
                        # so it is not modelled as one. Serving moves the carry and
                        # releases whole buckets as it fills; where the pack cannot
                        # reach the floor and still serve, service stops and the
                        # interval imports instead -- which is what the hardware
                        # does.
                        target = move.target
                        landed = carry
                        cost = outcome.cost_eur
                        if outcome.ambient is not None and steps > 0:
                            spent = carry + steps
                            released, landed = divmod(spent, carry_states)
                            served_target = target - released
                            if (
                                served_target >= 0
                                and physical[served_target][landed]
                                >= hard_floor_kwh - 1e-9
                            ):
                                target = served_target
                                cost = outcome.ambient.cost_eur
                            else:
                                landed = carry
                        if (
                            gated
                            and outcome.caused_export
                            and not export_free[position]
                            and physical[target][landed] < export_floor_kwh[position]
                        ):
                            continue
                        onward_state = _resolved_run_state(outcome.run_state, run)
                        onward = following[target][landed][onward_state]
                        if onward >= _UNREACHABLE:
                            continue
                        if onward_state != _RUN_IDLE and onward_state != run:
                            cost += minimum_trade_gain_eur
                        # The per-kWh margin, charged **locally** on this interval's
                        # own marginal grid-caused charging. Local is what makes it
                        # free: a cost that depends on a whole run's size could not
                        # be charged here at all, while one that depends only on
                        # this interval can.
                        #
                        # Adding ``margin * kWh`` is exactly "this energy must earn
                        # at least ``margin`` per kWh beyond what it costs to buy".
                        if grid_charge_margin_eur_per_kwh > 0.0:
                            cost += (
                                grid_charge_margin_eur_per_kwh * outcome.grid_charge_kwh
                            )
                        # **The only per-kWh cost on the discharge side.** Charged
                        # on AC throughput in *both* directions, so four shallow
                        # cycles cost four times what one equivalent cycle does and
                        # the search prefers the deep one at equal revenue.
                        #
                        # A different base from the margin, deliberately: that one
                        # measures *purchased* energy, this one measures
                        # *movement*. Neither is depreciation, and conflating them
                        # would charge grid charging twice.
                        if battery_throughput_cost_eur_per_kwh > 0.0:
                            cost += battery_throughput_cost_eur_per_kwh * (
                                outcome.charge_ac_kwh + outcome.discharge_ac_kwh
                            )
                        candidate = (
                            onward[0] + violations[target][landed],
                            onward[1] + cost,
                        )
                        if candidate < best:
                            best = candidate
                            best_move = offset
                    value[bucket][carry][run] = best
                    choice[position][bucket][carry][run] = best_move

    if value[start_bucket][0][head_run_state] >= _UNREACHABLE:  # pragma: no cover
        # Note the margin cannot reach this branch. It is a *cost*, and the
        # objective compares ``(violation, cost)`` lexicographically, so no cost
        # can make a state unreachable or outrank reserve feasibility -- it can
        # only order paths that violate the reserve equally. That is why the
        # margin needs no exemption for reserve or safety charging.
        # The ambient walk is itself a feasible path to ``terminal_bucket``, so
        # this is unreachable by construction. Reported rather than raised, and
        # named honestly: an earlier version reported "horizon empty" here, which
        # was a lie about a horizon that was four intervals long.
        return _empty_plan(
            enforced_floor_kwh, permitted, ECONOMIC_UNAVAILABLE_TERMINAL_UNREACHABLE
        )

    return _walk_forward(
        table=table,
        horizon=horizon,
        choice=choice,
        outcomes_per_interval=outcomes_per_interval,
        start_bucket=start_bucket,
        terminal_floor_kwh=enforced_floor_kwh,
        terminal_bucket=terminal_bucket,
        hard_floor_kwh=hard_floor_kwh,
        ambient_self_consumption=ambient_self_consumption,
        minimum_trade_gain_eur=minimum_trade_gain_eur,
        permitted=permitted,
        grid_charge_margin_eur_per_kwh=grid_charge_margin_eur_per_kwh,
        battery_throughput_cost_eur_per_kwh=battery_throughput_cost_eur_per_kwh,
        edge_value_eur_per_kwh=edge_value_eur_per_kwh,
        edge_creditable_kwh=edge_creditable_kwh,
        terminal_value=terminal,
        head_run_state=head_run_state,
        # **The head layer, kept rather than discarded.** ``value`` has just been
        # rotated for the last time, so it holds position zero: the optimal
        # cost-to-go from *now*, per bucket, per run state. That is the marginal
        # value of stored energy, already computed, and beta.34 threw it away every
        # refresh. Retaining it costs one reference and changes no decision.
        # **The head layer at carry zero**, which is the only carry the head can
        # be in: nothing has been drained yet. So the published curve keeps the
        # shape every reader already expects, and the retention gate and the
        # marginal-value machinery are untouched by the new axis.
        head_value=tuple(tuple(row[0]) for row in value),
        # The carry resolution the recursion used, so the walk replays the same
        # transition rather than re-deriving one.
        carry_step_kwh=carry_step_kwh,
        carry_states=carry_states,
        drain_steps=drain_steps,
    )


def _ambient_walk(
    *,
    table: PhysicsTable,
    outcomes_per_interval: list[dict[int, _DeltaOutcome]],
    start_bucket: int,
) -> list[int]:
    """Return the bucket doing nothing lands on, interval by interval.

    The bucketed counterpart of the Phase-3 hold trajectory, and **the one
    definition of "doing nothing" this module has.** Two callers depend on it and
    they must agree: the terminal bound (where it ends) and
    :func:`hold_cost` (what it costs along the way). Two expressions of one
    counterfactual is one too many -- the same reasoning that makes
    ``split_grid_energy`` the sole grid-residual authority.

    Computed here rather than read off ``plan.reference`` because that trajectory
    is continuous while this state space is not, and a bound expressed in the
    wrong resolution is a bound that can be unsatisfiable.

    At each interval it takes the highest reachable target among the deltas that
    are *not a decision* -- true idle and ambient absorption. Never a discharge,
    never a purchase, so the endpoint is a lower bound on what any feasible plan
    can reach and is therefore always itself feasible.

    Returns one bucket per interval, the bucket the interval **ends** on, so
    ``len(result) == len(outcomes_per_interval)``.
    """
    bucket = start_bucket
    walk: list[int] = []
    for outcomes in outcomes_per_interval:
        best = bucket
        for move in table.moves[bucket]:
            outcome = outcomes.get(move.target - bucket)
            if outcome is None or not outcome.permitted:
                continue
            if outcome.run_state in (_RUN_IDLE, _RUN_ABSORB) and move.target > best:
                best = move.target
        bucket = best
        walk.append(bucket)
    return walk


def _outcomes_with_carried_service(
    *,
    horizon: EconomicHorizon,
    ac_by_delta: dict[int, tuple[float, float]],
    permitted: frozenset[str],
    ambient_self_consumption: bool,
    max_discharge_ac_kwh: float,
    discharge_efficiency: float,
    smallest_discharge_ac_kwh: float,
    carry_step_kwh: float,
) -> tuple[list[dict[int, _DeltaOutcome]], tuple[int, ...]]:
    """Return the priced intervals and the carry steps each one takes.

    **Two passes, because the quantisation is cumulative and the flows have to
    agree with it.** The first pass prices every interval with the service
    unrounded, and is read only to find how much each interval *would* take. The
    second rebuilds them with the amount the carry axis can actually express, so
    the meter, the price and the state all come from one figure.

    **The meter is exact and the state is quantised, and that split is the whole
    design.** The flows and the price come from the residual load the household
    actually has, so the inverter never gives more than was asked for and no
    export is fabricated -- quantising the flows too was tried and cost 230
    failing tests across Stage-B families the change had no business touching,
    because a fabricated export changes campaign classification and row
    objectives.

    The *state* moves in whole carry steps, and the remainder is carried rather
    than discarded, which holds the horizon total to **0.1 %** instead of the
    ~90 % that flooring each interval independently would give. What remains is a
    timing discretisation: a fraction of one interval's service is recorded
    against the next. It is bounded by one step at any moment and nets to nothing
    across the horizon.
    """
    raw = [
        _interval_outcomes(
            ac_by_delta=ac_by_delta,
            load_ac_kwh=demand.baseline_kwh or 0.0,
            pv_ac_kwh=demand.pv_kwh or 0.0,
            price=horizon.prices[position],
            permitted=permitted,
            ambient_self_consumption=ambient_self_consumption,
            max_discharge_ac_kwh=max_discharge_ac_kwh,
            discharge_efficiency=discharge_efficiency,
            smallest_discharge_ac_kwh=smallest_discharge_ac_kwh,
        )
        for position, demand in enumerate(horizon.demands)
    ]
    if carry_step_kwh <= 0.0:
        return raw, tuple(0 for _ in raw)

    steps: list[int] = []
    owed = 0.0
    taken = 0
    for outcomes in raw:
        hold = outcomes.get(0)
        if hold is not None and hold.ambient is not None:
            owed += hold.ambient.dc_kwh
        whole = int(owed / carry_step_kwh + 1e-12)
        steps.append(whole - taken)
        taken = whole

    return raw, tuple(steps)


def _ambient_walk_physical_end_kwh(
    *,
    table: PhysicsTable,
    outcomes_per_interval: list[dict[int, _DeltaOutcome]],
    ambient_walk: list[int],
    start_bucket: int,
    hard_floor_kwh: float,
    carry_step_kwh: float,
    drain_steps: tuple[int, ...],
) -> float:
    """Return the energy the do-nothing trajectory physically ends holding.

    :func:`_ambient_walk` gives the *lattice* level doing nothing lands on, which
    since beta.41 is no longer the energy the pack will be holding: household
    service is taken along the way and the carry records it. The terminal
    reachability guard needs the physical figure, because a floor above what
    doing nothing can reach is a floor no state can pass.

    Walked with the same rule the recursion and the forward walk use, so all three
    agree on what "doing nothing" means -- the reason ``_ambient_walk`` is a single
    definition in the first place.
    """
    bucket = start_bucket
    carry = 0
    for position, target in enumerate(ambient_walk):
        outcome = outcomes_per_interval[position].get(target - bucket)
        landed = target
        steps = drain_steps[position] if position < len(drain_steps) else 0
        if outcome is not None and outcome.ambient is not None and steps > 0:
            released, spent = divmod(carry + steps, max(1, AMBIENT_CARRY_STEPS))
            served = target - released
            if (
                served >= 0
                and _physical_energy_kwh(table.energy(served), spent, carry_step_kwh)
                >= hard_floor_kwh - 1e-9
            ):
                landed = served
                carry = spent
        bucket = landed
    return _physical_energy_kwh(table.energy(bucket), carry, carry_step_kwh)


@dataclass(frozen=True, slots=True)
class _DeltaOutcome:
    """What one bucket-delta does in one interval, priced and classified.

    Keyed by the delta rather than by the move, because the AC energies for a
    given change in stored energy are identical from every bucket -- the clamp
    rejects any move it had to reduce, so every surviving move is unclamped and
    therefore exactly linear. That makes this table 177 entries per interval
    instead of one per state, which is the difference between calling
    :func:`battery.split_grid_energy` thirty-four thousand times and nine hundred
    thousand times for one solve.
    """

    charge_ac_kwh: float
    discharge_ac_kwh: float
    grid_import_kwh: float
    grid_export_kwh: float
    curtailed_kwh: float
    cost_eur: float
    action: str
    permitted: bool
    #: Which run this delta belongs to, and therefore whether it costs a switching
    #: fee. Derived from the *economic* classification rather than from the move's
    #: physical mode, because a run is an economic object: ambient absorption of
    #: production the house cannot use moves the battery without being a trade.
    #: May be ``_RUN_ABSORB``, which :func:`_resolved_run_state` turns into
    #: whatever run was already in progress.
    run_state: int
    #: What the interval would have imported, exported and cost with the battery
    #: left alone. Identical for every delta -- it is a property of the interval,
    #: not of the choice -- and carried here so the chosen outcome and its own
    #: counterfactual travel together.
    #:
    #: This is what makes marginal attribution *exact* rather than a heuristic:
    #: the grid import a run caused is its own import minus this.
    idle_import_kwh: float
    idle_export_kwh: float
    idle_cost_eur: float
    #: The grid import this move *caused*, and only when it caused it by charging:
    #: ``flows.import - idle.import`` for a discretionary charge, zero otherwise.
    #:
    #: The basis for ``grid_charge_margin_eur_per_kwh``, and the reason that margin
    #: needs no exemption rules. Ambient absorption causes no extra import, so the
    #: basis is zero for it. A discharge is not charging, so the basis is zero for
    #: load avoidance and for export. A quarter that mixes sun and grid is charged
    #: on the grid share alone, because the share is what this measures.
    grid_charge_kwh: float = 0.0
    #: Whether this move pushes energy across the meter *beyond* what the site
    #: would have exported anyway, by more than the actuator can express.
    #:
    #: Computed at the label site and carried rather than re-derived, because the
    #: export gate needs exactly this predicate and a second derivation is a second
    #: thing to keep in step. ``False`` for every charge, every hold, and every
    #: discharge whose spill is a lattice remainder.
    caused_export: bool = False
    #: The same, for grid-caused import. Carried for symmetry and for diagnostics.
    caused_import: bool = False
    #: The hold delta's *ambient* alternative: what the interval imports, exports
    #: and costs if the inverter covers the residual load from the battery instead
    #: of buying it, together with the AC and DC energy that costs.
    #:
    #: Carried rather than substituted because whether it applies depends on the
    #: **bucket** -- a pack at the floor cannot serve anything -- and this object is
    #: shared by every bucket at this interval. ``solve`` and ``_walk_forward``
    #: choose between the two with the bucket in hand. ``None`` on every non-hold
    #: delta and whenever ambient self-consumption is not modelled, in which case
    #: behaviour is byte-identical to beta.31.
    ambient: _AmbientOutcome | None = None


def upper_net_demand_curve(
    demands: Sequence[IntervalDemand],
    risk: ForecastRisk,
    *,
    adaptation_ceiling: float,
) -> tuple[tuple[float, ...], float, bool]:
    """Return the protective net-demand curve, the ratio used, and whether it clipped.

    ``max(0, baseline * adapt - pv + err)`` per interval, in **AC kWh** -- the same
    boundary ``baseline_kwh`` and ``pv_kwh`` are already at, so nothing here needs
    an efficiency.

    **This curve reaches the export permission and the Safety-Buy extension, and
    nothing else.** It must never enter a priced quantity: the cost objective keeps
    using ``demand.baseline_kwh``, because smuggling a pessimistic forecast into
    the objective would be building a second forecast, which is a stated non-goal.

    Adaptation is one-sided and clipped. A *quiet* today may not license selling
    more -- only "today is busier than the model expected" can strand the pack --
    and the ceiling stops an unstable early-morning ratio, when expected-so-far is
    small, from becoming a runaway multiplier.

    The cumulative error allowance is capped by the P50 demand it corrects: an
    allowance larger than the forecast is not a correction, it is a different
    forecast.
    """
    raw = 1.0 if risk.adaptation_ratio is None else risk.adaptation_ratio
    adapt = min(max(1.0, raw), adaptation_ceiling)
    clipped = raw > adaptation_ceiling

    curve: list[float] = []
    p50_total = 0.0
    err_total = 0.0
    for position, demand in enumerate(demands):
        baseline = demand.baseline_kwh or 0.0
        pv = demand.pv_kwh or 0.0
        factor = adapt if position < risk.today_interval_count else 1.0
        p50 = max(0.0, baseline - pv)
        err = err_for(demand, risk)
        p50_total += p50
        err_total += err
        curve.append(max(0.0, baseline * factor - pv + err))

    if err_total > p50_total > 0.0:
        # Scale the whole allowance back rather than truncating the tail, so the
        # shape of the protection still follows the shape of the demand.
        scale = p50_total / err_total
        curve = [
            max(
                0.0,
                (demand.baseline_kwh or 0.0)
                * (adapt if position < risk.today_interval_count else 1.0)
                - (demand.pv_kwh or 0.0)
                + err_for(demand, risk) * scale,
            )
            for position, demand in enumerate(demands)
        ]
    return tuple(curve), adapt, clipped


def survival_curves(
    upper_net_demand: Sequence[float],
    prices: Sequence[IntervalPrice],
    *,
    window_end: int,
    floor_energy_kwh: float,
    discharge_efficiency: float,
    ceiling_kwh: float | None = None,
) -> tuple[tuple[float, ...], tuple[float, ...], tuple[float | None, ...]]:
    """Return ``(raw_survival, effective_survival, p_protect)`` per interval.

    The energy curve is **DC**: the house is served at AC, so the pack must hold
    ``AC / eta_discharge`` to deliver it. The floor is added because survival means
    *reaching the refill without crossing the floor*, not *without emptying*.

    The price curve is **EUR per grid AC kWh on both sides, with no efficiency at
    all**, and that is worth stating because it looks wrong at first glance. One DC
    kWh held to serve the house later avoids ``p_import * eta_discharge``; the same
    DC kWh exported now earns ``p_export * eta_discharge``. Same energy, same
    single conversion -- **the efficiency cancels** and the comparison is prices
    directly. An earlier draft divided by the round trip, which made the gate about
    11 % too strict and would have refused genuinely good trades.

    Demand-weighted, because the energy is claimed by demand rather than by time:
    an hour of darkness and an hour of cooking do not have equal call on it.

    **Two energy curves since beta.34, and the difference is the whole point.**
    The raw curve is what the household would need; it is an estimate of *demand*
    and may legitimately exceed what any pack could hold. The effective curve is
    the raw one clamped to ``ceiling_kwh``, and it is the only one an export
    decision may read -- because a requirement above capacity is not a fact about
    this export, it is a fact about the week, and a test no state can pass is not
    evidence. The raw figure stays published so the over-capacity condition is
    *visible* rather than silently rounded away.
    """
    count = len(upper_net_demand)
    raw: list[float] = []
    energy: list[float] = []
    price: list[float | None] = []
    for position in range(count):
        stop = min(window_end, count)
        window = range(position, max(position, stop))
        needed_ac = sum(upper_net_demand[k] for k in window)
        required = floor_energy_kwh + (
            needed_ac / discharge_efficiency if discharge_efficiency > 0.0 else 0.0
        )
        raw.append(required)
        energy.append(required if ceiling_kwh is None else min(required, ceiling_kwh))
        weight = 0.0
        weighted = 0.0
        for k in window:
            if k >= len(prices):
                break
            import_price = prices[k].import_eur_kwh
            if import_price is None:
                continue
            weight += upper_net_demand[k]
            weighted += upper_net_demand[k] * import_price
        # No demand in the window means nothing is spoken for, so there is nothing
        # to protect and no price to protect it at. ``None``, never zero: zero would
        # read as "any export beats this".
        price.append(weighted / weight if weight > 0.0 else None)
    return tuple(raw), tuple(energy), tuple(price)


def _ambient_applies(
    outcome: _DeltaOutcome, *, energy_kwh: float, floor_energy_kwh: float
) -> bool:
    """Return whether the pack can actually cover this interval's residual load.

    **The third clamp, and the one that needs the bucket.** Net demand and
    discharge power are bounded once per interval; the energy available above the
    floor is a property of where the trajectory *is*. A pack at the floor cannot
    self-consume, and a model that said otherwise would tell the optimiser that
    holding at 20 % costs nothing -- removing the very pressure to buy that keeps
    the floor safe.

    The floor here is the configured hard floor, not the reserve curve: the clamp
    is about what the hardware can physically deliver, and the reserve curve is an
    economic instrument layered above it.
    """
    ambient = outcome.ambient
    if ambient is None:
        return False
    return energy_kwh - ambient.dc_kwh >= floor_energy_kwh - 1e-9


def _physical_energy_kwh(energy_kwh: float, carry: int, carry_step_kwh: float) -> float:
    """Return the energy actually left in the pack for a lattice state.

    **The one physical quantity, and beta.41 exists because there used to be
    two.** The lattice level is what the recursion can address; ``carry`` is the
    sub-bucket household service already taken out of it, in
    :data:`AMBIENT_CARRY_STEPS` steps of one bucket. Every physical constraint --
    the hard floor, the reserve, reachability, the terminal credit, the marginal
    worth of storage, the export permission and the forward reconstruction --
    reads this and nothing else.

    Before this, the recursion measured all of them against the lattice level
    alone while the forward walk subtracted the drain afterwards. On the live
    2026-09-03 horizon that left the optimiser believing it held 9.75 kWh where
    the pack held 4.32, so a terminal credit was paid on energy the household had
    already consumed and the same kilowatt-hour could be exported twice.
    """
    return energy_kwh - carry * carry_step_kwh


def _ambient_carry_steps(dc_kwh: float, carry_step_kwh: float) -> int:
    """Return an interval's household service in whole carry steps.

    **Rounded down, and the direction is a physical constraint rather than a
    preference.** The inverter covers the residual load and no more; rounding to
    nearest lets the modelled service exceed it -- 0.125 kWh against a 0.099 kWh
    residual on a measured interval -- and the surplus then has to leave as export
    or be spilled, neither of which the hardware does.

    Flooring costs fidelity in the other direction: an interval whose residual is
    under one step registers no service at all, and the grid covers it. That
    understates how long the pack lasts, which is the safe way to be wrong about a
    battery.
    """
    if carry_step_kwh <= 0.0 or dc_kwh <= 0.0:
        return 0
    return int(dc_kwh / carry_step_kwh)


@dataclass(frozen=True, slots=True)
class _AmbientOutcome:
    """What a hold interval costs when the inverter serves the house itself.

    Every figure is at a named boundary: the grid pair at the meter, the discharge
    at the battery AC terminal, and ``dc_kwh`` at the pack -- the last being what
    must be available above the floor for any of it to be possible.
    """

    grid_import_kwh: float
    grid_export_kwh: float
    cost_eur: float
    discharge_ac_kwh: float
    dc_kwh: float


def _ac_by_delta(table: PhysicsTable) -> dict[int, tuple[float, float]]:
    """Map each reachable bucket delta to the AC energies the clamp produced.

    Read out of the physics table rather than derived, so the AC figures used for
    pricing are the clamp's own even though they are indexed by delta.
    """
    found: dict[int, tuple[float, float]] = {}
    for source, row in enumerate(table.moves):
        for move in row:
            delta = move.target - source
            if delta not in found:
                found[delta] = (move.charge_ac_kwh, move.discharge_ac_kwh)
    return found


def _interval_outcomes(
    *,
    ac_by_delta: dict[int, tuple[float, float]],
    load_ac_kwh: float,
    pv_ac_kwh: float,
    price: IntervalPrice,
    permitted: frozenset[str],
    ambient_self_consumption: bool = False,
    max_discharge_ac_kwh: float = 0.0,
    discharge_efficiency: float = 1.0,
    smallest_discharge_ac_kwh: float = 0.0,
) -> dict[int, _DeltaOutcome]:
    """Price and classify every candidate delta for one interval.

    **Both permissions are measured against the idle baseline, not against the
    direction.** The idle case is computed first, and only what the battery causes
    *beyond* it counts as a choice the optimizer made:

    * Production exceeding house load spills to the grid whatever the battery
      does, so forbidding a state because of a spill the battery did not cause
      would make the interval infeasible rather than safe.
    * Symmetrically, storing production the house cannot use draws nothing from
      the grid. It is **ambient physical behaviour, never intent** -- the same
      thing :func:`simulation.simulate` models as ``absorb_surplus`` -- so it is
      always permitted, is labelled ``hold``, and costs no switching fee. Gating
      it behind the grid-charging opt-in made the model believe a battery never
      absorbs its own solar, which on any sunny day put the hold trajectory's
      endpoint out of reach and collapsed the whole plan to unavailable.
    """
    idle_flows = split_grid_energy(
        load_ac_kwh=load_ac_kwh,
        pv_ac_kwh=pv_ac_kwh,
        charge_ac_kwh=0.0,
        discharge_ac_kwh=0.0,
    )
    unavoidable_export = idle_flows.export_kwh
    unavoidable_import = idle_flows.import_kwh
    import_price = price.import_eur_kwh or 0.0
    export_price = price.export_eur_kwh or 0.0
    # The interval's cost with the battery left alone. Priced on exactly the same
    # grid quantities and the same prices as every other cost in this module, so
    # a marginal figure derived from it is a difference of like with like.
    idle_cost_eur = (
        import_price * unavoidable_import - export_price * unavoidable_export
    )
    curtail_allowed = ECONOMIC_ACTION_CURTAIL in permitted

    # **The ambient alternative to holding, computed once per interval.**
    #
    # An inverter with nothing dispatched does not let the house import while the
    # pack sits: it covers the residual load from the battery. That is the same
    # ambient behaviour beta.31 already models in the charge direction as surplus
    # absorption, and modelling only one direction of it is what left the discharge
    # side to a lattice that cannot express it (see the module note on R5).
    #
    # Clamped by the residual load -- it never *creates* a discharge -- and by the
    # quarter's discharge power. The third clamp, the energy actually available
    # above the floor, needs the bucket and is applied by the callers.
    ambient: _AmbientOutcome | None = None
    # **Only where the lattice cannot express the service.** This model exists to
    # fill exactly one gap: a residual load smaller than the smallest discharge the
    # state space can represent. Above that threshold the solver's own discharge
    # moves fit, and it must keep choosing them -- a load-serving discharge is a
    # real economic decision with a real published action, and replacing it with
    # ``hold`` would hide the battery covering an expensive evening.
    #
    # So the trigger is the lattice, not the price and not the mode. Below one
    # discharge bucket there is no move that serves without overshooting, and
    # beta.31 answered that by importing the whole load.
    if (
        ambient_self_consumption
        and 0.0 < unavoidable_import < smallest_discharge_ac_kwh
    ):
        served_ac = min(unavoidable_import, max_discharge_ac_kwh)
        if served_ac > 0.0:
            ambient_flows = split_grid_energy(
                load_ac_kwh=load_ac_kwh,
                pv_ac_kwh=pv_ac_kwh,
                charge_ac_kwh=0.0,
                discharge_ac_kwh=served_ac,
            )
            ambient = _AmbientOutcome(
                grid_import_kwh=ambient_flows.import_kwh,
                grid_export_kwh=ambient_flows.export_kwh,
                cost_eur=(
                    import_price * ambient_flows.import_kwh
                    - export_price * ambient_flows.export_kwh
                ),
                discharge_ac_kwh=served_ac,
                dc_kwh=(
                    served_ac / discharge_efficiency
                    if discharge_efficiency > 0.0
                    else 0.0
                ),
            )

    outcomes: dict[int, _DeltaOutcome] = {}
    for delta, (charge_ac, discharge_ac) in ac_by_delta.items():
        curtailed = 0.0
        effective_pv = pv_ac_kwh
        if curtail_allowed and export_price < 0.0:
            # Closed form: decline exactly the energy that would otherwise be
            # exported at a negative price, and no more. Declining past that
            # point would force import at a positive one.
            probe = split_grid_energy(
                load_ac_kwh=load_ac_kwh,
                pv_ac_kwh=pv_ac_kwh,
                charge_ac_kwh=charge_ac,
                discharge_ac_kwh=discharge_ac,
            )
            curtailed = probe.export_kwh
            effective_pv = max(0.0, pv_ac_kwh - curtailed)
        flows = split_grid_energy(
            load_ac_kwh=load_ac_kwh,
            pv_ac_kwh=effective_pv,
            charge_ac_kwh=charge_ac,
            discharge_ac_kwh=discharge_ac,
        )
        # **The export label is a materiality judgement, not an equality test.**
        # The bucket lattice cannot cancel a continuous residual load exactly:
        # ``_move_to`` discards any clamp-reduced move, so battery movement is
        # either zero or at least one bucket (0.15-0.40 kWh DC), while load and PV
        # are continuous forecasts. A discharge therefore *must* either under-serve
        # -- leaving an import remainder -- or over-serve, leaving an export one.
        #
        # Through beta.31 the threshold was ``1e-9`` kWh, so a lattice remainder of
        # a few watt-hours renamed the whole interval ``export``. Measured
        # consequences, all from that one epsilon: the DP's three run-state
        # transitions were published as ten runs; seven intervals carried an
        # ``export`` label for a rounding artefact; ``grid_export_target_kwh`` rows
        # appeared below what any command can realise; and -- the serious one --
        # with ``allow_battery_export`` off, *every* discharge became impermissible
        # (the remainder needs the export permission), so a household whose load
        # sits below one bucket could not use its battery at all: 0.000 kWh
        # discharged against 4.560 kWh imported at 0.35, EUR 2.79/day worse.
        #
        # ``MIN_EXECUTABLE_QUARTER_KWH`` is 0.1 kW held for a whole quarter -- the
        # finest energy the actuator can express. Below it there is no commanded
        # export, only arithmetic, so calling it one was the error.
        caused_export = (
            flows.export_kwh > unavoidable_export + MIN_EXECUTABLE_QUARTER_KWH
        )
        # **Deliberately asymmetric, and it must stay that way.** An import
        # remainder is a real purchase, and ``allow_grid_charging`` is a user
        # instruction *about purchases*; deadbanding it would buy ~0.02 kWh a
        # quarter, ~2.3 kWh a day, against the user's wishes. An export remainder
        # is a lattice artefact. Same epsilon as beta.31.
        caused_import = flows.import_kwh > unavoidable_import + 1e-9
        if delta > 0:
            # A charge that draws nothing extra from the grid is absorption, not
            # a purchase, and the two must not share a permission.
            allowed = not caused_import or ECONOMIC_ACTION_CHARGE in permitted
            action = ECONOMIC_ACTION_CHARGE if caused_import else ECONOMIC_ACTION_HOLD
            # ``_RUN_ABSORB`` rather than ``_RUN_IDLE``: absorption must not break
            # a paid charging campaign it happens to fall inside. See
            # ``_resolved_run_state``.
            run_state = _RUN_CHARGE if caused_import else _RUN_ABSORB
            # Only the grid-caused share, and only for a charge. Never the whole
            # battery movement: on a mixed quarter the sun's contribution owes
            # nothing, and multiplying total charge by the margin would tax it.
            grid_charge = (
                max(0.0, flows.import_kwh - unavoidable_import)
                if caused_import
                else 0.0
            )
        elif delta < 0:
            # A discharge is not charging. Load avoidance and export are outside
            # this margin by construction rather than by exemption.
            grid_charge = 0.0
            allowed = ECONOMIC_ACTION_DISCHARGE in permitted
            action = (
                ECONOMIC_ACTION_EXPORT if caused_export else ECONOMIC_ACTION_DISCHARGE
            )
            if caused_export:
                allowed = allowed and ECONOMIC_ACTION_EXPORT in permitted
            run_state = _RUN_DISCHARGE
        else:
            grid_charge = 0.0
            allowed = True
            action = ECONOMIC_ACTION_HOLD
            run_state = _RUN_IDLE
        if curtailed > 0.0:
            action = ECONOMIC_ACTION_CURTAIL
        outcomes[delta] = _DeltaOutcome(
            charge_ac_kwh=charge_ac,
            discharge_ac_kwh=discharge_ac,
            grid_import_kwh=flows.import_kwh,
            grid_export_kwh=flows.export_kwh,
            curtailed_kwh=curtailed,
            cost_eur=import_price * flows.import_kwh - export_price * flows.export_kwh,
            action=action,
            permitted=allowed,
            run_state=run_state,
            idle_import_kwh=unavoidable_import,
            idle_export_kwh=unavoidable_export,
            idle_cost_eur=idle_cost_eur,
            grid_charge_kwh=grid_charge,
            caused_export=caused_export,
            caused_import=caused_import,
            ambient=ambient if delta == 0 else None,
        )
    return outcomes


def _empty_plan(
    terminal_floor_kwh: float, permitted: frozenset[str], reason: str
) -> EconomicPlan:
    """Return the plan that plans nothing, and says why."""
    return EconomicPlan(
        intervals=(),
        runs=(),
        violation_kwh=0.0,
        cost_eur=0.0,
        hold_cost_eur=0.0,
        switching_cost_eur=0.0,
        grid_charge_margin_eur=0.0,
        marginal_grid_charge_kwh=0.0,
        terminal_floor_kwh=terminal_floor_kwh,
        terminal_binding=False,
        permitted=permitted,
        available=False,
        unavailable_reason=reason,
    )


def _walk_forward(
    *,
    table: PhysicsTable,
    horizon: EconomicHorizon,
    choice: list[list[list[int]]],
    outcomes_per_interval: list[dict[int, _DeltaOutcome]],
    start_bucket: int,
    terminal_floor_kwh: float,
    terminal_bucket: int,
    minimum_trade_gain_eur: float,
    permitted: frozenset[str],
    grid_charge_margin_eur_per_kwh: float = 0.0,
    battery_throughput_cost_eur_per_kwh: float = 0.0,
    edge_value_eur_per_kwh: float = 0.0,
    edge_creditable_kwh: float = float("inf"),
    terminal_value: TerminalValue | None = None,
    head_run_state: int = _RUN_IDLE,
    head_value: tuple[tuple[tuple[float, float], ...], ...] = (),
    hard_floor_kwh: float = 0.0,
    ambient_self_consumption: bool = False,
    carry_step_kwh: float = 0.0,
    carry_states: int = 1,
    drain_steps: tuple[int, ...] = (),
) -> EconomicPlan:
    """Replay the chosen moves to produce the plan the caller reads.

    Every figure below is recomputed from the chosen move rather than carried out
    of the value table, so the published plan's own accounting is exact and cannot
    inherit a rounding from the search.
    """
    entries: list[EconomicInterval] = []
    bucket = start_bucket
    # **The state the head is already in**, not an assumption that it is at rest.
    # A campaign in flight continues without paying a second run-start fee; see
    # ``solve``'s ``head_run_state``.
    run = head_run_state
    total_cost = 0.0
    # DC energy the inverter has drawn ambiently so far. Not representable on the
    # bucket lattice -- that is the whole reason ambient service exists as a
    # separate model -- so it is carried here and subtracted from every reported
    # state of charge. Bounded per interval by the residual load, so the divergence
    # from the lattice is always under one bucket per quarter, which is the
    # resolution the trajectory already has; and the plan is rebuilt from measured
    # state of charge every quarter, so the accumulation window is one interval.
    ambient_drained_dc_kwh = 0.0
    # Nothing has been served yet at the head, so the walk starts at carry zero --
    # the same slice the published ``head_value`` curve is taken from.
    carry = 0
    total_switching = 0.0
    total_margin = 0.0
    total_grid_charge = 0.0
    total_throughput = 0.0
    total_violation = 0.0
    worst_shortfall = 0.0
    first_violation: int | None = None

    for position, demand in enumerate(horizon.demands):
        offset = choice[position][bucket][carry][run]
        if offset < 0:  # pragma: no cover - the start state was reachable
            break
        move = table.moves[bucket][offset]
        price = horizon.prices[position]
        outcome = outcomes_per_interval[position][move.target - bucket]
        # **The report replays the recursion's own transition rather than
        # re-deriving one.** Physical energy, whether the inverter served, and
        # where the state lands are all read off the same rule the search used, so
        # a plan and its own published trajectory cannot drift apart -- which is
        # exactly what they did while the drain was a reporting correction applied
        # after the decision.
        energy_now_kwh = _physical_energy_kwh(
            table.energy(bucket), carry, carry_step_kwh
        )
        target_bucket = move.target
        landed_carry = carry
        steps = drain_steps[position] if position < len(drain_steps) else 0
        ambient = None
        served_dc_kwh = 0.0
        if outcome.ambient is not None and steps > 0:
            released, spent_carry = divmod(carry + steps, carry_states)
            served_target = target_bucket - released
            if (
                served_target >= 0
                and _physical_energy_kwh(
                    table.energy(served_target), spent_carry, carry_step_kwh
                )
                >= hard_floor_kwh - 1e-9
            ):
                target_bucket = served_target
                landed_carry = spent_carry
                ambient = outcome.ambient
                # **What the state moved, not what the unrounded model asked
                # for.** The carry advances in whole steps, so reporting the
                # unrounded figure would leave the published trajectory failing
                # its own energy balance by up to half a step.
                # Differenced from the two states rather than derived from the
                # step count, because the top of the lattice is clamped to the
                # pack ceiling and is therefore *not* uniformly spaced. A closed
                # form assuming uniform buckets was measured 8.9e-03 kWh out on
                # exactly that interval, at 21.47 kWh against a 21.6 kWh pack.
                served_dc_kwh = (
                    energy_now_kwh
                    + move.delta_dc_kwh
                    - _physical_energy_kwh(
                        table.energy(target_bucket), landed_carry, carry_step_kwh
                    )
                )
        resolved = _resolved_run_state(outcome.run_state, run)
        run_start = resolved != _RUN_IDLE and resolved != run
        if run_start:
            total_switching += minimum_trade_gain_eur
        # Reported separately and **never** folded into ``cost_eur``. Every euro
        # in that field reconciles to grid energy at the interval's own prices,
        # which a notional margin would silently break -- the same reason the
        # switching cost is kept out of it.
        total_margin += grid_charge_margin_eur_per_kwh * outcome.grid_charge_kwh
        total_grid_charge += outcome.grid_charge_kwh
        # Both directions, because churn is movement rather than purchase.
        total_throughput += outcome.charge_ac_kwh + outcome.discharge_ac_kwh
        total_cost += ambient.cost_eur if ambient is not None else outcome.cost_eur

        landed = _physical_energy_kwh(
            table.energy(target_bucket), landed_carry, carry_step_kwh
        )
        shortfall = max(0.0, horizon.planning_reserve_kwh[position] - landed)
        if shortfall > 0.0:
            total_violation += shortfall
            worst_shortfall = max(worst_shortfall, shortfall)
            if first_violation is None:
                first_violation = demand.index

        entries.append(
            EconomicInterval(
                index=demand.index,
                action=outcome.action,
                start_energy_dc_kwh=energy_now_kwh,
                battery_delta_dc_kwh=move.delta_dc_kwh,
                battery_charge_ac_kwh=outcome.charge_ac_kwh,
                battery_discharge_ac_kwh=(
                    outcome.discharge_ac_kwh
                    if ambient is None
                    else ambient.discharge_ac_kwh
                ),
                grid_import_kwh=(
                    outcome.grid_import_kwh
                    if ambient is None
                    else ambient.grid_import_kwh
                ),
                grid_export_kwh=(
                    outcome.grid_export_kwh
                    if ambient is None
                    else ambient.grid_export_kwh
                ),
                pv_curtailed_kwh=outcome.curtailed_kwh,
                cost_eur=(outcome.cost_eur if ambient is None else ambient.cost_eur),
                import_price_eur_kwh=price.import_eur_kwh,
                export_price_eur_kwh=price.export_eur_kwh,
                run_start=run_start,
                constraints=move.constraints,
                # **The counterfactual moves with the model.** A marginal figure is
                # a difference against what would otherwise have happened; where the
                # inverter would have served the house itself, *that* is the
                # alternative, not a full purchase. Leaving beta.31's
                # import-everything baseline here would have credited the battery
                # for savings the inverter delivers by itself.
                idle_import_kwh=(
                    outcome.idle_import_kwh
                    if ambient is None
                    else ambient.grid_import_kwh
                ),
                idle_export_kwh=(
                    outcome.idle_export_kwh
                    if ambient is None
                    else ambient.grid_export_kwh
                ),
                idle_cost_eur=(
                    outcome.idle_cost_eur if ambient is None else ambient.cost_eur
                ),
                ambient_self_consumption_ac_kwh=(
                    0.0 if ambient is None else ambient.discharge_ac_kwh
                ),
                battery_state_service_dc_kwh=served_dc_kwh,
                battery_state_quantisation_residual_kwh=(
                    0.0 if ambient is None else ambient.dc_kwh - served_dc_kwh
                ),
                counterfactual_basis=(
                    COUNTERFACTUAL_IDLE_IMPORT
                    if ambient is None
                    else COUNTERFACTUAL_AMBIENT_SELF_CONSUMPTION
                ),
                absorbing=outcome.run_state == _RUN_ABSORB,
                run_state=_RUN_STATE_NAMES[resolved],
            )
        )
        if ambient is not None:
            # The *state* movement, because this is what ``end_energy_dc_kwh``
            # and the reserve are measured against. The exact household figure is
            # reported per interval and summed by the accounting layer, which is a
            # different question.
            ambient_drained_dc_kwh += served_dc_kwh
        bucket = target_bucket
        carry = landed_carry
        run = resolved

    # The inventory the terminal credit is priced on, **on the seed's own basis**.
    # The seed is a function of the bucket alone -- the standing rule for anything
    # entering this recursion -- so it uses the horizon's drain bound rather than
    # this trajectory's own accrual. Recomputing the report from the accrual
    # instead would price one number two ways, which is how a plan and its own
    # published cost drift apart: measured at 1.34 EUR worst case across the seven
    # shapes without this line, against 0.78 for the gap that already existed.
    # The inventory the terminal credit is priced on: the physical energy of the
    # state the walk landed in, which is the same quantity the seed used for that
    # state. One endpoint, not two -- the 9.75-against-4.32 split beta.40 had to
    # publish two fields to explain does not arise.
    held_end_kwh = _physical_energy_kwh(table.energy(bucket), carry, carry_step_kwh)

    return EconomicPlan(
        intervals=tuple(entries),
        runs=runs_from(tuple(entries)),
        campaigns=campaigns_from(
            tuple(entries), minimum_trade_gain_eur=minimum_trade_gain_eur
        ),
        violation_kwh=total_violation,
        cost_eur=total_cost,
        hold_cost_eur=hold_cost(
            horizon=horizon,
            table=table,
            start_energy_kwh=table.energy(start_bucket),
            # beta.37: the baseline and the plan are priced under one model. See
            # ``hold_cost``.
            ambient_self_consumption=ambient_self_consumption,
            hard_floor_kwh=hard_floor_kwh,
        ),
        switching_cost_eur=total_switching,
        grid_charge_margin_eur=total_margin,
        battery_throughput_kwh=total_throughput,
        battery_throughput_cost_eur=(
            battery_throughput_cost_eur_per_kwh * total_throughput
        ),
        # **Physical, and therefore the same number as ``end_energy_dc_kwh``.**
        # beta.40 had to publish two endpoints with two bases because the lattice
        # level and the energy the pack would hold were different quantities --
        # 9.75 against 4.32 on the live horizon. They are one quantity now.
        edge_energy_kwh=held_end_kwh,
        # Recomputed from the same function the seed used, at the bucket the walk
        # actually landed on. Reporting only -- the policy was already chosen.
        #
        # **On the drained endpoint, because that is what the seed priced.** This
        # is ``end_energy_dc_kwh`` by construction wherever that figure is
        # non-negative, so the credit and the reported endpoint can no longer
        # describe different amounts of energy. The seed used the horizon's own
        # bound; this uses the drain this trajectory actually accrued, which is
        # the same number for a plan that holds and never larger for one that
        # acts.
        edge_value_eur=(
            terminal_value.credit_eur(held_end_kwh, terminal_floor_kwh)
            if terminal_value is not None
            else edge_value_eur_per_kwh * min(held_end_kwh, edge_creditable_kwh)
        ),
        ambient_drain_dc_kwh=ambient_drained_dc_kwh,
        terminal_value=terminal_value,
        head_run_state=head_run_state,
        head_value=head_value,
        marginal_grid_charge_kwh=total_grid_charge,
        terminal_floor_kwh=terminal_floor_kwh,
        terminal_binding=bucket <= terminal_bucket,
        permitted=permitted,
        available=bool(entries),
        unavailable_reason=None if entries else ECONOMIC_UNAVAILABLE_HORIZON_EMPTY,
        worst_shortfall_kwh=worst_shortfall,
        first_violation_index=first_violation,
    )


def hold_cost(
    *,
    horizon: EconomicHorizon,
    table: PhysicsTable,
    start_energy_kwh: float,
    ambient_self_consumption: bool = False,
    hard_floor_kwh: float = 0.0,
) -> float:
    """Return what the horizon costs if the battery is left alone.

    The counterfactual every economic figure is measured against, priced on the
    **ambient walk** -- the same trajectory :func:`_ambient_walk` gives the
    terminal bound. That is the correction beta.16 makes, and it matters:

    Until beta.15 this froze the battery entirely, so the baseline *sold* every
    kilowatt-hour of surplus production while the plan -- forced by the terminal
    bound onto the absorbing trajectory -- *banked* it and was given no credit for
    it. The two were not physically comparable, and the published gain was
    understated by roughly the export value of everything absorbed.

    Pricing both on one trajectory makes ``expected_net_value_eur`` a difference
    between two plans in the same physical world. The objective never reads this
    function, so nothing about the chosen plan changes -- only what is reported
    about it.

    **beta.37 completes that argument by pricing both under one *model*, not just
    one trajectory.** This function did not receive ``ambient_self_consumption``,
    whose default is ``False``, while every plan it is compared against *is* solved
    with it on an installation whose inverter reports that it serves house load from
    the battery unbidden (``coordinator._ambient_self_consumption``). So the baseline
    never discharged to the house while the plan modelled that it did, and the
    reported advantage credited the battery for a saving the inverter would have
    delivered while idle. That is the "battery power exactly zero" baseline, and it
    is not this product's concept of doing nothing economically active.

    The correction lowers ``expected_net_value_eur`` on affected installations. It
    is still not read by the objective, so it still changes no decision -- an exact
    plan-equality regression holds that.
    """
    if not horizon.intervals:
        return 0.0

    ac_by_delta = _ac_by_delta(table)
    # Mirrored from ``solve`` rather than re-derived: the clamp is the authority for
    # what a delta actually delivers, and two derivations are how a baseline and the
    # plan it is compared against come to model different hardware.
    max_discharge_ac_kwh = table.limits.max_discharge_kw * INTERVAL_HOURS
    discharges = [
        discharge_ac
        for delta, (_charge_ac, discharge_ac) in ac_by_delta.items()
        if delta < 0 and discharge_ac > 0.0
    ]
    smallest_discharge_ac_kwh = min(discharges) if discharges else 0.0
    carry_step_kwh = table.bucket_kwh / AMBIENT_CARRY_STEPS
    outcomes_per_interval, _steps = _outcomes_with_carried_service(
        horizon=horizon,
        ac_by_delta=ac_by_delta,
        permitted=_ALL_ACTIONS,
        ambient_self_consumption=ambient_self_consumption,
        max_discharge_ac_kwh=max_discharge_ac_kwh,
        discharge_efficiency=table.limits.discharge_efficiency,
        smallest_discharge_ac_kwh=smallest_discharge_ac_kwh,
        carry_step_kwh=carry_step_kwh,
    )
    start_bucket = table.bucket_at_or_below(start_energy_kwh)
    ambient = _ambient_walk(
        table=table,
        outcomes_per_interval=outcomes_per_interval,
        start_bucket=start_bucket,
    )

    total = 0.0
    bucket = start_bucket
    # **The same carried state the recursion and the forward walk use.** The
    # comparator has to be priced under the plan's own model or the difference
    # between them measures the models rather than the decisions, so household
    # service moves this trajectory exactly as it moves that one.
    carry = 0
    for position, target in enumerate(ambient):
        outcome = outcomes_per_interval[position].get(target - bucket)
        if outcome is not None:
            served = False
            if outcome.ambient is not None:
                steps = _ambient_carry_steps(outcome.ambient.dc_kwh, carry_step_kwh)
                if steps > 0:
                    released, spent = divmod(carry + steps, AMBIENT_CARRY_STEPS)
                    landed = target - released
                    if (
                        landed >= 0
                        and _physical_energy_kwh(
                            table.energy(landed), spent, carry_step_kwh
                        )
                        >= hard_floor_kwh - 1e-9
                    ):
                        total += outcome.ambient.cost_eur
                        target = landed
                        carry = spent
                        served = True
            if not served:
                total += outcome.cost_eur
        bucket = target
    return total


def _segments_from(
    intervals: Sequence[EconomicInterval], direction: str
) -> tuple[EconomicSegment, ...]:
    """Split one campaign into contiguous same-intent stretches."""
    found: list[EconomicSegment] = []
    current: list[EconomicInterval] = []
    current_intent = ""

    def flush() -> None:
        if not current:
            return
        intent = current_intent
        battery = sum(
            entry.battery_charge_ac_kwh + entry.battery_discharge_ac_kwh
            for entry in current
        )
        if intent == EXECUTION_INTENT_NET_EXPORT:
            objective = sum(entry.grid_export_kwh for entry in current)
        elif intent == EXECUTION_INTENT_GRID_CHARGE:
            objective = sum(entry.battery_charge_ac_kwh for entry in current)
        else:
            # ``serve_load`` and ``hold`` command nothing, so they have no
            # objective to fall short of. Not zero-because-unknown: zero because
            # there is nothing to deliver.
            objective = 0.0
        found.append(
            EconomicSegment(
                intent=intent,
                start_index=current[0].index,
                end_index=current[-1].index,
                interval_count=len(current),
                objective_kwh=objective,
                battery_ac_kwh=battery,
                executable=intent in CONTROL_LIVE_DISPATCH_INTENTS,
            )
        )
        current.clear()

    for entry in intervals:
        intent = intent_for_action(entry.action)
        if current and intent != current_intent:
            flush()
        current_intent = intent
        current.append(entry)
    flush()
    return tuple(found)


def campaigns_from(
    intervals: Sequence[EconomicInterval],
    *,
    minimum_trade_gain_eur: float,
) -> tuple[EconomicCampaign, ...]:
    """Group solved intervals into the campaigns the objective itself formed.

    Maximal contiguous stretches of one non-idle ``run_state``. Idle intervals
    separate campaigns and belong to none, which is the same treatment
    ``runs_from`` gives ``hold`` -- except that absorption is already folded into
    the surrounding charge by ``_resolved_run_state``, so a solar quarter no longer
    splits anything.

    **``sell_announcement_material`` is a Sell-announcement rule, and nothing
    wider.** It answers "is this discretionary *sell* worth telling a person
    about", which is the question the observed micro-run spam actually raised. It
    is deliberately **asymmetric by direction**, because the two directions realise
    value in different places:

    * **A discharge campaign realises its value locally** -- avoided import,
      export revenue, or both, inside its own intervals. So a local test is
      meaningful::

          sell_announcement_material = (-marginal_cost_eur) > switching_fee_eur

      The campaign must save more, against leaving the battery alone through the
      same intervals, than the fee the DP charged it. ``marginal_cost_eur``
      excludes that fee (tracked separately as ``charged_switching_fee`` and
      ``plan.switching_cost_eur``), so gross advantage meets the fee exactly once.
      An earlier draft compared a *net-of-fee* value against the fee, demanding
      twice the gain.

    * **A charge campaign cannot be judged this way, and measurement proved it.**
      Buying always costs money locally -- that is what buying *is* -- so
      ``-marginal_cost_eur`` is negative for every Buy and the local test can never
      pass. Applied universally it marked a deliberate 16.944 kWh DP-selected
      charge campaign immaterial, whose value was realised in the discharge
      campaigns it enabled (-2.720 and -4.292 EUR). A Buy's value is
      **inter-temporal** and no campaign-local quantity can express it.

      So for a charge campaign the test is **executability, not economics**: it is
      material when it has a real charge objective the actuator can deliver. The DP
      already applied the whole-horizon objective, ``minimum_trade_gain_eur``,
      ``grid_charge_margin_eur_per_kwh``, future avoided-import value and the
      reachability constraints when it chose to buy. **No second economic Buy gate
      is invented here**, and an executable DP-selected Buy is never suppressed.

    It gates **announcements only**: nothing here withholds an execution target,
    because the DP's own trajectory assumes the energy moved.
    """
    campaigns: list[EconomicCampaign] = []
    current: list[EconomicInterval] = []

    def flush() -> None:
        if not current:
            return
        direction = current[0].run_state
        marginal = sum(entry.marginal_cost_eur for entry in current)
        fee = minimum_trade_gain_eur if any(e.run_start for e in current) else 0.0
        segments = _segments_from(current, direction)
        if direction == ECONOMIC_DIRECTION_CHARGE:
            # Executability, not economics. See the docstring.
            objective = sum(entry.battery_charge_ac_kwh for entry in current)
            material = objective >= MIN_EXECUTABLE_QUARTER_KWH
            reason = None if material else ECONOMIC_IMMATERIAL_NOT_EXECUTABLE
        else:
            advantage = -marginal
            material = advantage > fee
            reason = None if material else ECONOMIC_IMMATERIAL_BELOW_TRADE_GAIN
        campaigns.append(
            EconomicCampaign(
                index=len(campaigns),
                direction=direction,
                start_index=current[0].index,
                end_index=current[-1].index,
                interval_count=len(current),
                battery_charge_ac_kwh=sum(
                    entry.battery_charge_ac_kwh for entry in current
                ),
                battery_discharge_ac_kwh=sum(
                    entry.battery_discharge_ac_kwh for entry in current
                ),
                grid_import_kwh=sum(entry.grid_import_kwh for entry in current),
                grid_export_kwh=sum(entry.grid_export_kwh for entry in current),
                marginal_grid_import_kwh=sum(
                    entry.marginal_grid_import_kwh for entry in current
                ),
                marginal_grid_export_kwh=sum(
                    entry.marginal_grid_export_kwh for entry in current
                ),
                marginal_cost_eur=marginal,
                switching_fee_eur=fee,
                segments=segments,
                sell_announcement_material=material,
                immaterial_reason=reason,
            )
        )
        current.clear()

    for entry in intervals:
        if entry.run_state == ECONOMIC_DIRECTION_IDLE:
            flush()
            continue
        if current and entry.run_state != current[0].run_state:
            flush()
        current.append(entry)
    flush()
    return tuple(campaigns)


def runs_from(intervals: tuple[EconomicInterval, ...]) -> tuple[EconomicRun, ...]:
    """Group a plan's intervals into maximal contiguous runs of one action.

    Runs, not intervals, are the unit a user reads and the unit the switching cost
    is charged against. A run broken by a **true** idle interval is two runs,
    which is what makes the cost discourage chattering rather than long windows.

    An *absorbing* interval is transparent: it continues whatever run is in
    progress rather than breaking it, so the reported run and the fee the
    objective charged describe the same campaign. Without that, a sunny quarter in
    the middle of a paid charging window split the window in two and the second
    half paid the fee again.

    Note that the run's ``action`` is a *label*, and one physical discharge can
    carry both ``discharge`` and ``export`` as house load rises and falls beneath
    it. ``direction`` is what the objective actually saw, and it is what the fee
    was charged against -- so the number of runs is an upper bound on the number
    of switches, never the switches themselves.
    """
    runs: list[EconomicRun] = []
    current: list[EconomicInterval] = []

    def flush() -> None:
        if not current:
            return
        # **A run with nothing in it is not a run.** Observed on a live plan: a
        # ``curtail_pv`` run carrying zero battery movement, zero import, zero
        # export and zero curtailment -- published, counted, and given an execution
        # plan id. Nothing downstream can act on it and no reader can learn
        # anything from it. Checked on all four flows rather than on the label, so a
        # genuine curtailment (which moves no battery energy at all) still forms.
        if not any(
            (
                entry.battery_charge_ac_kwh
                or entry.battery_discharge_ac_kwh
                or entry.grid_import_kwh
                or entry.grid_export_kwh
                or entry.pv_curtailed_kwh
            )
            for entry in current
        ):
            current.clear()
            return
        prices = [
            entry.export_price_eur_kwh
            if entry.action in (ECONOMIC_ACTION_EXPORT, ECONOMIC_ACTION_DISCHARGE)
            else entry.import_price_eur_kwh
            for entry in current
        ]
        known = [value for value in prices if value is not None]
        runs.append(
            EconomicRun(
                action=current[0].action,
                start_index=current[0].index,
                end_index=current[-1].index,
                interval_count=len(current),
                battery_charge_ac_kwh=sum(e.battery_charge_ac_kwh for e in current),
                battery_discharge_ac_kwh=sum(
                    e.battery_discharge_ac_kwh for e in current
                ),
                grid_import_kwh=sum(e.grid_import_kwh for e in current),
                grid_export_kwh=sum(e.grid_export_kwh for e in current),
                pv_curtailed_kwh=sum(e.pv_curtailed_kwh for e in current),
                first_power_kw=(
                    (
                        current[0].battery_charge_ac_kwh
                        + current[0].battery_discharge_ac_kwh
                    )
                    / INTERVAL_HOURS
                ),
                peak_power_kw=max(
                    (
                        entry.battery_charge_ac_kwh + entry.battery_discharge_ac_kwh
                        for entry in current
                    ),
                    default=0.0,
                )
                / INTERVAL_HOURS,
                net_cash_flow_eur=-sum(e.cost_eur for e in current),
                min_price_eur_kwh=min(known) if known else None,
                max_price_eur_kwh=max(known) if known else None,
                average_price_eur_kwh=(sum(known) / len(known)) if known else None,
                marginal_grid_import_kwh=sum(
                    e.marginal_grid_import_kwh for e in current
                ),
                marginal_grid_export_kwh=sum(
                    e.marginal_grid_export_kwh for e in current
                ),
                marginal_cost_eur=sum(e.marginal_cost_eur for e in current),
                direction=_direction_of_run(current),
                charged_switching_fee=any(e.run_start for e in current),
            )
        )
        current.clear()

    for entry in intervals:
        # Absorption is ambient, so inside a charge campaign it neither starts a
        # run nor breaks one. Only inside a charge campaign: absorption *is* a
        # charge, so it cannot continue a discharge run -- there it breaks the run
        # exactly as a true idle interval does, which the hold branch below
        # handles.
        if entry.absorbing and current and _charging(current[0]):
            current.append(entry)
            continue
        if entry.action == ECONOMIC_ACTION_HOLD:
            flush()
            continue
        if current and entry.action != current[0].action:
            flush()
        current.append(entry)
    flush()
    return tuple(runs)


def _charging(entry: EconomicInterval) -> bool:
    """Return whether an interval belongs to a charging campaign."""
    return entry.battery_charge_ac_kwh > 0.0


def _direction_of_run(intervals: list[EconomicInterval]) -> str:
    """Return the battery direction a run moved in, ignoring its labels."""
    for entry in intervals:
        if entry.battery_charge_ac_kwh > 0.0 and not entry.absorbing:
            return ECONOMIC_DIRECTION_CHARGE
        if entry.battery_discharge_ac_kwh > 0.0:
            return ECONOMIC_DIRECTION_DISCHARGE
    for entry in intervals:
        if entry.battery_charge_ac_kwh > 0.0:
            return ECONOMIC_DIRECTION_CHARGE
    return ECONOMIC_DIRECTION_IDLE


def build_outcome(
    *,
    table: PhysicsTable,
    horizon: EconomicHorizon,
    start_energy_kwh: float,
    terminal_floor_kwh: float,
    floor_energy_kwh: float,
    minimum_trade_gain_eur: float,
    allow_grid_charging: bool,
    allow_battery_export: bool,
    reserve_above_capacity_kwh: float = 0.0,
    table_ms: float = 0.0,
    bucket_rule: str = ECONOMIC_BUCKET_RULE_CONSTANT,
    grid_charge_margin_eur_per_kwh: float = 0.0,
    battery_throughput_cost_eur_per_kwh: float = 0.0,
    edge_value_eur_per_kwh: float = 0.0,
    edge_creditable_kwh: float = float("inf"),
    autonomy: tuple[float | None, ...] = (),
    reachability: Any = None,
    uncertainty: Any = None,
    actionable_interval_count: int = 0,
    compare_legacy: bool = False,
    #: Measured evidence that the inverter covers residual house load from the
    #: battery when nothing is dispatched. Defaults to false: unknown means not
    #: modelled, exactly as surplus absorption already treats an unreadable
    #: control surface.
    ambient_self_consumption: bool = False,
    #: The measured forecast-quality evidence the export permission may use.
    #: ``None`` disables the permission entirely, so a caller with no evidence
    #: plans exactly as beta.31 did.
    forecast_risk: ForecastRisk | None = None,
    #: What terminal inventory is worth. ``None`` keeps the beta.34 flat credit,
    #: so every caller that predates beta.35 solves the problem it always did.
    terminal_value: TerminalValue | None = None,
    #: The run state Stage B is *already* in at the head of this horizon, reported
    #: as a fact. See ``solve``'s own parameter for why continuing must be free.
    head_run_state: int = _RUN_IDLE,
) -> EconomicOutcome:
    """Run both solves and the label solve, and derive everything published.

    Three solves, and each earns its place: the desired plan is the economic
    intent, the capability plan is what implemented actuators could achieve, and
    the relaxed plan exists only so a charge can be *attributed* to the reserve
    rather than guessed at.
    """
    desired_actions = {ECONOMIC_ACTION_DISCHARGE, ECONOMIC_ACTION_CURTAIL}
    if allow_grid_charging:
        desired_actions.add(ECONOMIC_ACTION_CHARGE)
    if allow_battery_export:
        desired_actions.add(ECONOMIC_ACTION_EXPORT)
    desired_permitted = frozenset(desired_actions)
    capability_permitted = frozenset(desired_actions & IMPLEMENTED_ACTIONS)

    # Shared by every solve, so the only thing that differs between them stays
    # the *reserve*. A relaxed plan priced on different economics would not be a
    # counterfactual, it would be a different question.
    # **The ambient gate, and why export permission is one of its two triggers.**
    #
    # An inverter forbidden to export cannot answer a residual house load any way
    # but from the battery or the grid, and Stage B commands neither -- so with
    # ``allow_battery_export`` off, ambient self-consumption is not a hypothesis,
    # it is the only physical possibility. Modelling it is what stops the lattice
    # (whose smallest discharge is a whole 0.25 kWh AC bucket) from freezing the
    # pack at low load; see the R5 note on ``_interval_outcomes``.
    #
    # ``ambient_self_consumption`` is the measured evidence for the export-enabled
    # case and defaults to false, so an installation whose inverter does *not*
    # self-consume, with export enabled, plans exactly as beta.31 did.
    ambient_modelled = ambient_self_consumption or not allow_battery_export
    economics = {
        "minimum_trade_gain_eur": minimum_trade_gain_eur,
        "grid_charge_margin_eur_per_kwh": grid_charge_margin_eur_per_kwh,
        "battery_throughput_cost_eur_per_kwh": battery_throughput_cost_eur_per_kwh,
        "edge_value_eur_per_kwh": edge_value_eur_per_kwh,
        "edge_creditable_kwh": edge_creditable_kwh,
        "floor_energy_kwh": floor_energy_kwh,
        "ambient_self_consumption": ambient_modelled,
        # Shared by every pass for the same reason the fees are: a counterfactual
        # priced on a different terminal value would not be a counterfactual, it
        # would be a different question. The one deliberate exception is the
        # terminal counterfactual itself, below, which varies exactly this.
        "terminal_value": terminal_value,
        "head_run_state": head_run_state,
    }

    started = time.perf_counter()
    # ------------------------------------------------------------------ pass 1
    #
    # **The ungated solve, and it is load bearing twice over.**
    #
    # The export permission needs to know which refill the plan expects to use,
    # and the only definition that cannot drift from the plan is the plan's own
    # choice. That is circular unless the circle is cut, so it is cut here: solve
    # once with the permission off, read the refill it selects, build the
    # protection from that, and solve once more. Two passes, fixed, terminating,
    # no iteration.
    #
    # Safe by construction: removing the permission can only *free* inventory, so
    # the ungated plan's charge campaign is no later and no smaller than the gated
    # one's. The distance it yields is a lower bound on the true distance, so the
    # protection is never overstated by the pass structure.
    #
    # And the same solve is the audit: ``export_gate_cost_eur`` is what the
    # permission cost, published beside ``reserve_protection_cost_eur`` for
    # exactly the reason that field exists. A protection nobody can price is a
    # protection nobody can challenge.
    # **And it is conditional.** With no measured evidence the permission is off, so
    # an ungated solve would be byte-identical to ``desired`` -- and a solve whose
    # difference from another is identically zero by construction is precisely the
    # fourth solve beta.18 deleted. It runs when there is a permission to establish,
    # and ``export_gate_cost_eur`` is ``None`` rather than a meaningless zero when
    # there is not.
    ungated: EconomicPlan | None = None

    export_floor_kwh: tuple[float, ...] = ()
    export_floor_raw_kwh: tuple[float, ...] = ()
    protect_price: tuple[float | None, ...] = ()
    export_free: tuple[bool, ...] = ()
    upper_net_demand: tuple[float, ...] = ()
    survival_window = 0
    survival_basis = SURVIVAL_WINDOW_ACTIONABLE_PREFIX
    # Incremented at every call site below rather than inferred from which plans
    # came back: two of the passes assign the same name, so a count derived from
    # the results would silently report one where two ran.
    solve_count = 0
    adaptation_applied = 1.0
    adaptation_clipped = False
    if forecast_risk is not None and horizon.intervals:
        ungated = solve(
            table=table,
            horizon=horizon,
            start_energy_kwh=start_energy_kwh,
            terminal_floor_kwh=terminal_floor_kwh,
            permitted=desired_permitted,
            **economics,
        )
        solve_count += 1
        upper_net_demand, adaptation_applied, adaptation_clipped = (
            upper_net_demand_curve(
                horizon.demands,
                forecast_risk,
                adaptation_ceiling=ADAPT_PROTECTION_CEILING,
            )
        )
        survival_window, survival_basis = survival_window_end(
            ungated,  # the plan's own refill, read from the pass without the gate
            actionable_intervals=(actionable_interval_count or horizon.intervals),
            # **The head, so the campaign's absolute index becomes an offset.**
            # Every demand carries the civil-day index it was forecast for; the
            # curve below is indexed from the head. Before beta.34 the two frames
            # were mixed and the window was the head index itself.
            head_index=horizon.demands[0].index if horizon.demands else 0,
        )
        export_floor_raw_kwh, export_floor_kwh, protect_price = survival_curves(
            upper_net_demand,
            horizon.prices,
            window_end=survival_window,
            floor_energy_kwh=floor_energy_kwh,
            discharge_efficiency=table.limits.discharge_efficiency,
            ceiling_kwh=table.ceiling_kwh,
        )
        export_free = tuple(
            # No protection price means nothing is spoken for, so the export is
            # free. And the comparison is prices directly, on the same grid
            # boundary: the discharge efficiency cancels between holding a kWh for
            # the house and exporting it, because both pay it exactly once.
            True
            if protect is None
            else (horizon.prices[position].export_eur_kwh or 0.0) >= protect
            for position, protect in enumerate(protect_price)
        )

    # ---------------------------------------------- the anti-churn head bump
    #
    # **The one place a measured forecast may enlarge a purchase, and it is
    # deliberately not a reserve.** Four properties, each structural rather than
    # asserted, and together they are why this cannot become a second autonomy
    # curve:
    #
    # 1. **It is gated on a condition its own action destroys.** The bump exists
    #    only while a bridge exists. The purchase it causes lifts stored energy
    #    above the physical head, so at the next refresh the bridge is zero, the
    #    bump is zero, and the enforced curve is the physical one again. It cannot
    #    survive two consecutive refreshes after being satisfied.
    # 2. **It touches interval 0 and nothing else.** Every later interval carries
    #    the unmodified physical requirement, so nothing downstream is protected
    #    and the pack may spend the buffer on the house immediately.
    # 3. **It never raises the physical curve itself.** ``reachability`` and
    #    ``bridge_kwh_now`` are computed before this and are untouched, so the
    #    compulsory/discretionary split stays measured against pure physics.
    # 4. **It cannot initiate a purchase.** No bridge, no bump -- so the buffer can
    #    only enlarge a Safety Buy the physics already compelled. That is its own
    #    third attribution category, not ordinary discretionary energy.
    gated_horizon = horizon
    buffer_kwh = 0.0
    physical_head_kwh = horizon.planning_reserve_kwh[0] if horizon.intervals else None
    if (
        forecast_risk is not None
        and horizon.intervals
        and max(0.0, horizon.planning_reserve_kwh[0] - start_energy_kwh) > 0.0
    ):
        buffer_kwh = anti_churn_buffer_kwh(
            horizon.demands,
            forecast_risk,
            window_end=min(survival_window, horizon.intervals),
            bucket_kwh=table.bucket_kwh,
            discharge_efficiency=table.limits.discharge_efficiency,
        )
        raw_head = horizon.planning_reserve_kwh[0] + buffer_kwh
        head = table.energy(min(table.bucket_at_or_above(raw_head), table.buckets))
        buffer_kwh = max(0.0, head - horizon.planning_reserve_kwh[0])
        if buffer_kwh > 0.0:
            gated_horizon = EconomicHorizon(
                demands=horizon.demands,
                prices=horizon.prices,
                planning_reserve_kwh=(head, *horizon.planning_reserve_kwh[1:]),
                limited_by=horizon.limited_by,
            )
            # **The audit baseline moves with it**, so ``export_gate_cost_eur``
            # prices the permission and not the buffer. One extra solve, and only
            # on a refresh where a Safety Buy is already compelled -- the rare
            # case, and the one where an extra 100 ms buys a real answer.
            ungated = solve(
                table=table,
                horizon=gated_horizon,
                start_energy_kwh=start_energy_kwh,
                terminal_floor_kwh=terminal_floor_kwh,
                permitted=desired_permitted,
                **economics,
            )
            solve_count += 1

    # The compulsory purchase, expressed at the boundary the runs are measured
    # at. ``bridge_kwh`` is DC energy the pack is short of its reachability
    # requirement; a run reports AC energy bought, and the two differ by the
    # measured charge ratio. Used only where the relaxed baseline is itself in
    # violation -- see :func:`_safety_buy_attribution`.
    bridge_dc_kwh = (
        None if reachability is None else reachability.bridge_kwh(start_energy_kwh)
    )
    compelled_ac_kwh = (
        None
        if bridge_dc_kwh is None or table.charge_dc_per_ac <= 0.0
        else bridge_dc_kwh / table.charge_dc_per_ac
    )

    # ------------------------------------------------------------------ pass 2
    solve_count += 3  # desired, capability and reserve-relaxed, always all three
    desired = solve(
        table=table,
        horizon=gated_horizon,
        start_energy_kwh=start_energy_kwh,
        terminal_floor_kwh=terminal_floor_kwh,
        permitted=desired_permitted,
        export_floor_kwh=export_floor_kwh or None,
        export_free=export_free or None,
        **economics,
    )
    capability = solve(
        table=table,
        horizon=gated_horizon,
        start_energy_kwh=start_energy_kwh,
        terminal_floor_kwh=terminal_floor_kwh,
        permitted=capability_permitted,
        **economics,
    )
    relaxed_horizon = EconomicHorizon(
        demands=horizon.demands,
        prices=horizon.prices,
        planning_reserve_kwh=tuple(floor_energy_kwh for _ in horizon.demands),
        limited_by=horizon.limited_by,
    )
    relaxed = solve(
        table=table,
        horizon=relaxed_horizon,
        start_energy_kwh=start_energy_kwh,
        terminal_floor_kwh=terminal_floor_kwh,
        permitted=desired_permitted,
        **economics,
    )

    # ------------------------------------------------------------- coverage
    #
    # **The household will buy this energy anyway; this asks whether it could
    # buy it earlier for less.** That is not arbitrage and it must not be able to
    # become arbitrage, so the counterfactual is built so that a purchased
    # kilowatt-hour has exactly one way to pay for itself:
    #
    #   * **export is forbidden**, so nothing bought can be sold;
    #   * **the terminal spare segment earns nothing**, so nothing bought can be
    #     parked at the horizon edge and credited at the export price;
    #   * the discretionary gates are set aside, because their job is to demand a
    #     *profit* on a trade, and this is not a trade -- it is the same purchase
    #     at a better hour.
    #
    # What is left is that a purchased kilowatt-hour pays only by displacing
    # household import the forecast says will otherwise happen. So every grid
    # charge in this solve is coverage **by construction** rather than by
    # inspection, which is what makes the attribution below sound rather than
    # heuristic. The reserve, the hard floor, the power limits and the carry-axis
    # physical state are identical to the desired solve: this changes what a
    # purchase must *earn*, never what the pack may *do*.
    coverage_economics = dict(economics)
    coverage_economics["minimum_trade_gain_eur"] = 0.0
    coverage_economics["grid_charge_margin_eur_per_kwh"] = 0.0
    #
    # **Terminal inventory must earn only what the household will take.** With the
    # demand-bounded rule that means zeroing the spare segment, which is priced at
    # the export price: keep it and a purchase could pay for itself by sitting at
    # the horizon edge, which is the arbitrage this counterfactual exists to
    # exclude.
    #
    # With the flat legacy rule there is no served segment to keep -- it credits
    # *any* terminal energy at one rate -- so the whole credit goes. Leaving it
    # would let coverage buy simply to hold, be paid for holding, and call the
    # difference a saving.
    if terminal_value is not None:
        coverage_economics["terminal_value"] = replace(
            terminal_value, export_price_eur_kwh=0.0
        )
    else:
        coverage_economics["terminal_value"] = TerminalValue(
            discharge_efficiency=table.limits.discharge_efficiency,
            edge_value_eur_per_kwh=0.0,
            edge_creditable_kwh=edge_creditable_kwh,
            basis=TERMINAL_VALUE_BASIS_FLAT_EDGE,
        )
    coverage_economics["edge_value_eur_per_kwh"] = 0.0
    coverage_permitted = desired_permitted - {ECONOMIC_ACTION_EXPORT}
    solve_count += 1
    coverage = solve(
        table=table,
        horizon=gated_horizon,
        start_energy_kwh=start_energy_kwh,
        terminal_floor_kwh=terminal_floor_kwh,
        permitted=coverage_permitted,
        **coverage_economics,
    )

    # **Precedence, and it is decided on one yardstick.** Coverage outranks
    # discretion only where it leaves the household better off in cash *including
    # the inventory each plan ends with*, both valued under the rule the executed
    # plan will be judged by. A plan that merely spends less because it bought
    # less is not cheaper, and this is what stops that being mistaken for a saving.
    #
    # Two further conditions, and neither is a taste:
    #
    #   * it must buy **more** than discretion would, by more than one state-space
    #     bucket. Coverage that changes nothing is not coverage, and a rounding
    #     may not promote a whole trajectory.
    #   * it must not be **less safe**. The reserve is lexicographically above
    #     money and stays there: a coverage plan that violated more would be
    #     refused however cheap it was.
    #
    # Promoted whole. ``desired`` becomes this solve or stays the discretionary
    # one; the two are never spliced, so whatever executes is a single complete
    # dynamic-programming solution with one physical trajectory.
    gated_plan = desired
    coverage_saving_eur = 0.0
    if coverage.available and desired.available:
        gated_cash = _household_cash_eur(desired, terminal_value, terminal_floor_kwh)
        coverage_cash = _household_cash_eur(
            coverage, terminal_value, terminal_floor_kwh
        )
        coverage_saving_eur = gated_cash - coverage_cash
        buys_more = (
            coverage.planned_charge_ac_kwh
            > desired.planned_charge_ac_kwh + table.bucket_kwh
        )
        no_less_safe = coverage.violation_kwh <= desired.violation_kwh + 1e-9
        if coverage_saving_eur > 0.0 and buys_more and no_less_safe:
            desired = coverage
        else:
            coverage_saving_eur = 0.0

    # **A fourth solve, and only in Shadow.** ``legacy`` is the same problem under
    # beta.30's economics: the whole-horizon autonomy curve as a hard floor, and no
    # value on terminal inventory. It exists so the change can be *watched* against
    # live inputs before it is trusted with money -- which is the only honest way to
    # gate a change of this size, since the historical days needed to replay it
    # offline were never recorded.
    #
    # Off by default and off in Live, because it doubles the solve for a payload
    # nobody reads while the plan is executing. **Temporary**: it should be removed
    # once the replay shows the new architecture dominating on recorded days.
    legacy = None
    if compare_legacy and autonomy:
        legacy_horizon = EconomicHorizon(
            demands=horizon.demands,
            prices=horizon.prices,
            planning_reserve_kwh=tuple(
                table.energy(min(table.bucket_at_or_above(value), table.buckets))
                if value is not None
                else floor_energy_kwh
                for value in autonomy[: len(horizon.demands)]
            ),
            limited_by=horizon.limited_by,
        )
        if len(legacy_horizon.planning_reserve_kwh) == len(horizon.demands):
            solve_count += 1
            legacy = solve(
                table=table,
                horizon=legacy_horizon,
                start_energy_kwh=start_energy_kwh,
                terminal_floor_kwh=terminal_floor_kwh,
                permitted=desired_permitted,
                minimum_trade_gain_eur=minimum_trade_gain_eur,
                grid_charge_margin_eur_per_kwh=grid_charge_margin_eur_per_kwh,
                battery_throughput_cost_eur_per_kwh=(
                    battery_throughput_cost_eur_per_kwh
                ),
                # No terminal value: that is precisely what beta.30 did not have.
                edge_value_eur_per_kwh=0.0,
            )

    # There is no *fifth* solve, and no comparison to publish beyond it.
    #
    # beta.16 and beta.17 ran one with the terminal bound relaxed to the
    # configured floor, to price what the hold-end constraint cost. Candidate B
    # removed that constraint, so the relaxed solve and the desired solve are now
    # the *same problem* -- the difference would be identically zero, and
    # publishing a zero would state that a constraint costs nothing rather than
    # that no constraint exists. The terminal figures are reported absent instead.
    unbounded = None

    # ------------------------------------------- the terminal counterfactual
    #
    # **beta.35 ships a new terminal value binding, and audits it live.** The old
    # flat credit is solved beside the new one on every refresh that could differ,
    # and the difference is published -- campaign shapes, end energy, export, the
    # credit itself. Diagnostics only: nothing here reaches an execution target,
    # and a structural test pins that.
    #
    # Skipped when the binding rule *is* the flat rule, because then the two solves
    # are the same arithmetic and one of them would be waste. This is the common
    # case for a caller with no post-horizon demand.
    terminal_legacy: EconomicPlan | None = None
    if (
        terminal_value is not None
        and not terminal_value.equivalent_to_flat
        and horizon.intervals
    ):
        legacy_economics = dict(economics)
        legacy_economics["terminal_value"] = terminal_value.flat
        solve_count += 1
        terminal_legacy = solve(
            table=table,
            horizon=gated_horizon,
            start_energy_kwh=start_energy_kwh,
            terminal_floor_kwh=terminal_floor_kwh,
            permitted=desired_permitted,
            export_floor_kwh=export_floor_kwh or None,
            export_free=export_free or None,
            **legacy_economics,
        )
    solve_ms = (time.perf_counter() - started) * 1000.0

    # **Safety is measured where the question is well-posed.** The compelled
    # quantity is a property of the reserve and the forecast, not of which
    # economics won, so it is differenced between the discretionary plan and the
    # same plan with the reserve relaxed -- a pair that differs in nothing else.
    #
    # Where coverage was promoted the executed plan is not that pair, and neither
    # candidate replacement works. Differencing the coverage plan against
    # ``relaxed`` attributes the gates to the reserve, and a band fixture where
    # discretion bought nothing and coverage bought 8.611 kWh then reported all of
    # it as Safety Buy. Differencing it against a *coverage*-economics relaxed
    # solve is comparable but answers the wrong question: with the gates at zero
    # the optimiser buys the compelled energy for economic reasons anyway, the
    # difference collapses to zero, and a purchase the pack cannot decline is
    # published as though price had chosen it. Both were implemented and measured
    # before this was.
    #
    # So the quantity is taken from the discretionary pair and carried onto the
    # executed plan's runs in index order. Promotion requires the coverage plan to
    # buy strictly more, so the compelled energy is always inside it, and a later
    # run is credited only with what the earlier ones left unfilled.
    #
    # Not the head bridge, deliberately. Capping at ``compelled_ac_kwh`` was tried
    # and is the defect beta.31 exists to have removed: on the winter shape the
    # head asks 9.590 kWh while the curve peaks at 10.855 four quarters later, so a
    # pack at 46 % has a head deficit of exactly zero and 1.25 kWh it cannot
    # decline to buy.
    if desired is gated_plan:
        safety_attribution = _safety_buy_attribution(desired, relaxed, compelled_ac_kwh)
    else:
        gated_attribution = _safety_buy_attribution(
            gated_plan, relaxed, compelled_ac_kwh
        )
        safety_attribution = _carry_compelled_forward(
            desired, sum(compelled for compelled, _ in gated_attribution.values())
        )
    coverage_attribution = _coverage_attribution(
        desired, gated_plan, safety_attribution
    )

    return EconomicOutcome(
        desired=desired,
        capability=capability,
        relaxed=relaxed,
        unbounded=unbounded,
        horizon=horizon,
        reserve_above_capacity_kwh=reserve_above_capacity_kwh,
        buckets=table.buckets,
        bucket_kwh=table.bucket_kwh,
        max_representable_power_kw=table.max_representable_power_kw,
        max_representable_charge_kw=table.max_representable_charge_kw,
        max_representable_discharge_kw=table.max_representable_discharge_kw,
        configured_charge_kw=table.limits.max_charge_kw,
        configured_discharge_kw=table.limits.max_discharge_kw,
        bucket_rule=bucket_rule,
        table_ms=table_ms,
        solve_ms=solve_ms,
        solve_count=solve_count,
        edge_value_eur_per_kwh=edge_value_eur_per_kwh,
        edge_creditable_kwh=edge_creditable_kwh,
        battery_throughput_cost_eur_per_kwh=battery_throughput_cost_eur_per_kwh,
        grid_charge_margin_eur_per_kwh=grid_charge_margin_eur_per_kwh,
        autonomy=autonomy,
        reachability=reachability,
        uncertainty=uncertainty,
        actionable_interval_count=actionable_interval_count,
        bridge_kwh_now=bridge_dc_kwh,
        discharge_efficiency=table.limits.discharge_efficiency,
        ungated=ungated,
        anti_churn_buffer_kwh=buffer_kwh,
        forecast_risk=forecast_risk,
        ambient_self_consumption_modelled=ambient_modelled,
        physical_reserve_head_kwh=physical_head_kwh,
        enforced_reserve_head_kwh=(
            gated_horizon.planning_reserve_kwh[0] if gated_horizon.intervals else None
        ),
        export_floor_kwh=export_floor_kwh,
        export_floor_raw_kwh=export_floor_raw_kwh,
        protect_price_eur_per_kwh=protect_price,
        export_free=export_free,
        upper_net_demand_ac_kwh=upper_net_demand,
        survival_window_end=survival_window,
        survival_window_basis=survival_basis,
        adaptation_ratio_applied=adaptation_applied,
        adaptation_clipped=adaptation_clipped,
        terminal_legacy=terminal_legacy,
        coverage_buy_runs=_coverage_runs(coverage_attribution, table.bucket_kwh),
        coverage_buy_attribution=coverage_attribution,
        coverage_saving_eur=coverage_saving_eur,
        coverage_baseline_charge_ac_kwh=(
            gated_plan.planned_charge_ac_kwh if gated_plan.available else 0.0
        ),
        safety_buy_runs=_runs_above(safety_attribution, table.bucket_kwh),
        safety_buy_attribution=_net_of_coverage(
            safety_attribution, coverage_attribution
        ),
        legacy=legacy,
    )


def _household_cash_eur(
    plan: EconomicPlan, terminal: TerminalValue | None, floor_kwh: float
) -> float:
    """Return what a plan costs the household, inventory included, on one yardstick.

    ``_cash_eur`` is the metered money and stops at the horizon edge, which is the
    right answer for pricing a *permission* but the wrong one for choosing between
    two plans: a plan that ends holding more has bought something, and comparing it
    against one that did not, on cash alone, would prefer whichever spent least
    regardless of what it has to show for it.

    So the terminal inventory is valued and subtracted, and **both plans are valued
    under the same terminal rule** -- the one the executed plan will be judged by.
    Valuing each under its own would compare the rules rather than the decisions.
    """
    if terminal is None:
        return _cash_eur(plan)
    return _cash_eur(plan) - terminal.credit_eur(plan.end_energy_dc_kwh, floor_kwh)


def _runs_above(
    attribution: Mapping[int, tuple[float, float]], bucket_kwh: float
) -> tuple[int, ...]:
    """Return the runs whose compelled share clears one state-space bucket.

    The materiality threshold beta.16 chose and this release did not move: a run is
    a safety buy when the reserve is responsible for more of it than the lattice can
    resolve, so a rounding can never label one.
    """
    return tuple(
        index
        for index, (compelled, _economic) in sorted(attribution.items())
        if compelled > bucket_kwh
    )


def _carry_compelled_forward(
    executed: EconomicPlan, compelled_ac_kwh: float
) -> dict[int, tuple[float, float]]:
    """Spread a compelled quantity across an executed plan's charge runs.

    Used only where the executed plan is not the one the compelled quantity was
    measured on -- that is, where coverage was promoted. Allocated in index order,
    earliest first, because the reserve is a deadline: energy that has to exist by
    a given quarter has to be bought before it, and a later run cannot satisfy an
    earlier requirement.

    Capped at each run's own charge, so the shares still sum to the run, and the
    remainder is economic exactly as it is in the windowed attribution.
    """
    remaining = max(0.0, compelled_ac_kwh)
    found: dict[int, tuple[float, float]] = {}
    for run in executed.runs:
        if run.action != ECONOMIC_ACTION_CHARGE:
            continue
        compelled = min(run.battery_charge_ac_kwh, remaining)
        remaining -= compelled
        found[run.start_index] = (compelled, run.battery_charge_ac_kwh - compelled)
    return found


def _net_of_coverage(
    safety: Mapping[int, tuple[float, float]], coverage: Mapping[int, float]
) -> dict[int, tuple[float, float]]:
    """Return the safety pair with coverage energy taken out of the economic half.

    ``_safety_buy_attribution`` answers one question -- how much of this run does
    the reserve compel -- and calls the remainder economic, which was exact while
    there were only two categories. There are three now, and the published pair
    must not report a coverage kilowatt-hour as a discretionary trade any more than
    it may report it as compulsory.

    Precedence is unchanged and the arithmetic is a subtraction, so the three
    shares still sum to the run and still cannot overlap. Where coverage is zero --
    which is every horizon on which discretion already buys the useful energy --
    this returns the pair untouched.
    """
    if not coverage:
        return dict(safety)
    return {
        index: (compelled, max(0.0, economic - coverage.get(index, 0.0)))
        for index, (compelled, economic) in safety.items()
    }


def _coverage_attribution(
    executed: EconomicPlan,
    gated: EconomicPlan,
    safety: Mapping[int, tuple[float, float]],
) -> dict[int, float]:
    """Return, per charge run, the AC energy coverage is responsible for.

    **Precedence, not arithmetic taste: safety, then coverage, then discretion.**
    A run's charge is attributed to the reserve first -- that quantity is
    compulsory and its size is not a matter of price -- and coverage claims only
    what is left *and* only what the discretionary plan would not have bought
    anyway. Whatever remains is ordinary economics.

    So the three shares are disjoint by construction and sum to the run's charge,
    and when the executed plan **is** the discretionary plan every coverage share
    is zero without needing a special case: ``executed - gated`` is zero
    everywhere.

    Measured within the run's own index window, exactly as
    :func:`_safety_buy_attribution` is, and with the same stated boundary: a
    counterfactual is free to move charging to different intervals, so these are
    "coverage energy *within this run window*" rather than a globally exact
    decomposition.
    """
    if executed is gated:
        return {}
    gated_by_index = {
        entry.index: entry.battery_charge_ac_kwh for entry in gated.intervals
    }
    found: dict[int, float] = {}
    for run in executed.runs:
        if run.action != ECONOMIC_ACTION_CHARGE:
            continue
        compelled = safety.get(run.start_index, (0.0, 0.0))[0]
        remaining = max(0.0, run.battery_charge_ac_kwh - compelled)
        discretionary = sum(
            gated_by_index.get(index, 0.0)
            for index in range(run.start_index, run.end_index + 1)
        )
        extra = max(0.0, run.battery_charge_ac_kwh - discretionary)
        found[run.start_index] = min(remaining, extra)
    return found


def _coverage_runs(coverage: Mapping[int, float], bucket_kwh: float) -> tuple[int, ...]:
    """Return the runs coverage is materially responsible for.

    One state-space bucket, the same materiality threshold Safety Buy uses, so a
    rounding cannot label a run.
    """
    return tuple(
        index for index, energy in sorted(coverage.items()) if energy > bucket_kwh
    )


def _safety_buy_attribution(
    desired: EconomicPlan,
    relaxed: EconomicPlan,
    compelled_ac_kwh: float | None = None,
) -> dict[int, tuple[float, float]]:
    """Return, per charge run, how much of it the reserve is responsible for.

    Keyed by start index, valued ``(safety_buy_kwh, economic_buy_kwh)``.

    Attributed by comparison rather than by inspection of prices: a charge is
    reserve-driven to the extent that the same horizon, solved with the reserve
    relaxed to the configured floor, charges *less* over the same intervals. That
    is a statement about **why** the charge is there, which a price threshold
    could never make -- a cheap interval and a reserve deadline often coincide.

    **The relaxed solve already happens.** Until beta.25 the difference was
    computed here, compared against one bucket, and then thrown away, so the split
    a user actually wants needed no new solve and no change to the objective --
    only that the figure be returned instead of a boolean.

    **Documented limitation, not papered over.** The relaxed solve is free to move
    economically desirable charging to *different* intervals, so these are
    "reserve-attributable and economic energy **within this run window**", not a
    globally exact decomposition. The diagnostics say so in the field own rule
    string, because a figure that looks exact and is not is worse than one that
    admits its boundary.

    **beta.41: and the difference is abandoned entirely where it means nothing.**
    Below the hard floor the relaxed solve is in violation too, both solves are
    minimising violation rather than cost, and their difference reflects tie-breaks
    instead of motives. There the whole charge is attributed to safety, which is
    what it physically is.
    """
    if not relaxed.available:
        return {}
    # **A baseline that is itself in violation is not a baseline.** The relaxed
    # solve exists to answer "what would this horizon buy if only the *hard floor*
    # had to be met", and the difference is the reserve's responsibility. When the
    # relaxed solve cannot meet the hard floor either, the pack is below the
    # physical minimum and there is no discretionary component to separate out:
    # energy you do not have and must not spend cannot be traded, so every
    # kilowatt-hour bought is compelled. Differencing two violation-dominated
    # solves measures their tie-breaks, not their motives.
    #
    # This is pre-existing and beta.41 only made it visible. Until the ambient
    # correction landed, holding cost nothing, so on a below-floor shape the whole
    # plan was price-invariant and the two solves were identical -- which made the
    # unsound difference look like a stable zero.
    # **The difference only means anything between plans priced the same way**, and
    # that is the caller's obligation rather than this function's: ``relaxed`` must
    # be the executed plan's own solve with the reserve removed and nothing else
    # changed. Where coverage was promoted ``build_outcome`` does *not* re-solve
    # under the coverage economics -- an earlier draft of this comment said it did,
    # and no such solve has ever existed here. It carries the compelled total
    # forward from the gated attribution instead, which is the choice the block
    # above explains.
    if relaxed.violation_kwh > 0.0:
        # The compelled quantity is the one this module already names as the only
        # compulsory purchase, and it is price-blind by construction. Allocated in
        # index order, so a later run is credited only with what the earlier ones
        # left unfilled. Anything beyond it is economic even down here: at a dear
        # price the plan legitimately holds *more* than the bridge so the inverter
        # can self-consume rather than import, and calling that safety would make
        # the published safety figure move with the tariff.
        remaining = max(0.0, compelled_ac_kwh or 0.0)
        emergency: dict[int, tuple[float, float]] = {}
        for run in desired.runs:
            if run.action != ECONOMIC_ACTION_CHARGE:
                continue
            safety = min(run.battery_charge_ac_kwh, remaining)
            remaining -= safety
            emergency[run.start_index] = (
                safety,
                max(0.0, run.battery_charge_ac_kwh - safety),
            )
        return emergency
    relaxed_by_index = {
        entry.index: entry.battery_charge_ac_kwh for entry in relaxed.intervals
    }
    found: dict[int, tuple[float, float]] = {}
    for run in desired.runs:
        if run.action != ECONOMIC_ACTION_CHARGE:
            continue
        relaxed_charge = sum(
            relaxed_by_index.get(index, 0.0)
            for index in range(run.start_index, run.end_index + 1)
        )
        # Both clamped into the run own charge, so they always sum to it and
        # neither can go negative when the relaxed solve buys *more* here.
        economic = max(0.0, min(relaxed_charge, run.battery_charge_ac_kwh))
        safety = max(0.0, run.battery_charge_ac_kwh - economic)
        found[run.start_index] = (safety, economic)
    return found


def _safety_buy_runs(
    desired: EconomicPlan,
    relaxed: EconomicPlan,
    bucket_kwh: float,
    compelled_ac_kwh: float | None = None,
) -> tuple[int, ...]:
    """Return the start indices of charge runs that exist because of the reserve.

    Derived from :func:`_safety_buy_attribution` so the label and the published
    figures can never disagree: a run is a safety buy exactly when the energy
    attributed to the reserve exceeds one state-space bucket, which is the same
    threshold beta.16 used and is unchanged.
    """
    return _runs_above(
        _safety_buy_attribution(desired, relaxed, compelled_ac_kwh), bucket_kwh
    )


#: Floating-point slack when a projected pack energy is compared with the floor.
#: One milliwatt-hour: far below anything the lattice can express, and enough that
#: a walk which landed exactly on the floor is not read as sitting above it.
PROJECTION_FLOOR_TOLERANCE_KWH = 1e-6


def start_energy_at_index(
    intervals: tuple[EconomicInterval, ...], index: int
) -> float | None:
    """Return the pack energy the plan stood at when ``index`` opened.

    **Matched by equality in one index frame, never by list position.**
    :attr:`EconomicInterval.index` is the chronological quarter within the plan's
    target day, and the horizon's head is wherever the day has got to -- so a
    horizon that begins at 40 has that interval at position 0. Subtracting a base,
    or trusting the position, reads the wrong interval, and that is the shape of the
    frame confusion this integration has already had to fix once.

    ``None`` when the horizon does not cover the index, which is a real answer: the
    plan makes no claim about a quarter it never solved.
    """
    for entry in intervals:
        if entry.index == index:
            return entry.start_energy_dc_kwh
    return None


def interval_end_energy_dc_kwh(
    intervals: tuple[EconomicInterval, ...],
    position: int,
    *,
    plan_end_energy_dc_kwh: float,
) -> float | None:
    """Return the pack energy at the close of ``intervals[position]``.

    **The next interval's start, and never ``start + delta``.** The walk lands at
    ``start + delta - battery_state_service_dc_kwh``: the recursion also drains
    whatever the inverter covered for the household without being dispatched, and
    that term is non-zero on exactly the hold intervals a projection is most often
    asked about. Adding the delta would report a pack fuller than the plan expects,
    on the sunny afternoons where the difference matters.

    The last interval has no successor, so it uses the endpoint the plan publishes.
    A non-adjacent successor is refused rather than assumed: the walk appends every
    horizon interval so it cannot arise today, and the failure mode of assuming is a
    silently plausible number.
    """
    if position < 0 or position >= len(intervals):
        return None
    entry = intervals[position]
    if position + 1 >= len(intervals):
        return plan_end_energy_dc_kwh
    following = intervals[position + 1]
    if following.index != entry.index + 1:
        return None
    return following.start_energy_dc_kwh


def floor_reached_index(
    intervals: tuple[EconomicInterval, ...],
    *,
    floor_energy_kwh: float,
    plan_end_energy_dc_kwh: float,
    tolerance_kwh: float = PROJECTION_FLOOR_TOLERANCE_KWH,
) -> int | None:
    """Return the chronological index from which the plan holds the pack at its floor.

    **At or below, not a crossing.** Every movement in this plan passes through
    ``battery.apply_request``, which clamps at the floor, so the trajectory *sits* on
    the floor rather than passing through it. A test for ``previous > floor and end <
    floor`` would therefore never fire on a real plan.

    A pack already at or below the floor answers with the horizon's own head, which
    is a real answer -- there is no time left before it gets there -- and must stay
    distinguishable from ``None``. ``None`` means the plan does not take the pack to
    its floor anywhere in this horizon, so it makes no such claim.
    """
    if not intervals:
        return None
    if intervals[0].start_energy_dc_kwh <= floor_energy_kwh + tolerance_kwh:
        return intervals[0].index
    for position, entry in enumerate(intervals):
        end = interval_end_energy_dc_kwh(
            intervals, position, plan_end_energy_dc_kwh=plan_end_energy_dc_kwh
        )
        if end is None:
            continue
        if end <= floor_energy_kwh + tolerance_kwh:
            # The pack stands there from the *next* quarter, which is the same
            # instant this one closes at.
            return entry.index + 1
    return None


def desired_grid_kw_at(
    intervals: tuple[EconomicInterval, ...], index: int
) -> float | None:
    """Return the signed grid target for one interval, or ``None`` if absent.

    ``> 0`` is intended net **import**, ``< 0`` intended net **export**, matching
    the sign convention in :mod:`.dispatch`.

    Read off the solved plan own per-interval grid energies -- which already exist
    and are already what the cost was computed from -- and converted to a rate.
    Never parsed out of a reason string, and never inferred from the action: an
    action says which direction the *battery* moves, and this is a **meter**
    quantity.

    A quarter average of a forecast, and it has to be: Stage A solves in quarter
    energies. Stage B holds it fixed for the quarter and follows it with live
    measurements, which is exactly the point -- the average is the *money* the plan
    authorised, and the instantaneous setpoint is how that money is spent as
    production and load move.
    """
    for entry in intervals:
        if entry.index == index:
            return (entry.grid_import_kwh - entry.grid_export_kwh) / INTERVAL_HOURS
    return None


def day_block_for(
    plan: EconomicPlan, *, today_interval_count: int, tomorrow: bool = False
) -> dict[str, Any]:
    """Return one civil day's cash decomposition for a solved plan.

    **The public door onto** :func:`_day_block`, added in beta.39 because the day
    accounting needs the same figures the Economic Value sensor already publishes
    and a second slice-and-sum would be a second derivation of one quantity. The
    slicing rule and the per-start fee are computed here exactly as
    :func:`economic_value_summary` computes them, so the two cannot drift.
    """
    fee_per_start = plan.switching_cost_eur / max(1, plan.direction_changes)
    entries = _day_slice(
        plan, today_interval_count=today_interval_count, tomorrow=tomorrow
    )
    return _day_block(entries, fee_per_start_eur=fee_per_start)


def campaign_identity(direction: str, campaign_end_utc: datetime) -> str:
    """Return a short stable identifier for one economic campaign.

    ``(direction, end instant)``, and every part of that is a correction.

    **Absolute time, not an index.** ``EconomicInterval.index`` is day-absolute
    within the plan's *target day* and rebases at midnight, so an index-derived
    identity is stable within a day and silently different across the boundary.

    **The end, not the start** -- the same reason ``PlanIdentity`` already settled
    on. The horizon's head advances every refresh, so a campaign that is running
    has a start instant moving underneath it while its end sits still. Anchoring on
    the start is what made the beta.29/beta.30 plan ids churn, and this is the
    identity that has to survive twenty refreshes of one campaign.

    **Minute resolution**, because the end is a quarter boundary: seconds and
    microseconds can only carry noise from whichever clock resolved the instant.
    """
    stamp = campaign_end_utc.strftime("%Y-%m-%dT%H:%M")
    digest = hashlib.sha256(f"{direction}|{stamp}".encode()).hexdigest()
    return digest[:ECONOMIC_FINGERPRINT_CHARS]


def campaign_instance_identity(campaign_id: str, opened_at: datetime) -> str:
    """Return the identity of one **physical attempt** at one economic campaign.

    ``(campaign_id, opened_at)``, digested. **beta.36.**

    :func:`campaign_identity` answers *which campaign*, and answers it the same way
    on every refresh -- which is exactly what it is for, and exactly why it cannot
    also answer *which attempt*. An economic campaign may legitimately be attempted
    twice in one day: once aborted for a genuine hazard, once afresh once the hazard
    has cleared. Those are two lifecycles, with two frozen objectives, two realised
    totals and two terminals, because they are two different things that happened --
    and keying the lifecycle on the campaign alone forced them to be one, which is
    how "exactly one terminal" and "a new attempt may proceed" became contradictory.

    **Microsecond resolution, unlike the campaign's own minute resolution.** A
    campaign end is a quarter boundary and sub-minute digits there could only carry
    clock noise; an attempt's opening instant is a real event, and two attempts
    within one minute must not collide.
    """
    stamp = opened_at.isoformat()
    digest = hashlib.sha256(f"{campaign_id}|{stamp}".encode()).hexdigest()
    return digest[:ECONOMIC_FINGERPRINT_CHARS]
