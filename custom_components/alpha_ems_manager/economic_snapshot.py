"""The economic snapshot, outcome and execution types that outlive the DP solver.

Moved verbatim out of ``economic.py`` (DP removal); no behaviour change.
"""

from __future__ import annotations

import hashlib
import json
import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any

from .battery import (
    INTERVAL_HOURS,
)
from .const import (
    ADVANTAGE_BASIS_METERED_CASH,
    AVOIDANCE_BASIS_NO_BATTERY,
    BATTERY_KWH_PRECISION,
    COMPARATOR_MODEL_AMBIENT_WALK,
    COUNTERFACTUAL_IDLE_IMPORT,
    DAY_SPLIT_BASIS_INTERVAL_IDLE,
    ECONOMIC_ACTION_CHARGE,
    ECONOMIC_ACTION_CURTAIL,
    ECONOMIC_ACTION_DISCHARGE,
    ECONOMIC_ACTION_EXPORT,
    ECONOMIC_ACTION_HOLD,
    ECONOMIC_ACTION_IDLE,
    ECONOMIC_ACTION_SAFETY_BUY,
    ECONOMIC_BUCKET_KWH,
    ECONOMIC_BUCKET_RULE_CONSTANT,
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
    ECONOMIC_MODEL_VERSION,
    ECONOMIC_POWER_PRECISION,
    ECONOMIC_REASON_CHEAP_WINDOW,
    ECONOMIC_REASON_EXPENSIVE_WINDOW,
    ECONOMIC_REASON_MAKE_HEADROOM,
    ECONOMIC_REASON_NEGATIVE_EXPORT,
    ECONOMIC_REASON_NO_ACTION,
    ECONOMIC_REASON_RESERVE_RECOVERY,
    ECONOMIC_REASON_SAFETY_BUY,
    ECONOMIC_UNAVAILABLE_HORIZON_EMPTY,
    ECONOMIC_VALUE_UNAVAILABLE_EMPTY_HORIZON,
    ECONOMIC_VALUE_UNAVAILABLE_NO_PLAN,
    ECONOMIC_VALUE_UNAVAILABLE_NOT_ACTIONABLE,
    ECONOMIC_VALUE_UNAVAILABLE_VIOLATION,
    EXECUTION_INTENT_NET_EXPORT,
    MARGINAL_VALUE_BASIS_RETENTION,
    MARGINAL_VALUE_KINK_TOLERANCE_EUR_KWH,
    REASON_CODE_AWAITING_PLANNED_ACTION,
    REASON_CODE_CHEAP_CHARGE_HELPS,
    REASON_CODE_EXPORT_NOW_DOMINATES,
    REASON_CODE_NO_MATERIAL_ACTION,
    REASON_CODE_PHYSICAL_SAFETY_BUY,
    REASON_CODE_RETAINED_ABOVE_EXPORT,
    REASON_CODE_VALUE_UNDEFINED,
    STORED_VALUE_UNDEFINED_BOTTOM_BUCKET,
    STORED_VALUE_UNDEFINED_NO_CURVE,
    STORED_VALUE_UNDEFINED_TOP_BUCKET,
    STORED_VALUE_UNDEFINED_UNREACHABLE,
    STORED_VALUE_UNDEFINED_VIOLATION,
    SURVIVAL_WINDOW_ACTIONABLE_PREFIX,
    SURVIVAL_WINDOW_PLAN_CAMPAIGN,
    TERMINAL_VALUE_BASIS_DEMAND_BOUNDED,
    TERMINAL_VALUE_BASIS_FLAT_EDGE,
    TERMINAL_WINDOW_EMPTY,
    TERMINAL_WINDOW_STOP_NONE,
)
from .simulation import IntervalDemand

#: Run-state of the previous interval, which is what makes a *run* detectable and
#: therefore what makes ``minimum_trade_gain_eur`` a per-run cost rather than a
#: per-interval one.
_RUN_IDLE = 0


def _round_kwh(value: float | None) -> float | None:
    """Round an energy for reporting, preserving ``None``."""
    return None if value is None else round(value, BATTERY_KWH_PRECISION)


def _round_eur(value: float | None) -> float | None:
    """Round a money amount for reporting, preserving ``None``."""
    return None if value is None else round(value, ECONOMIC_EUR_PRECISION)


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
