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
import json
import math
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import date, datetime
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
    ADVANTAGE_BASIS_METERED_CASH,
    AMBIENT_CARRY_STEPS,
    AVOIDANCE_BASIS_NO_BATTERY,
    BATTERY_KWH_PRECISION,
    BUY_REASON_ARBITRAGE,
    BUY_REASON_FUTURE_SELF_USE,
    BUY_REASON_MIXED,
    BUY_REASON_REACHABILITY,
    BUY_REASON_UNCERTAINTY,
    BUY_REASON_UNKNOWN,
    CAMPAIGN_BOUNDARY_BATTERY,
    CAMPAIGN_BOUNDARY_METER,
    CAMPAIGN_REJECTED_PROTECTION,
    COMPARATOR_MODEL_AMBIENT_WALK,
    CONTROL_EXECUTION_AVAILABLE,
    CONTROL_LIVE_DISPATCH_INTENTS,
    COUNTERFACTUAL_AMBIENT_SELF_CONSUMPTION,
    COUNTERFACTUAL_IDLE_IMPORT,
    DAY_SPLIT_BASIS_INTERVAL_IDLE,
    ECONOMIC_ACTION_CHARGE,
    ECONOMIC_ACTION_CURTAIL,
    ECONOMIC_ACTION_DISCHARGE,
    ECONOMIC_ACTION_EXPORT,
    ECONOMIC_ACTION_HOLD,
    ECONOMIC_ACTION_IDLE,
    ECONOMIC_ACTION_MIXED_BUY,
    ECONOMIC_ACTION_SAFETY_BUY,
    ECONOMIC_BUCKET_BAND_KWH,
    ECONOMIC_BUCKET_KWH,
    ECONOMIC_BUCKET_MAX_DIVISOR,
    ECONOMIC_BUCKET_RULE_ALIGNED,
    ECONOMIC_BUCKET_RULE_CONSTANT,
    ECONOMIC_BUCKET_STATE_BUDGET,
    ECONOMIC_CHARGE_SOURCE_GRID,
    ECONOMIC_CHARGE_SOURCE_MIXED,
    ECONOMIC_CHARGE_SOURCE_NONE,
    ECONOMIC_CHARGE_SOURCE_PRODUCTION,
    ECONOMIC_DEADBAND_POWER_KW,
    ECONOMIC_DIRECTION_CHARGE,
    ECONOMIC_DIRECTION_DISCHARGE,
    ECONOMIC_DIRECTION_IDLE,
    ECONOMIC_EUR_PRECISION,
    ECONOMIC_FINGERPRINT_CHARS,
    ECONOMIC_GAP_FORECAST_INFEASIBLE,
    ECONOMIC_GAP_NO_PRIMITIVE,
    ECONOMIC_GAP_NONE,
    ECONOMIC_IMMATERIAL_BELOW_TRADE_GAIN,
    ECONOMIC_IMMATERIAL_NOT_EXECUTABLE,
    ECONOMIC_MODEL_VERSION,
    ECONOMIC_POWER_PRECISION,
    ECONOMIC_REASON_CHEAP_WINDOW,
    ECONOMIC_REASON_EXPENSIVE_WINDOW,
    ECONOMIC_REASON_MAKE_HEADROOM,
    ECONOMIC_REASON_NEGATIVE_EXPORT,
    ECONOMIC_REASON_NO_ACTION,
    ECONOMIC_REASON_RESERVE_RECOVERY,
    ECONOMIC_REASON_SAFETY_BUY,
    ECONOMIC_TOMORROW_ABSENT,
    ECONOMIC_UNAVAILABLE_HORIZON_EMPTY,
    ECONOMIC_UNAVAILABLE_TERMINAL_UNREACHABLE,
    ECONOMIC_VALUE_UNAVAILABLE_EMPTY_HORIZON,
    ECONOMIC_VALUE_UNAVAILABLE_NO_PLAN,
    ECONOMIC_VALUE_UNAVAILABLE_NOT_ACTIONABLE,
    ECONOMIC_VALUE_UNAVAILABLE_VIOLATION,
    EXECUTION_INTENT_ACTIONS,
    EXECUTION_INTENT_GRID_CHARGE,
    EXECUTION_INTENT_HOLD,
    EXECUTION_INTENT_NET_EXPORT,
    EXECUTION_INTENT_SERVE_LOAD,
    HEADROOM_RULE,
    MARGINAL_VALUE_BASIS_RETENTION,
    MARGINAL_VALUE_KINK_TOLERANCE_EUR_KWH,
    MAX_ECONOMIC_RUN_INTERVALS_REPORTED,
    MAX_ECONOMIC_RUNS_REPORTED,
    MAX_VALUE_CURVE_POINTS_PUBLISHED,
    MIN_CONTROLLABLE_QUARTER_KWH,
    MIN_EXECUTABLE_QUARTER_KWH,
    MODE_CHARGE,
    MODE_DISCHARGE,
    MODE_IDLE,
    PLAN_END_ENERGY_BASIS_PHYSICAL_STATE,
    QUARTER_NOT_EXECUTABLE_BELOW_CONTROLLABLE,
    QUARTER_NOT_EXECUTABLE_INTENT,
    QUARTER_NOT_EXECUTABLE_NO_OBJECTIVE,
    QUARTER_NOT_EXECUTABLE_SUB_RESOLUTION,
    REASON_CODE_AWAITING_PLANNED_ACTION,
    REASON_CODE_CHEAP_CHARGE_HELPS,
    REASON_CODE_EXPORT_NOW_DOMINATES,
    REASON_CODE_NO_MATERIAL_ACTION,
    REASON_CODE_PHYSICAL_SAFETY_BUY,
    REASON_CODE_RETAINED_ABOVE_EXPORT,
    REASON_CODE_VALUE_UNDEFINED,
    RETENTION_GATE_AUTHORISED,
    RETENTION_GATE_EXPORT_SUPERIOR,
    RETENTION_GATE_NO_PRICE,
    RETENTION_GATE_NOT_A_CHARGE,
    RETENTION_GATE_VALUE_UNDEFINED,
    STORED_VALUE_UNDEFINED_BOTTOM_BUCKET,
    STORED_VALUE_UNDEFINED_NO_CURVE,
    STORED_VALUE_UNDEFINED_TOP_BUCKET,
    STORED_VALUE_UNDEFINED_UNREACHABLE,
    STORED_VALUE_UNDEFINED_VIOLATION,
    SURVIVAL_WINDOW_ACTIONABLE_PREFIX,
    SURVIVAL_WINDOW_PLAN_CAMPAIGN,
    TERMINAL_LOOKAHEAD_INTERVALS,
    TERMINAL_VALUE_BASIS_DEMAND_BOUNDED,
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

