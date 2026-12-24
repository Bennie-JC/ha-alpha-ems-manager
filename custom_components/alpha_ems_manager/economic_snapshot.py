"""The economic snapshot, outcome and execution types that outlive the DP solver.

Moved verbatim out of ``economic.py`` (DP removal); no behaviour change.
"""

from __future__ import annotations

import hashlib
import json
import math
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

from .const import (
    COUNTERFACTUAL_IDLE_IMPORT,
    ECONOMIC_ACTION_HOLD,
    ECONOMIC_BUCKET_KWH,
    ECONOMIC_DIRECTION_IDLE,
    ECONOMIC_FINGERPRINT_CHARS,
    ECONOMIC_MODEL_VERSION,
    ECONOMIC_REASON_NO_ACTION,
    ECONOMIC_VALUE_UNAVAILABLE_NO_PLAN,
)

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


# -- the horizon -------------------------------------------------------------


# -- the solver --------------------------------------------------------------


# LEGACY (D-0229): the DP optimizer is removed in beta.60, so this terminal
# value is not authoritative. The LP one in ems/optimizer/terminal.py is the
# only terminal value; the DP removal chain (#636-#641) deletes this class.


# -- the pair of plans, and what a consumer reads ---------------------------


# ===========================================================================
# Economic value -- beta.37, and it decides nothing
# ===========================================================================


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


def economic_value_summary(outcome: None = None) -> dict[str, Any]:
    """Return the Economic Value payload: always the unavailable answer.

    The dynamic-programming outcome this once summarised no longer exists, so no
    value can be formed. A fresh dict is returned because the caller adds keys.
    """
    return {
        "available": False,
        "state": None,
        "unavailable_reason": ECONOMIC_VALUE_UNAVAILABLE_NO_PLAN,
    }