#: What an actuator exists for in this release. The capability solve is restricted
#: to these; the desired solve is not.
#:
#: **``export`` joined in beta.32, and its absence was a lie with consequences.**
#: ``CONTROL_EXECUTABLE_ACTIONS_BY_INTENT`` has authorised an admitted
#: ``net_export`` since beta.27, ``CONTROL_LIVE_DISPATCH_INTENTS`` contains it,
#: and the hardware has performed one -- while this set said no actuator existed.
#: Two sets disagreeing about the same fact, and this one was the wrong one.
#:
#: Not cosmetic: it also bounded the **capability solve**, so every export day
#: reported value the plant could supposedly not capture, and it put an
#: ``Advisory`` marker on Live export lines that a command was about to be sent
#: for. Widening it changes the capability plan, which is the point.
#:
#: Still gated by ``allow_battery_export`` at every decision -- an actuator
#: existing and a user permitting its use are different questions, and only the
#: first one lives here.
IMPLEMENTED_ACTIONS: frozenset[str] = frozenset(
    {ECONOMIC_ACTION_CHARGE, ECONOMIC_ACTION_DISCHARGE, ECONOMIC_ACTION_EXPORT}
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

#: Run-state of the previous interval, which is what makes a *run* detectable and
#: therefore what makes ``minimum_trade_gain_eur`` a per-run cost rather than a
#: per-interval one.
_RUN_IDLE = 0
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


def _round_kwh(value: float | None) -> float | None:
    """Round an energy for reporting, preserving ``None``."""
    return None if value is None else round(value, BATTERY_KWH_PRECISION)


def _round_eur(value: float | None) -> float | None:
    """Round a money amount for reporting, preserving ``None``."""
    return None if value is None else round(value, ECONOMIC_EUR_PRECISION)


def _round_kw(value: float | None) -> float | None:
    """Round a power for reporting, preserving ``None``."""
    return None if value is None else round(value, ECONOMIC_POWER_PRECISION)


# -- prices, as plain numbers -----------------------------------------------


@dataclass(frozen=True, slots=True)
class IntervalPrice:
    """What one interval costs to import from and earns to export to.

    Two separate figures, never one signed number. The purchase side carries a
    fixed floor of energy tax plus sourcing markup that the export side does not,
    so on a negative wholesale interval importing still costs money while
    exporting earns a negative amount. A single "price" cannot answer both
    questions, and the whole objective depends on not conflating them.
    """

    import_eur_kwh: float | None = None
    export_eur_kwh: float | None = None

    @property
    def known(self) -> bool:
        """Return whether this interval can be priced at all.

        Both sides are needed: a charge is priced on import and a discharge that
        reaches the grid on export, and the optimizer chooses between them.
        """
        return self.import_eur_kwh is not None and self.export_eur_kwh is not None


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


def bucket_at_or_below_kwh(energy_kwh: float, *, bucket_kwh: float) -> int:
    """Return the highest bucket at or below an energy, without a table.

    **The same arithmetic as :meth:`PhysicsTable.bucket_at_or_below`, epsilon
    included, for the two publish paths that do not hold a table.** beta.35 wrote
    both of them as a bare ``int(energy_kwh / bucket_kwh)``, and that mis-floors an
    exact multiple to ``n - 1``: ``start_energy_dc_kwh`` is the float product
    ``n * bucket_kwh``, which need not divide cleanly, and roughly four per cent of
    bucket sizes in the live 0.15--0.40 band land on the wrong side. The published
    marginal value was then the slope of the neighbouring interval and
    ``stored_value_eur`` was short by one bucket's worth.

    Unclamped at the top, because the callers do not know ``buckets``; every caller
    passes the value to a method that range-checks it and answers ``None`` with a
    reason if it is out of range.
    """
    if energy_kwh <= 0.0 or bucket_kwh <= 0.0:
        return 0
    return math.floor(energy_kwh / bucket_kwh + 1e-9)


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


# -- what one interval of a plan looks like ---------------------------------


@dataclass(frozen=True, slots=True)
class EconomicInterval:
    """One interval of a solved plan, with every boundary stated separately.

    Six energies, because a euro figure is only meaningful against the boundary
    it was measured at. Prices apply to the **grid** pair; the battery pair is
    what a command would set; the DC figure is the pack's own state change. They
    are not interchangeable, and every one of them comes from an existing
    primitive.
    """

    index: int
    action: str
    start_energy_dc_kwh: float
    battery_delta_dc_kwh: float
    battery_charge_ac_kwh: float
    battery_discharge_ac_kwh: float
    grid_import_kwh: float
    grid_export_kwh: float
    pv_curtailed_kwh: float
    cost_eur: float
    import_price_eur_kwh: float | None
    export_price_eur_kwh: float | None
    run_start: bool
    constraints: tuple[str, ...] = ()
    #: What this interval would have imported, exported and cost with the battery
    #: left alone. The interval's own counterfactual, carried so every marginal
    #: figure below is an exact difference rather than an estimate.
    idle_import_kwh: float = 0.0
    idle_export_kwh: float = 0.0
    idle_cost_eur: float = 0.0
    #: Whether this interval stored production the house could not use. Ambient
    #: physical behaviour, so it is transparent to a run in progress -- it neither
    #: starts one nor breaks one.
    absorbing: bool = False
    #: The run state the DP actually occupied for this interval: ``idle``,
    #: ``charge`` or ``discharge``.
    #:
    #: **This is the objective's own unit, and until beta.32 it was computed and
    #: thrown away.** ``_walk_forward`` already resolves it in order to decide
    #: ``run_start``; carrying it is what lets a campaign be grouped on what the
    #: solver did rather than on what a label says. Absorption is already
    #: transparent here, because ``_resolved_run_state`` folds ``_RUN_ABSORB``
    #: into whichever run was in progress.
    run_state: str = ECONOMIC_DIRECTION_IDLE
    #: AC energy the inverter covered from the battery without being dispatched,
    #: **at the meter, exact**. Non-zero only on a hold interval where ambient
    #: self-consumption is modelled and the pack had room above the floor to
    #: supply it.
    #:
    #: **This is household energy and it is not quantised.** Every grid figure on
    #: this interval is split against it, so the no-battery counterfactual stays
    #: exact and the price is the price the household actually pays. The pack's
    #: *state* moves in whole carry steps, which is a different quantity --
    #: :attr:`battery_state_service_dc_kwh` -- and conflating the two is what
    #: beta.41 stopped doing.
    ambient_self_consumption_ac_kwh: float = 0.0
    #: DC energy the same service moved the **solver's state** by, in whole carry
    #: steps. This is the figure the energy balance closes on, because it is what
    #: the recursion actually did.
    battery_state_service_dc_kwh: float = 0.0
    #: ``exact - quantised``, in DC kWh: the household service this interval
    #: incurred that the state could not express and carried to a later one.
    #:
    #: **Published rather than absorbed, and bounded by one carry step.** A
    #: residual that nothing reports is how a solver and its own trajectory drift
    #: apart -- which is the defect beta.41 exists to remove, so it would be
    #: perverse to reintroduce a smaller one silently. It reaches no decision:
    #: nothing in the objective, the reserve, the export permission or Stage B
    #: reads it.
    battery_state_quantisation_residual_kwh: float = 0.0
    #: Which counterfactual every marginal figure on this interval rests on. See
    #: ``COUNTERFACTUAL_*``; published so a reader never has to guess.
    counterfactual_basis: str = COUNTERFACTUAL_IDLE_IMPORT

    @property
    def moves_battery(self) -> bool:
        """Return whether the battery moved at all in this interval."""
        return self.battery_charge_ac_kwh > 0.0 or self.battery_discharge_ac_kwh > 0.0

    @property
    def marginal_grid_import_kwh(self) -> float:
        """Return the grid import the battery caused, signed.

        Positive when the battery bought; negative when it displaced an import
        that would have happened anyway. Exact within the model -- the idle
        baseline is computed from the same ``split_grid_energy`` as the flow it is
        subtracted from -- so this is attribution, not a heuristic.
        """
        return self.grid_import_kwh - self.idle_import_kwh

    @property
    def marginal_grid_export_kwh(self) -> float:
        """Return the grid export the battery caused, signed."""
        return self.grid_export_kwh - self.idle_export_kwh

    @property
    def no_battery_import_kwh(self) -> float:
        """Return the import a household with **no battery at all** would make.

        ``max(0, load - pv)`` for this interval, recovered exactly rather than
        estimated. **beta.39, and it exists to stop two counterfactuals being
        added together.**

        Realised load avoidance (see ``realized.realized_window``) is measured
        against no battery: ``max(0, max(0, load - pv) - import)``, both sides at
        the meter. The plan's ``avoided_import_eur`` is measured against leaving
        the battery alone *this* interval, which since beta.31 includes the
        inverter serving the residual load from the pack by itself. Those are
        different alternatives, and a day total that added one to the other would
        rest on neither.

        Two cases, and the identity is exact in both:

        * ``counterfactual_basis == idle_import`` -- ``idle_import_kwh`` is
          literally ``split_grid_energy(load, pv, 0, 0).import_kwh``, which *is*
          ``max(0, load - pv)``. Nothing to add: ambient self-consumption is zero
          on such an interval.
        * ``counterfactual_basis == ambient_self_consumption`` -- the baseline was
          replaced by the ambient one, so ``idle_import_kwh`` is
          ``max(0, load - pv) - served`` and ``ambient_self_consumption_ac_kwh`` is
          ``served``. The ambient discharge is clamped by the residual load and
          never creates one, so the subtraction cannot have hit the ``max`` and the
          sum restores the residual exactly.

        No new field and no solve: both terms are already on the interval.
        """
        return self.idle_import_kwh + self.ambient_self_consumption_ac_kwh

    @property
    def avoided_import_no_battery_kwh(self) -> float:
        """Return the import this interval avoided, against having no battery.

        Clamped at zero, exactly as the realised figure is: an interval that
        imports *more* than a battery-less household would has avoided nothing,
        and reporting a negative avoidance would net a purchase against a saving
        under a name that says saving. The purchase is already in
        ``grid_import_kwh`` and priced there.
        """
        return max(0.0, self.no_battery_import_kwh - self.grid_import_kwh)

    @property
    def marginal_cost_eur(self) -> float:
        """Return what this interval cost *versus leaving the battery alone*.

        Negative means the battery saved money here. This is the figure a reader
        wants and the one the old per-run ``expected_value_eur`` could not
        express: a discharge that exactly covers house load has a raw cash flow
        of zero while saving the entire import bill, and only a difference
        against the counterfactual shows it.
        """
        return self.cost_eur - self.idle_cost_eur


@dataclass(frozen=True, slots=True)
class EconomicRun:
    """A maximal contiguous stretch of one action.

    The same unit ``minimum_trade_gain_eur`` is charged against, deliberately: the
    diagnostics and the objective then talk about the same object, so a user can
    check the threshold against the figure it was applied to.
    """

    action: str
    start_index: int
    end_index: int
    interval_count: int
    battery_charge_ac_kwh: float
    battery_discharge_ac_kwh: float
    grid_import_kwh: float
    grid_export_kwh: float
    pv_curtailed_kwh: float
    first_power_kw: float
    #: The run's raw cash flow, sign-flipped: ``-sum(cost_eur)``.
    #:
    #: **Named for what it is.** Until beta.16 this was called
    #: ``expected_value_eur``, which it never was: every charge run is negative by
    #: construction because it imports at a positive price, and a discharge that
    #: exactly covers house load reads zero while saving the whole import bill.
    #: Use :attr:`marginal_cost_eur` for the economics.
    net_cash_flow_eur: float
    min_price_eur_kwh: float | None
    max_price_eur_kwh: float | None
    average_price_eur_kwh: float | None
    #: The grid flows and cost this run caused, each measured against the run's
    #: own idle counterfactual. Exact, not estimated -- see
    #: :attr:`EconomicInterval.marginal_grid_import_kwh`.
    #: The largest battery power any single quarter of this run commands, AC.
    #:
    #: Beside the mean because a run legitimately varies quarter to quarter, and
    #: the mean alone is actively misleading when it does: a real campaign
    #: averaging 3.50 kW bought at 10 kW in two quarters and absorbed free
    #: production in eleven more. A max over the same intervals the sums above
    #: come from -- a reading, not a computation.
    peak_power_kw: float = 0.0
    marginal_grid_import_kwh: float = 0.0
    marginal_grid_export_kwh: float = 0.0
    #: What the run cost versus leaving the battery alone through the same
    #: intervals. **Negative means it saved money.** This is the economics.
    marginal_cost_eur: float = 0.0
    #: Which direction the battery actually moved, as the objective saw it. A
    #: single physical discharge can carry both the ``discharge`` and ``export``
    #: labels as house load rises and falls, so the label is not the direction and
    #: the run count is not the number of switches.
    direction: str = ECONOMIC_DIRECTION_IDLE
    #: Whether the switching fee was charged at this run's start.
    charged_switching_fee: bool = False

    @property
    def charge_source(self) -> str:
        """Return where a charge run's energy came from: production, grid, or both.

        Derived from the exact marginal import, not a heuristic. The boundary is one
        state-space bucket of energy (``ECONOMIC_BUCKET_KWH``): below that the grid
        contribution is unrepresentable, so calling it anything but production would
        be over-claiming.

        Meaningless for a non-charging run, which reports
        ``ECONOMIC_CHARGE_SOURCE_NONE``.
        """
        if self.battery_charge_ac_kwh <= 0.0:
            return ECONOMIC_CHARGE_SOURCE_NONE
        from_grid = max(0.0, self.marginal_grid_import_kwh)
        if from_grid <= ECONOMIC_BUCKET_KWH:
            return ECONOMIC_CHARGE_SOURCE_PRODUCTION
        if self.battery_charge_ac_kwh - from_grid <= ECONOMIC_BUCKET_KWH:
            return ECONOMIC_CHARGE_SOURCE_GRID
        return ECONOMIC_CHARGE_SOURCE_MIXED

    @property
    def energy_kwh(self) -> float:
        """Return the AC energy of the flow this action controls.

        Per action, because the economically relevant flow differs. A charge sets
        a battery rate and the pack gains that energy; an export is paid for at
        the meter and the battery movement behind it is larger by the house load;
        a curtailment is production declined. Reporting one number for all four
        would be wrong for three of them.
        """
        if self.action in (ECONOMIC_ACTION_CHARGE, ECONOMIC_ACTION_SAFETY_BUY):
            return self.battery_charge_ac_kwh
        if self.action == ECONOMIC_ACTION_DISCHARGE:
            return self.battery_discharge_ac_kwh
        if self.action == ECONOMIC_ACTION_EXPORT:
            return self.grid_export_kwh
        if self.action == ECONOMIC_ACTION_CURTAIL:
            return self.pv_curtailed_kwh
        return 0.0

    @property
    def average_power_kw(self) -> float:
        """Return the mean battery power across the run, AC.

        A mean, and named as one. The published entity carries the *first*
        interval's power instead, because a run legitimately varies interval to
        interval and an average would describe none of them.
        """
        if not self.interval_count:
            return 0.0
        energy = self.battery_charge_ac_kwh + self.battery_discharge_ac_kwh
        return energy / (self.interval_count * INTERVAL_HOURS)


@dataclass(frozen=True, slots=True)
class EconomicPlan:
    """One solve. Frozen, never written to disk in this shape.

    Recomputable from the price, load, production and reserve fingerprints plus
    the model version, which is why the evidence layer stores scalars.
    """

    intervals: tuple[EconomicInterval, ...]
    runs: tuple[EconomicRun, ...]
    violation_kwh: float
    cost_eur: float
    hold_cost_eur: float
    switching_cost_eur: float
    terminal_floor_kwh: float
    terminal_binding: bool
    permitted: frozenset[str]
    available: bool
    unavailable_reason: str | None = None
    worst_shortfall_kwh: float = 0.0
    first_violation_index: int | None = None
    #: What the per-kWh grid-charge margin charged this plan, and the energy it
    #: was charged on. Notional, exactly like the switching cost: nobody pays it,
    #: so it is added back in :attr:`expected_net_value_eur` rather than being
    #: allowed to understate what the plan earns.
    grid_charge_margin_eur: float = 0.0
    marginal_grid_charge_kwh: float = 0.0
    #: AC energy this plan moves through the battery, both directions summed, and
    #: what the throughput term charged for it. **The churn measure**: a plan that
    #: earns the same money on twice the throughput is the worse plan, and before
    #: beta.31 nothing in the payload said so. Notional like the two above.
    battery_throughput_kwh: float = 0.0
    battery_throughput_cost_eur: float = 0.0
    #: What the terminal inventory was worth, and the energy it was worth it on.
    #: ``edge_value_eur`` is a *credit*, so it raises expected value rather than
    #: lowering cost -- energy left in the pack at the price horizon's end is an
    #: asset, not a saving.
    edge_energy_kwh: float = 0.0
    edge_value_eur: float = 0.0
    #: DC energy ambient self-consumption took out of the pack across this plan.
    #: The exact difference between the two published endpoints -- the decided
    #: lattice level and the reported walk -- and the amount the terminal credit is
    #: discounted by. Published so the gap beta.40 had to explain in prose is a
    #: number a reader can check.
    ambient_drain_dc_kwh: float = 0.0
    #: How that credit was arrived at. ``None`` on a plan solved by a pre-beta.35
    #: caller, which is the flat rule by definition.
    terminal_value: TerminalValue | None = None
    #: The run state the head was in when this plan was solved.
    head_run_state: int = _RUN_IDLE
    #: The optimal cost-to-go from *now*, per bucket, per run state.
    #:
    #: **The dual of the storage constraint, and beta.34 computed it every refresh
    #: and threw it away.** ``solve`` rotates a two-layer value table, so after the
    #: last backward step the surviving layer *is* position zero -- the exact worth
    #: of standing at each energy level with the whole horizon still ahead.
    #: Differencing it across adjacent buckets gives the marginal value of one
    #: stored kilowatt-hour, which is the honest answer to "is this energy worth
    #: more held, spent, or sold" and needs no inventory convention whatsoever.
    #:
    #: Read-only. Nothing in the recursion consults it, so publishing it cannot
    #: change a decision.
    head_value: tuple[tuple[tuple[float, float], ...], ...] = ()

    # -- the marginal value of stored energy ------------------------------

    def _head_row(self, bucket: int) -> tuple[float, float] | None:
        """Return the head value at ``bucket`` in the head run state, or ``None``."""
        if not self.head_value or not 0 <= bucket < len(self.head_value):
            return None
        row = self.head_value[bucket]
        if not 0 <= self.head_run_state < len(row):
            return None
        pair = row[self.head_run_state]
        return None if pair >= _UNREACHABLE else pair

    def marginal_value_eur_per_kwh(
        self, bucket: int, *, bucket_kwh: float
    ) -> tuple[float | None, str | None]:
        """Return what one more stored kWh is worth here, and why not where not.

        ``(value, None)`` or ``(None, reason)``. The gradient of the cost-to-go
        across one bucket, negated because the table holds a cost and the answer is
        a worth.

        **``None`` is a defined answer and zero is not.** Three cases earn it:

        * the two buckets disagree about ``violation``. The pair is lexicographic,
          so their money terms were never ranked against one another and their
          difference is not a price of anything;
        * either state is unreachable, and carries a sentinel rather than a cost;
        * the top bucket, whose energy interval is short because ``PhysicsTable``
          clamps it to the ceiling -- dividing by that width would report a slope
          the lattice cannot actually offer.

        Publishing ``0.00`` for any of them would read as "this energy is
        worthless", which is a claim, and the wrong one.
        """
        if not self.head_value:
            return None, STORED_VALUE_UNDEFINED_NO_CURVE
        if bucket >= len(self.head_value) - 1:
            return None, STORED_VALUE_UNDEFINED_TOP_BUCKET
        here = self._head_row(bucket)
        above = self._head_row(bucket + 1)
        if here is None or above is None:
            return None, STORED_VALUE_UNDEFINED_UNREACHABLE
        if here[0] != above[0]:
            return None, STORED_VALUE_UNDEFINED_VIOLATION
        if bucket_kwh <= 0.0:
            return None, STORED_VALUE_UNDEFINED_NO_CURVE
        return (here[1] - above[1]) / bucket_kwh, None

    def stored_value_eur(
        self, *, floor_bucket: int, current_bucket: int
    ) -> tuple[float | None, str | None]:
        """Return what the energy above the floor is worth, and why not where not.

        ``V(floor) - V(current)``: how much better off this plan is for standing at
        the current level rather than at the floor, with the whole horizon still to
        come. By telescoping it is exactly the integral of
        :meth:`marginal_value_eur_per_kwh` over the buckets between them, so the
        two figures cannot disagree.

        **This is the answer to "was buying twenty and selling five a good trade",
        and it needs no inventory model at all.** It prices the *position*, from
        now forward, at the margin -- not the history of how the position was
        acquired. What a kilowatt-hour cost in the past cannot change what the next
        one is worth, which is the argument ``realized`` has made since beta.18.
        """
        if not self.head_value:
            return None, STORED_VALUE_UNDEFINED_NO_CURVE
        low = self._head_row(max(0, floor_bucket))
        high = self._head_row(current_bucket)
        if low is None or high is None:
            return None, STORED_VALUE_UNDEFINED_UNREACHABLE
        if low[0] != high[0]:
            return None, STORED_VALUE_UNDEFINED_VIOLATION
        return low[1] - high[1], None

    # -- what the entity reads --------------------------------------------

    #: The campaigns the objective itself formed, grouped on the DP's own run
    #: state. Published **beside** ``runs`` rather than instead of them: a run is
    #: the honest record of what one interval was doing, and a campaign is the
    #: unit the fee was charged against. ``len(campaigns) == direction_changes``
    #: by construction, which is the proof the grouping changed no decision.
    campaigns: tuple[EconomicCampaign, ...] = ()

    @property
    def objective_eur(self) -> float:
        """Return the scalar this plan was chosen to minimise.

        **``cost_eur`` is not it, and assuming otherwise inverts comparisons.**
        ``cost_eur`` is the metered cash flow alone; the recursion also charges the
        switching fee, the grid-charge margin and the throughput cost, and credits
        the terminal inventory at the edge value -- each of them published as its own
        field precisely so a reader can see what money was which. Their sum is what
        the lexicographic pair's second element actually holds.

        Measured on the live 17:45 horizon while auditing the beta.32 export
        permission: ``cost_eur`` fell by 0.022 while the switching fee rose by 0.20,
        so a comparison on ``cost_eur`` alone reported that a restriction had *saved*
        money. Over a 64-shape sweep the margin term inverted the sign again on its
        own. Two plans may only be compared on this figure.

        Comparing two plans is meaningful only when both carry the same
        ``violation_kwh``: the objective is lexicographic, and no amount of money
        outranks a violation.
        """
        return (
            self.cost_eur
            + self.switching_cost_eur
            + self.grid_charge_margin_eur
            + self.battery_throughput_cost_eur
            - self.edge_value_eur
        )

    @property
    def action(self) -> str:
        """Return the action of the run in progress, or ``hold``."""
        run = self.current_run
        return ECONOMIC_ACTION_HOLD if run is None else run.action

    @property
    def current_run(self) -> EconomicRun | None:
        """Return the run in progress, if one starts at the horizon's head.

        "In progress" means starting at the **first interval of this horizon**,
        not at interval zero of the civil day. Until beta.16 this tested
        ``start_index == 0``, which production could never satisfy: the horizon
        begins at ``elapsed_intervals + 1``, so index zero is midnight and is
        already in the past. The property was therefore always ``None`` and
        :attr:`published_run` silently degraded to :attr:`next_run` -- which is
        why the published action could not distinguish "happening now" from
        "planned for tomorrow evening".
        """
        if not self.intervals:
            return None
        head = self.intervals[0].index
        for run in self.runs:
            if run.start_index == head:
                return run
        return None

    @property
    def next_run(self) -> EconomicRun | None:
        """Return the first run that does not start immediately."""
        for run in self.runs:
            if run.start_index > 0:
                return run
        return None

    @property
    def upcoming_run(self) -> EconomicRun | None:
        """Return the first run that starts strictly **after** the head.

        **beta.34.** :attr:`next_run` tests ``start_index > 0``, which is an
        absolute day index, so a run beginning at the horizon's head satisfies it
        too -- the property returns the run in progress and calls it the next one.
        That is harmless inside :attr:`published_run`, where :attr:`current_run` is
        consulted first and wins, and it is wrong anywhere the question really is
        "what comes after this". ``next_run`` is left exactly as it was so nothing
        reading it changes behaviour.
        """
        if not self.intervals:
            return None
        head = self.intervals[0].index
        for run in self.runs:
            if run.start_index > head:
                return run
        return None

    @property
    def published_run(self) -> EconomicRun | None:
        """Return the run the entity describes: the current one, else the next."""
        return self.current_run or self.next_run

    @property
    def power_kw(self) -> float:
        """Return the battery power of the published run's **first** interval.

        Not the run average. A multi-interval run varies with load, production,
        headroom, the reserve trajectory and the clamp, so the number a user needs
        for "what would it do now" is the first interval's, and the average lives
        in diagnostics.
        """
        run = self.published_run
        return 0.0 if run is None else run.first_power_kw

    @property
    def expected_net_value_eur(self) -> float:
        """Return the gain over doing nothing, **before** the switching cost.

        The switching cost is a notional device for suppressing pointless action;
        it is not money anybody pays. Reporting a gain net of it would understate
        what the plan actually earns.
        """
        return (
            (self.hold_cost_eur - self.cost_eur)
            - self.switching_cost_eur
            # Terminal inventory is an asset the plan ends holding, so it *raises*
            # what the plan is worth. Reported inside the gain rather than folded
            # into ``cost_eur``, which must keep reconciling to grid energy at the
            # interval's own prices -- the same discipline as the margin.
            + self.edge_value_eur
        )

    # -- totals -----------------------------------------------------------

    @property
    def planned_charge_ac_kwh(self) -> float:
        """Return AC energy charged into the battery across the plan."""
        return sum(entry.battery_charge_ac_kwh for entry in self.intervals)

    @property
    def planned_discharge_ac_kwh(self) -> float:
        """Return AC energy discharged from the battery across the plan."""
        return sum(entry.battery_discharge_ac_kwh for entry in self.intervals)

    @property
    def planned_grid_import_kwh(self) -> float:
        """Return grid import across the plan."""
        return sum(entry.grid_import_kwh for entry in self.intervals)

    @property
    def planned_grid_export_kwh(self) -> float:
        """Return grid export across the plan."""
        return sum(entry.grid_export_kwh for entry in self.intervals)

    @property
    def planned_curtailed_kwh(self) -> float:
        """Return production declined across the plan."""
        return sum(entry.pv_curtailed_kwh for entry in self.intervals)

    @property
    def direction_changes(self) -> int:
        """Return how many times the battery actually changed direction.

        The number the switching fee was charged against, and **not** the run
        count: one physical discharge can be reported as several runs as its
        label flips between ``discharge`` and ``export`` beneath a varying house
        load. On the live installation seven reported runs were three direction
        changes.
        """
        # **Since beta.32 this also equals ``len(campaigns)``**, because a
        # campaign *is* a maximal stretch of one run state and the fee is charged
        # exactly at each transition into one. Asserted in the tests rather than
        # assumed here: that equality is what proves the campaign layer, which
        # exists purely to group, decided nothing.
        return sum(1 for entry in self.intervals if entry.run_start)

    @property
    def intervals_evaluated(self) -> int:
        """Return how many intervals the plan covers."""
        return len(self.intervals)

    @property
    def end_energy_dc_kwh(self) -> float:
        """Return the physical energy the plan ends holding.

        **One endpoint, and beta.41 is the release that makes it one.** beta.40
        had to publish two -- the lattice level the recursion decided and the
        ambient-corrected walk -- because they were genuinely different
        quantities: 9.75 kWh against 4.32 on the live 2026-09-03 horizon, with a
        violation of 0.00 that was correct only because violations were evaluated
        on the level rather than on the energy the pack would hold.

        The recursion now carries household service in its own state, so the level
        and the energy are the same quantity. This returns
        :attr:`edge_energy_kwh` exactly. Both names are kept because two names
        are cheaper than a migration, and a test pins their equality.
        """
        return self.edge_energy_kwh


# -- the horizon -------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class EconomicHorizon:
    """The intersection of everything that is actually known.

    A **contiguous prefix**, deliberately. Prices stop at the first gap because
    Phase 6 defines the horizon that way -- knowing prices either side of a hole
    is not knowing them continuously -- and a plan that spanned the hole would be
    planning over invented data. The same rule applies to a missing forecast
    interval and to an unreachable reserve figure.
    """

    demands: tuple[IntervalDemand, ...]
    prices: tuple[IntervalPrice, ...]
    planning_reserve_kwh: tuple[float, ...]
    limited_by: str

    @property
    def intervals(self) -> int:
        """Return how many intervals are jointly known."""
        return len(self.demands)


def actionable_intervals(
    demands: Sequence[IntervalDemand],
    prices: Sequence[IntervalPrice],
) -> int:
    """Return how many leading intervals the optimiser can actually act in.

    The contiguous prefix where a price exists *and* a demand is forecast -- the
    same prefix :func:`build_horizon` keeps, computed separately because the
    reachability reserve needs the count *before* the horizon can be built, and
    the horizon needs the reserve. Deriving it from prices and demands alone
    breaks that circularity without either input having to know about the other.

    This is the number handed to the reachability recursion as
    ``grid_credit_intervals``, and it is the whole of what the reserve layer is
    told: a count, with no hint of why the window ends. Inside it a refill can be
    priced and chosen; beyond it, nothing may be assumed.
    """
    count = 0
    for position, demand in enumerate(demands):
        if position >= len(prices) or not prices[position].known:
            break
        if demand.net_demand_kwh is None:
            break
        count += 1
    return count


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


def edge_value_eur_per_kwh(
    prices: Sequence[IntervalPrice],
    *,
    discharge_efficiency: float,
) -> float:
    """Return what a kWh still in the pack is worth when the prices run out.

    **The horizon edge must be neither a wall nor a cliff.** The autonomy reserve
    made it a wall -- provisioning a whole unpriced day with a hard bound, which
    immobilised the pack. Removing it entirely makes it a cliff: energy above the
    terminal floor becomes worth exactly zero, so the plan sells it at whatever
    export pays. Both faults have one cause, an unpriced future represented as a
    *bound* instead of a *value*, and one fix.

    The figure is a **replacement cost**: what it would cost to buy this kWh back
    at a price we have actually seen. So the solver becomes indifferent between
    holding a kWh to the edge and buying one in the cheapest visible quarter,
    which removes the incentive to hoard and the incentive to dump in one number.

    Four deliberate choices, each ruling out a failure:

    * **The 25th percentile, not the minimum.** ``min`` is the least robust
      statistic there is: one freak-cheap quarter drags the whole estimate down
      and the planner *under-holds*. The quantile absorbs an outlier.
    * **Floored at zero.** Negative wholesale intervals are routine here, and a
      negative edge value would make the objective *reward dumping* energy at the
      horizon's end -- a real pathology, not a corner case.
    * **Capped at the dearest price seen.** A kWh can never be worth more than
      the most anyone was ever charged for one, so "pay anything to hold
      inventory" is structurally impossible rather than merely unlikely.
    * **Discharge efficiency only, never round trip.** The energy is *already
      stored*; only the outbound conversion remains. Charging it the inbound loss
      as well would understate stock by about five per cent.

    Only prices that exist. No forecast, no assumed tomorrow, and no slope
    carried from the previous refresh -- that last would be a temporal feedback
    loop, which is precisely the ratcheting beta.18 removed from the old terminal
    constraint.
    """
    known = sorted(
        price.import_eur_kwh
        for price in prices
        if price.import_eur_kwh is not None and math.isfinite(price.import_eur_kwh)
    )
    if not known or discharge_efficiency <= 0.0:
        return 0.0
    index = max(0, min(len(known) - 1, int(0.25 * (len(known) - 1) + 0.5)))
    ceiling = discharge_efficiency * known[-1]
    if ceiling <= 0.0:
        return 0.0
    return max(0.0, min(discharge_efficiency * known[index], ceiling))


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


# -- the solver --------------------------------------------------------------


# LEGACY (D-0229): the DP optimizer is removed in beta.60, so this terminal
# value is not authoritative. The LP one in ems/optimizer/terminal.py is the
# only terminal value; the DP removal chain (#636-#641) deletes this class.
@dataclass(frozen=True, slots=True)
class TerminalValue:
    """What energy left in the pack at the end of the horizon is worth.

    **beta.35, and it replaces a flat rate with a shape.** Through beta.34 the
    terminal credit was ``v_edge * min(E, cap)`` -- one scalar, linear in stored
    energy, where ``v_edge`` was the 25th percentile of known import prices. That
    figure is a *replacement cost sampled from the wrong distribution*: energy
    sitting in the pack at the horizon's end is consumed by the household overnight
    and next morning, not at the cheapest quartile of the whole day. On the
    reference installation the consequence was visible in one number -- the chosen
    plan ended the horizon at ``end_energy_dc_kwh: 0.00``, having exported 14.22
    kWh on its last evening. The optimiser was liquidating the pack because it had
    been told the pack was nearly worthless.

    The replacement is the same question asked properly: **what will this energy
    actually do?**

    * The household will consume some of it before the pack refills for nothing.
      That share is worth the import price it displaces.
    * Whatever is left over will still be there when production arrives, so it is
      worth at most what it could have been sold for -- and, above the room the
      incoming surplus needs, nothing at all, which is the beta.32 headroom rule
      kept intact.

    Two segments, so the function is **concave**: the first kilowatt-hour is worth
    the most and the marginal worth falls as the pack fills. That is the correct
    shape for storage and it is what stops the value becoming a licence to hoard --
    a flat rate high enough to prevent liquidation would also have justified buying
    a full pack at any price.

    Every input is a quantity the planner already had:

    ``demand_ac_kwh``
        Forecast net household demand after the horizon ends, stopping at the first
        interval that forecasts a production surplus -- the next *free* refill,
        which is a physical fact and carries no price.

        **beta.41 corrects the claim that used to stand here.** This said the
        demand forecast "already outlives the price horizon by design". It does
        not: the price series is built one entry per demand, so once tomorrow
        day-ahead publishes the two end at the same instant and the window is
        empty. :func:`post_horizon_window` is the bound now, and it replays the
        horizon own intervals by clock position when the real tail runs out.
    ``displaced_price_eur_kwh``
        What that demand would otherwise cost, demand-weighted over clock-matched
        prices drawn only from the priced prefix -- so an unknown price can never
        reach a decision through it. Not ``protect_price``, which an earlier
        version of this docstring claimed: ``survival_curves`` weights known
        in-horizon prices by demand and does no clock matching at all. The rule it
        does share is the demand weighting.
    ``export_price_eur_kwh``
        What the spare share could be sold for, or zero where export is not
        permitted.

    ``flat`` reconstructs the beta.34 rule exactly, for the live counterfactual.
    """

    demand_ac_kwh: float = 0.0
    displaced_price_eur_kwh: float = 0.0
    export_price_eur_kwh: float = 0.0
    discharge_efficiency: float = 1.0
    #: The beta.34 terms, kept because the counterfactual needs them and because
    #: the spare segment is still bounded by the incoming surplus.
    edge_value_eur_per_kwh: float = 0.0
    edge_creditable_kwh: float = float("inf")
    basis: str = TERMINAL_VALUE_BASIS_DEMAND_BOUNDED
    #: How the demand window above was obtained and where it stopped. Provenance
    #: only -- nothing branches on these. They exist because the beta.40 failure
    #: was that a *collapsed* window and a genuine forecast of darkness published
    #: identical figures, so a defect that fired every afternoon was invisible.
    window_basis: str = TERMINAL_WINDOW_EMPTY
    window_intervals: int = 0
    window_stopped_by: str = TERMINAL_WINDOW_STOP_NONE

    @property
    def flat(self) -> TerminalValue:
        """Return the beta.34 rule, for comparison and for nothing else."""
        return TerminalValue(
            demand_ac_kwh=0.0,
            displaced_price_eur_kwh=0.0,
            export_price_eur_kwh=0.0,
            discharge_efficiency=self.discharge_efficiency,
            edge_value_eur_per_kwh=self.edge_value_eur_per_kwh,
            edge_creditable_kwh=self.edge_creditable_kwh,
            basis=TERMINAL_VALUE_BASIS_FLAT_EDGE,
        )

    @property
    def equivalent_to_flat(self) -> bool:
        """Return whether the two rules must produce identical credits.

        With no post-horizon demand to serve and no export price, the served
        segment vanishes and the spare segment is credited at zero -- which is not
        the flat rule, so the two genuinely differ and the counterfactual is worth
        solving. They coincide only when this rule is already the flat one.
        """
        return self.basis == TERMINAL_VALUE_BASIS_FLAT_EDGE

    def credit_eur(self, energy_kwh: float, floor_kwh: float) -> float:
        """Return the credit for ending with ``energy_kwh`` stored. Never negative.

        Split at the boundary the energy will actually cross. ``served`` is AC --
        it is what the house takes -- so it is converted back through the discharge
        efficiency to find how much DC inventory it consumes, and the remainder is
        the spare.
        """
        above = max(0.0, energy_kwh - floor_kwh)
        if self.basis == TERMINAL_VALUE_BASIS_FLAT_EDGE:
            return self.edge_value_eur_per_kwh * min(
                energy_kwh, self.edge_creditable_kwh
            )
        eta = self.discharge_efficiency if self.discharge_efficiency > 0.0 else 1.0
        served_ac = min(above * eta, max(0.0, self.demand_ac_kwh))
        served_dc = served_ac / eta
        spare_dc = max(0.0, above - served_dc)
        # The headroom cap applies to the spare share only. Energy the house will
        # have eaten before the sun arrives cannot be displaced by it, which is
        # what the ``demand`` bound already established.
        creditable_spare = min(spare_dc, max(0.0, self.edge_creditable_kwh))
        return max(
            0.0,
            served_ac * max(0.0, self.displaced_price_eur_kwh)
            + creditable_spare * eta * max(0.0, self.export_price_eur_kwh),
        )

    def as_dict(self) -> dict[str, Any]:
        """Return the bounded diagnostics form."""
        return {
            "basis": self.basis,
            "post_horizon_demand_ac_kwh": _round_kwh(self.demand_ac_kwh),
            "displaced_price_eur_kwh": round(self.displaced_price_eur_kwh, 5),
            "export_price_eur_kwh": round(self.export_price_eur_kwh, 5),
            "edge_value_eur_per_kwh": round(self.edge_value_eur_per_kwh, 5),
            "edge_creditable_kwh": (
                None
                if not math.isfinite(self.edge_creditable_kwh)
                else _round_kwh(self.edge_creditable_kwh)
            ),
            "post_horizon_window_basis": self.window_basis,
            "post_horizon_window_intervals": self.window_intervals,
            "post_horizon_window_stopped_by": self.window_stopped_by,
            "rule": (
                "energy the household will consume before the next forecast "
                "production surplus is credited at the import price it displaces; "
                "everything above that is credited at the export price and only "
                "within the room the incoming surplus needs. concave by "
                "construction, and lexicographically subordinate to reserve "
                "feasibility -- it lives in the cost term and never in the "
                "violation term"
            ),
        }


#: A value that is worse than any reachable one, for an infeasible state. A
#: finite sentinel rather than an infinity so an arithmetic slip surfaces as an
#: absurd number in a test rather than as a ``nan`` two steps later.
_UNREACHABLE = (1e18, 1e18)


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


@dataclass(frozen=True, slots=True)
class ForecastRisk:
    """The measured forecast-quality evidence the export gate is allowed to use.

    Every field is a quantity the learning stack already computes and, before
    beta.32, published to nobody who could act on it. There is **no distribution
    here and no quantile**: ``WindowSummary`` carries first moments only, so a
    "p80 demand" would be a normality claim the system has never tested. What it
    does carry is a mean signed error, a mean absolute error split by provenance,
    and -- new in beta.32 -- how much of a day's error points the same way.

    ``None`` everywhere means "no claim", and the cascade in :func:`err_for` then
    falls back *conservatively*: a thin history yields **more** protection, not
    less, which is the correct direction when the model is least trustworthy.
    """

    #: Mean signed error, positive when the model over-predicts. Only the negative
    #: side is used: over-predicting cannot strand the pack.
    bias_kwh: float | None = None
    mae_kwh: float | None = None
    mae_modelled_kwh: float | None = None
    mae_filled_kwh: float | None = None
    mae_by_band: dict[str, float] | None = None
    #: ``rho``: 1.0 when a day's errors are one-directional, ~1/sqrt(n) when they
    #: cancel. Unavailable means 1.0 -- the conservative end.
    error_persistence: float | None = None
    #: Today's measured consumption against what was expected by now. Applied to
    #: **protection only**, one-sided, clipped, and to today's intervals alone.
    adaptation_ratio: float | None = None
    #: How many leading intervals of the horizon belong to today. Adaptation is
    #: meaningless beyond it.
    today_interval_count: int = 0

    def mae_for(self, filled: bool | None, band: str | None) -> float | None:
        """Return the most specific measured error available for one interval.

        Provenance first: an extrapolated interval is not as trustworthy as a
        modelled one, and ``mae_filled_kwh`` / ``mae_modelled_kwh`` measure exactly
        that difference. Then the band, then the window as a whole.
        """
        if filled and self.mae_filled_kwh is not None:
            return self.mae_filled_kwh
        if filled is False and self.mae_modelled_kwh is not None:
            return self.mae_modelled_kwh
        if band and self.mae_by_band:
            value = self.mae_by_band.get(band)
            if value is not None:
                return value
        return self.mae_kwh


def err_for(demand: IntervalDemand, risk: ForecastRisk) -> float:
    """Return the one-sided AC allowance for one interval's forecast error.

    ``max(0, -bias) + rho * mae`` -- both terms measured, neither assumed.

    One-sided on the bias because only *under*-prediction can strand the pack: a
    model that habitually over-predicts is already protected by its own optimism.
    Scaled by ``rho`` because whether error accumulates as ``mae * sqrt(n)`` or
    ``mae * n`` is a fact about the household, and the window's rows measure it.

    Fallback cascade, each rung an existing measured quantity, and each *more*
    conservative than the one above:

    1. ``rho`` unavailable -> treat it as 1.0, the persistent end;
    2. ``bias`` unavailable -> the MAE term alone;
    3. no MAE at all -> no statistical term, and the caller's own floors apply.
    """
    bias = 0.0 if risk.bias_kwh is None else max(0.0, -risk.bias_kwh)
    mae = risk.mae_for(demand.filled, None)
    if mae is None:
        return bias
    rho = 1.0 if risk.error_persistence is None else risk.error_persistence
    return bias + max(0.0, rho) * max(0.0, mae)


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


def anti_churn_buffer_kwh(
    demands: Sequence[IntervalDemand],
    risk: ForecastRisk,
    *,
    window_end: int,
    bucket_kwh: float,
    discharge_efficiency: float,
) -> float:
    """Return how much a triggered Safety Buy should over-buy, in **DC kWh**.

    ``bucket_kwh + min(sum p50_net, sum err) / eta_discharge`` over the survival
    window. Every term is measured or physical and there is no decay constant --
    an earlier draft had one, applied backwards, so that the buffer was *largest*
    when the refill was closest.

    **The distance lives in the quantity, not in a decay factor.** Both sums run
    to the refill the plan expects to use, so a refill next quarter yields
    essentially the bucket floor and a refill four hours out yields four hours of
    the smaller of the two terms. Monotonic non-decreasing in the distance, by
    construction: both sums are of non-negative terms, and the minimum of two
    non-decreasing sequences is non-decreasing.

    **The floor is one lattice bucket**, because below one bucket the state space
    cannot represent a difference -- so a purchase flip driven by less than a
    bucket is driven by noise the model cannot resolve. ``_safety_buy_runs``
    already uses the bucket for the same judgement.

    **The cap is the P50 load term, not the bridge.** Bounding it by the immediate
    bridge would defeat the point: the requirement is to cover the household until
    the *meaningful* refill, which is generally more than the head deficit. What
    the buffer may never exceed is the demand it is protecting.

    This quantity **cannot initiate a purchase** -- see :func:`build_outcome`,
    where it is applied to the enforced head only while a bridge already exists.
    """
    if window_end <= 0:
        return bucket_kwh
    p50_total = 0.0
    err_total = 0.0
    for demand in demands[:window_end]:
        p50_total += max(0.0, (demand.baseline_kwh or 0.0) - (demand.pv_kwh or 0.0))
        err_total += err_for(demand, risk)
    if discharge_efficiency <= 0.0:
        return bucket_kwh
    return bucket_kwh + min(p50_total, err_total) / discharge_efficiency


def _cash_eur(plan: EconomicPlan) -> float:
    """Return the metered money one plan moves, terminal value excluded.

    Every term the household actually pays or is paid inside the horizon, and
    nothing that prices what is left in the pack at the end of it. Used to state
    the export permission's cost without the terminal credit netting it away.
    """
    return (
        plan.cost_eur
        + plan.switching_cost_eur
        + plan.grid_charge_margin_eur
        + plan.battery_throughput_cost_eur
    )


def survival_window_end(
    plan: EconomicPlan, *, actionable_intervals: int, head_index: int = 0
) -> tuple[int, str]:
    """Return where the survival window closes, and on what basis.

    **The refill the plan expects to use, not the first tolerable price.** A
    price-only rule cannot get this right: with ``[0.30 now, 0.24 tonight, 0.35 x
    n, 0.12 tomorrow]`` every relative test picks tonight's mediocre 0.24, because
    it genuinely beats everything seen so far -- and the household would be far
    better off surviving to 0.12. The only definition that cannot drift from the
    plan is the plan's own choice.

    So: the start of the first **material, executable charge campaign**. Absent
    one, the window is the reliably known horizon -- the actionable prefix, which
    breaks at the first unpriced *or* unforecast interval. Nothing is invented
    beyond it, and no price is guessed.

    **Both branches return an offset from the horizon head, and beta.34 is where
    that became true of the first one.** ``campaign.start_index`` is an
    ``EconomicInterval.index`` -- the *absolute* quarter index within the civil
    day, 0..95 today and 96..191 tomorrow -- while the caller uses the result as a
    position into a curve whose zero is the head. The two agreed only while the
    head was zero, which is the case in every fixture and in no live refresh.

    Measured on the live installation, 2026-08-29 at 14:00: head 57, first charge
    campaign at absolute 132, window published as **132** rather than 75. The
    survival window spanned 33 hours instead of 19, and the export floor it
    produced was 23.09 kWh against a 21.6 kWh pack -- an unsatisfiable
    requirement, which :func:`solve` then read as "never export".

    ``head_index`` defaults to zero so a caller that genuinely works in
    head-relative indices is unchanged.
    """
    for campaign in plan.campaigns:
        if campaign.direction != ECONOMIC_DIRECTION_CHARGE:
            continue
        if not campaign.sell_announcement_material:
            continue
        # Clamped at both ends. A campaign that starts at or before the head is
        # already under way, and a refill in progress is a zero-length window --
        # nothing has to be survived to, because the pack is filling now. The
        # actionable prefix is the furthest anything may be believed.
        #
        # Skipping an in-progress campaign and protecting to the *next* one was
        # tried and withdrawn: the same window sizes the anti-churn buffer
        # (:func:`anti_churn_buffer_kwh`), so lengthening it raised the enforced
        # reserve head beyond what a nearly-empty pack could reach and the
        # permission started causing reserve violations -- which is precisely the
        # one thing ``tests/test_beta32_protection_is_not_a_bound.py`` exists to
        # forbid. Measured at 0.6 kWh/quarter and 5.0 kWh stored: 0.79 kWh of
        # violation that the ungated solve did not have.
        offset = max(0, campaign.start_index - head_index)
        return min(offset, actionable_intervals), SURVIVAL_WINDOW_PLAN_CAMPAIGN
    return actionable_intervals, SURVIVAL_WINDOW_ACTIONABLE_PREFIX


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


@dataclass(frozen=True, slots=True)
class EconomicSegment:
    """One contiguous stretch of a campaign that shares an execution intent.

    **The layer that exists because a campaign must not collapse the intent.**
    ``CONTROL_LIVE_DISPATCH_INTENTS`` is ``{grid_charge, net_export}``,
    ``carry_plan`` refuses anything else, and ``admit_quarter`` takes the intent
    from the *plan* rather than the row -- so handing Stage B a whole discharge
    campaign under one intent would either dispatch export in quarters planned as
    self-consumption or lose the genuine export quarters entirely.

    So a campaign is the economic and identity unit, and a segment is what Stage B
    can be handed. A ``serve_load`` segment emits nothing: ordinary
    self-consumption stays inverter behaviour, exactly as it is today.
    """

    intent: str
    start_index: int
    end_index: int
    interval_count: int
    #: The objective at the boundary this intent is paid at: meter export for
    #: ``net_export``, battery charge for ``grid_charge``, and zero for
    #: ``serve_load`` -- which has no objective because it commands nothing.
    objective_kwh: float
    battery_ac_kwh: float
    #: Whether Stage B can be handed this segment at all.
    executable: bool


@dataclass(frozen=True, slots=True)
class EconomicCampaign:
    """One maximal contiguous stretch of a single DP run state.

    **The objective's own unit, and the first object in this codebase to
    represent it.** ``EconomicRun`` is a *label slice* of a campaign: one physical
    discharge carries both ``discharge`` and ``export`` as house load rises and
    falls beneath it, and ``runs_from`` starts a new run at every flip. Measured on
    a realistic today+tomorrow horizon: the DP flagged **three** run-state
    transitions and charged three switching fees, while ``runs_from`` published
    **ten** runs -- with ``charged_switching_fee`` false on every artefact split,
    because the DP never saw them.

    Grouping on ``EconomicInterval.run_state`` reproduces the transitions the fee
    was charged against, so ``len(campaigns) == sum(run_start)`` by construction.
    That equality is asserted in the tests, and it is the proof that this layer
    changed no decision.

    Runs are still published beside campaigns: the label slices remain the honest
    record of what each interval was doing, and nothing about the economics is
    lost by grouping them.
    """

    index: int
    direction: str
    start_index: int
    end_index: int
    interval_count: int
    battery_charge_ac_kwh: float
    battery_discharge_ac_kwh: float
    grid_import_kwh: float
    grid_export_kwh: float
    marginal_grid_import_kwh: float
    marginal_grid_export_kwh: float
    #: The campaign's advantage over leaving the battery alone through the same
    #: intervals. Negative means it saved money.
    marginal_cost_eur: float
    #: The fee the DP charged this campaign, which is exactly one
    #: ``minimum_trade_gain_eur`` -- or zero for a campaign the DP did not
    #: consider a run start.
    switching_fee_eur: float
    segments: tuple[EconomicSegment, ...]
    #: Whether this campaign is worth *announcing as a Sell*.
    #:
    #: **Scoped, and the scope is the whole point.** This is not a verdict on the
    #: campaign's economic validity -- the optimiser is the authority for that, and
    #: for a Buy it is the only possible authority. See :func:`campaigns_from`.
    sell_announcement_material: bool
    immaterial_reason: str | None = None

    @property
    def battery_ac_kwh(self) -> float:
        """Return the total AC energy the battery moved. One direction only."""
        return self.battery_charge_ac_kwh + self.battery_discharge_ac_kwh

    @property
    def objective_kwh(self) -> float:
        """Return the campaign's own objective, at the boundary it is paid at.

        A charge is judged at the battery; a discharge campaign is judged at the
        **meter**, summed over its executable export segments only. A discharge
        campaign whose segments are all ``serve_load`` therefore has an objective
        of zero, which is correct: it sells nothing, so it is not a sell.
        """
        if self.direction == ECONOMIC_DIRECTION_CHARGE:
            return self.battery_charge_ac_kwh
        return sum(
            segment.objective_kwh
            for segment in self.segments
            if segment.intent == EXECUTION_INTENT_NET_EXPORT
        )

    @property
    def self_consumption_ac_kwh(self) -> float:
        """Return the AC energy this campaign spent on the house, not the meter.

        **AC, and the name says so.** Both inputs are AC -- battery discharge at
        the battery boundary, export at the meter -- so their difference is AC and
        no efficiency belongs anywhere near it. An earlier draft called this
        ``_dc_kwh`` while computing exactly this subtraction, and the plan it came
        from computed ``discharge_ac - export/eta``, which subtracts a DC quantity
        from an AC one. Both were the boundary error this project forbids
        elsewhere; measured cleanly it is 8.750 - 2.648 = 6.102 kWh AC.

        Published because it is the largest quantity in a live discharge campaign
        and beta.31 made it invisible. Ambient inverter behaviour -- no target, no
        command, no Activity line.
        """
        if self.direction != ECONOMIC_DIRECTION_DISCHARGE:
            return 0.0
        return max(0.0, self.battery_discharge_ac_kwh - self.grid_export_kwh)

    def self_consumption_dc_kwh(self, discharge_efficiency: float) -> float:
        """Return the same energy at the pack, given the outbound efficiency.

        A **method, not a property**, because it needs a figure this dataclass does
        not carry and must not invent. Deriving it costs one division; guessing the
        efficiency would cost correctness.
        """
        if discharge_efficiency <= 0.0:
            return 0.0
        return self.self_consumption_ac_kwh / discharge_efficiency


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


# -- the pair of plans, and what a consumer reads ---------------------------


def _direction_of(action: str) -> str:
    """Return the battery direction an action represents.

    ``safety_buy`` is a *reason* wearing an action's clothes: it is a charge, and
    comparing it against a plain charge as though the two were different actions
    is how a spurious capability gap appears.
    """
    return ECONOMIC_ACTION_CHARGE if action == ECONOMIC_ACTION_SAFETY_BUY else action


@dataclass(frozen=True, slots=True)
class EconomicOutcome:
    """Both solves, the labels derived from them, and nothing executed.

    Two plans rather than one and a downgrade. ``desired`` is the economic intent
    over every action the physics allows, including actions no actuator in this
    release can perform; ``capability`` is a separately computed plan over the
    actions that do have a primitive. Keeping them apart is what lets the optimum
    stay undistorted while execution never silently substitutes anything.

    ``relaxed`` exists only to attribute a label: it is the same solve with the
    reserve relaxed to the configured floor, and the difference tells us which
    charging exists *because* of the reserve. It is never published as a plan and
    never acted on.
    """

    desired: EconomicPlan
    capability: EconomicPlan
    relaxed: EconomicPlan | None
    #: The same solve with the terminal bound dropped to the configured floor.
    #: Instrumentation only -- never published as a plan, never acted on. It
    #: exists so the terminal condition's price is a measurement rather than an
    #: argument. See :attr:`terminal_plan_cost_eur`.
    unbounded: EconomicPlan | None
    horizon: EconomicHorizon
    reserve_above_capacity_kwh: float
    buckets: int
    bucket_kwh: float
    #: The largest AC power any single transition can express, carried from the
    #: table so a reporting layer never has to rebuild one to describe it.
    max_representable_power_kw: float
    table_ms: float
    solve_ms: float
    #: How many backward inductions this refresh actually performed. **Counted,
    #: never asserted**: three run unconditionally and the rest depend on the day,
    #: so a literal here would be right once and wrong afterwards -- which is
    #: exactly what the published ``4`` had been for two releases.
    solve_count: int = 0
    #: Per-direction peaks, and the configured limits they are measured against.
    #: beta.16 published only the larger of the two, which hid an asymmetry that
    #: reaches thirty per cent on a small-power installation.
    max_representable_charge_kw: float = 0.0
    max_representable_discharge_kw: float = 0.0
    configured_charge_kw: float = 0.0
    configured_discharge_kw: float = 0.0
    #: Which rule chose the lattice. Two installations can legitimately differ:
    #: one where alignment regressed a direction keeps the beta.16 bucket.
    bucket_rule: str = ECONOMIC_BUCKET_RULE_CONSTANT
    safety_buy_runs: tuple[int, ...] = ()
    #: The economic terms this outcome was solved under, published so a reader
    #: never has to guess which thresholds produced the plan -- and so a replay
    #: can reproduce it exactly. ``grid_charge_margin`` in particular spent a
    #: release invisible, which is why no historical decision is reproducible.
    edge_value_eur_per_kwh: float = 0.0
    edge_creditable_kwh: float = float("inf")
    battery_throughput_cost_eur_per_kwh: float = 0.0
    grid_charge_margin_eur_per_kwh: float = 0.0
    #: The **autonomy** curve, verbatim, and consumed by no solve since beta.31.
    #: Kept because "could this pack ride out the forecast with no grid at all?"
    #: is a real question -- it simply is not the question a hard bound may ask.
    autonomy: tuple[float | None, ...] = ()
    #: The **reachability** projection the solver actually obeyed, and the bounded
    #: margin added to its floor. Published so a reader can see the constraint
    #: rather than infer it from the plan it produced.
    reachability: Any = None
    uncertainty: Any = None
    #: How many leading intervals could be priced and acted in. The boundary that
    #: makes reachability honest: grid replenishment is credited inside it and
    #: never beyond it.
    actionable_interval_count: int = 0
    #: The only compulsory purchase, ``max(0, reachability_now - stored)``. Carried
    #: on the outcome because it needs the pack's *state*, which the solver does
    #: not see -- and because every published purchase is attributed against it.
    bridge_kwh_now: float | None = None
    #: The pack's outbound conversion efficiency, carried so a purchase can be
    #: attributed to a future avoided import without this module having to name an
    #: efficiency of its own.
    discharge_efficiency: float = 1.0
    #: The same horizon solved with the export permission **off**. Load bearing:
    #: it is where the survival window's refill comes from, and its cost is what
    #: makes the permission auditable.
    ungated: EconomicPlan | None = None
    #: The same horizon solved with the **beta.34 flat terminal credit**, so what
    #: the new terminal value changed is visible rather than asserted. Diagnostics
    #: only: it never reaches an execution target and never executes. ``None`` when
    #: the two rules are the same arithmetic and a second solve would be waste.
    terminal_legacy: EconomicPlan | None = None
    #: The triggered Safety extension, DC kWh. **Zero whenever no bridge exists**,
    #: which is what makes it incapable of initiating a purchase; see
    #: :func:`anti_churn_buffer_kwh`.
    anti_churn_buffer_kwh: float = 0.0
    #: The physical requirement at the head, and the head actually enforced. They
    #: differ by exactly ``anti_churn_buffer_kwh``, and every later interval is
    #: equal in both curves by construction.
    physical_reserve_head_kwh: float | None = None
    enforced_reserve_head_kwh: float | None = None
    #: The measured evidence this plan was made with, carried rather than re-read.
    #: A diagnostic that fetched it again could describe a different refresh from
    #: the decision printed beside it -- the fault the ``issued_at`` note records.
    forecast_risk: ForecastRisk | None = None
    #: Whether the idle counterfactual modelled ambient self-consumption. Decides
    #: which basis every marginal euro figure in this outcome was measured against.
    ambient_self_consumption_modelled: bool = False
    #: Per interval, the DC energy the pack should still hold to reach the refill
    #: the plan expects to use. **A permission input, never a reserve** -- it does
    #: not appear in any violation term and cannot force a purchase.
    export_floor_kwh: tuple[float, ...] = ()
    #: The same requirement **before** the capacity clamp. Published so an
    #: over-capacity demand estimate stays visible as evidence -- it is a true
    #: statement about the household -- without being readable as an export
    #: decision, which is what :attr:`export_floor_kwh` is for.
    export_floor_raw_kwh: tuple[float, ...] = ()
    #: Per interval, what the protected energy is worth to the house: the
    #: demand-weighted mean import price across the survival window, in EUR per
    #: grid AC kWh. ``None`` where no demand is spoken for.
    protect_price_eur_per_kwh: tuple[float | None, ...] = ()
    #: Per interval, whether the export price already beats that.
    export_free: tuple[bool, ...] = ()
    #: The protective demand estimate, AC kWh. Reaches the permission and the
    #: Safety-Buy extension only -- never a priced quantity.
    upper_net_demand_ac_kwh: tuple[float, ...] = ()
    survival_window_end: int = 0
    survival_window_basis: str = SURVIVAL_WINDOW_ACTIONABLE_PREFIX
    adaptation_ratio_applied: float = 1.0
    adaptation_clipped: bool = False

    @property
    def export_gate_cost_eur(self) -> float | None:
        """Return the **cash** the export permission cost this horizon.

        ``desired - ungated`` on identical inputs, measured on the metered money
        the household actually moves: ``cost_eur + switching_cost_eur +
        grid_charge_margin_eur + battery_throughput_cost_eur``. Positive means the
        permission spent cash it did not have to.

        **The basis changed in beta.34, and the reason is a measured
        contradiction.** It used to read :attr:`EconomicPlan.objective_eur`, on the
        stated grounds that only the whole objective is monotone under removing
        moves. On the live installation it published **-0.1338** and **-1.3259** --
        a permission reporting a profit. Decomposed on a reconstruction of that
        horizon: the gated plan spent **1.46 EUR more cash** and ended with
        **7.93 kWh more** in the pack, credited at 1.74 EUR by the terminal edge
        value, for a net -0.28. Both halves are true and the sum hid both.

        The monotonicity argument also does not survive contact with the code:
        ``objective_eur`` is re-derived by :func:`_walk_forward`, which evaluates
        the ambient-service predicate against ``table.energy(bucket) -
        ambient_drained_dc_kwh`` while the recursion evaluates it against
        ``table.energy(bucket)``. The two answers differ near the floor, so the
        published objective is not exactly the scalar that was minimised, and a
        subset can report a better one. Measured: 5 of 35 sampled states.

        So this figure is now one honest half of a two-part answer, and
        :attr:`export_gate_retained_kwh` is the other. Cash out, inventory in --
        stated separately, because netting them is what produced a permission that
        appeared to pay for itself.

        **It may be negative, and beta.34 states that rather than asserting
        otherwise.** beta.32 claimed non-negativity in a docstring and pinned it
        over 48 shapes; the claim is false and the sweep simply did not contain a
        counterexample. Two were found on a two-day reconstruction of the live
        horizon:

        * stored 18.0 kWh: cash **-0.67**, export withheld 4.81 kWh, and the gated
          plan ends **3.69 kWh lower** than the ungated one. It moved less money
          because it also kept less energy -- a restriction re-optimises globally,
          and where the end state is a free variable it can land anywhere.
        * stored 17.0 kWh on a today-only horizon: cash **-0.0046** with 0.29 kWh
          *more* retained -- half a cent of genuine free lunch, and the direct
          fingerprint of the ``_walk_forward`` discrepancy above.

        Neither is large and neither is hidden. The rule for reading it is stated
        in the payload beside it: **cash and inventory are two measurements, and
        one of them alone is not the cost of the permission.**
        """
        if self.ungated is None:
            return None
        if self.desired.violation_kwh != self.ungated.violation_kwh:
            # Lexicographic: with different violations the money figures are not
            # comparable, and a difference computed anyway would be a number with
            # no meaning. ``None`` says so.
            return None
        return _cash_eur(self.desired) - _cash_eur(self.ungated)

    @property
    def export_gate_withheld_kwh(self) -> float | None:
        """Return the meter export the permission declined, in kWh.

        The least ambiguous statement the permission can make about itself: this
        many kilowatt-hours would have crossed the meter and did not.
        """
        if self.ungated is None:
            return None
        return max(
            0.0,
            self.ungated.planned_grid_export_kwh - self.desired.planned_grid_export_kwh,
        )

    @property
    def export_gate_retained_kwh(self) -> float | None:
        """Return the DC energy still in the pack because of the permission.

        The other half of :attr:`export_gate_cost_eur`. A reader comparing the two
        can see the whole trade at once: cash spent against inventory kept.
        """
        if self.ungated is None:
            return None
        return self.desired.end_energy_dc_kwh - self.ungated.end_energy_dc_kwh

    #: The same problem solved under beta.30's economics, for comparison only.
    #: ``None`` unless Shadow asked for it. **Temporary**, and flagged as such in
    #: the payload: it doubles the solve to publish something no decision reads.
    legacy: EconomicPlan | None = None
    #: Per charge run, the AC energy bought because the household will otherwise
    #: import it later at a dearer price. Keyed by start index.
    #:
    #: **A third category, and the three are disjoint by construction.** Safety is
    #: what physical reachability compels and is price-blind; coverage is the same
    #: energy the household was going to buy, bought at a better hour; economic is
    #: a discretionary trade and answers to the user's own thresholds. Each
    #: kilowatt-hour is attributed to exactly one, in that order of precedence.
    coverage_buy_attribution: dict[int, float] = field(default_factory=dict)
    #: The runs coverage is materially responsible for, above one bucket.
    coverage_buy_runs: tuple[int, ...] = ()
    #: What promoting the coverage plan saved the household, in cash including the
    #: inventory each plan ends with. Zero when discretion already bought the
    #: energy, which is the ordinary case.
    coverage_saving_eur: float = 0.0
    #: What the **discretionary** plan would have bought, in AC kWh, whether or not
    #: coverage was promoted.
    #:
    #: Published so the coverage attribution is auditable from outside: coverage is
    #: a difference against this plan, and without the figure the claim "coverage
    #: never takes credit for energy discretion would have bought anyway" is a
    #: property only ``build_outcome`` could check. With it, the bound is
    #: arithmetic a reader can do. Diagnostics only -- nothing reads it to decide.
    coverage_baseline_charge_ac_kwh: float = 0.0
    #: Per charge run, ``(safety_buy_kwh, economic_buy_kwh)``, keyed by start
    #: index. Diagnostics only: nothing in :func:`solve` reads it, and it is
    #: derived from a solve that already happened rather than a new one.
    safety_buy_attribution: dict[int, tuple[float, float]] = field(default_factory=dict)

    # -- what the entity reads --------------------------------------------

    @property
    def available(self) -> bool:
        """Return whether a plan could be built at all."""
        return self.desired.available

    @property
    def unavailable_reason(self) -> str | None:
        """Return why not, or ``None``."""
        return self.desired.unavailable_reason

    @property
    def action(self) -> str:
        """Return the economically desired action, ``safety_buy`` where it applies."""
        run = self.desired.published_run
        if run is None:
            return ECONOMIC_ACTION_HOLD
        if run.start_index in self.safety_buy_runs:
            return ECONOMIC_ACTION_SAFETY_BUY
        return run.action

    @property
    def current_action(self) -> str:
        """Return what is happening in **this** interval, or ``idle``.

        The present tense of :attr:`action`, and the difference is that this one
        refuses to reach forward. :attr:`action` reads
        :attr:`EconomicPlan.published_run`, which falls through to a run that may
        be a day and a half away; on 2026-08-29 at 14:00 the live installation
        published ``export`` for a sale planned at 20:30 **tomorrow**.

        ``idle`` rather than ``hold`` when no run is in progress: ``hold`` claims
        the optimiser weighed the prices and chose to do nothing, which is a
        different and stronger statement than "this interval has no run in it".
        """
        run = self.desired.current_run
        if run is None:
            return ECONOMIC_ACTION_IDLE
        if run.start_index in self.safety_buy_runs:
            return ECONOMIC_ACTION_SAFETY_BUY
        return run.action

    @property
    def upcoming_action(self) -> str:
        """Return the action of the next run that has not started, or ``idle``."""
        run = self.desired.upcoming_run
        if run is None:
            return ECONOMIC_ACTION_IDLE
        if run.start_index in self.safety_buy_runs:
            return ECONOMIC_ACTION_SAFETY_BUY
        return run.action

    @property
    def capability_action(self) -> str:
        """Return the action selected using only implemented actuators.

        **Before** the global execution barrier, and that is the whole contract:
        it is not a claim that anything was or could be executed in this release,
        only that the actuators which exist could have produced it.
        """
        run = self.capability.published_run
        if run is None:
            return ECONOMIC_ACTION_HOLD
        if run.start_index in self.safety_buy_runs:
            return ECONOMIC_ACTION_SAFETY_BUY
        return run.action

    @property
    def capability_gap_reason(self) -> str:
        """Return why the two differ, for diagnostics rather than the entity.

        Compared on the underlying *direction*, with ``safety_buy`` normalised
        back to the charge it is. Otherwise a desired charge attributed to the
        reserve and a capability charge that was not would read as a capability
        gap, when both plans are doing the same thing for the same reason.
        """
        desired = _direction_of(self.action)
        capability = _direction_of(self.capability_action)
        if desired == capability:
            return ECONOMIC_GAP_NONE
        if desired in (ECONOMIC_ACTION_EXPORT, ECONOMIC_ACTION_CURTAIL):
            return ECONOMIC_GAP_NO_PRIMITIVE
        return ECONOMIC_GAP_FORECAST_INFEASIBLE

    @property
    def reason(self) -> str:
        """Return why the optimizer wants what it wants.

        A bounded vocabulary, read off the plan rather than declared. Reserve
        recovery outranks everything because it is the only reason that is not
        economic, and a user seeing it needs to know the figure beside it was not
        chosen for profit.
        """
        run = self.desired.published_run
        if run is None:
            return ECONOMIC_REASON_NO_ACTION
        if self.desired.violation_kwh > 0.0:
            return ECONOMIC_REASON_RESERVE_RECOVERY
        if run.start_index in self.safety_buy_runs:
            return ECONOMIC_REASON_SAFETY_BUY
        if run.action == ECONOMIC_ACTION_CURTAIL:
            return ECONOMIC_REASON_NEGATIVE_EXPORT
        if run.action == ECONOMIC_ACTION_CHARGE:
            return ECONOMIC_REASON_CHEAP_WINDOW
        if self._makes_headroom(run):
            return ECONOMIC_REASON_MAKE_HEADROOM
        return ECONOMIC_REASON_EXPENSIVE_WINDOW

    def _makes_headroom(self, run: EconomicRun) -> bool:
        """Return whether this discharge is followed by free replenishment.

        "Free" means charged with no grid import at all -- production the house
        could not use. A sale followed by that is a sale that created room for the
        sun, which is a different thing from a sale taken purely on price, and the
        distinction is worth naming for a user staring at a summer evening.
        """
        after = [
            entry
            for entry in self.desired.intervals
            if entry.index > run.end_index
            and entry.battery_charge_ac_kwh > 0.0
            and entry.grid_import_kwh <= 1e-9
        ]
        return sum(entry.battery_charge_ac_kwh for entry in after) > self.bucket_kwh

    @property
    def price_eur_kwh(self) -> float | None:
        """Return the price of the published action, on its own side.

        Import for a charge, export for an export, and for a load-serving
        discharge the import price it avoids -- which is the price that makes
        load shifting worth anything at all.
        """
        run = self.desired.published_run
        if run is None:
            return None
        first = next(
            (
                entry
                for entry in self.desired.intervals
                if entry.index == run.start_index
            ),
            None,
        )
        if first is None:  # pragma: no cover - runs come from these intervals
            return None
        if run.action == ECONOMIC_ACTION_EXPORT:
            return first.export_price_eur_kwh
        return first.import_price_eur_kwh

    @property
    def economic_value_forgone_eur(self) -> float:
        """Return what the missing primitives cost.

        The desired plan's advantage over the capability plan. Zero when every
        action the optimizer wants has an actuator, and the number that justifies
        building one when it does not.
        """
        return self.desired.expected_net_value_eur - (
            self.capability.expected_net_value_eur
        )

    @property
    def reserve_protection_cost_eur(self) -> float:
        """Return what protecting the reserve costs.

        The difference between the lexicographic optimum and the same solve with
        the reserve relaxed to the configured floor. Published prominently because
        it is the figure that would expose a reserve being defended at an absurd
        price, and a lexicographic order needs that visible rather than argued.
        """
        if self.relaxed is None:
            return 0.0
        return self.desired.cost_eur - self.relaxed.cost_eur

    @property
    def terminal_plan_cost_eur(self) -> float | None:
        """Return the **whole-horizon** cost of ending at the hold endpoint.

        The difference between the plan and the same solve with the terminal bound
        dropped to the configured floor. Positive means the bound made the plan
        more expensive.

        **This is not realised money, and beta.16 published it as though it
        were.** The name says ``plan`` because that is its scope: a plan is
        rebuilt every quarter-hour and only its *first* interval is ever
        executed, so a difference concentrated in the tail is discarded before it
        can happen. Measured against a rolling re-solve -- re-plan each quarter,
        execute one interval, roll the state through the same physics -- the
        realised difference between this bound and every alternative was
        0.03-0.10 EUR per day, while this figure read 1.4-5.1 EUR. It overstated
        by roughly fortyfold, and it was read as a reason to redesign the bound.

        Kept, because it is the right measure of *how tightly the bound binds*.
        Read it beside :attr:`terminal_first_run_changed`, which is the part a
        reader can act on.
        """
        if self.unbounded is None or not self.unbounded.available:
            return None
        return self.desired.cost_eur - self.unbounded.cost_eur

    @property
    def terminal_plan_import_kwh(self) -> float | None:
        """Return the whole-horizon extra grid import the bound is responsible for.

        Same scope and the same caveat as :attr:`terminal_plan_cost_eur`. The
        kilowatt-hours are what make the bound's signature recognisable in a
        download: a maximum-power purchase in the final quarters.
        """
        if self.unbounded is None or not self.unbounded.available:
            return None
        return (
            self.desired.planned_grid_import_kwh
            - self.unbounded.planned_grid_import_kwh
        )

    @property
    def terminal_first_run_changed(self) -> bool | None:
        """Return whether the terminal bound altered the run about to happen.

        **The only part of the terminal condition a reader can act on**, and the
        figure beta.16 should have led with. Everything else the bound does lies
        further out than the next refresh, and is replaced by it.

        Compared on identity and quantity rather than on the whole plan: the
        action, the interval it starts in, and the first interval's battery
        movement. A tail that differs is expected and uninteresting; a *first
        run* that differs means the bound is shaping something that will actually
        be executed, which on measurement happens only when the horizon is short
        -- late in the day with tomorrow's prices still unpublished.
        """
        if self.unbounded is None or not self.unbounded.available:
            # No comparison was performed, so there is no answer. A ``False``
            # here would claim the bound left the next run alone, when in fact
            # there is no bound to leave anything alone.
            return None
        if not self.desired.available or not self.desired.intervals:
            return False
        if not self.unbounded.intervals:
            return True
        bounded, free = self.desired.intervals[0], self.unbounded.intervals[0]
        if bounded.action != free.action:
            return True
        moved = bounded.battery_charge_ac_kwh - bounded.battery_discharge_ac_kwh
        otherwise = free.battery_charge_ac_kwh - free.battery_discharge_ac_kwh
        # One state-space bucket: below that the two plans are the same move as
        # far as the lattice can tell, so calling them different would be noise.
        return abs(moved - otherwise) > ECONOMIC_BUCKET_KWH

    @property
    def terminal_near_field_cost_eur(self) -> float | None:
        """Return what the bound costs over the intervals that will be executed.

        The first hour, because a refresh is a quarter and four of them is a
        generous view of "about to happen". Bounded above by
        :attr:`terminal_plan_cost_eur` and normally a small fraction of it -- and
        when the two are close, the bound is binding *now* rather than at the far
        end, which is the case worth investigating.
        """
        if self.unbounded is None or not self.unbounded.available:
            return None
        near = 4
        bounded = sum(e.cost_eur for e in self.desired.intervals[:near])
        free = sum(e.cost_eur for e in self.unbounded.intervals[:near])
        return bounded - free

    @property
    def safety_buy_ac_kwh(self) -> float:
        """Return the charging that exists because of the reserve."""
        return sum(
            run.battery_charge_ac_kwh
            for run in self.desired.runs
            if run.start_index in self.safety_buy_runs
        )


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


@dataclass(frozen=True, slots=True)
class RetentionGate:
    """Whether keeping one more free kWh beats selling it. **beta.40.**

    **The economic half of the beta.40 envelope, and deliberately the whole of
    Stage A's share of it.** The product goal is to stop exporting production the
    household would rather keep -- but "would rather keep" is a comparison against
    the tariff, not a preference, and on an interval where selling genuinely pays
    more than storing, selling is the right answer and this gate says so.

    The comparison, per interval:

        keep beats sell   <=>   eta_charge * eta_discharge * V  >  export_price

    ``V`` is the optimiser's **own dual** -- the gradient of its cost-to-go table
    across one bucket, which is exactly "what is one more stored kWh worth to this
    plan". Nothing is invented and no second model is introduced: it is the figure
    the Economic Value sensor already publishes as
    ``stored_energy_marginal_value_eur_kwh``, and it arrives as ``None`` with a
    reason rather than a zero when the lattice cannot answer -- which becomes a
    published refusal instead of a silent grant.

    **It answers whether, never how much, and that boundary is the design.** How
    much free production the plant can actually take is a question about inverter
    power and pack headroom, and this module is forbidden to hold either: every
    physical bound in this integration comes out of one clamp, because a second
    copy is a second thing to keep in step and the first time the two disagreed it
    would be the copy that got believed. Stage B already applies both bounds to
    every charge it commands, so the magnitude needs no term here at all -- which
    is why the published row carries a verdict and not a kilowatt-hour.

    **The one approximation, stated rather than hidden.** ``V`` is read from the
    *head* layer of the solve -- the worth of standing at this energy with the
    whole horizon ahead -- so it is a single number applied to every row of the
    schedule, while the export price it is compared against is per-interval and is
    where the variation actually is. Stage A republishes every quarter and Stage B
    freezes a row one refresh before it opens, so the row that ever executes is at
    most one refresh stale -- the same staleness its objective already carries. A
    per-interval dual would mean retaining every layer of the value table, and the
    recursion discards them by design.
    """

    #: The optimiser's marginal worth of one stored kWh **at the pack's current
    #: level**, EUR/kWh, or ``None`` when the lattice cannot define it. ``None``
    #: refuses; it never grants.
    marginal_value_eur_kwh: float | None
    #: Round-trip efficiency, applied once to the value side. A stored kWh comes
    #: back smaller, and pretending otherwise would over-authorise every interval.
    round_trip_efficiency: float
    #: The same marginal value at **every** level of the lattice, head layer, or
    #: empty when there is no curve. beta.40 corrective: the verdict above is a
    #: statement about one level, and a row may move the pack several levels.
    marginal_curve_eur_kwh: tuple[float | None, ...] = ()
    #: Where the pack stands on that lattice now.
    current_bucket: int = 0
    #: One lattice step, DC. Zero disables the ceiling, which then reads ``None``
    #: -- unbounded, on the same terms as every other absent figure here.
    bucket_dc_kwh: float = 0.0

    def retain_until_dc_kwh(self, export_price: float | None) -> float | None:
        """Return the stored energy above which keeping stops paying, DC.

        **The bound the boolean verdict was missing, and the audit that found it.**
        :meth:`verdict` compares the dual *at the level the pack stands at now*.
        One quarter at full charge power moves the pack several lattice steps, and
        the dual falls as the pack fills -- so the first kilowatt-hour of a row can
        clear the tariff comfortably while a later one in the *same* row does not.

        Measured on the production horizon shapes: in five of seven, states exist
        where the verdict grants at the opening level and the same row reaches a
        level whose own comparison is negative -- worst case 2.108 kWh DC retained
        past the crossing at -0.171 EUR/kWh, which is 0.36 EUR on one row and
        larger than the gain the release was built to capture. A verdict without
        this ceiling is economic authority the plan never granted.

        **The first crossing, and nothing cleverer.** The curve is *not* concave:
        swept across the seven shapes it rises again in places, so the set of
        levels that pass is not an interval and there is no highest-passing level
        to aim at. Walking up to the first failure is the only bound that cannot
        over-retain, and stopping early on a curve that later recovers costs a
        forgone gain rather than an unwanted loss -- the conservative direction.

        ``None`` means unbounded, never zero, on the same terms as every other
        absent figure in this contract: no curve, or no lattice, is not a
        prohibition on filling the pack.
        """
        if not self.marginal_curve_eur_kwh or self.bucket_dc_kwh <= 0.0:
            return None
        if export_price is None:
            return None
        # The last step whose own worth clears the tariff. ``current_bucket`` is
        # the step the verdict already answered for, so the walk starts above it.
        last = self.current_bucket
        for bucket in range(self.current_bucket + 1, len(self.marginal_curve_eur_kwh)):
            value = self.marginal_curve_eur_kwh[bucket]
            if value is None or self.round_trip_efficiency * value <= export_price:
                break
            last = bucket
        # The energy at the top of that step: a step from ``last`` to ``last + 1``
        # is worth taking, so the level it lands on is the level to stop at.
        #
        # **Unclamped by the pack, deliberately, and clamped by the caller.**
        # The lattice is sized ``ceil(ceiling / bucket)``, so its top level
        # over-represents the battery by up to one bucket, and a curve that still
        # pays at its last step lands there: the reference installation published
        # ``21.61`` for a 21.6 kWh pack. That is a real defect in a published
        # authorisation bound -- and the fix does not belong here. This gate holds
        # prices, a value curve and the lattice pitch, and nothing physical, so
        # that the pack ceiling has exactly one home; beta.40's neutrality suite
        # pins this field list against precisely the temptation to add one, by
        # name. :func:`quarter_schedule_for` applies the ceiling as the row is
        # published, and Stage B has always taken ``min(until, ceiling)`` before
        # commanding anything, so no dispatch was ever endangered by it.
        return (last + 1) * self.bucket_dc_kwh

    def verdict(self, export_price: float | None) -> tuple[bool, str]:
        """Return whether this interval may keep free production, and why."""
        if export_price is None:
            return False, RETENTION_GATE_NO_PRICE
        value = self.marginal_value_eur_kwh
        if value is None:
            return False, RETENTION_GATE_VALUE_UNDEFINED
        if self.round_trip_efficiency * value <= export_price:
            # The tariff's own answer: this kWh is worth more sold than kept.
            return False, RETENTION_GATE_EXPORT_SUPERIOR
        return True, RETENTION_GATE_AUTHORISED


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


def objective_boundary_for(action: str) -> str | None:
    """Return which meter face :attr:`EconomicRun.energy_kwh` is measured at. beta.53.

    **The label that figure was published without, and it is the most misreadable
    number this integration puts on an entity.** ``energy_kwh`` switches boundary
    with the action -- battery terminals for a purchase or a discharge, the grid
    meter for a sale -- and its own docstring says reporting one number for all four
    would be wrong for three of them. It was then published unlabelled, leaving a
    dashboard to infer which face it was looking at.

    ``None`` for a curtailment, which declines production and is measured at neither
    face, and for any action whose energy falls through to zero. Absent is the honest
    answer there: a boundary for a figure that is zero by fallback would be a claim
    about a quantity nobody reported.

    **Not an AC/DC flag.** Every objective published anywhere in this integration is
    AC. See :data:`const.OBJECTIVE_BOUNDARY_RULE`, and mirror this function against
    ``energy_kwh`` rather than against an intent -- they must agree by construction,
    because they describe one number.
    """
    if action in (
        ECONOMIC_ACTION_CHARGE,
        ECONOMIC_ACTION_SAFETY_BUY,
        ECONOMIC_ACTION_DISCHARGE,
    ):
        return CAMPAIGN_BOUNDARY_BATTERY
    if action == ECONOMIC_ACTION_EXPORT:
        return CAMPAIGN_BOUNDARY_METER
    return None


def quarter_schedule_for(
    intervals: tuple[EconomicInterval, ...],
    *,
    start_index: int,
    end_index: int,
    intent: str,
    moment: Any,
    retention: RetentionGate | None = None,
    #: The pack's own ceiling, DC. **beta.56.** Supplied by the layer that owns
    #: every physical bound, and used for one thing: keeping the published
    #: retention level inside the battery. ``None`` leaves it exactly as beta.55
    #: published it rather than inventing a limit.
    ceiling_dc_kwh: float | None = None,
) -> list[dict[str, Any]]:
    """Return the per-quarter execution rows for one run. **No new solve.**

    Every figure is read off a row the optimizer already produced. This exists
    because the run-level publication is too coarse to execute against: a run's
    ``desired_grid_kw`` is its *first* interval's rate, and a multi-quarter run
    executed against that rate follows the wrong target from its second quarter on.

    Three grid quantities, and they are not interchangeable:

    * ``grid_authorised_kwh`` -- :attr:`marginal_grid_import_kwh`, the import the
      charge *causes*. A **ceiling** on how much of the battery target may be
      bought, never an amount to consume.
    * ``grid_export_target_kwh`` -- :attr:`grid_export_kwh`, the **actual** meter
      export. The **objective** for an export, and the same quantity the run-level
      ``grid_target_kwh`` is summed from, so the quarter rows and the run agree.
    * ``grid_export_caused_kwh`` -- :attr:`marginal_grid_export_kwh`, attribution
      and diagnostics only. Using it as the objective would under-export by exactly
      the production the site was exporting anyway.

    **A verdict since beta.40, and deliberately not a fourth quantity.**
    ``retention_authorised`` says whether the tariff prefers *keeping* one more
    free kWh this interval to selling it -- ``eta_rt * marginal_value >
    export_price``, read off the optimiser's own dual. It authorises the
    controller to raise the battery up to the **measured** production surplus and
    no further, so it can never cause grid import.

    How much the plant can physically take is not answered here and must not be:
    inverter power and pack headroom are bounds this module is forbidden to hold,
    because every physical limit in this integration comes out of one clamp.
    ``retention == None`` publishes the pre-beta.40 shape exactly, which is what
    makes a release that adds this provably move no decision on a plan without it.
    """
    rows: list[dict[str, Any]] = []
    for entry in intervals:
        if entry.index < start_index or entry.index > end_index:
            continue
        start = moment(entry.index)
        end = moment(entry.index + 1)
        if start is None or end is None:
            continue
        # **Read the interval, not the intent.** Through beta.31 this asked the
        # *intent* which battery figure to use, so a ``serve_load`` row resolved to
        # ``battery_charge_ac_kwh`` -- which is 0.0 on a discharging interval. Every
        # quarter of every load-serving run was therefore stamped ``no_objective``,
        # a false diagnostic on exactly the rows a reader most wants to understand.
        #
        # An interval moves the battery in one direction only, so the sum is a read
        # rather than a mix: whichever term is non-zero is the movement.
        battery_kwh = entry.battery_charge_ac_kwh + entry.battery_discharge_ac_kwh
        # **Whether this row is physically deliverable, decided here.**
        #
        # The objective is the battery figure for a charge and the actual meter
        # export for an export -- the contract's asymmetry. Below the actuator's
        # resolution there is no command that realises it: the Dispatch power helper
        # quantises to 0.1 kW, so the smallest non-zero energy a quarter can deliver
        # is 0.025 kWh. beta.29 published export rows of 0.01 and 0.02 kWh, which the
        # actuator can only answer with 0.025 -- a 150 % overshoot -- or with nothing.
        #
        # Decided in Stage A because "is this run worth forming" is an economic
        # question, and because the row must stay **visible** either way: the
        # economics are still true, and a reader has to be able to see what was
        # planned and why it was not armed. Stage B carries its own backstop.
        objective_kwh = (
            entry.grid_export_kwh
            if intent == EXECUTION_INTENT_NET_EXPORT
            else battery_kwh
        )
        not_executable: str | None = None
        if intent not in EXECUTION_INTENT_ACTIONS:
            # **No actuator exists for this intent**, so no magnitude makes the row
            # armable. ``serve_load`` runs are published like every other run --
            # they carry the campaign identity across the gap between two exports --
            # and through beta.32 their rows reported ``not_executable: null``,
            # which this contract reads as "Stage B may arm this". It never could.
            not_executable = QUARTER_NOT_EXECUTABLE_INTENT
        elif objective_kwh <= 0.0:
            not_executable = QUARTER_NOT_EXECUTABLE_NO_OBJECTIVE
        elif objective_kwh < MIN_EXECUTABLE_QUARTER_KWH:
            not_executable = QUARTER_NOT_EXECUTABLE_SUB_RESOLUTION
        elif (
            intent == EXECUTION_INTENT_NET_EXPORT
            and objective_kwh < MIN_CONTROLLABLE_QUARTER_KWH
        ):
            # **Representable, and still not steerable. beta.43.**
            #
            # The rule above asks whether the actuator can *say* the number. This
            # one asks whether the loop can *hold* it, and the two differ by the
            # deadband -- 0.2 kW, twice the resolution step, and the band the
            # controller deliberately does not correct inside. Over a quarter that
            # is 0.05 kWh of meter movement nothing answers, on top of the 0.025 kWh
            # it cannot express.
            #
            # The live 2026-09-05 row is the case: a 0.04 kWh meter objective,
            # 0.16 kW average. Its whole incremental export revenue was 0.0083 EUR
            # against 0.010 EUR of deadband exposure, while the 0.21 kWh of avoided
            # import beside it -- the great majority of the row's published value --
            # needed no dispatch at all. Arming it risked the part that works to
            # chase the part that cannot be measured.
            #
            # **Export only, and that asymmetry is the point.** A charge objective
            # is battery-side and its rows are usually continuations inside one arm,
            # so a per-row test there would cost an extra cycle nothing, forfeit
            # authorised PV absorption -- 62 % of the live charge campaign's energy
            # -- and change what ``retention_authorised`` means. The charge-side
            # question is a campaign-level one and is deliberately left alone here.
            #
            # Not armed is not failed: self-consumption continues, the pack keeps
            # the energy for a window that can actually be steered, and the row
            # stays published with its economics and its reason intact.
            not_executable = QUARTER_NOT_EXECUTABLE_BELOW_CONTROLLABLE
        # **The economic verdict, and nothing physical.** A refusal publishes
        # ``False``, which is what a pre-beta.40 row reads back as, so Stage B's
        # free-production branch cannot fire on it. The verdict is frozen onto
        # the row with everything else, so once a row opens no later publication
        # can re-decide it.
        retention_ok = False
        retention_gate: str | None = None
        retention_until: float | None = None
        if retention is not None:
            if intent != EXECUTION_INTENT_GRID_CHARGE or not_executable is not None:
                retention_gate = RETENTION_GATE_NOT_A_CHARGE
            else:
                retention_ok, retention_gate = retention.verdict(
                    entry.export_price_eur_kwh
                )
                if retention_ok:
                    retention_until = retention.retain_until_dc_kwh(
                        entry.export_price_eur_kwh
                    )
                    # **Brought back inside the hardware, here rather than in the
                    # gate. beta.56.** The lattice is sized
                    # ``ceil(ceiling / bucket)``, so its top level sits up to one
                    # bucket above the pack and a curve that pays all the way up
                    # lands there -- 21.61 kWh published for a 21.6 kWh battery on
                    # the reference installation. A bound nobody can reach is not a
                    # bound, and this is the layer that may hold the ceiling: the
                    # gate may not, so that a physical limit has one home.
                    if retention_until is not None and ceiling_dc_kwh is not None:
                        retention_until = min(retention_until, ceiling_dc_kwh)
        row: dict[str, Any] = {
            "start": start.isoformat(),
            "end": end.isoformat(),
            "not_executable": not_executable,
            "battery_kwh": _round_kwh(battery_kwh),
            "grid_authorised_kwh": _round_kwh(max(0.0, entry.marginal_grid_import_kwh)),
            "grid_export_target_kwh": _round_kwh(entry.grid_export_kwh),
            "grid_export_caused_kwh": _round_kwh(
                max(0.0, entry.marginal_grid_export_kwh)
            ),
            "desired_grid_kw": _round_kw(
                (entry.grid_import_kwh - entry.grid_export_kwh) / INTERVAL_HOURS
            ),
        }
        # **Omitted entirely without an envelope, not published as zero.** A caller
        # that supplies no envelope gets the pre-beta.40 row shape byte for byte,
        # which is what lets the whole beta.39 test surface keep asserting on these
        # rows unchanged -- and absent is already the value ``_quarter_rows`` reads
        # as "objective only".
        if retention_gate is not None:
            row["retention_authorised"] = retention_ok
            row["retention_gate"] = retention_gate
            row["retention_until_dc_kwh"] = _round_kwh(retention_until)
        rows.append(row)
    return rows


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


# -- reporting ---------------------------------------------------------------


ECONOMIC_BASIS: str = (
    "the least-cost way through the prices, load and production that are "
    "actually known, subject to the Phase-7 reserve. beta.25 executes the "
    "buying half of this plan and refuses the rest: export and photovoltaic "
    "curtailment have no actuator at all -- they are modelled so the strategy "
    "can be validated before anything is allowed to act on it"
)

#: What the terminal floor is measured against. Named rather than inlined,
#: because the evidence layer and the diagnostics payload must agree on it.
#:
#: Until beta.18 this read ``hold_trajectory_end_on_bucket_grid``: the floor was
#: the idle-with-absorption endpoint, reproduced on the solver's grid. beta.18
#: removed that rule, and the value has to move with it -- a basis string naming a
#: trajectory the floor no longer follows would be a false statement about a
#: published number, which is worse than no basis string at all.
TERMINAL_BASIS: str = "configured_floor_on_bucket_grid"

#: **Scoped to this module, since beta.33.** It read "no service call reaches the
#: inverter", which was true of the whole integration when it was written and false
#: from beta.24 on -- and it is published in diagnostics, so a user auditing safety
#: read it as a live guarantee. What is still true, and is what the field is for,
#: is that Stage A itself actuates nothing: the plan beside it describes what an
#: actuator could achieve, never what was done.
ECONOMIC_DECIDES_NOTHING: str = (
    "Phase 8 calculates a plan. It never executes one: this module calls no "
    "service and names no helper, and the capability plan beside the desired one "
    "describes what implemented actuators could achieve rather than what was "
    "done. What is actually sent, and what is standing in the way, is reported "
    "by the control section and by execution_blocked_reason"
)


def classify_purchase(
    run: EconomicRun,
    *,
    bridge_kwh_now: float | None,
    uncertainty_dc_kwh: float | None,
    edge_value_eur_per_kwh: float,
    survives_to_edge_kwh: float,
    attribution: tuple[float, float] | None = None,
    future_spread_eur_kwh: float | None = None,
    future_spread_price_eur_kwh: float | None = None,
    anti_churn_buffer_kwh: float = 0.0,
) -> dict[str, Any]:
    """Return why this charge run exists, and how much of it was unavoidable.

    **Derived, never asserted.** The rule is the split between energy the physics
    compelled and energy an economic gate let through:

    * the compulsory share is what the **reserve-relaxed counterfactual declines
      to buy** over the same intervals -- the same solve, the same prices, with the
      reserve relaxed to the hard floor. That is a statement about *why* the
      energy is there, which no price threshold could make.
    * whatever the run buys beyond it is discretionary, and had to clear the trade
      gain, the grid-charge margin and the throughput cost to be here.

    **``bridge_kwh_now`` is supporting evidence, not the measure**, and an earlier
    draft of this function used it as the measure and was wrong. The requirement is
    a curve that usually peaks *ahead* of the head, so a head deficit of zero is
    entirely compatible with compulsory purchasing: on a winter shape the head
    asked 9.59 kWh while the curve peaked at 10.855 four quarters later, and a pack
    at 10.80 had a zero head bridge and 0.56 kWh it could not decline. Reporting
    that as discretionary would have been the mirror of the fault this release
    exists to fix -- and it is the reason the counterfactual, not the head figure,
    decides.

    The discretionary half is then attributed by **where its value comes from**,
    and the test is a known future spread rather than a run that pays for itself:

    * ``economic_arbitrage`` -- a *concrete* future interval, inside the priced
      horizon, whose import price beats this purchase by more than the outbound
      conversion costs. Buying at 0.10 to displace a 0.38 import tonight is
      arbitrage, and an earlier draft of this function said it was not: it asked
      whether the *charging window itself* showed a net saving, which for a charge
      run measured against its own idle counterfactual is essentially never true.
      That made the label unreachable and pushed every discretionary purchase into
      the strategic bucket.
    * ``strategic_future_self_use`` -- the energy is worth holding on general
      grounds, but no specific window in the horizon can be pointed at. Its payoff
      is the terminal value, which is a replacement cost rather than a spread.

    The distinction is worth keeping precisely because one of them is auditable
    against a price a reader can look up and the other is not.

    **beta.32 splits the compulsory share in two, because "can it force a
    purchase?" was one question standing in for two.** Physical reachability can
    *initiate* a Safety Buy; the anti-churn extension cannot, but while it sits in
    the enforced head the solver must buy it, and it is released for household use
    the moment the buy lands. Folding it into either neighbour would misdescribe
    it -- as physics it is not, and as ordinary discretionary energy it was not
    optional. So it is published as its own third category.

    The physical requirement gets first claim on the compelled energy, deliberately:
    attributing genuine physical need to the buffer would make the physical
    requirement look smaller than it is, which is the wrong direction to be wrong
    in. The buffer only claims compelled energy the head deficit does not explain,
    and never more than the buffer itself.

    A figure that cannot be derived honestly is published as ``None``. That is the
    whole difference from ``safety_buy``, which always had an answer because the
    answer was a label.
    """
    energy = max(0.0, run.energy_kwh)
    if run.direction != ECONOMIC_DIRECTION_CHARGE:
        return {
            "classification": BUY_REASON_UNKNOWN,
            "bridge_kwh_now": None,
            "economic_extra_kwh": None,
        }

    if bridge_kwh_now is None:
        return {
            "classification": BUY_REASON_UNKNOWN,
            "bridge_kwh_now": None,
            "economic_extra_kwh": None,
            "why_now": "reachability was not computed for this refresh",
        }

    if attribution is not None:
        compelled = min(energy, max(0.0, attribution[0]))
    else:
        compelled = min(energy, max(0.0, bridge_kwh_now))
    discretionary = max(0.0, energy - compelled)
    # Physics first, then the extension, then nothing: the three shares sum to the
    # compelled energy exactly, and the buffer can never exceed itself.
    beyond_head = max(0.0, compelled - min(compelled, max(0.0, bridge_kwh_now)))
    anti_churn = min(beyond_head, max(0.0, anti_churn_buffer_kwh))
    safety_bridge = max(0.0, compelled - anti_churn)
    pays_for_itself = run.marginal_cost_eur < 0.0
    # A concrete spread beats a general claim: it names an interval and a price.
    has_spread = future_spread_eur_kwh is not None and future_spread_eur_kwh > 0.0

    if compelled > 0.0 and discretionary > 0.0:
        label = BUY_REASON_MIXED
    elif compelled > 0.0:
        # The margin is part of the floor the bridge was measured against, so a
        # bridge that exists only because of it is named for it.
        label = (
            BUY_REASON_UNCERTAINTY
            if uncertainty_dc_kwh is not None and compelled <= uncertainty_dc_kwh
            else BUY_REASON_REACHABILITY
        )
    elif has_spread:
        label = BUY_REASON_ARBITRAGE
    elif edge_value_eur_per_kwh > 0.0 and survives_to_edge_kwh > 0.0:
        label = BUY_REASON_FUTURE_SELF_USE
    else:
        label = BUY_REASON_UNKNOWN

    return {
        "classification": label,
        "bridge_kwh_now": _round_kwh(bridge_kwh_now),
        "compulsory_basis": (
            "reserve_relaxed_counterfactual"
            if attribution is not None
            else "head_bridge"
        ),
        "compulsory_kwh": _round_kwh(compelled),
        # The three-way split. ``safety_bridge_kwh + safety_anti_churn_buffer_kwh``
        # is ``compulsory_kwh`` exactly, and ``economic_buy_kwh`` is the same figure
        # as ``economic_extra_kwh`` under its attribution name -- both published,
        # because the older name is what existing readers look for.
        "safety_bridge_kwh": _round_kwh(safety_bridge),
        "safety_anti_churn_buffer_kwh": _round_kwh(anti_churn),
        "economic_buy_kwh": _round_kwh(discretionary),
        "can_initiate_grid_purchase": {
            "safety_bridge_kwh": True,
            # The whole point of the category: no bridge, no bump.
            "safety_anti_churn_buffer_kwh": False,
            "economic_buy_kwh": False,
        },
        "can_increase_triggered_grid_purchase": {
            "safety_bridge_kwh": True,
            "safety_anti_churn_buffer_kwh": True,
            "economic_buy_kwh": False,
        },
        "anti_churn_released_after_buy": anti_churn > 0.0,
        "economic_extra_kwh": _round_kwh(discretionary),
        "why_now": (
            "the pack cannot stay above its floor without this energy"
            if compelled > 0.0
            else "no energy was compulsory; this run cleared the economic gates"
        ),
        "why_not_earlier": (
            "the requirement binds ahead of this interval, not at it"
            if compelled > 0.0 and not (bridge_kwh_now or 0.0) > 0.0
            else None
        ),
        "why_this_much": (
            f"{_round_kwh(compelled)} kWh compelled by reachability, "
            f"{_round_kwh(discretionary)} kWh discretionary"
        ),
        "why_not_wait": (
            "waiting would cross the floor"
            if compelled >= energy and compelled > 0.0
            else (
                "a later interval in this horizon imports at "
                f"{_round_eur(future_spread_price_eur_kwh)} EUR/kWh, which this "
                "purchase displaces"
                if has_spread
                else "the energy is worth more held than the cost of buying it"
            )
        ),
        "marginal_cost_eur": _round_eur(run.marginal_cost_eur),
        "pays_for_itself_in_horizon": pays_for_itself,
        # The spread the label rests on, and the price it was measured against, so
        # a reader can check the attribution against a figure they can look up.
        "future_spread_eur_kwh": (
            None if future_spread_eur_kwh is None else _round_eur(future_spread_eur_kwh)
        ),
        "future_spread_price_eur_kwh": (
            None
            if future_spread_price_eur_kwh is None
            else _round_eur(future_spread_price_eur_kwh)
        ),
        "edge_value_eur_kwh": _round_eur(edge_value_eur_per_kwh),
        "uncertainty_dc_kwh": (
            None if uncertainty_dc_kwh is None else _round_kwh(uncertainty_dc_kwh)
        ),
        "rule": (
            "the compulsory share is what the reserve-relaxed solve declines to "
            "buy over the same intervals; everything above it is discretionary and "
            "had to clear the trade gain, the grid-charge margin and the "
            "throughput cost. bridge_kwh_now is the deficit at *this* interval and "
            "is supporting evidence only -- the requirement is a curve and usually "
            "binds ahead of the head, so a zero there does not mean nothing was "
            "compulsory. a figure that cannot be derived honestly is null"
        ),
    }


def _run_as_dict(
    run: EconomicRun,
    *,
    safety_buy: bool,
    intervals: list[dict[str, Any]] | None = None,
    omitted: int = 0,
    purchase: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Return one planned run, bounded and flat.

    Every boundary is stated separately because a euro figure is only meaningful
    against the boundary it was measured at, and this is where a reader audits
    that the energy-volume scheduling did what it claims.
    """
    return {
        "action": ECONOMIC_ACTION_SAFETY_BUY if safety_buy else run.action,
        # **Why this purchase exists, derived rather than labelled.** ``None`` for a
        # run that is not a charge, and for a refresh where reachability was not
        # computed -- which is the honest answer rather than a reassuring one.
        "purchase": purchase,
        "start_interval": run.start_index,
        "end_interval": run.end_index,
        "interval_count": run.interval_count,
        "energy_kwh": _round_kwh(run.energy_kwh),
        "first_power_kw": _round_kw(run.first_power_kw),
        "peak_power_kw": _round_kw(run.peak_power_kw),
        # A mean over the whole run. Published beside the peak rather than alone,
        # because on a campaign that varies it describes no quarter of it.
        "average_power_kw": _round_kw(run.average_power_kw),
        # What the run cost against leaving the battery alone through the same
        # intervals. **This is the economics.** Negative means it saved money.
        "marginal_cost_eur": _round_eur(run.marginal_cost_eur),
        # The raw cash flow, named for what it is. Negative for every charge run
        # by construction, and zero for a discharge that exactly covers house
        # load -- which is why it is not the economics.
        "net_cash_flow_eur": _round_eur(run.net_cash_flow_eur),
        "battery_charge_ac_kwh": _round_kwh(run.battery_charge_ac_kwh),
        "battery_discharge_ac_kwh": _round_kwh(run.battery_discharge_ac_kwh),
        # Site flows first, then the part this run actually caused. The two are
        # different quantities: the site figure includes house load, so a charge
        # run's site import is not what the run bought.
        "grid_import_kwh": _round_kwh(run.grid_import_kwh),
        "grid_export_kwh": _round_kwh(run.grid_export_kwh),
        "marginal_grid_import_kwh": _round_kwh(run.marginal_grid_import_kwh),
        "marginal_grid_export_kwh": _round_kwh(run.marginal_grid_export_kwh),
        "charge_source": run.charge_source,
        "direction": run.direction,
        "charged_switching_fee": run.charged_switching_fee,
        "pv_curtailed_kwh": _round_kwh(run.pv_curtailed_kwh),
        "min_price_eur_kwh": run.min_price_eur_kwh,
        "max_price_eur_kwh": run.max_price_eur_kwh,
        "average_price_eur_kwh": _round_eur(run.average_price_eur_kwh),
        "attribution_rule": (
            "marginal figures are measured against this run's own idle "
            "counterfactual, interval by interval, so they are exact rather than "
            "apportioned: a charge whose energy came from production shows a "
            "small marginal import beside a large battery charge"
        ),
        # **The per-quarter allocation, so a window can be audited rather than
        # inferred.** ``average_power_kw`` above is a mean over the whole run and
        # a run legitimately varies quarter to quarter -- on a real plan it read
        # 3.50 kW for a campaign that bought at 10 kW in two quarters and absorbed
        # free production in eleven more. Nothing here changes what was allocated.
        "intervals": intervals,
        "intervals_omitted": omitted,
        "intervals_rule": (
            "one row per quarter of this run, read off the solved plan. a broad "
            "window is not the same thing as energy spread across it: check "
            "battery_power_kw per quarter, and absorbing, which marks a quarter "
            "that stored production and bought nothing. direction is the action "
            "and power is an unsigned magnitude"
        ),
    }


def _interval_as_dict(
    entry: EconomicInterval, reserve_kwh: float | None
) -> dict[str, Any]:
    """Return one quarter of a run's allocation, for auditing it.

    **Every figure here already existed.** This is a reading of the solved plan,
    not a computation over it: no economics is introduced, nothing is
    apportioned, and no allocation is changed by publishing it. ``marginal_*`` are
    the existing per-interval properties -- exact differences against that
    interval's own idle counterfactual.

    Power is an unsigned magnitude and ``action`` carries the direction, the same
    convention the control surface uses. A signed power would be a second way to
    express direction and the two would eventually disagree.
    """
    charge = entry.battery_charge_ac_kwh
    discharge = entry.battery_discharge_ac_kwh
    return {
        "interval": entry.index,
        "action": entry.action,
        "import_price_eur_kwh": entry.import_price_eur_kwh,
        "export_price_eur_kwh": entry.export_price_eur_kwh,
        # Direction is the action; this is a magnitude.
        "battery_power_kw": _round_kw(max(charge, discharge) / INTERVAL_HOURS),
        "battery_charge_ac_kwh": _round_kwh(charge),
        "battery_discharge_ac_kwh": _round_kwh(discharge),
        "start_energy_dc_kwh": _round_kwh(entry.start_energy_dc_kwh),
        # Site flows, then the part this interval actually caused.
        "grid_import_kwh": _round_kwh(entry.grid_import_kwh),
        "grid_export_kwh": _round_kwh(entry.grid_export_kwh),
        "marginal_grid_import_kwh": _round_kwh(entry.marginal_grid_import_kwh),
        "marginal_grid_export_kwh": _round_kwh(entry.marginal_grid_export_kwh),
        # What this quarter cost against leaving the battery alone through it.
        "marginal_cost_eur": _round_eur(entry.cost_eur - entry.idle_cost_eur),
        # **The field that resolves the ambiguity.** True means the pack stored
        # production the house could not use: real battery movement that bought
        # nothing, so it widens a reported charge window without buying.
        "absorbing": entry.absorbing,
        "reserve_requirement_kwh": (
            None if reserve_kwh is None else _round_kwh(reserve_kwh)
        ),
        "run_start": entry.run_start,
    }


def _run_intervals(
    plan: EconomicPlan,
    run: EconomicRun,
    reserve: Mapping[int, float],
    budget: int,
) -> tuple[list[dict[str, Any]], int]:
    """Return this run's per-quarter rows within ``budget``, and how many were cut.

    Runs are contiguous by construction, so the slice is the run. Truncation
    takes from the tail and is reported, because a silently short list would read
    as a short campaign -- the exact misreading this breakdown exists to prevent.
    """
    if budget <= 0:
        return [], run.interval_count
    entries = [
        entry
        for entry in plan.intervals
        if run.start_index <= entry.index <= run.end_index
    ]
    omitted = max(0, len(entries) - budget)
    rows = [
        _interval_as_dict(entry, reserve.get(entry.index)) for entry in entries[:budget]
    ]
    return rows, omitted


def future_spread_for(
    run: EconomicRun,
    plan: EconomicPlan,
    *,
    discharge_efficiency: float,
) -> tuple[float | None, float | None]:
    """Return the best known spread this purchase can be attributed to.

    ``(spread_eur_kwh, the import price it was measured against)``, or
    ``(None, None)`` when nothing in the horizon after this run can be pointed at.

    The comparison is the honest one for stored energy: a kWh bought now and
    discharged later returns ``price * eta_discharge`` of avoided import, because
    only the outbound conversion is still to come -- the inbound loss is already
    paid for in what was bought. Measured strictly *after* the run ends, since a
    purchase cannot displace an import that has already happened.
    """
    buy_price = run.average_price_eur_kwh
    if buy_price is None or discharge_efficiency <= 0.0:
        return (None, None)
    later = [
        entry.import_price_eur_kwh
        for entry in plan.intervals
        if entry.index > run.end_index and entry.import_price_eur_kwh is not None
    ]
    if not later:
        return (None, None)
    best = max(later)
    return (best * discharge_efficiency - buy_price, best)


def _campaigns_as_dicts(
    plan: EconomicPlan, discharge_efficiency: float
) -> list[dict[str, Any]]:
    """Return the four-layer figures for each campaign the objective formed.

    **Four layers, named separately so they cannot be conflated.** The live example
    is the argument: one discharge campaign over intervals 0-12 moved 8.750 kWh of
    battery and sold 2.648 kWh at the meter. The difference -- 6.102 kWh AC -- went
    to the house, and beta.31 made the largest quantity in the campaign invisible.

    * **campaign**: the physical direction. The identity, materiality and Activity
      unit.
    * **segment**: a contiguous stretch of one *intent* inside it. ``net_export``
      and ``grid_charge`` become execution targets; ``serve_load`` emits nothing.
    * **quarter row**: the frozen objective, published per run.
    * **economic export objective**: the meter energy the campaign genuinely
      intends to sell, which is what the Activity announcement quotes.
    """
    by_index = {row.index: row for row in plan.intervals}
    payload: list[dict[str, Any]] = []
    for campaign in plan.campaigns:
        rows = [
            by_index[index]
            for index in range(campaign.start_index, campaign.end_index + 1)
            if index in by_index
        ]
        payload.append(
            {
                "index": campaign.index,
                **_campaign_economics(campaign, rows, discharge_efficiency),
                "direction": campaign.direction,
                "start_index": campaign.start_index,
                "end_index": campaign.end_index,
                "interval_count": campaign.interval_count,
                # Layer one: the battery, at the battery boundary.
                "battery_ac_kwh": _round_kwh(campaign.battery_ac_kwh),
                "battery_charge_ac_kwh": _round_kwh(campaign.battery_charge_ac_kwh),
                "battery_discharge_ac_kwh": _round_kwh(
                    campaign.battery_discharge_ac_kwh
                ),
                # Layer two: the meter, at the meter boundary.
                "grid_import_kwh": _round_kwh(campaign.grid_import_kwh),
                "grid_export_kwh": _round_kwh(campaign.grid_export_kwh),
                "marginal_grid_import_kwh": _round_kwh(
                    campaign.marginal_grid_import_kwh
                ),
                "marginal_grid_export_kwh": _round_kwh(
                    campaign.marginal_grid_export_kwh
                ),
                # Layer three: what went to the house, in both boundaries and each
                # labelled -- an earlier draft named this ``_dc`` while computing
                # the AC subtraction, which is the boundary error this project
                # forbids everywhere else.
                "self_consumption_ac_kwh": _round_kwh(campaign.self_consumption_ac_kwh),
                "self_consumption_dc_kwh": _round_kwh(
                    campaign.self_consumption_dc_kwh(discharge_efficiency)
                ),
                # Layer four: the objective, at the boundary it is paid at.
                "objective_kwh": _round_kwh(campaign.objective_kwh),
                "objective_boundary": (
                    CAMPAIGN_BOUNDARY_BATTERY
                    if campaign.direction == ECONOMIC_DIRECTION_CHARGE
                    else CAMPAIGN_BOUNDARY_METER
                ),
                "marginal_cost_eur": _round_eur(campaign.marginal_cost_eur),
                "switching_fee_eur": _round_eur(campaign.switching_fee_eur),
                "material": campaign.sell_announcement_material,
                "immaterial_reason": campaign.immaterial_reason,
                "segments": [
                    {
                        "intent": segment.intent,
                        "start_index": segment.start_index,
                        "end_index": segment.end_index,
                        "objective_kwh": _round_kwh(segment.objective_kwh),
                        "executable": segment.intent
                        in (EXECUTION_INTENT_NET_EXPORT, EXECUTION_INTENT_GRID_CHARGE),
                    }
                    for segment in campaign.segments
                ],
                "rule": (
                    "campaign figures do not sum to the plan's: each is measured "
                    "against its own idle counterfactual over its own intervals. "
                    "materiality is a verdict on whether this is worth announcing "
                    "as a Sell, never on whether the optimiser was right"
                ),
            }
        )
    return payload


def _campaign_economics(
    campaign: EconomicCampaign,
    rows: Sequence[EconomicInterval],
    discharge_efficiency: float,
) -> dict[str, Any]:
    """Return one campaign's euros and its energy provenance, priced per interval.

    **beta.34, and every figure here already existed inside the solve.** The
    campaign block published the energies and the marginal cost, so a reader could
    see that a sale moved 8.75 kWh and cost -1.42, and could not see what the
    -1.42 was made of. Three quantities have entirely different characters and
    were summed into one: money paid at the meter, money received at the meter,
    and money **not** paid because the house drank from the pack instead. The
    third is the one people distrust, and it was the one with no line of its own.

    Priced from ``plan.intervals``, which carry the prices the solve actually
    used -- not re-derived from a forecast that may since have been revised.

    The charge split is by cause, matching the margin the objective charges: the
    grid share is the import this campaign's charging *caused*, and everything
    else came from production that would otherwise have been exported or spilled.
    """
    buy = 0.0
    revenue = 0.0
    avoided = 0.0
    for row in rows:
        if row.import_price_eur_kwh is not None:
            buy += row.grid_import_kwh * row.import_price_eur_kwh
            # What the house took from the pack in this interval, at the price it
            # would otherwise have been bought for.
            served = max(0.0, row.battery_discharge_ac_kwh - row.grid_export_kwh)
            avoided += served * row.import_price_eur_kwh
        if row.export_price_eur_kwh is not None:
            revenue += row.grid_export_kwh * row.export_price_eur_kwh
    # **Clamped into the charge itself, at both ends.** ``marginal_grid_import_kwh``
    # is a *difference* against the idle counterfactual and is legitimately
    # negative on a discharge campaign -- it bought less than doing nothing would
    # have. Unclamped that produced ``grid_charge_ac_kwh: -6.92`` beside
    # ``pv_charge_ac_kwh: 6.92`` on a campaign that charged nothing at all.
    grid_charge = min(
        campaign.battery_charge_ac_kwh,
        max(0.0, campaign.marginal_grid_import_kwh),
    )
    start = rows[0].start_energy_dc_kwh if rows else None
    end = None
    if rows:
        last = rows[-1]
        end = last.start_energy_dc_kwh + last.battery_delta_dc_kwh
    return {
        "buy_cost_eur": _round_eur(buy),
        "export_revenue_eur": _round_eur(revenue),
        "avoided_import_eur": _round_eur(avoided),
        "grid_charge_ac_kwh": _round_kwh(grid_charge),
        "pv_charge_ac_kwh": _round_kwh(
            max(0.0, campaign.battery_charge_ac_kwh - grid_charge)
        ),
        "start_energy_dc_kwh": None if start is None else _round_kwh(start),
        "end_energy_dc_kwh": None if end is None else _round_kwh(end),
    }


def _rejected_campaigns(outcome: EconomicOutcome) -> list[dict[str, Any]]:
    """Return the campaigns the ungated solve wanted and the gate did not allow.

    **beta.34, and it is the missing half of the export-permission story.** The
    payload published what the gate cost in euros and never named a single thing
    it had withheld, so a user whose battery declined to sell into a visible
    evening peak had no way to see that a decision had been made at all. The
    ungated plan is already solved every refresh for exactly this comparison.

    ``protection`` is the only value produced here, and deliberately so: this
    function compares the two plans the export gate separates. A campaign missing
    for any other reason was never in the ungated plan either.
    """
    ungated = outcome.ungated
    if ungated is None or not ungated.available:
        return []
    kept = {
        (campaign.direction, campaign.end_index)
        for campaign in outcome.desired.campaigns
    }
    rejected: list[dict[str, Any]] = []
    for campaign in ungated.campaigns:
        if (campaign.direction, campaign.end_index) in kept:
            continue
        rejected.append(
            {
                "direction": campaign.direction,
                "start_index": campaign.start_index,
                "end_index": campaign.end_index,
                "objective_kwh": _round_kwh(campaign.objective_kwh),
                "grid_export_kwh": _round_kwh(campaign.grid_export_kwh),
                "marginal_cost_eur": _round_eur(campaign.marginal_cost_eur),
                "rejected_because": CAMPAIGN_REJECTED_PROTECTION,
            }
        )
    return rejected


# ===========================================================================
# Economic value -- beta.37, and it decides nothing
# ===========================================================================


def _day_slice(
    plan: EconomicPlan, *, today_interval_count: int, tomorrow: bool
) -> tuple[EconomicInterval, ...]:
    """Return the plan's intervals belonging to one civil day.

    The boundary is the single integer ``today_interval_count``: an index below it
    is today, at or above it is tomorrow. That integer is 92, 96 or 100 depending
    on the civil day, so it is **read rather than assumed** -- this is the first
    economic figure whose correctness depends on it.

    ``today_interval_count <= 0`` means the caller could not establish the day
    length, and the honest answer is an empty slice rather than a guess about which
    day a figure belongs to.
    """
    if today_interval_count <= 0:
        return ()
    if tomorrow:
        return tuple(
            entry for entry in plan.intervals if entry.index >= today_interval_count
        )
    return tuple(
        entry for entry in plan.intervals if entry.index < today_interval_count
    )


def _day_block(
    entries: tuple[EconomicInterval, ...], *, fee_per_start_eur: float
) -> dict[str, Any]:
    """Return one civil day's cash decomposition, from per-interval sums only.

    **Every figure here is exactly additive**, because ``cost_eur`` is built as a
    sum over these same intervals (see ``_walk_forward``) and each energy is a field
    on the interval. Nothing whose value depends on the whole horizon appears: the
    terminal credit is a boundary term and the passive comparator has no
    per-interval series, so both are published once, unsplit, elsewhere.
    """
    if not entries:
        return {
            "intervals": 0,
            "interval_value_eur": None,
            "grid_import_cost_eur": None,
            "export_revenue_eur": None,
            "avoided_import_eur": None,
            "avoided_import_no_battery_kwh": None,
            "avoided_import_no_battery_eur": None,
            "no_battery_value_eur": None,
            "avoidance_basis": AVOIDANCE_BASIS_NO_BATTERY,
            "switching_cost_eur": None,
            "grid_import_kwh": None,
            "grid_export_kwh": None,
            "battery_charge_ac_kwh": None,
            "battery_discharge_ac_kwh": None,
        }
    imports = sum(
        entry.grid_import_kwh * (entry.import_price_eur_kwh or 0.0) for entry in entries
    )
    exports = sum(
        entry.grid_export_kwh * (entry.export_price_eur_kwh or 0.0) for entry in entries
    )
    # **Avoided import is the import the plan did *not* make**, priced at the same
    # interval's own import price. ``marginal_grid_import_kwh`` is
    # ``grid_import - idle_import``, so a plan importing less than idle gives a
    # negative marginal and a positive avoidance.
    avoided = sum(
        -entry.marginal_grid_import_kwh * (entry.import_price_eur_kwh or 0.0)
        for entry in entries
    )
    # **The same quantity on the counterfactual the *realised* ledger uses.**
    # beta.39. Not a replacement for the line above -- both are published, with
    # their bases named -- because the two answer different questions and only one
    # of them can be added to a measured figure.
    avoided_no_battery_kwh = sum(
        entry.avoided_import_no_battery_kwh for entry in entries
    )
    avoided_no_battery = sum(
        entry.avoided_import_no_battery_kwh * (entry.import_price_eur_kwh or 0.0)
        for entry in entries
    )
    return {
        "intervals": len(entries),
        # The per-interval idle counterfactual, sign-flipped so positive is money
        # saved. **Not the same basis as the sensor state** -- see the rule string.
        "interval_value_eur": _round_eur(
            -sum(entry.marginal_cost_eur for entry in entries)
        ),
        "grid_import_cost_eur": _round_eur(imports),
        "export_revenue_eur": _round_eur(exports),
        "avoided_import_eur": _round_eur(avoided),
        "avoided_import_no_battery_kwh": _round_kwh(avoided_no_battery_kwh),
        "avoided_import_no_battery_eur": _round_eur(avoided_no_battery),
        # **The figure the day accounting adds, and the only one it may.**
        #
        # ``export_revenue - grid_import_cost + avoided_no_battery`` is term for
        # term the construction ``realized.realized_net_value_eur`` uses on
        # measured flows, so the two are addable. ``switching_cost_eur`` is
        # deliberately absent: it is a hurdle rate, ``is_cash: False``, and no
        # cash total in this project has ever contained one.
        "no_battery_value_eur": _round_eur(exports - imports + avoided_no_battery),
        "avoidance_basis": AVOIDANCE_BASIS_NO_BATTERY,
        # A model term, apportioned to the day a run *starts* in. Not cash.
        "switching_cost_eur": _round_eur(
            fee_per_start_eur * sum(1 for entry in entries if entry.run_start)
        ),
        "grid_import_kwh": _round_kwh(sum(e.grid_import_kwh for e in entries)),
        "grid_export_kwh": _round_kwh(sum(e.grid_export_kwh for e in entries)),
        "battery_charge_ac_kwh": _round_kwh(
            sum(e.battery_charge_ac_kwh for e in entries)
        ),
        "battery_discharge_ac_kwh": _round_kwh(
            sum(e.battery_discharge_ac_kwh for e in entries)
        ),
    }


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


def _next_planned_charge_price(plan: EconomicPlan) -> float | None:
    """Return the average import price of the next planned charge run, or ``None``.

    **Offered as what refilling would cost according to the plan already chosen**,
    and deliberately not as a "replacement cost". It is ``None`` whenever the plan
    contains no future charge -- which is often, and is the honest answer rather
    than reaching for the cheapest visible price and calling it a refill.
    """
    if not plan.intervals:
        return None
    head = plan.intervals[0].index
    for run in plan.runs:
        if run.action != ECONOMIC_ACTION_CHARGE:
            continue
        if run.start_index < head:
            continue
        return run.average_price_eur_kwh
    return None


def _reason_code(
    outcome: EconomicOutcome,
    *,
    action: str,
    advantage_eur: float,
    marginal_eur_kwh: float | None,
    export_price_eur_kwh: float | None,
    material_eur: float,
) -> str:
    """Return why the plan is doing what it is doing. **Explanatory only.**

    Derived from the selected plan -- the run covering the horizon head, and the
    Safety-Buy attribution the reserve comparison already produced -- and never from
    a comparison of two prices. A reason code computed as
    ``export_price > stored_value`` would be a second, cruder optimiser whose answer
    could contradict the real one, and the contradiction would be invisible.

    The order is by *authority*, not by convenience: a compelled purchase outranks
    every economic reading, an immaterial advantage outranks a direction, and an
    undefined marginal value is stated rather than worked around.
    """
    run = outcome.desired.current_run
    if run is not None and run.start_index in outcome.safety_buy_runs:
        return REASON_CODE_PHYSICAL_SAFETY_BUY
    if abs(advantage_eur) < material_eur:
        return REASON_CODE_NO_MATERIAL_ACTION
    if action == ECONOMIC_ACTION_CHARGE:
        return REASON_CODE_CHEAP_CHARGE_HELPS
    if action in (ECONOMIC_ACTION_EXPORT, ECONOMIC_ACTION_DISCHARGE):
        return REASON_CODE_EXPORT_NOW_DOMINATES
    if marginal_eur_kwh is None:
        return REASON_CODE_VALUE_UNDEFINED
    if export_price_eur_kwh is not None and marginal_eur_kwh > export_price_eur_kwh:
        return REASON_CODE_RETAINED_ABOVE_EXPORT
    # **Idle at the head with something material ahead is not "nothing worth
    # doing".** The plan may be worth several euros over the horizon and simply have
    # its first run later -- which is the ordinary Hold, and reporting it as
    # immaterial would be the most misleading answer available.
    if outcome.desired.next_run is not None:
        return REASON_CODE_AWAITING_PLANNED_ACTION
    return REASON_CODE_NO_MATERIAL_ACTION


def economic_value_summary(
    outcome: EconomicOutcome | None,
    *,
    today_interval_count: int = 0,
    import_price_eur_kwh: float | None = None,
    export_price_eur_kwh: float | None = None,
    comparator_model: str = COMPARATOR_MODEL_AMBIENT_WALK,
    tomorrow_prices_known: bool = False,
) -> dict[str, Any]:
    """Return everything the Economic Value sensor publishes. Pure, and read-only.

    **The one place the figures are derived**, so the entity, the diagnostics
    payload and the persisted evidence cannot disagree about what any of them mean.
    Nothing here solves anything: every quantity is read from the outcome this
    refresh already produced, which is why the release adds no dynamic-programming
    solve at all.

    ``state`` is ``hold_cost_eur - cost_eur``: the expected advantage of the
    selected plan over the passive counterfactual over the horizon that is known.

    **``None`` and ``0.0`` are different answers, and the distinction is
    load-bearing.** ``None`` means no valid comparison could be formed -- an
    unavailable plan, an empty horizon, no actionable interval, or a reserve
    violation, which under the lexicographic objective means no monetary
    alternative was ever ranked. ``0.0`` means a *valid* comparison whose plan and
    counterfactual are economically equal, which is a real result and must not be
    suppressed into ``unknown``. Both failure directions are forbidden: no-data must
    never render as zero, and a genuine zero must never render as no-data.
    """
    if outcome is None:
        return {
            "available": False,
            "state": None,
            "unavailable_reason": ECONOMIC_VALUE_UNAVAILABLE_NO_PLAN,
        }
    plan = outcome.desired
    reason: str | None = None
    if not plan.available:
        reason = ECONOMIC_VALUE_UNAVAILABLE_NO_PLAN
    elif not plan.intervals:
        reason = ECONOMIC_VALUE_UNAVAILABLE_EMPTY_HORIZON
    elif outcome.actionable_interval_count <= 0:
        reason = ECONOMIC_VALUE_UNAVAILABLE_NOT_ACTIONABLE
    elif plan.violation_kwh > 0.0:
        reason = ECONOMIC_VALUE_UNAVAILABLE_VIOLATION
    if reason is not None:
        return {"available": False, "state": None, "unavailable_reason": reason}

    advantage = plan.hold_cost_eur - plan.cost_eur

    # --- the marginal worth of stored energy, retention side ----------------
    bucket_kwh = outcome.bucket_kwh
    current_bucket = bucket_at_or_below_kwh(
        plan.intervals[0].start_energy_dc_kwh, bucket_kwh=bucket_kwh
    )
    floor_bucket = bucket_at_or_below_kwh(
        plan.terminal_floor_kwh, bucket_kwh=bucket_kwh
    )
    if current_bucket <= 0:
        retention: float | None = None
        retention_reason: str | None = STORED_VALUE_UNDEFINED_BOTTOM_BUCKET
    else:
        retention, retention_reason = plan.marginal_value_eur_per_kwh(
            current_bucket - 1, bucket_kwh=bucket_kwh
        )
    upward, upward_reason = plan.marginal_value_eur_per_kwh(
        current_bucket, bucket_kwh=bucket_kwh
    )
    stored_value, stored_value_reason = plan.stored_value_eur(
        floor_bucket=floor_bucket, current_bucket=current_bucket
    )
    # **A kink is reported, never smoothed.** A fixed switching fee inside a
    # minimisation breaks concavity, so the two one-sided slopes genuinely disagree
    # at a fee boundary -- by up to ``fee / bucket_kwh``. Publishing their average
    # would invent a derivative the lattice does not have.
    kinked = (
        None
        if retention is None or upward is None
        else abs(retention - upward) > MARGINAL_VALUE_KINK_TOLERANCE_EUR_KWH
    )

    action = outcome.current_action
    material = (
        ECONOMIC_DEADBAND_POWER_KW
        * INTERVAL_HOURS
        * max(0.0, import_price_eur_kwh or 0.0)
    )
    fee_per_start = plan.switching_cost_eur / max(1, plan.direction_changes)
    today = _day_slice(plan, today_interval_count=today_interval_count, tomorrow=False)
    tomorrow = _day_slice(
        plan, today_interval_count=today_interval_count, tomorrow=True
    )
    today_block = _day_block(today, fee_per_start_eur=fee_per_start)
    tomorrow_block = _day_block(tomorrow, fee_per_start_eur=fee_per_start)

    return {
        "available": True,
        "state": _round_eur(advantage),
        "unavailable_reason": None,
        "current_action": action,
        "reason_code": _reason_code(
            outcome,
            action=action,
            advantage_eur=advantage,
            marginal_eur_kwh=retention,
            export_price_eur_kwh=export_price_eur_kwh,
            material_eur=material,
        ),
        "decision_advantage_eur": _round_eur(advantage),
        # **Equal to the state, and publishing both is the proof rather than a
        # duplication.** ``cost_eur`` and ``hold_cost_eur`` are both metered cash --
        # every euro in them reconciles to grid energy at the interval's own prices
        # -- so their difference contains no model term. The switching fee, the
        # grid-charge margin, the throughput cost and the terminal credit all sit
        # *outside* it, in ``objective_eur``, and are published as plan context with
        # ``is_cash: False``. A reader comparing these two lines can see that
        # nothing notional leaked into the headline.
        "advantage_cash_eur": _round_eur(advantage),
        "advantage_basis": ADVANTAGE_BASIS_METERED_CASH,
        "comparator_model": comparator_model,
        "today_interval_value_eur": today_block["interval_value_eur"],
        "tomorrow_interval_value_eur": tomorrow_block["interval_value_eur"],
        "day_split_basis": DAY_SPLIT_BASIS_INTERVAL_IDLE,
        "day_split_rule": (
            "the two interval values sum exactly over their own components and do "
            "NOT sum to decision_advantage_eur: the state is the plan against one "
            "whole-horizon ambient walk, and these are each interval against its "
            "own leave-the-battery-alone baseline. the terminal credit is a "
            "boundary term and belongs to neither day. the attribute names carry "
            "the basis for that reason"
        ),
        "stored_energy_marginal_value_eur_kwh": _round_eur(retention),
        "marginal_value_basis": MARGINAL_VALUE_BASIS_RETENTION,
        "marginal_value_unavailable_reason": retention_reason,
        "terminal_edge_value_eur_kwh": _round_eur(outcome.edge_value_eur_per_kwh),
        "next_planned_charge_price_eur_kwh": _round_eur(
            _next_planned_charge_price(plan)
        ),
        "current_import_price_eur_kwh": _round_eur(import_price_eur_kwh),
        "current_export_price_eur_kwh": _round_eur(export_price_eur_kwh),
        "stored_energy_kwh": _round_kwh(plan.intervals[0].start_energy_dc_kwh),
        "first_interval_index": plan.intervals[0].index,
        "last_interval_index": plan.intervals[-1].index,
        "horizon_intervals": len(plan.intervals),
        "actionable_intervals": outcome.actionable_interval_count,
        "tomorrow_prices_known": tomorrow_prices_known,
        "stored_value": {
            "marginal_value_up_eur_kwh": _round_eur(upward),
            "marginal_value_down_eur_kwh": _round_eur(retention),
            "marginal_value_kinked": kinked,
            "marginal_value_basis": MARGINAL_VALUE_BASIS_RETENTION,
            # Four decimals, not two: the bucket is the width of the difference quotient
            # and rounding 0.2635 to 0.26 would misstate the number the slope
            # was actually divided by.
            "marginal_value_resolution_kwh": _round_eur(bucket_kwh),
            "marginal_value_unavailable_reason": retention_reason,
            "marginal_value_up_unavailable_reason": upward_reason,
            "head_run_state": plan.head_run_state,
            "current_bucket": current_bucket,
            "stored_value_eur": _round_eur(stored_value),
            "stored_value_unavailable_reason": stored_value_reason,
            "rule": (
                "the headline is the retention side, V(b-1) - V(b): the alternative "
                "to holding is giving energy up. the upward side is what one more "
                "kWh would be worth and is a diagnostic, never the headline. null "
                "with a reason is a defined answer and zero is not"
            ),
        },
        "plan": {
            "selected_plan_cost_eur": _round_eur(plan.cost_eur),
            "counterfactual_cost_eur": _round_eur(plan.hold_cost_eur),
            "objective_eur": _round_eur(plan.objective_eur),
            "expected_net_value_eur": _round_eur(plan.expected_net_value_eur),
            "switching_cost_eur": _round_eur(plan.switching_cost_eur),
            "grid_charge_margin_eur": _round_eur(plan.grid_charge_margin_eur),
            "battery_throughput_cost_eur": _round_eur(plan.battery_throughput_cost_eur),
            "edge_value_eur": _round_eur(plan.edge_value_eur),
            "run_count": len(plan.runs),
            "campaign_count": len(plan.campaigns),
            "safety_buy_ac_kwh": _round_kwh(outcome.safety_buy_ac_kwh),
            "coverage_buy_ac_kwh": _round_kwh(
                sum(outcome.coverage_buy_attribution.values())
            ),
            "coverage_saving_eur": _round_eur(outcome.coverage_saving_eur),
            "coverage_baseline_charge_ac_kwh": _round_kwh(
                outcome.coverage_baseline_charge_ac_kwh
            ),
            "bridge_kwh_now": _round_kwh(outcome.bridge_kwh_now),
            "purchase_categories": (
                "safety, then coverage, then economic. disjoint by construction and "
                "in that precedence: safety is what physical reachability compels "
                "and is price-blind, coverage is household import the forecast says "
                "will happen anyway bought at a cheaper reachable hour, economic is "
                "a discretionary trade answering to the user's own thresholds"
            ),
            "model_terms_are_cash": False,
            "rule": (
                "positive cost means money leaves the household. the four model "
                "terms and the terminal credit are NOT in cost_eur and therefore "
                "not in the advantage: they live in objective_eur, which is the "
                "scalar the plan was chosen to minimise. no model term is cash"
            ),
        },
        "energy": {
            "expected_grid_import_kwh": _round_kwh(plan.planned_grid_import_kwh),
            "expected_grid_export_kwh": _round_kwh(plan.planned_grid_export_kwh),
            "expected_battery_throughput_kwh": _round_kwh(plan.battery_throughput_kwh),
            "expected_curtailed_kwh": _round_kwh(plan.planned_curtailed_kwh),
            "rule": (
                "plan-level sums over the intervals, not the per-run "
                "expected_grid_* fields in the execution targets -- those are "
                "marginal figures against an idle baseline and a different quantity "
                "under a similar name"
            ),
        },
        "today": today_block,
        "tomorrow": tomorrow_block,
    }


def _stored_value_as_dict(outcome: EconomicOutcome) -> dict[str, Any]:
    """Return the marginal worth of stored energy, and why not where not.

    **The number a reader needs to judge a partial sale.** Selling five of twenty
    kilowatt-hours is not a good trade because the five cleared a spread; it is a
    good trade if the fifteen still in the pack are worth less held than sold, and
    that is exactly what the marginal value says.

    ``None`` with a reason is a real answer here and zero is not -- see
    ``EconomicPlan.marginal_value_eur_per_kwh``.
    """
    plan = outcome.desired
    bucket_kwh = outcome.bucket_kwh
    if not plan.available or not plan.intervals or not bucket_kwh:
        return {"available": False}
    floor_bucket = bucket_at_or_below_kwh(
        plan.terminal_floor_kwh, bucket_kwh=bucket_kwh
    )
    current_bucket = bucket_at_or_below_kwh(
        plan.intervals[0].start_energy_dc_kwh, bucket_kwh=bucket_kwh
    )
    marginal, marginal_reason = plan.marginal_value_eur_per_kwh(
        current_bucket, bucket_kwh=bucket_kwh
    )
    stored, stored_reason = plan.stored_value_eur(
        floor_bucket=floor_bucket, current_bucket=current_bucket
    )
    return {
        "available": bool(plan.head_value),
        "floor_bucket": floor_bucket,
        "current_bucket": current_bucket,
        "bucket_kwh": round(bucket_kwh, 6),
        "marginal_value_eur_per_kwh": (
            None if marginal is None else round(marginal, 5)
        ),
        "marginal_value_undefined_reason": marginal_reason,
        "stored_value_eur": None if stored is None else _round_eur(stored),
        "stored_value_undefined_reason": stored_reason,
        "value_curve": _value_curve(plan, bucket_kwh),
        "rule": (
            "the dual of the storage constraint, read from the optimiser's own "
            "cost-to-go table at the head of this solve. stored_value_eur is "
            "V(floor) - V(current): how much better off the plan is for holding "
            "this energy rather than sitting at the floor. it is an opportunity "
            "value from now and never a purchase cost, so it needs no inventory "
            "convention and makes no claim about where any kilowatt-hour came "
            "from. read by no decision path"
        ),
    }


def _value_curve(plan: EconomicPlan, bucket_kwh: float) -> list[dict[str, Any]]:
    """Return the head value curve, sampled evenly with both endpoints kept.

    The shape is the point: a reader should be able to see the concavity that
    makes a marginal value meaningful, and eighty-three rows in a download is not
    something a person reads.

    **Spaced across the lattice rather than stepped along it.** A fixed stride of
    ``total // 15`` collapses to one on any pack whose lattice is smaller than
    sixteen times the sample count -- so a 27-bucket solve published all 27 rows
    and quietly broke the diagnostics size bound. The endpoints are always kept,
    because the floor and the full pack are the two buckets a reader compares.
    """
    if not plan.head_value:
        return []
    total = len(plan.head_value)
    wanted = max(1, min(total, MAX_VALUE_CURVE_POINTS_PUBLISHED))
    if wanted == 1:
        indices = [0]
    else:
        span = total - 1
        indices = sorted(
            {round(point * span / (wanted - 1)) for point in range(wanted)}
        )
    points: list[dict[str, Any]] = []
    for bucket in indices:
        marginal, reason = plan.marginal_value_eur_per_kwh(
            bucket, bucket_kwh=bucket_kwh
        )
        points.append(
            {
                "bucket": bucket,
                "energy_dc_kwh": round(bucket * bucket_kwh, 3),
                "marginal_value_eur_per_kwh": (
                    None if marginal is None else round(marginal, 5)
                ),
                "undefined_reason": reason,
            }
        )
    return points


def _terminal_value_as_dict(outcome: EconomicOutcome) -> dict[str, Any]:
    """Return how the horizon's edge was priced, and what that changed.

    The counterfactual is the whole point of publishing this: beta.35 ships a new
    terminal value **binding**, so what it altered has to be visible rather than
    argued. ``legacy`` is the same horizon solved with the beta.34 flat credit and
    is executed by nothing.
    """
    terminal = outcome.desired.terminal_value
    if terminal is None:
        return {"available": False, "basis": TERMINAL_VALUE_BASIS_FLAT_EDGE}
    payload: dict[str, Any] = {"available": True, **terminal.as_dict()}
    payload["credit_eur"] = _round_eur(outcome.desired.edge_value_eur)
    payload["terminal_energy_dc_kwh"] = _round_kwh(outcome.desired.edge_energy_kwh)
    legacy = outcome.terminal_legacy
    if legacy is None or not legacy.available:
        payload["legacy"] = None
        payload["legacy_skipped_reason"] = (
            "identical_arithmetic" if terminal.equivalent_to_flat else "not_solved"
        )
        return payload
    payload["legacy"] = {
        "credit_eur": _round_eur(legacy.edge_value_eur),
        "end_energy_dc_kwh": _round_kwh(legacy.end_energy_dc_kwh),
        "grid_export_kwh": _round_kwh(legacy.planned_grid_export_kwh),
        "grid_import_kwh": _round_kwh(legacy.planned_grid_import_kwh),
        "cost_eur": _round_eur(legacy.cost_eur),
        "run_count": len(legacy.runs),
    }
    payload["plan_change"] = {
        "end_energy_dc_kwh": _round_kwh(
            outcome.desired.end_energy_dc_kwh - legacy.end_energy_dc_kwh
        ),
        "grid_export_kwh": _round_kwh(
            outcome.desired.planned_grid_export_kwh - legacy.planned_grid_export_kwh
        ),
        "grid_import_kwh": _round_kwh(
            outcome.desired.planned_grid_import_kwh - legacy.planned_grid_import_kwh
        ),
        "cost_eur": _round_eur(outcome.desired.cost_eur - legacy.cost_eur),
        "run_count": len(outcome.desired.runs) - len(legacy.runs),
        "rule": (
            "the binding plan minus the beta.34 flat-terminal plan, on the same "
            "horizon and the same economics. diagnostics only: the legacy solve "
            "never reaches an execution target"
        ),
    }
    return payload


def _runs_as_dicts(
    outcome: EconomicOutcome,
    desired: EconomicPlan,
    runs: Sequence[EconomicRun],
) -> list[dict[str, Any]]:
    """Return the published runs, each with its per-quarter allocation.

    The interval budget is shared in run order, so the runs a reader sees first
    are the ones that are complete.
    """
    # **Keyed by the absolute interval index, because that is what a run
    # carries.** ``planning_reserve_kwh`` is a list positioned by *horizon
    # offset*, and beta.21 indexed it with the interval's own index -- so on a
    # horizon starting at interval 44 every published requirement was the one
    # belonging forty-four intervals later, and everything past the horizon
    # length read ``null``. A real snapshot showed interval 44 carrying 12.39 kWh
    # where its requirement was 5.67. Zipping against ``demands`` removes the
    # possibility: both sides now name the same interval.
    # The spread each charge run can be attributed to, computed once from the
    # plan's own published prices so the label and the figure cannot disagree.
    _spreads = {
        run.start_index: future_spread_for(
            run, desired, discharge_efficiency=outcome.discharge_efficiency
        )
        for run in runs
        if run.direction == ECONOMIC_DIRECTION_CHARGE
    }
    reserve = {
        demand.index: value
        for demand, value in zip(
            outcome.horizon.demands,
            outcome.horizon.planning_reserve_kwh,
            strict=False,
        )
    }
    budget = MAX_ECONOMIC_RUN_INTERVALS_REPORTED
    payload: list[dict[str, Any]] = []
    for run in runs:
        rows, omitted = _run_intervals(desired, run, reserve, budget)
        budget -= len(rows)
        payload.append(
            _run_as_dict(
                run,
                safety_buy=run.start_index in outcome.safety_buy_runs,
                intervals=rows,
                omitted=omitted,
                purchase=classify_purchase(
                    run,
                    attribution=outcome.safety_buy_attribution.get(run.start_index),
                    future_spread_eur_kwh=_spreads.get(run.start_index, (None, None))[
                        0
                    ],
                    future_spread_price_eur_kwh=(
                        _spreads.get(run.start_index, (None, None))[1]
                    ),
                    bridge_kwh_now=outcome.bridge_kwh_now,
                    uncertainty_dc_kwh=(
                        None
                        if outcome.uncertainty is None
                        else outcome.uncertainty.total_dc_kwh
                    ),
                    edge_value_eur_per_kwh=outcome.edge_value_eur_per_kwh,
                    survives_to_edge_kwh=desired.edge_energy_kwh,
                    anti_churn_buffer_kwh=outcome.anti_churn_buffer_kwh,
                ),
            )
        )
    return payload


def _legacy_comparison(outcome: EconomicOutcome) -> dict[str, Any] | None:
    """Return beta.30's plan beside beta.31's, on identical inputs.

    ``None`` unless the fourth solve ran. Published so the change of architecture
    can be *watched* on live data before it is trusted with money: the two plans
    saw the same prices, the same forecast and the same pack, and differ only in
    which reserve they obeyed and whether terminal inventory was worth anything.

    **Temporary and diagnostic.** Only one planner controls hardware, and it is
    always the new one; this is the other one's answer, for reading.
    """
    legacy = outcome.legacy
    if legacy is None:
        return None
    new = outcome.desired
    return {
        "legacy_beta30_plan": _comparison_row(legacy),
        "new_beta31_plan": _comparison_row(new),
        "delta": {
            "grid_import_kwh": _round_kwh(
                new.planned_grid_import_kwh - legacy.planned_grid_import_kwh
            ),
            "cost_eur": _round_eur(new.cost_eur - legacy.cost_eur),
            "throughput_kwh": _round_kwh(
                new.battery_throughput_kwh - legacy.battery_throughput_kwh
            ),
            "end_energy_dc_kwh": _round_kwh(
                new.end_energy_dc_kwh - legacy.end_energy_dc_kwh
            ),
            "reserve_violation_kwh": _round_kwh(
                new.violation_kwh - legacy.violation_kwh
            ),
        },
        "rule": (
            "the same inputs under both architectures. legacy obeys the "
            "whole-horizon autonomy curve as a hard floor and puts no value on "
            "terminal inventory, which is beta.30 exactly. only the new plan ever "
            "reaches hardware -- this is comparison only, it is computed in shadow "
            "alone, and it is temporary: it should be removed once the replay "
            "shows the new architecture dominating on recorded days"
        ),
    }


def _comparison_row(plan: EconomicPlan) -> dict[str, Any]:
    """Return the figures the two architectures are compared on."""
    return {
        "action": plan.action,
        "cost_eur": _round_eur(plan.cost_eur),
        "expected_net_value_eur": _round_eur(plan.expected_net_value_eur),
        "grid_import_kwh": _round_kwh(plan.planned_grid_import_kwh),
        "grid_export_kwh": _round_kwh(plan.planned_grid_export_kwh),
        "battery_charge_ac_kwh": _round_kwh(plan.planned_charge_ac_kwh),
        "battery_discharge_ac_kwh": _round_kwh(plan.planned_discharge_ac_kwh),
        "battery_throughput_kwh": _round_kwh(plan.battery_throughput_kwh),
        "end_energy_dc_kwh": _round_kwh(plan.end_energy_dc_kwh),
        "edge_energy_kwh": _round_kwh(plan.edge_energy_kwh),
        "edge_value_eur": _round_eur(plan.edge_value_eur),
        "reserve_violation_kwh": _round_kwh(plan.violation_kwh),
        "run_count": len(plan.runs),
        "direction_changes": plan.direction_changes,
        "switching_cost_eur": _round_eur(plan.switching_cost_eur),
    }


def _plan_totals(plan: EconomicPlan) -> dict[str, Any]:
    """Return one plan's totals, all at their own boundary."""
    return {
        "expected_net_value_eur": _round_eur(plan.expected_net_value_eur),
        "cost_eur": _round_eur(plan.cost_eur),
        "hold_cost_eur": _round_eur(plan.hold_cost_eur),
        "switching_cost_eur": _round_eur(plan.switching_cost_eur),
        "battery_charge_ac_kwh": _round_kwh(plan.planned_charge_ac_kwh),
        "battery_discharge_ac_kwh": _round_kwh(plan.planned_discharge_ac_kwh),
        "grid_import_kwh": _round_kwh(plan.planned_grid_import_kwh),
        "grid_export_kwh": _round_kwh(plan.planned_grid_export_kwh),
        "pv_curtailed_kwh": _round_kwh(plan.planned_curtailed_kwh),
        "run_count": len(plan.runs),
        # The number the switching fee was actually charged against. A single
        # physical discharge can be reported as several runs as its label flips
        # between discharge and export under a varying house load, so the run
        # count is an upper bound on switches and never the switches themselves.
        "direction_changes": plan.direction_changes,
        # **A projection, and named as one. beta.40.** Ambient self-consumption is
        # applied to the reported walk but is not a lattice transition, so this
        # figure can sit below the configured hard floor while the plan's own
        # decisions never do -- and ``reserve_violation_kwh`` is 0.0 in that case
        # because violations are evaluated on the decided state. The endpoint the
        # optimiser actually chose is ``planned_end_energy_dc_kwh``.
        "end_energy_dc_kwh": _round_kwh(plan.end_energy_dc_kwh),
        "end_energy_basis": PLAN_END_ENERGY_BASIS_PHYSICAL_STATE,
        "planned_end_energy_dc_kwh": _round_kwh(plan.edge_energy_kwh),
        "planned_end_energy_basis": PLAN_END_ENERGY_BASIS_PHYSICAL_STATE,
        "end_energy_rule": (
            "end_energy_dc_kwh and planned_end_energy_dc_kwh are the same "
            "quantity: the physical energy the pack ends holding, which is also "
            "the state the recursion ends in and the figure the terminal credit "
            "was priced on. beta.40 had to publish them separately because "
            "household self-consumption was real discharge that moved no lattice "
            "state, so the two differed by kilowatt-hours and a violation of 0.0 "
            "was correct only because violations were measured on the state "
            "rather than on the energy. that service is a state transition now, "
            "so reserve_violation_kwh and the trajectory describe the same pack. "
            "both keys are kept so existing readers keep working. neither is an "
            "executable target -- Stage B executes the quarter schedule"
        ),
    }


def execution_intent(run: EconomicRun) -> str:
    """Return what Stage B would have to *do*, not what the plan calls it.

    The action label answers "what is this economically?"; this answers "which
    physical quantity is the target?". They are not the same question and the
    difference is dangerous: a ``discharge`` and an ``export`` are both the
    battery delivering energy, but one is measured at the battery and the other at
    the meter, and on the live installation those differ by the whole house load
    -- 2.2 kW of battery for 1.3 kW of export.

    ``curtail_pv`` is deliberately **not** an intent. No actuator can decline
    production in this release, so emitting it would imply a capability that does
    not exist; a curtailment plan reports ``hold`` here and says what it wanted in
    ``economic_reason``.
    """
    return intent_for_action(run.action)


def intent_for_action(action: str) -> str:
    """Return the execution intent one action label implies.

    Split out of :func:`execution_intent` in beta.32 so a *segment* -- which is a
    stretch of intervals rather than a run -- can ask the same question of the same
    table. One mapping, two callers; a second copy is a second thing to keep in
    step, and this mapping decides which physical quantity Stage B targets.
    """
    if action in (ECONOMIC_ACTION_CHARGE, ECONOMIC_ACTION_SAFETY_BUY):
        return EXECUTION_INTENT_GRID_CHARGE
    if action == ECONOMIC_ACTION_DISCHARGE:
        return EXECUTION_INTENT_SERVE_LOAD
    if action == ECONOMIC_ACTION_EXPORT:
        return EXECUTION_INTENT_NET_EXPORT
    return EXECUTION_INTENT_HOLD


def _compelled_kwh(
    safety_buy_kwh: float | None, coverage_buy_kwh: float | None
) -> float | None:
    """Return the compulsory energy of a charge run, or ``None``. beta.54.

    Safety plus coverage, and nothing else. ``None`` when neither figure was formed,
    so a caller can tell "no compulsory component" from "the attribution is not
    available" -- and both deny the compulsory authority, which is the direction
    that cannot over-buy.
    """
    if safety_buy_kwh is None and coverage_buy_kwh is None:
        return None
    return max(0.0, (safety_buy_kwh or 0.0) + (coverage_buy_kwh or 0.0))


def purchase_purpose(
    action: str,
    *,
    safety_buy: bool,
    safety_buy_kwh: float | None,
    economic_buy_kwh: float | None,
) -> str:
    """Return what a run is *for*, from the attribution and nothing else.

    **beta.39, and it is observability only.** Three answers for a charge:

    * ``safety_buy`` -- compulsory energy and no discretionary energy;
    * ``mixed_buy`` -- both, which is one run with two reasons;
    * the run's own action -- no compulsory energy at all.

    Derived strictly *after* the economic plan and its purchase attribution have
    been computed, from the two figures they produced, and read by nothing that
    decides. It cannot reach Stage-A optimisation, trade admission, the reserve,
    Safety-Buy triggering, the charge quantity, the campaign window, Stage-B
    execution, authority or the frozen schedule -- the ``intent`` beside it in
    :func:`execution_target` is what carries execution meaning, and this release
    does not touch it.

    **What it does not mean.** A mixed run is *not* a Safety Buy that grew.
    Physical reachability made a compulsory component exist; the optimiser then
    found additional charging worth doing in the same window, independently and
    on price. The economic component never becomes safety energy, and only
    physical reachability may initiate a compulsory purchase.

    **``None`` is not zero.** Where the attribution could not be formed -- no
    reachability this refresh, or a pre-beta.32 record -- the answer falls back to
    the binary beta.38 behaviour. "We cannot tell how this run splits" must not
    render as "it is mixed", which would be an invention, nor as a discretionary
    charge, which would hide a compulsion.

    The same predicate lives in :func:`activity.category_of`, which cannot call
    this one: ``activity`` imports only ``const``, deliberately, so that the
    surface a user reads cannot reach the optimiser. The two are held to one
    answer by ``test_beta39_mixed_buy`` over all four quadrants rather than by a
    shared import.
    """
    if not safety_buy:
        return action
    if safety_buy_kwh is None or economic_buy_kwh is None:
        return ECONOMIC_ACTION_SAFETY_BUY
    if safety_buy_kwh > 0.0 and economic_buy_kwh > 0.0:
        return ECONOMIC_ACTION_MIXED_BUY
    return ECONOMIC_ACTION_SAFETY_BUY


def execution_target(
    run: EconomicRun,
    *,
    window_start: datetime,
    window_end: datetime,
    reserve_floor_kwh: float,
    issued_at: datetime,
    stale_after: datetime,
    safety_buy: bool = False,
    margin_passed: bool = True,
    expected_pv_production_kwh: float | None = None,
    expected_house_load_kwh: float | None = None,
    required_headroom_kwh: float | None = None,
    max_end_energy_kwh: float | None = None,
    headroom_until: datetime | None = None,
    headroom_reason: str | None = None,
    desired_grid_kw: float | None = None,
    safety_buy_kwh: float | None = None,
    economic_buy_kwh: float | None = None,
    coverage_buy_kwh: float | None = None,
    intervals: tuple[EconomicInterval, ...] = (),
    moment: Any = None,
    campaign_id: str | None = None,
    campaign_end: datetime | None = None,
    retention: RetentionGate | None = None,
    #: The pack ceiling, DC, passed straight through to the row builder so the
    #: published retention level stays inside the battery. **beta.56.**
    ceiling_dc_kwh: float | None = None,
) -> dict[str, Any]:
    """Return the machine-readable target a future Stage B would consume.

    **Nothing consumes this in beta.18.** It is published so that Stage B can be
    written against a contract that already exists, rather than inventing one and
    discovering the ambiguities afterwards.

    Three properties are the whole point:

    * **Absolute time.** ``window_start`` and ``window_end`` are instants, never
      horizon indices. An index moves every quarter as the horizon advances, which
      is precisely the defect that made the beta.16 Activity log announce the same
      run over and over. Stage B would have inherited it.
    * **Two boundaries, two fields.** ``battery_target_kwh`` is at the battery and
      ``grid_target_kwh`` is at the meter. A single ``energy_kwh`` whose meaning
      changes with the action is exactly how 1.3 kW of intended export becomes a
      1.3 kW battery command and delivers 0.4 kW.
    * **Identity that survives replanning.** ``plan_id`` is ``(intent, start
      instant)``, so a run whose remaining energy shrinks as it is executed keeps
      its identity, while a genuinely different run gets a different one.

    ``revision`` is supplied by the caller, which is the only layer that can
    remember the previous target -- and since beta.19 the only layer that can
    remember it *across a restart*.

    **Two independent clocks, since beta.19.** ``window_start``/``window_end`` say
    when the energy is wanted; ``issued_at``/``stale_after`` say how long this
    statement of intent may be believed. beta.18 derived the second from the first,
    which made it useless for the job it is named for: a run eighteen hours out
    carried a freshness deadline eighteen and a half hours out, so a target could
    be stale by any ordinary meaning of the word and still be inside it.

    **Two power figures, because one was misnamed.**
    ``initial_average_power_kw`` is the run's *mean* -- it always was, despite the
    name -- and is kept unchanged so nothing reading it breaks.
    ``first_power_kw`` is the first interval's power, which is what a controller
    starting a run actually wants. Both are published rather than one being
    quietly redefined.

    **The charge balance and the headroom constraint** are published for a
    ``grid_charge`` so Stage B can preserve headroom without doing economics. See
    :func:`charge_window_balance`. ``required_headroom_kwh``,
    ``max_end_energy_kwh`` and ``headroom_until`` are ``None`` when the plan
    imposes no such constraint, and absent means *unconstrained* -- never zero,
    which would forbid the pack from filling at all.

    **``headroom_reason`` since beta.56, and it is always present.** The three
    fields above flip together, so ``null`` was one silence covering three facts:
    no ceiling is known, the plan absorbs nothing later, or the plan genuinely
    does cap this run. Only the third is not a refusal, and no consumer could tell
    which it had. See :data:`const.HEADROOM_RULE` for what the cap is -- a Stage B
    faithfulness bound on the plan's own trajectory -- and for where the headroom
    *economics* actually live, which is not here.
    """
    intent = EXECUTION_INTENT_GRID_CHARGE if safety_buy else execution_intent(run)
    # One row per solved interval of this run, off the rows the optimizer already
    # produced. No new solve, and no economics touched.
    quarter_rows = (
        quarter_schedule_for(
            intervals,
            start_index=run.start_index,
            end_index=run.end_index,
            intent=intent,
            moment=moment,
            retention=retention,
            ceiling_dc_kwh=ceiling_dc_kwh,
        )
        if intervals and moment is not None
        else []
    )
    battery = run.battery_charge_ac_kwh + run.battery_discharge_ac_kwh
    return {
        "plan_id": _execution_plan_id(intent, window_start),
        # **Which campaign this target belongs to**, so the surfaces can hold one
        # lifecycle over a campaign that Stage B necessarily sees as several
        # separate windows. ``None`` on a pre-beta.32 record and on any target the
        # caller could not place -- and absent means *fall back to run-level
        # behaviour*, the beta.27 ``quarter_schedule`` precedent, never an error.
        "campaign_id": campaign_id,
        "campaign_end": None if campaign_end is None else campaign_end.isoformat(),
        "intent": intent,
        # **What the run is for, and since beta.39 it may say "both".** The
        # ``intent`` above is unchanged and is what carries execution meaning; this
        # is read by the two economic entities and by Activity, and by nothing that
        # decides. See :func:`purchase_purpose`.
        "purpose": purchase_purpose(
            run.action,
            safety_buy=safety_buy,
            safety_buy_kwh=safety_buy_kwh,
            economic_buy_kwh=economic_buy_kwh,
        ),
        # **How much of this run physical reachability compelled. beta.54.**
        #
        # Safety and coverage energy together: both exist because the pack could
        # not otherwise hold its floor or cover its horizon, neither was chosen on
        # price, and the planner already carves coverage out of the economic half so
        # the two cannot overlap. The discretionary remainder is deliberately
        # excluded -- promoting it would be exactly the error
        # :func:`purchase_purpose` refuses to make.
        #
        # ``None`` where the attribution could not be formed -- no reachability this
        # refresh, or a pre-beta.54 record -- because nothing may be treated as
        # compelled on the strength of a missing figure. Absent is not zero, and
        # here both read as "no compulsory authority", which is the safe direction.
        "compelled_kwh": _compelled_kwh(safety_buy_kwh, coverage_buy_kwh),
        "window_start": window_start.isoformat(),
        "window_end": window_end.isoformat(),
        # When this was said, and how long it may be believed. Independent of the
        # window on purpose -- see the docstring.
        "issued_at": issued_at.isoformat(),
        "stale_after": stale_after.isoformat(),
        # Battery side. Authoritative for a charge: the AlphaESS dispatch setpoint
        # is a battery figure, and house load must **not** be added to it.
        "battery_target_kwh": _round_kwh(battery),
        # Meter side. Present only when the meter is what the plan is aiming at,
        # so a consumer cannot mistake one for the other by reading whichever is
        # non-zero.
        "grid_target_kwh": (
            _round_kwh(run.grid_export_kwh)
            if intent == EXECUTION_INTENT_NET_EXPORT
            else None
        ),
        # **The signed grid target for the current quarter, and the beta.25
        # contract.** A *rate*, not an energy, and deliberately a separate field
        # from ``grid_target_kwh`` above -- that one is an export energy, present
        # only for a net-export intent, and merging the two is exactly the
        # confusion its own comment guards against. Positive is intended import,
        # negative intended export.
        "desired_grid_kw": _round_kw(desired_grid_kw),
        # What the reserve is responsible for, and what it is not. Both within
        # this run window; see ``_safety_buy_attribution`` for why that boundary
        # is stated rather than glossed.
        "safety_buy_kwh": _round_kwh(safety_buy_kwh),
        "economic_buy_kwh": _round_kwh(economic_buy_kwh),
        # **The per-quarter execution rows, since beta.27.** The run aggregates
        # above are unchanged and still published, so nothing that read the
        # contract before has to change; this is what Stage B executes against,
        # because a run-level rate cannot describe a run's later quarters.
        #
        # **Built here rather than handed in**, which is the beta.27.1 fix. The
        # rows depend on ``intent``, and ``intent`` is derived *inside* this
        # function -- so a caller assembling the schedule itself would need a
        # second copy of that derivation. It had a worse failure than drift: the
        # parameter was optional, the production call site never passed it, and
        # every run published an empty list beside a rule describing what the list
        # would have contained. Taking the rows instead of the result means the
        # only way to get an empty schedule is to have no rows.
        "quarter_schedule": quarter_rows,
        # **Why the list is the length it is.** An empty schedule is a real answer
        # when a run has no solved rows to publish, and was a *silent bug* when the
        # call site forgot to pass them. Saying which of the two happened is what
        # makes the difference visible in a hardware download rather than only in
        # the source.
        "quarter_schedule_source": (
            "solved_intervals" if intervals else "no_intervals_supplied"
        ),
        "retention_rule": (
            "retention_until_dc_kwh is the stored energy, DC, above which keeping "
            "stops paying on this interval's own price -- the first level at "
            "which the optimiser's dual no longer clears it. null means "
            "unbounded, never zero. it exists because the verdict below is a "
            "statement about the level the pack stands at now, while one "
            "quarter at full power moves it several levels and the dual falls "
            "as the pack fills. "
            "retention_authorised is Stage A's answer to one economic question: "
            "is keeping one more kWh of free production worth more than selling "
            "it, i.e. eta_rt * marginal_value_of_stored_energy > export_price. it "
            "authorises Stage B to raise the battery up to the MEASURED "
            "production surplus and no further, so it can never cause grid "
            "import, and it bounds nothing physical -- inverter power and pack "
            "headroom are applied by the single clamp that owns them. frozen "
            "with the row: once a row opens the verdict is not re-decided, and a "
            "later publication reaches only rows that have not opened. "
            "retention_gate says why -- refused_export_superior is the tariff "
            "answering that selling beats keeping, which is why this is an "
            "economic preference and not a zero-export rule"
        ),
        "quarter_schedule_rule": (
            "one row per solved interval of this run. battery_kwh is the "
            "objective for a charge and the ceiling for an export; "
            "grid_authorised_kwh is the marginal import ceiling for a charge; "
            "grid_export_target_kwh is the ACTUAL meter export objective for an "
            "export and is what the run-level grid_target_kwh is summed from. "
            "grid_export_caused_kwh is attribution only. not_executable names why "
            "a row cannot be armed and is null when it can: an objective below the "
            "actuator's 0.025 kWh resolution is economically real and physically "
            "meaningless, so it stays visible here and is never sent"
        ),
        "buy_attribution_rule": (
            "reserve-attributable and economic energy within this run window, "
            "from the reserve-relaxed counterfactual the plan already solves. "
            "not a globally exact decomposition: the relaxed solve may move "
            "economic charging to other quarters"
        ),
        # The run mean. Named "initial" since beta.14 and never was; kept
        # unchanged for compatibility, with the honest figure beside it.
        "initial_average_power_kw": _round_kw(run.average_power_kw),
        "average_power_kw": _round_kw(run.average_power_kw),
        "first_power_kw": _round_kw(run.first_power_kw),
        "reserve_floor_kwh": _round_kwh(reserve_floor_kwh),
        "expected_grid_import_kwh": _round_kwh(run.marginal_grid_import_kwh),
        "expected_grid_export_kwh": _round_kwh(run.marginal_grid_export_kwh),
        "economic_reason": run.action,
        "expected_value_eur": _round_eur(-run.marginal_cost_eur),
        "margin_passed": margin_passed,
        # The physical constraint Stage B must preserve, and until when. Absent
        # means unconstrained.
        "required_headroom_kwh": _round_kwh(required_headroom_kwh),
        "max_end_energy_kwh": _round_kwh(max_end_energy_kwh),
        "headroom_until": (
            None if headroom_until is None else headroom_until.isoformat()
        ),
        # **Why the three above read as they do. beta.56.** Never null itself:
        # the constrained case is named too, so the field is an answer rather
        # than a second silence.
        "headroom_reason": headroom_reason,
        "headroom_rule": HEADROOM_RULE,
        **(
            charge_window_balance(
                run,
                expected_pv_production_kwh=expected_pv_production_kwh,
                expected_house_load_kwh=expected_house_load_kwh,
            )
            if intent == EXECUTION_INTENT_GRID_CHARGE
            else {}
        ),
        "boundary_rule": (
            "battery_target_kwh is AC energy at the battery and is what a charge "
            "command must aim at -- house load is NOT added to it. "
            "grid_target_kwh is AC energy at the meter and is set only for "
            "net_export, where the battery must deliver the target plus whatever "
            "the house is taking at the time. measured on the live installation: "
            "1.3 kW of net export needed 2.2 kW of battery against 0.9 kW of load"
        ),
        # **Corrected in beta.42, and it is the highest-priority of the ~20 stale
        # execution claims because it ships inside *every published execution
        # target*.** It still said only an authorised charge executes and that
        # export is refused -- true when beta.25 wrote it, and false since beta.27
        # admitted ``net_export``. The authoritative statement is
        # ``coordinator._EXECUTION_SCOPE``; this is the same rule, said here.
        "contract_rule": (
            "consumed by the Stage B controller, which executes two intents on the "
            "dispatch mode 2 surface and nothing else: grid_charge with a negative "
            "power, and net_export with a positive one, inside an admitted quarter. "
            "serve_load, the reserve guard's discharge, pv curtailment, panel "
            "shutdown and dispatch modes 6 and 7 are refused at the authorisation "
            "boundary and again at the send site, and the force-charging and "
            "force-discharging helper families are never written for either intent. "
            "identity is (intent, window_start) so a run keeps its plan_id as its "
            "remaining energy shrinks; revision increments when the target moves "
            "beyond the published deadband and survives a restart; stale_after is "
            "anchored to issued_at, not to the window, and IS enforced -- a stale "
            "target may not start, and an owned run whose target goes stale is "
            "stopped"
        ),
    }


def charge_window_balance(
    run: EconomicRun,
    *,
    expected_pv_production_kwh: float | None,
    expected_house_load_kwh: float | None,
) -> dict[str, Any]:
    """Return the charge-window energy balance Stage B needs, and no economics.

    Stage B has to be able to preserve headroom without deciding *how much*
    headroom is worth preserving. That is an economic judgement, and it belongs
    here. So the balance is published rather than left to be inferred.

    **Expected production is not production available to the battery.** The house
    is consuming throughout the window, and its share is taken first -- so a
    fifteen-kilowatt-hour afternoon with five kilowatt-hours of load offers
    substantially less than fifteen to the pack. Publishing production alone would
    invite Stage B to preserve headroom against energy the house was always going
    to eat.

    The split itself needs no new arithmetic. ``marginal_grid_import_kwh`` is
    already the exact grid share of this run measured against its own idle
    counterfactual, computed from the same ``split_grid_energy`` call as the flow
    it is subtracted from -- so what the grid supplied is known, and what is left
    of the battery's charge came from production.

    ``expected_grid_to_battery_kwh`` is a **maximum**, not an allowance Stage B may
    spend up to. If production disappoints, buying the difference is a fresh
    economic decision and Stage A must make it.
    """
    charge = run.battery_charge_ac_kwh
    grid_share = max(0.0, run.marginal_grid_import_kwh)
    return {
        "expected_pv_production_kwh": _round_kwh(expected_pv_production_kwh),
        "expected_house_load_kwh": _round_kwh(expected_house_load_kwh),
        # What is left of the charge once the grid's measured share is removed.
        # Bounded below at zero: a rounding artefact must not publish a negative
        # contribution, and bounded above by the charge itself.
        "expected_pv_to_battery_kwh": _round_kwh(max(0.0, charge - grid_share)),
        "expected_grid_to_battery_kwh": _round_kwh(min(grid_share, charge)),
        "charge_source": run.charge_source,
    }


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


def _execution_plan_id(intent: str, window_start: datetime) -> str:
    """Return a short stable identifier for one planned run.

    Over the intent and the absolute start instant, and nothing else. Not the
    energy, which shrinks as the run is executed; not the index, which moves every
    refresh; not the price, which is revised.
    """
    digest = hashlib.sha256(f"{intent}|{window_start.isoformat()}".encode()).hexdigest()
    return digest[:ECONOMIC_FINGERPRINT_CHARS]


def execution_revision(previous: dict[str, Any] | None, current: dict[str, Any]) -> int:
    """Return the revision ``current`` should carry, given what was last published.

    Starts at one. Holds while nothing actionable has moved; increments when it
    has. The deadbands are the same constants the Activity surface uses, for the
    same reason -- a revision that churned on floating-point noise would make a
    future Stage B re-plan continuously, which is the control jitter this contract
    exists to avoid:

    * energy, either boundary, by more than one state-space bucket;
    * the window end by more than one planning interval;
    * the intent at all.

    A different ``plan_id`` is a different run, so it starts again at one rather
    than continuing someone else's numbering.
    """
    if previous is None or previous.get("plan_id") != current.get("plan_id"):
        return 1
    if previous.get("intent") != current.get("intent"):
        return int(previous.get("revision", 1)) + 1

    def moved(key: str, tolerance: float) -> bool:
        before, after = previous.get(key), current.get(key)
        if before is None or after is None:
            return before is not after
        return abs(float(after) - float(before)) > tolerance

    if moved("battery_target_kwh", ECONOMIC_BUCKET_KWH) or moved(
        "grid_target_kwh", ECONOMIC_BUCKET_KWH
    ):
        return int(previous.get("revision", 1)) + 1
    if previous.get("window_end") != current.get("window_end"):
        return int(previous.get("revision", 1)) + 1
    return int(previous.get("revision", 1))


def economic_as_dict(
    outcome: EconomicOutcome | None,
    *,
    execution_blocked_reason: str,
    table_max_power_kw: float = 0.0,
    table_max_charge_kw: float = 0.0,
    table_max_discharge_kw: float = 0.0,
    configured_charge_kw: float = 0.0,
    configured_discharge_kw: float = 0.0,
    bucket_rule: str = ECONOMIC_BUCKET_RULE_CONSTANT,
    tomorrow_prices: str = ECONOMIC_TOMORROW_ABSENT,
    reserve_basis: str | None = None,
    reachability: Any = None,
    uncertainty: Any = None,
    bridge_kwh_now: float | None = None,
    actionable_interval_count: int = 0,
    edge_value_eur_per_kwh: float = 0.0,
    edge_creditable_kwh: float = float("inf"),
    minimum_trade_gain_eur: float = 0.0,
    grid_charge_margin_eur_per_kwh: float = 0.0,
    battery_throughput_cost_eur_per_kwh: float = 0.0,
    floor_energy_kwh: float = 0.0,
    #: The pack's measured stored energy, DC kWh, and the discharge efficiency the
    #: meter boundary is crossed at. Both supplied rather than derived: this
    #: function has no plan and no battery, and inventing either would be a figure
    #: that could disagree with the decision it is describing.
    stored_dc_kwh: float | None = None,
    discharge_efficiency: float = 1.0,
    bridge_requirement_kwh: float | None = None,
    pack_ceiling_kwh: float | None = None,
    execution_targets: list[dict[str, Any]] | None = None,
    realized: dict[str, Any] | None = None,
    realized_multi_day: dict[str, Any] | None = None,
    battery_return: dict[str, Any] | None = None,
    horizon_start: Any = None,
    horizon_end: Any = None,
    provenance: dict[str, Any] | None = None,
    unavailable_reason: str | None = None,
) -> dict[str, Any]:
    """Return the bounded diagnostics form.

    Counts, totals, edges, status and at most eight runs. Never the per-interval
    trajectory: a hundred and ninety-two rows would breach the sixteen-entry
    ceiling every list in this payload is held to, and a truncated one would read
    as a short horizon rather than as a clipped payload.
    """
    if outcome is None or not outcome.available:
        return {
            "available": False,
            "unavailable_reason": (
                unavailable_reason
                or (outcome.unavailable_reason if outcome else None)
                or ECONOMIC_UNAVAILABLE_HORIZON_EMPTY
            ),
            "model_version": ECONOMIC_MODEL_VERSION,
            "decides_nothing": ECONOMIC_DECIDES_NOTHING,
        }

    desired = outcome.desired
    runs = desired.runs[:MAX_ECONOMIC_RUNS_REPORTED]
    payload: dict[str, Any] = {
        "available": True,
        "unavailable_reason": None,
        "model_version": ECONOMIC_MODEL_VERSION,
        "decides_nothing": ECONOMIC_DECIDES_NOTHING,
        "desired": {
            "action": outcome.action,
            "reason": outcome.reason,
            "power_kw": _round_kw(desired.power_kw),
            "energy_kwh": _round_kwh(
                0.0
                if desired.published_run is None
                else desired.published_run.energy_kwh
            ),
            "price_eur_kwh": outcome.price_eur_kwh,
            "totals": _plan_totals(desired),
        },
        "capability": {
            "action": outcome.capability_action,
            "gap_reason": outcome.capability_gap_reason,
            "power_kw": _round_kw(outcome.capability.power_kw),
            # **Both read the runtime, since beta.33.** This pair was a literal
            # ``False`` and a constant ``execution_unavailable`` -- correct in
            # beta.18, when nothing was sent, and a plain untruth from beta.24 on.
            # Publishing them side by side made the contradiction worse: the same
            # download showed a running dispatch and a capability block saying
            # execution was unavailable.
            "execution_available": CONTROL_EXECUTION_AVAILABLE,
            "execution_blocked_reason": execution_blocked_reason,
            "permitted_actions": sorted(outcome.capability.permitted),
            "totals": _plan_totals(outcome.capability),
        },
        "forgone": {
            "economic_value_forgone_eur": _round_eur(
                outcome.economic_value_forgone_eur
            ),
            "rule": (
                "what the missing actuators cost: the desired plan's advantage "
                "over the plan implemented primitives could achieve"
            ),
        },
        "horizon": {
            "start": None if horizon_start is None else horizon_start.isoformat(),
            "end": None if horizon_end is None else horizon_end.isoformat(),
            "intervals": outcome.horizon.intervals,
            "limited_by": outcome.horizon.limited_by,
            # Whether tomorrow is in the horizon at all, from what the source has
            # actually published. Never from a clock: there is no publication
            # time in this integration, and inventing one would turn a data
            # question into a scheduling assumption.
            "tomorrow_prices": tomorrow_prices,
            # What Phase 7 says about its own tail. "truncated" means its final
            # requirements are *lower bounds* because the drawdown window ran off
            # the end of the forecast -- which is why the reserve alone cannot
            # serve as a terminal condition, and why the bound above exists.
            "reserve_basis": reserve_basis,
            # The energy the same Phase-7 recursion asks for at the horizon's end
            # when the forecast is extended a day, in kWh. Physics only: forecast
            # load less usable production, through the same clamp. Published to
            # be *measured*, and consumed by nothing -- on synthetic shapes it
            # runs 15.7 kWh in summer and 33-61 kWh in winter against a 22 kWh
            # pack, so it cannot be a bound, and pretending otherwise would make
            # every winter horizon infeasible.
            "bridge_requirement_kwh": _round_kwh(bridge_requirement_kwh),
            "bridge_exceeds_pack": (
                None
                if bridge_requirement_kwh is None
                else pack_ceiling_kwh is not None
                and bridge_requirement_kwh > pack_ceiling_kwh
            ),
        },
        # **What the planner actually obeyed, and what it valued.** Published
        # whole rather than as a single number, because the whole point of beta.31
        # is that a reader must be able to tell a physical bound from a price.
        "planning": {
            "reserve_semantics": (
                None if reachability is None else reachability.semantics
            ),
            "reachability_now_dc_kwh": (
                None
                if reachability is None
                else _round_kwh(reachability.required_now_dc_kwh)
            ),
            # **Where the curve actually binds**, which is rarely the head. A
            # reader who sees only the head figure will conclude that a purchase
            # was discretionary when it was not.
            "reachability_peak_dc_kwh": (
                None
                if reachability is None
                else _round_kwh(reachability.peak_required_dc_kwh)
            ),
            "reachability_peak_interval": (
                None if reachability is None else reachability.peak_required_interval
            ),
            "hard_floor_dc_kwh": (
                None if reachability is None else _round_kwh(floor_energy_kwh)
            ),
            "bridge_kwh_now": _round_kwh(bridge_kwh_now),
            # **The surplus, with the floor counted exactly once.** An earlier draft
            # published ``stored - floor - reachability_now``, which subtracts the
            # floor twice: ``reserve.py`` computes ``required = floor + deficit``,
            # and production calls it a second time at ``floor + margin``, so
            # ``reachability_now`` already *contains* both. Live figures:
            # 14.77 stored, 4.32 floor, 5.13 reachable -> the surplus is
            # 14.77 - 5.13 = 9.64 DC, and the wrong form gave 5.32.
            "exportable_surplus_dc_kwh": (
                None
                if reachability is None or stored_dc_kwh is None
                else _round_kwh(
                    max(0.0, stored_dc_kwh - reachability.required_now_dc_kwh)
                )
            ),
            "exportable_surplus_ac_kwh": (
                None
                if reachability is None or stored_dc_kwh is None
                else _round_kwh(
                    max(0.0, stored_dc_kwh - reachability.required_now_dc_kwh)
                    * discharge_efficiency
                )
            ),
            # **Published separately and explicitly not the surplus.** It ignores
            # the uncertainty margin, so a reader who subtracted one from the other
            # would be subtracting the margin twice. Both appear, both named.
            "deliverable_above_floor_ac_kwh": (
                None
                if stored_dc_kwh is None
                else _round_kwh(
                    max(0.0, stored_dc_kwh - floor_energy_kwh) * discharge_efficiency
                )
            ),
            "surplus_rule": (
                "exportable_surplus = stored - reachability_now, and nothing else. "
                "reachability_now already contains the hard floor and the "
                "uncertainty margin, so subtracting either again double counts it. "
                "deliverable_above_floor_ac_kwh is a different figure: it ignores "
                "the margin and is not the surplus"
            ),
            "forecast_uncertainty_protection_kwh": (
                None if uncertainty is None else _round_kwh(uncertainty.total_dc_kwh)
            ),
            "forecast_uncertainty_role": (
                "provenance of reachability_now, never a further subtraction"
            ),
            # **The evidence the protection is built from, published in full.**
            # Every figure here already existed and was read by nobody who could
            # act on it. ``error_persistence`` is new in beta.32 and is the answer
            # to a question no assumption could settle: an allowance for cumulative
            # error over n intervals grows as ``mae * sqrt(n)`` if the errors are
            # independent and as ``mae * n`` if they are perfectly persistent, and
            # neither is defensible -- beta.31's implicit sqrt(n) is why its
            # statistical term was inert at 0.06 * sqrt(48) = 0.42 kWh against a
            # 21.6 kWh pack. The window's own rows hold the answer, so it is
            # measured, and no free statistical constant is introduced.
            "forecast_evidence": (
                None
                if outcome.forecast_risk is None
                else {
                    "bias_kwh": _round_kwh(outcome.forecast_risk.bias_kwh),
                    "mae_kwh": _round_kwh(outcome.forecast_risk.mae_kwh),
                    "mae_modelled_kwh": _round_kwh(
                        outcome.forecast_risk.mae_modelled_kwh
                    ),
                    "mae_filled_kwh": _round_kwh(outcome.forecast_risk.mae_filled_kwh),
                    "error_persistence": (
                        None
                        if outcome.forecast_risk.error_persistence is None
                        else round(outcome.forecast_risk.error_persistence, 4)
                    ),
                    "adaptation_ratio": (
                        None
                        if outcome.forecast_risk.adaptation_ratio is None
                        else round(outcome.forecast_risk.adaptation_ratio, 4)
                    ),
                    "today_interval_count": outcome.forecast_risk.today_interval_count,
                    # Which rung of the cascade the allowance actually used, so a
                    # reader can tell a mature installation from a thin one without
                    # inferring it from the size of the number.
                    "allowance_basis": (
                        "bias_and_persistent_mae"
                        if outcome.forecast_risk.error_persistence is not None
                        and outcome.forecast_risk.bias_kwh is not None
                        else "bias_and_mae"
                        if outcome.forecast_risk.bias_kwh is not None
                        else "mae_only"
                        if outcome.forecast_risk.mae_kwh is not None
                        else "none"
                    ),
                    "provenance_split_rule": (
                        "mae_modelled_kwh and mae_filled_kwh are null on the "
                        "refresh path by design: they live on WindowMetrics, which "
                        "needs a partition load, and the refresh must not touch "
                        "disk. the allowance falls back to the pooled mae_kwh, "
                        "which is the honest figure the cheap path can establish"
                    ),
                    "rule": (
                        "err(k) = max(0, -bias) + rho * mae. one-sided, because "
                        "only under-prediction can strand the pack -- bias is "
                        "positive when the model over-predicts. rho absent means "
                        "rho = 1, the conservative end: sparse history yields "
                        "*more* protection, never zero"
                    ),
                }
            ),
            "actionable_intervals": actionable_interval_count,
            "grid_credit_intervals": (
                None if reachability is None else reachability.grid_credit_intervals
            ),
            "uncertainty": None if uncertainty is None else uncertainty.as_dict(),
            "edge_value_eur_kwh": _round_eur(edge_value_eur_per_kwh),
            "edge_creditable_kwh": (
                None
                if edge_creditable_kwh == float("inf")
                else _round_kwh(edge_creditable_kwh)
            ),
            "edge_energy_kwh": _round_kwh(desired.edge_energy_kwh),
            "edge_value_eur": _round_eur(desired.edge_value_eur),
            "battery_throughput_kwh": _round_kwh(desired.battery_throughput_kwh),
            "battery_throughput_cost_eur": _round_eur(
                desired.battery_throughput_cost_eur
            ),
            # **Which counterfactual every marginal euro figure was measured
            # against.** ``docs/ARCHITECTURE.md`` has asserted since Phase 2 that
            # baseline self-consumption is real in the default configuration, and
            # until beta.32 nothing checked -- the only measurement in the codebase
            # detects the *charge* direction. The idle counterfactual charged the
            # house full import price for an interval whose real import may be zero.
            #
            # It matters beyond reporting: ``unavoidable_import`` feeds
            # ``grid_charge_kwh``, which is the basis for the grid-charge margin, so
            # an overstated unavoidable import *understates* the margin and biases
            # the plan toward charging too readily.
            "counterfactual": {
                "basis": (
                    COUNTERFACTUAL_AMBIENT_SELF_CONSUMPTION
                    if outcome.ambient_self_consumption_modelled
                    else COUNTERFACTUAL_IDLE_IMPORT
                ),
                "ambient_self_consumption_modelled": (
                    outcome.ambient_self_consumption_modelled
                ),
                "rule": (
                    "with ambient self-consumption unmodelled every published euro "
                    "figure is byte-identical to beta.31, so an installation where "
                    "the inverter does not self-consume sees no change at all. "
                    "unknown means not modelled: the optimistic error would be a "
                    "plan that believes the house is fed for free"
                ),
                "deferred": (
                    "the state *transition* is not corrected, and the reason is "
                    "recorded rather than left implicit: 0.105 kWh DC of ambient "
                    "discharge against a 0.264 kWh lattice bucket is not "
                    "representable, and _move_to discards clamp-reduced moves"
                ),
            },
            "gates": {
                "minimum_trade_gain_eur": minimum_trade_gain_eur,
                "grid_charge_margin_eur_per_kwh": grid_charge_margin_eur_per_kwh,
                "battery_throughput_cost_eur_per_kwh": (
                    battery_throughput_cost_eur_per_kwh
                ),
                "bases_rule": (
                    "three disjoint bases and they must stay disjoint: the trade "
                    "gain is per discretionary run, the grid-charge margin is per "
                    "kWh of grid-caused charging, the throughput cost is per kWh "
                    "of movement in either direction. none of the three is a "
                    "degradation model, and setting two of them to depreciation "
                    "would charge the buy side twice"
                ),
            },
            # ------------------------------------------------ beta.32
            #
            # **The export permission, and the four quantities it must not become.**
            # Two booleans each rather than one, because initiating a purchase and
            # enlarging an already-triggered one are different powers.
            "export_permission": {
                "active": bool(outcome.export_free),
                "export_floor_dc_kwh": [
                    _round_kwh(value) for value in outcome.export_floor_kwh[:12]
                ],
                # **The requirement before the capacity clamp, since beta.34.**
                # A household can genuinely need more than its pack can hold; that
                # is a true statement and it stays visible here. What it may not
                # do is become an export decision, because a test no reachable
                # state can pass is not evidence about any particular sale. The
                # live installation published 23.09 against a 21.6 kWh pack on
                # 2026-08-29 and sold nothing all day.
                "export_floor_raw_dc_kwh": [
                    _round_kwh(value) for value in outcome.export_floor_raw_kwh[:12]
                ],
                "export_floor_clamped": bool(
                    outcome.export_floor_raw_kwh
                    and outcome.export_floor_raw_kwh[0]
                    > outcome.export_floor_kwh[0] + 1e-9
                ),
                "protect_price_eur_per_kwh": [
                    None if value is None else _round_eur(value)
                    for value in outcome.protect_price_eur_per_kwh[:12]
                ],
                "export_free": list(outcome.export_free[:12]),
                "upper_net_demand_ac_kwh": [
                    _round_kwh(value) for value in outcome.upper_net_demand_ac_kwh[:12]
                ],
                "survival_window_end": outcome.survival_window_end,
                "survival_window_basis": outcome.survival_window_basis,
                "survival_window_quarters": max(0, outcome.survival_window_end),
                "adaptation_ratio_applied": _round_eur(
                    outcome.adaptation_ratio_applied
                ),
                "adaptation_clipped": outcome.adaptation_clipped,
                # **The counterfactual that keeps it honest, in two halves.**
                # Cash out and inventory in, stated separately: netting them is
                # what let beta.33 publish -1.3259 for a permission that had cost
                # the household 1.46 EUR of cash that horizon. See
                # ``EconomicOutcome.export_gate_cost_eur`` for the measurement.
                "export_gate_cost_eur": _round_eur(outcome.export_gate_cost_eur),
                "export_gate_cost_basis": (
                    "metered cash only -- import cost, export revenue, switching "
                    "fees, grid-charge margin and throughput cost. the terminal "
                    "value of energy left in the pack is deliberately excluded "
                    "and reported beside it as export_gate_retained_kwh"
                ),
                "export_gate_withheld_kwh": _round_kwh(
                    outcome.export_gate_withheld_kwh
                ),
                "export_gate_retained_kwh": _round_kwh(
                    outcome.export_gate_retained_kwh
                ),
                "selected_export_energy_kwh": _round_kwh(
                    sum(entry.grid_export_kwh for entry in desired.intervals)
                ),
                "rule": (
                    "a permission on a caused-export delta and nothing else. it "
                    "never enters a violation term, never gates a hold, a charge "
                    "or a load-serving discharge, and never changes the reserve "
                    "curve -- so self-consumption is never gated and the pack can "
                    "always reach its floor feeding the house. the price test "
                    "compares two prices at the same grid boundary with no "
                    "efficiency: one DC kWh held avoids p_import * eta_d and the "
                    "same kWh exported earns p_export * eta_d, so it cancels"
                ),
            },
            "purchase_powers": {
                "physical_reachability_now_dc_kwh": {
                    "value": (
                        None
                        if reachability is None
                        else _round_kwh(reachability.required_now_dc_kwh)
                    ),
                    "can_initiate_grid_purchase": True,
                    "can_increase_triggered_grid_purchase": True,
                },
                "safety_bridge_kwh": {
                    "value": _round_kwh(bridge_kwh_now),
                    "can_initiate_grid_purchase": True,
                    "can_increase_triggered_grid_purchase": True,
                },
                "safety_anti_churn_buffer_kwh": {
                    "value": _round_kwh(outcome.anti_churn_buffer_kwh),
                    # The whole point of the category: no bridge, no bump.
                    "can_initiate_grid_purchase": False,
                    "can_increase_triggered_grid_purchase": True,
                    "released_for_household_use_after_buy": True,
                },
                "economic_survival_to_refill_kwh": {
                    "value": (
                        None
                        if not outcome.export_floor_kwh
                        else _round_kwh(outcome.export_floor_kwh[0])
                    ),
                    "raw_value": (
                        None
                        if not outcome.export_floor_raw_kwh
                        else _round_kwh(outcome.export_floor_raw_kwh[0])
                    ),
                    "can_initiate_grid_purchase": False,
                    "can_increase_triggered_grid_purchase": False,
                },
                "physical_reserve_head_dc_kwh": _round_kwh(
                    outcome.physical_reserve_head_kwh
                ),
                "enforced_reserve_head_dc_kwh": _round_kwh(
                    outcome.enforced_reserve_head_kwh
                ),
                "enforced_reserve_equals_physical_beyond_head": True,
                "rule": (
                    "only physical reachability may *initiate* a Safety Buy. the "
                    "anti-churn extension may enlarge one already triggered and is "
                    "zero whenever the bridge is zero, vanishes from the enforced "
                    "head on the refresh after the buy lands, and is then free for "
                    "household self-consumption. the survival figure and the "
                    "export protection can do neither"
                ),
            },
            "rule": (
                "bridge_kwh_now is the only compulsory purchase: max(0, "
                "reachability_now - stored). zero means nothing is compulsory and "
                "every further kWh must clear the economic gates. the reserve "
                "here contains physics only -- it never prefers a cheap refill to "
                "a dear one, which is the objective's job"
            ),
        },
        "reserve": {
            "violation_kwh_intervals": _round_kwh(desired.violation_kwh),
            "worst_shortfall_kwh": _round_kwh(desired.worst_shortfall_kwh),
            "first_violation_interval": desired.first_violation_index,
            "irreducible": desired.violation_kwh > 0.0,
            "reserve_above_capacity_kwh": _round_kwh(
                outcome.reserve_above_capacity_kwh
            ),
            "reserve_protection_cost_eur": _round_eur(
                outcome.reserve_protection_cost_eur
            ),
            "quantisation_margin_kwh": outcome.bucket_kwh,
            "safety_buy_ac_kwh": _round_kwh(outcome.safety_buy_ac_kwh),
            "rule": (
                "reserve feasibility is compared before economics, so a "
                "shortfall can never unlock a profitable export. The planning "
                "requirement is quantised up to a bucket, so at most one bucket "
                "too much is protected and a violation is always an exact "
                "multiple of it"
            ),
        },
        "terminal": {
            "floor_kwh": _round_kwh(desired.terminal_floor_kwh),
            "basis": TERMINAL_BASIS,
            "binding": desired.terminal_binding,
            # Absent, and absent on purpose. beta.16 and beta.17 priced a
            # hold-end terminal constraint against a relaxed re-solve; beta.18
            # removed that constraint, so there is no comparison left to make.
            # Publishing zeroes would say the constraint is free rather than
            # gone.
            "first_run_changed": outcome.terminal_first_run_changed,
            "near_field_cost_eur": _round_eur(outcome.terminal_near_field_cost_eur),
            "plan_cost_eur": _round_eur(outcome.terminal_plan_cost_eur),
            "plan_import_kwh": _round_kwh(outcome.terminal_plan_import_kwh),
            "plan_cost_rule": (
                "null since beta.18. these figures priced a hold-trajectory "
                "terminal constraint that no longer exists: it duplicated "
                "reserve semantics, collapsed to the current state of charge on a "
                "flat idle horizon, and ratcheted upward across refreshes. the "
                "dynamic reserve is now the only physical floor, and documents "
                "written by beta.16 or beta.17 still read back with their "
                "recorded values"
            ),
            "rule": (
                "the configured physical floor, and nothing else. until beta.18 "
                "this was the idle trajectory's endpoint, which on a horizon "
                "with no surplus production ahead is simply the current state of "
                "charge -- so it forbade net discharge rather than forbidding "
                "dumping, and ratcheted upward as the pack charged. the pointwise "
                "dynamic reserve is the authoritative requirement, and its own "
                "forecast outlives the price horizon, so it is substantial "
                "exactly where the prices stop. energy above it is discretionary"
            ),
        },
        # What a future Stage B would consume, and what today actually cost.
        # Neither is read by anything in this release: there is no Stage B, no
        # actuator behind the targets, and the realised figures are measurements
        # rather than inputs. They are published so the contract can be written
        # against and the arithmetic checked.
        "execution_targets": execution_targets or [],
        "execution_contract_rule": (
            "advisory. one target per planned run, addressed by absolute instants "
            "rather than horizon indices so identity survives replanning, with "
            "the battery-side and grid-side quantities in separate fields so a "
            "consumer cannot mistake one boundary for the other. nothing in "
            "the Stage B controller consumes these; only an authorised charge "
            "is executable"
        ),
        "realized": realized or {"available": False, "reason": "not_computed"},
        # **The same ledger, unbound from the civil day. beta.35.** A pack charged
        # overnight and sold the next evening is one economic position, and a view
        # that resets at midnight cannot describe it.
        "realized_window": (
            realized_multi_day or {"available": False, "reason": "not_computed"}
        ),
        # **What the pack has recovered of what it cost, and over which days.
        # beta.42.** Published here as well as on its entity because the coverage of
        # a lifetime figure -- which days it seals, which past days it does not
        # cover, and which price basis each leg used -- is what a support download is
        # read for.
        "battery_return": (
            battery_return or {"available": False, "reason": "not_computed"}
        ),
        "solver": {
            "buckets": outcome.buckets,
            "bucket_kwh": outcome.bucket_kwh,
            "table_ms": round(outcome.table_ms, 1),
            "solve_ms": round(outcome.solve_ms, 1),
            # **Counted, not asserted. beta.35.** This was a literal ``4`` while
            # six passes ran, which is the shape of every reporting defect this
            # project has met: a figure that was true once and has been agreeing
            # with nothing ever since. Three passes always run; the rest are
            # conditional, so the honest number is the one this refresh actually
            # performed.
            "solves": outcome.solve_count,
            # **Corrected in beta.42, and by exactly the defect the ``solves``
            # count above was fixed for.** This claimed three unconditional passes
            # where four run, and named ``coverage`` nowhere at all -- so the string
            # explaining the pass structure was the one thing in this block that
            # misdescribed it. The count beside it was honest; the sentence was not.
            "solve_rule": (
                "every pass is executor-bound and none touches the event loop. "
                "four run unconditionally -- desired, capability, reserve-relaxed "
                "and coverage -- and the remainder are conditional: the ungated "
                "pass the export permission is built from, the audit baseline "
                "re-solve after an anti-churn head bump, the Shadow-only legacy "
                "comparison, and the beta.35 terminal-value counterfactual. the "
                "four are kept separate on purpose rather than fused into one "
                "objective: relaxed is what makes a Safety Buy attributable, "
                "coverage is what makes coverage sound by construction, and "
                "ungated is what prices the export permission. solve_ms is the "
                "wall time of all of them"
            ),
            # The largest AC power a single transition can express, per
            # direction. beta.16 published only the larger of the two, which hid
            # an asymmetry reaching thirty per cent on a small-power pack.
            "max_representable_power_kw": table_max_power_kw,
            "max_representable_charge_kw": table_max_charge_kw,
            "max_representable_discharge_kw": table_max_discharge_kw,
            "configured_charge_kw": configured_charge_kw,
            "configured_discharge_kw": configured_discharge_kw,
            "bucket_rule": bucket_rule,
            "power_limit_rule": (
                "quantisation, not a configured limit and not a clamp fault: the "
                "next bucket up would need more AC power than the inverter "
                "allows, so the clamp reduces it and the move is discarded. "
                "beta.17 chooses the bucket to divide a maximum-power quarter "
                "exactly where it can do so without regressing either direction, "
                "without collapsing energy resolution and without growing the "
                "state count; bucket_rule says which rule produced this lattice"
            ),
        },
        "legacy_comparison": _legacy_comparison(outcome),
        # beta.35. What the pack is worth and what the horizon's edge is worth --
        # the two halves of "should this energy be held, spent or sold".
        "stored_value": _stored_value_as_dict(outcome),
        "terminal_value": _terminal_value_as_dict(outcome),
        "runs": _runs_as_dicts(outcome, desired, runs),
        # **The campaigns, beside the runs and not instead of them.** A run is the
        # honest per-interval record of what the battery was doing; a campaign is
        # the unit the switching fee was charged against, and the unit the user made
        # one decision about. Measured on the live 17:45 horizon: the DP flagged
        # three run-state transitions and ``runs_from`` published fifteen label
        # slices, with ``charged_switching_fee`` false on every artefact split.
        "campaigns": _campaigns_as_dicts(desired, discharge_efficiency),
        # **What the gate withheld, named.** See ``_rejected_campaigns``.
        "rejected_campaigns": _rejected_campaigns(outcome),
        "campaign_counts": {
            "economic_campaign_count": len(desired.campaigns),
            "buy_campaign_count": sum(
                1
                for campaign in desired.campaigns
                if campaign.direction == ECONOMIC_DIRECTION_CHARGE
            ),
            "sell_campaign_count": sum(
                1
                for campaign in desired.campaigns
                if campaign.direction == ECONOMIC_DIRECTION_DISCHARGE
                and campaign.objective_kwh > 0.0
            ),
            # **Published, because buy + sell does not equal the total and a reader
            # will otherwise file a bug.** A discharge campaign whose segments are
            # all ``serve_load`` sells nothing: it is self-consumption, which is
            # inverter behaviour and not an event.
            "serve_load_campaign_count": sum(
                1
                for campaign in desired.campaigns
                if campaign.direction == ECONOMIC_DIRECTION_DISCHARGE
                and campaign.objective_kwh <= 0.0
            ),
            "campaign_count_rule": (
                "grouped on the DP's own contiguous run state, so "
                "len(campaigns) == direction_changes by construction -- which is "
                "the proof this layer changed no decision. buy + sell does not sum "
                "to the total: a discharge campaign that sells nothing is a "
                "self-consumption campaign and is counted on its own"
            ),
        },
        "runs_total": len(desired.runs),
        "basis": ECONOMIC_BASIS,
    }
    if provenance is not None:
        payload["provenance"] = provenance
    return payload


# -- fingerprints and evidence ----------------------------------------------


def _digest(payload: Any) -> str:
    """Return a short stable digest of a canonical JSON payload."""
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()[
        :ECONOMIC_FINGERPRINT_CHARS
    ]


def fingerprint_economic(
    *,
    price_fingerprint: str | None,
    load_fingerprint: str | None,
    pv_fingerprint: str | None,
    reserve_fingerprint: str | None,
    config_fingerprint: str,
    settings_fingerprint: str,
) -> str:
    """Return the digest that decides whether to store a snapshot.

    Keyed on the **inputs**, never on the plan. The plan is a function of the
    interval it is asked from -- the horizon starts at the next boundary -- so it
    differs every quarter-hour even when nothing has changed, and a digest over it
    would store ninety-six documents a day and break the rule that a refresh
    reproducing what it produced fifteen minutes ago costs no I/O. The reserve
    layer learned this the hard way; this inherits the lesson rather than
    repeating it.
    """
    return _digest(
        {
            "model_version": ECONOMIC_MODEL_VERSION,
            "price": price_fingerprint,
            "load": load_fingerprint,
            "pv": pv_fingerprint,
            "reserve": reserve_fingerprint,
            "config": config_fingerprint,
            "settings": settings_fingerprint,
        }
    )


def fingerprint_settings(
    *,
    minimum_trade_gain_eur: float,
    grid_charge_margin_eur_per_kwh: float,
    battery_throughput_cost_eur_per_kwh: float,
    allow_grid_charging: bool,
    allow_battery_export: bool,
    bucket_kwh: float,
) -> str:
    """Return a digest of the economic settings a plan rests on.

    Separate from the battery-configuration digest because these are the user's
    *economic* choices rather than their hardware, and a later phase asking "why
    did it want that" needs to know which threshold was in force.

    **All three economic terms are required arguments, and beta.31 added the two
    that were missing.** Until then this digest covered only the fixed per-run
    threshold, so two installations differing by a whole per-kWh margin produced
    the *same* fingerprint -- which means a recorded decision could not be
    replayed, because the settings it was made under were not recoverable from
    the evidence. They are keyword-only and **have no defaults** on purpose: a
    parameter with a default is a setting a future caller can silently drop, and
    that is exactly how ``grid_charge_margin_eur_per_kwh`` spent a release doing
    nothing.
    """
    return _digest(
        {
            "minimum_trade_gain_eur": minimum_trade_gain_eur,
            "grid_charge_margin_eur_per_kwh": grid_charge_margin_eur_per_kwh,
            "battery_throughput_cost_eur_per_kwh": (
                battery_throughput_cost_eur_per_kwh
            ),
            "allow_grid_charging": allow_grid_charging,
            "allow_battery_export": allow_battery_export,
            "bucket_kwh": bucket_kwh,
            "model_version": ECONOMIC_MODEL_VERSION,
        }
    )


@dataclass(frozen=True, slots=True)
class EconomicSnapshot:
    """What Phase 8 believed, at one instant. Scalars only.

    Why record it when nothing in this release learns from it: the *economic
    settings and the actuator capability* a plan was computed under are not
    recoverable afterwards. Prices, load, production and the reserve are already
    persisted, so the arithmetic is reproducible -- but a threshold the user
    changed, or an opt-in they turned on, would otherwise make every earlier plan
    unverifiable.

    No outcome half. What a plan *actually* cost needs measured grid flows, which
    this release begins recording separately and which Phase 9 will score against.
    """

    issued_at: Any
    target_day: Any
    tz_key: str

    available: bool
    unavailable_reason: str | None

    desired_action: str
    capability_action: str
    reason: str
    execution_blocked_reason: str

    desired_value_eur: float | None
    capability_value_eur: float | None
    value_forgone_eur: float | None
    reserve_protection_cost_eur: float | None

    violation_kwh: float
    safety_buy_ac_kwh: float
    terminal_floor_kwh: float
    terminal_binding: bool

    horizon_intervals: int
    horizon_limited_by: str
    bucket_kwh: float

    price_fingerprint: str | None
    load_fingerprint: str | None
    pv_fingerprint: str | None
    reserve_fingerprint: str | None
    config_fingerprint: str
    settings_fingerprint: str

    fingerprint: str
    model_version: int = ECONOMIC_MODEL_VERSION
    #: What ending the horizon at the hold endpoint cost, and the grid import it
    #: was responsible for. Persisted for the same reason the reserve's own
    #: protection cost is: a constraint that can quietly cost money needs its
    #: price recoverable afterwards, or a later decision about it rests on memory.
    terminal_plan_cost_eur: float | None = None
    terminal_plan_import_kwh: float | None = None
    terminal_first_run_changed: bool | None = None
    #: The lattice this plan was solved on, beyond the bucket size already stored
    #: above. beta.17 chooses the bucket per installation instead of fixing it, so
    #: a figure recorded before the upgrade and one recorded after can differ by
    #: up to one bucket for no reason other than the grid it was quantised on.
    #: Persisting the rule and both directional peaks is what makes that
    #: explicable from the document itself rather than by recomputation -- and
    #: recomputation is exactly what is unavailable later, because the chosen
    #: lattice depends on limits the user may since have changed.
    bucket_rule: str | None = None
    max_representable_charge_kw: float | None = None
    max_representable_discharge_kw: float | None = None
    #: How many times the battery actually changed direction. Stored beside the
    #: plan because the run count over-states it and a later reader cannot
    #: recompute the difference from scalars alone.
    direction_changes: int = 0
    #: **The Economic Value scalars. beta.37, and the reason this store is where the
    #: thirty days live.**
    #:
    #: The decision-time half of a comparison a later release can complete against
    #: measured outcomes, and the half that cannot be recovered afterwards: prices are
    #: revised, forecasts are replaced, and the pack moves. Written change-triggered
    #: on the input fingerprint like every other snapshot family, so a quiet day costs
    #: one row rather than ninety-six near-identical ones -- which is what makes a
    #: month of evidence affordable in a partitioned document.
    #:
    #: Additive. A document from any earlier release simply has none of them, and they
    #: are **not** back-filled: they were not computed then, and making old and new
    #: figures look continuous would be a fabrication.
    decision_advantage_eur: float | None = None
    advantage_cash_eur: float | None = None
    counterfactual_cost_eur: float | None = None
    stored_energy_marginal_value_eur_kwh: float | None = None
    marginal_value_unavailable_reason: str | None = None
    terminal_edge_value_eur_kwh: float | None = None
    stored_energy_dc_kwh: float | None = None
    head_run_state: int | None = None
    reason_code: str | None = None
    today_interval_value_eur: float | None = None
    tomorrow_interval_value_eur: float | None = None
    tomorrow_prices_known: bool | None = None
    actionable_intervals: int | None = None
    comparator_model: str | None = None
    state_unavailable_reason: str | None = None

    def to_dict(self) -> dict[str, Any]:
        """Return the compact serialisable form, matching the sibling families."""
        return {
            "at": self.issued_at.isoformat(),
            "tz": self.tz_key,
            "a": 1 if self.available else 0,
            "ur": self.unavailable_reason,
            "da": self.desired_action,
            "ca": self.capability_action,
            "rs": self.reason,
            "eb": self.execution_blocked_reason,
            "dv": self.desired_value_eur,
            "cv": self.capability_value_eur,
            "fg": self.value_forgone_eur,
            "rp": self.reserve_protection_cost_eur,
            # Renamed in beta.17 from ``tpc``/``tpi``. The old keys said
            # "protection cost" for a figure that is a whole-horizon plan
            # difference and not realised money, and it was read as the latter.
            "tplc": self.terminal_plan_cost_eur,
            "tpli": self.terminal_plan_import_kwh,
            "tfrc": self.terminal_first_run_changed,
            "br": self.bucket_rule,
            "mrc": self.max_representable_charge_kw,
            "mrd": self.max_representable_discharge_kw,
            "dc": self.direction_changes,
            # beta.37, short-keyed like every other field here because a month of
            # partitions is read by a machine and written on every issuance.
            "eva": self.decision_advantage_eur,
            "evc": self.advantage_cash_eur,
            "evcf": self.counterfactual_cost_eur,
            "evm": self.stored_energy_marginal_value_eur_kwh,
            "evmr": self.marginal_value_unavailable_reason,
            "evte": self.terminal_edge_value_eur_kwh,
            "evs": self.stored_energy_dc_kwh,
            "evhr": self.head_run_state,
            "evrc": self.reason_code,
            "evtd": self.today_interval_value_eur,
            "evtm": self.tomorrow_interval_value_eur,
            "evtk": self.tomorrow_prices_known,
            "evai": self.actionable_intervals,
            "evcm": self.comparator_model,
            "evur": self.state_unavailable_reason,
            "vi": self.violation_kwh,
            "sb": self.safety_buy_ac_kwh,
            "tf": self.terminal_floor_kwh,
            "tb": 1 if self.terminal_binding else 0,
            "n": self.horizon_intervals,
            "lb": self.horizon_limited_by,
            "bk": self.bucket_kwh,
            "pf": self.price_fingerprint,
            "lf": self.load_fingerprint,
            "vf": self.pv_fingerprint,
            "rf": self.reserve_fingerprint,
            "cf": self.config_fingerprint,
            "sf": self.settings_fingerprint,
            "f": self.fingerprint,
            "mv": self.model_version,
        }

    @classmethod
    def from_dict(cls, target_day: date, raw: Any) -> EconomicSnapshot | None:
        """Rebuild a snapshot, or return ``None`` when the entry is unusable."""
        if not isinstance(raw, Mapping):
            return None
        stamp = raw.get("at")
        if not isinstance(stamp, str) or not stamp:
            return None
        try:
            issued = datetime.fromisoformat(stamp)
        except ValueError:
            return None
        if issued.tzinfo is None:
            return None
        tz_key = raw.get("tz")
        return cls(
            issued_at=issued,
            target_day=target_day,
            tz_key=tz_key if isinstance(tz_key, str) and tz_key else "UTC",
            available=bool(raw.get("a")),
            unavailable_reason=(raw["ur"] if isinstance(raw.get("ur"), str) else None),
            desired_action=str(raw.get("da") or ECONOMIC_ACTION_HOLD),
            capability_action=str(raw.get("ca") or ECONOMIC_ACTION_HOLD),
            reason=str(raw.get("rs") or ECONOMIC_REASON_NO_ACTION),
            execution_blocked_reason=str(raw.get("eb") or ""),
            desired_value_eur=_finite(raw.get("dv")),
            capability_value_eur=_finite(raw.get("cv")),
            value_forgone_eur=_finite(raw.get("fg")),
            reserve_protection_cost_eur=_finite(raw.get("rp")),
            # Both spellings, so a beta.16 document reads back with every
            # figure intact rather than losing two of them to a rename.
            terminal_plan_cost_eur=_finite(
                raw.get("tplc") if "tplc" in raw else raw.get("tpc")
            ),
            terminal_plan_import_kwh=_finite(
                raw.get("tpli") if "tpli" in raw else raw.get("tpi")
            ),
            terminal_first_run_changed=(
                bool(raw["tfrc"]) if raw.get("tfrc") is not None else None
            ),
            # Absent in every document written before beta.17, and absent is the
            # honest answer for them: those plans were solved on the constant
            # bucket, but saying so here would be inferring it rather than
            # reading it.
            bucket_rule=raw.get("br") if isinstance(raw.get("br"), str) else None,
            max_representable_charge_kw=_finite(raw.get("mrc")),
            max_representable_discharge_kw=_finite(raw.get("mrd")),
            direction_changes=(raw["dc"] if isinstance(raw.get("dc"), int) else 0),
            # **Read defensively, and absent rather than zero.** A pre-beta.37
            # document has none of these, and a missing advantage is not an advantage
            # of nothing.
            decision_advantage_eur=_finite(raw.get("eva")),
            advantage_cash_eur=_finite(raw.get("evc")),
            counterfactual_cost_eur=_finite(raw.get("evcf")),
            stored_energy_marginal_value_eur_kwh=_finite(raw.get("evm")),
            marginal_value_unavailable_reason=(
                raw.get("evmr") if isinstance(raw.get("evmr"), str) else None
            ),
            terminal_edge_value_eur_kwh=_finite(raw.get("evte")),
            stored_energy_dc_kwh=_finite(raw.get("evs")),
            head_run_state=(raw["evhr"] if isinstance(raw.get("evhr"), int) else None),
            reason_code=(raw.get("evrc") if isinstance(raw.get("evrc"), str) else None),
            today_interval_value_eur=_finite(raw.get("evtd")),
            tomorrow_interval_value_eur=_finite(raw.get("evtm")),
            tomorrow_prices_known=(
                raw["evtk"] if isinstance(raw.get("evtk"), bool) else None
            ),
            actionable_intervals=(
                raw["evai"] if isinstance(raw.get("evai"), int) else None
            ),
            comparator_model=(
                raw.get("evcm") if isinstance(raw.get("evcm"), str) else None
            ),
            state_unavailable_reason=(
                raw.get("evur") if isinstance(raw.get("evur"), str) else None
            ),
            violation_kwh=_finite(raw.get("vi")) or 0.0,
            safety_buy_ac_kwh=_finite(raw.get("sb")) or 0.0,
            terminal_floor_kwh=_finite(raw.get("tf")) or 0.0,
            terminal_binding=bool(raw.get("tb")),
            horizon_intervals=(raw["n"] if isinstance(raw.get("n"), int) else 0),
            horizon_limited_by=str(raw.get("lb") or "unknown"),
            bucket_kwh=_finite(raw.get("bk")) or ECONOMIC_BUCKET_KWH,
            price_fingerprint=(raw["pf"] if isinstance(raw.get("pf"), str) else None),
            load_fingerprint=(raw["lf"] if isinstance(raw.get("lf"), str) else None),
            pv_fingerprint=(raw["vf"] if isinstance(raw.get("vf"), str) else None),
            reserve_fingerprint=(raw["rf"] if isinstance(raw.get("rf"), str) else None),
            config_fingerprint=str(raw.get("cf") or ""),
            settings_fingerprint=str(raw.get("sf") or ""),
            fingerprint=str(raw.get("f") or ""),
            model_version=(
                raw["mv"] if isinstance(raw.get("mv"), int) else ECONOMIC_MODEL_VERSION
            ),
        )


def _finite(value: Any) -> float | None:
    """Return a usable float, or ``None``. Booleans are refused."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    return number if math.isfinite(number) else None


def build_economic_snapshot(
    outcome: EconomicOutcome | None,
    *,
    issued_at: Any,
    target_day: Any,
    tz_key: str,
    execution_blocked_reason: str,
    config_fingerprint: str,
    settings_fingerprint: str,
    price_fingerprint: str | None = None,
    load_fingerprint: str | None = None,
    pv_fingerprint: str | None = None,
    reserve_fingerprint: str | None = None,
    unavailable_reason: str | None = None,
    economic_value: dict[str, Any] | None = None,
) -> EconomicSnapshot:
    """Return the snapshot for one refresh.

    ``economic_value`` is the payload :func:`economic_value_summary` produced for the
    same outcome, passed in rather than recomputed so the persisted figures and the
    published ones are the *same* derivation. ``None`` -- or an unavailable payload --
    leaves every beta.37 field absent, which is what an earlier document also looks
    like and is the honest state for a refresh that could form no comparison.
    """
    available = outcome is not None and outcome.available
    value = economic_value or {}
    valued = bool(value.get("available"))
    stored_block = value.get("stored_value") or {}
    return EconomicSnapshot(
        issued_at=issued_at,
        target_day=target_day,
        tz_key=tz_key,
        available=available,
        unavailable_reason=(
            None
            if available
            else (
                unavailable_reason
                or (outcome.unavailable_reason if outcome else None)
                or ECONOMIC_UNAVAILABLE_HORIZON_EMPTY
            )
        ),
        desired_action=outcome.action if available else ECONOMIC_ACTION_HOLD,
        capability_action=(
            outcome.capability_action if available else ECONOMIC_ACTION_HOLD
        ),
        reason=outcome.reason if available else ECONOMIC_REASON_NO_ACTION,
        execution_blocked_reason=execution_blocked_reason,
        desired_value_eur=(
            _round_eur(outcome.desired.expected_net_value_eur) if available else None
        ),
        capability_value_eur=(
            _round_eur(outcome.capability.expected_net_value_eur) if available else None
        ),
        value_forgone_eur=(
            _round_eur(outcome.economic_value_forgone_eur) if available else None
        ),
        reserve_protection_cost_eur=(
            _round_eur(outcome.reserve_protection_cost_eur) if available else None
        ),
        terminal_plan_cost_eur=(
            _round_eur(outcome.terminal_plan_cost_eur) if available else None
        ),
        terminal_plan_import_kwh=(
            _round_kwh(outcome.terminal_plan_import_kwh) if available else None
        ),
        terminal_first_run_changed=(
            outcome.terminal_first_run_changed if available else None
        ),
        bucket_rule=outcome.bucket_rule if available else None,
        max_representable_charge_kw=(
            round(outcome.max_representable_charge_kw, ECONOMIC_POWER_PRECISION)
            if available
            else None
        ),
        max_representable_discharge_kw=(
            round(outcome.max_representable_discharge_kw, ECONOMIC_POWER_PRECISION)
            if available
            else None
        ),
        direction_changes=(outcome.desired.direction_changes if available else 0),
        decision_advantage_eur=(
            value.get("decision_advantage_eur") if valued else None
        ),
        advantage_cash_eur=value.get("advantage_cash_eur") if valued else None,
        counterfactual_cost_eur=(
            (value.get("plan") or {}).get("counterfactual_cost_eur") if valued else None
        ),
        stored_energy_marginal_value_eur_kwh=(
            value.get("stored_energy_marginal_value_eur_kwh") if valued else None
        ),
        marginal_value_unavailable_reason=(
            value.get("marginal_value_unavailable_reason") if valued else None
        ),
        terminal_edge_value_eur_kwh=(
            value.get("terminal_edge_value_eur_kwh") if valued else None
        ),
        stored_energy_dc_kwh=value.get("stored_energy_kwh") if valued else None,
        head_run_state=stored_block.get("head_run_state") if valued else None,
        reason_code=value.get("reason_code") if valued else None,
        today_interval_value_eur=(
            value.get("today_interval_value_eur") if valued else None
        ),
        tomorrow_interval_value_eur=(
            value.get("tomorrow_interval_value_eur") if valued else None
        ),
        tomorrow_prices_known=(value.get("tomorrow_prices_known") if valued else None),
        actionable_intervals=value.get("actionable_intervals") if valued else None,
        comparator_model=value.get("comparator_model") if valued else None,
        # Present on both branches, because "why is there no state" is the question a
        # reader has about a row with no advantage in it.
        state_unavailable_reason=(
            None if valued else (value.get("unavailable_reason") or None)
        ),
        violation_kwh=(
            _round_kwh(outcome.desired.violation_kwh) or 0.0 if available else 0.0
        ),
        safety_buy_ac_kwh=(
            _round_kwh(outcome.safety_buy_ac_kwh) or 0.0 if available else 0.0
        ),
        terminal_floor_kwh=(
            _round_kwh(outcome.desired.terminal_floor_kwh) or 0.0 if available else 0.0
        ),
        terminal_binding=bool(available and outcome.desired.terminal_binding),
        horizon_intervals=outcome.horizon.intervals if available else 0,
        horizon_limited_by=outcome.horizon.limited_by if available else "unknown",
        bucket_kwh=outcome.bucket_kwh if available else ECONOMIC_BUCKET_KWH,
        price_fingerprint=price_fingerprint,
        load_fingerprint=load_fingerprint,
        pv_fingerprint=pv_fingerprint,
        reserve_fingerprint=reserve_fingerprint,
        config_fingerprint=config_fingerprint,
        settings_fingerprint=settings_fingerprint,
        fingerprint=fingerprint_economic(
            price_fingerprint=price_fingerprint,
            load_fingerprint=load_fingerprint,
            pv_fingerprint=pv_fingerprint,
            reserve_fingerprint=reserve_fingerprint,
            config_fingerprint=config_fingerprint,
            settings_fingerprint=settings_fingerprint,
        ),
    )
