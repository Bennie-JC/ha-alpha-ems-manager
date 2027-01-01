"""The LP plan as the public sensors read it. Pure: no Home Assistant imports.

One immutable snapshot of the last good LP solve, taken from the solved plan and
the problem it answered, so a sensor never has to reach into the planner. The
series are copied, so later mutation of the problem cannot change the view.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta, tzinfo
from typing import Any, Final

from .const import (
    DECISION_MODEL_SELF_CONSUME,
    EXECUTION_INTENT_GRID_CHARGE,
    EXECUTION_INTENT_NET_EXPORT,
    FLOOR_HOLD_REARM_MARGIN_PERCENT,
    PROJECTION_BASIS,
    PROJECTION_FLOOR_REACHED_TOLERANCE_KWH,
    PROJECTION_REASON_NOT_REACHED,
    PROJECTION_UNAVAILABLE_NO_BATTERY_STATE,
    PROJECTION_UNAVAILABLE_NO_PLAN,
)
from .ems.energy.expectation import (
    EnergyExpectation,
    build_expectation,
    modelled_price_mask,
)
from .ems.insight.decision_benefit import NO_COST_INPUT_REASON
from .ems.tariffs.assessment import TariffAssessment


@dataclass(frozen=True)
class HoldExecutionRecord:
    """The modelling decision for one plan quarter (display only).

    ``quarter_start`` is the ISO UTC start of the plan quarter (the ``start``
    format of ``lp_series_rows``). It is the only expiry key: a consumer
    ignores a record whose ``quarter_start`` differs from the row it reads.
    """

    quarter_start: str
    decision: str
    reason: str
    #: ISO UTC end (exclusive) of a multi-quarter window; ``None`` keeps the
    #: single-quarter equality on ``quarter_start``.
    window_end: str | None = None

    def covers(self, start: str | None) -> bool:
        """Whether the plan quarter starting at ``start`` is inside the record."""
        if start is None:
            return False
        if self.window_end is None:
            return self.quarter_start == start
        return self.quarter_start <= start < self.window_end


#: ``plan_source`` attribute values: which planner the entity describes.
PLAN_SOURCE_LP: Final = "lp"
#: ``basis`` attribute values for the plan-derived sensors.
PLAN_BASIS_LP: Final = "lp_plan"

_QUARTER: Final = timedelta(minutes=15)


def quarter_floor(moment: datetime) -> datetime:
    """The UTC start of the quarter hour that contains ``moment``."""
    moment_utc = moment.astimezone(UTC)
    return moment_utc - (moment_utc - datetime(1970, 1, 1, tzinfo=UTC)) % _QUARTER


@dataclass(frozen=True)
class LpPlanView:
    """The last good LP plan and the inputs it was solved on.

    ``plan`` is the solver's ``PlanResult`` (``plan.steps[i]`` is the interval
    starting ``anchor + i * step_h``); the series are per step, in EUR/kWh and kWh.
    """

    anchor: datetime
    step_h: float
    plan: Any
    import_price: tuple[float, ...]
    export_price: tuple[float, ...]
    load_kwh: tuple[float, ...]
    pv_kwh: tuple[float, ...]
    soc0_kwh: float
    #: Central energy expectation of the plan, ``None`` until built.
    expectation: EnergyExpectation | None = None
    #: When the plan was solved (the build ``now``), ``None`` when unknown.
    generated_at: datetime | None = None
    #: Envelope segments of the SoC-dependent charge ceiling the LP used (0: none).
    ceiling_envelope_segments: int = 0
    #: Per step: the price is only modelled (not published); see
    #: ``modelled_price_mask``. Empty when unknown.
    modelled_price: tuple[bool, ...] = ()
    #: Wear per AC kWh discharged of the solve that produced ``plan`` (display
    #: only, set by the runner); ``None`` when unknown.
    wear_eur_per_ac_kwh: float | None = None
    #: Tariff assessment of that same solve; ``None`` when unknown.
    tariff_assessment: TariffAssessment | None = None


def build_plan_view(
    plan: Any,
    problem: Any,
    now: datetime,
    tz: tzinfo | None = None,
    actual_so_far_kwh: float = 0.0,
    modelled_price: Sequence[bool] | None = None,
) -> LpPlanView:
    """Return the view of ``plan``, solved on ``problem`` at ``now``.

    With ``tz`` the view also carries the expectation, built from the base load
    series the plan was solved on and the energy measured so far today. Equipment
    that is absent from ``plan.loads`` gives no component.
    """
    expectation = None
    if tz is not None:
        expectation = build_expectation(
            plan,
            tuple(float(x) for x in problem.load_kwh),
            actual_so_far_kwh,
            now,
            tz,
            import_price=tuple(float(x) for x in problem.import_price),
            export_price=tuple(float(x) for x in problem.export_price),
            modelled_price=modelled_price,
        )
    return LpPlanView(
        anchor=quarter_floor(now),
        step_h=float(problem.step_h),
        plan=plan,
        import_price=tuple(float(x) for x in problem.import_price),
        export_price=tuple(float(x) for x in problem.export_price),
        load_kwh=tuple(float(x) for x in problem.load_kwh),
        pv_kwh=tuple(float(x) for x in problem.pv_kwh),
        soc0_kwh=float(problem.soc0_kwh),
        expectation=expectation,
        generated_at=now,
        ceiling_envelope_segments=_ceiling_segments(problem),
        modelled_price=modelled_price_mask(
            modelled_price, len(tuple(problem.import_price))
        ),
    )


def _ceiling_segments(problem: Any) -> int:
    try:
        return len(problem.battery.charge_ceiling_envelope())
    except Exception:  # a view never fails on a stub problem
        return 0


def planned_grid_flows(
    view: LpPlanView | None,
    solve_status: str | None,
    first: datetime,
    steps: int,
) -> tuple[tuple[float, ...], tuple[float, ...]]:
    """Planned (export, import) kWh of the previous solve on the grid from ``first``.

    ``first`` is the UTC start of the new first quarter and ``steps`` the new
    length. The previous plan is shifted by ``(first - anchor) / step_h``
    quarters (indexing is by absolute UTC quarter, never by local date).
    Quarters beyond the previous horizon get 0.0: the export headroom stays
    unused there, the optimistic side. Without a view, with a step other than a
    quarter, after a failed last solve or when ``first`` lies before the anchor,
    both series are empty (unknown).
    """
    if view is None or solve_status != "ok" or abs(view.step_h - 0.25) > 1e-9:
        return (), ()
    quarter_steps = getattr(view.plan, "steps", None)
    # A plan whose ``steps`` is not a sequence is as unknown as no plan.
    if not isinstance(quarter_steps, (list, tuple)) or not quarter_steps or steps <= 0:
        return (), ()
    delta = (first - view.anchor) / _QUARTER
    shift = round(delta)
    if abs(delta - shift) > 1e-6 or shift < 0:
        return (), ()
    export = [0.0] * steps
    imported = [0.0] * steps
    for i in range(steps):
        j = i + shift
        if j >= len(quarter_steps):
            break
        export[i] = max(0.0, float(quarter_steps[j].export_kwh))
        imported[i] = max(0.0, float(quarter_steps[j].import_kwh))
    return tuple(export), tuple(imported)


#: Projection key words and the intent each one is read at (charge, export).
_PROJECTION_INTENTS: Final = (
    ("charge", EXECUTION_INTENT_GRID_CHARGE),
    ("export", EXECUTION_INTENT_NET_EXPORT),
)

#: The keys the projection payload carries, all ``None`` until filled.
_LP_PROJECTION_KEYS: Final = (
    "battery_before_next_charge_dc_kwh",
    "battery_before_next_charge_soc_percent",
    "next_charge_projection_at",
    "next_charge_projection_end_at",
    "next_charge_campaign_id",
    "battery_before_next_export_dc_kwh",
    "battery_before_next_export_soc_percent",
    "next_export_projection_at",
    "next_export_projection_end_at",
    "next_export_campaign_id",
    "minutes_until_reserve_floor",
    "reserve_floor_reached_at",
    "reserve_floor_reason",
    "next_grid_purchase_at",
    "next_grid_purchase_end_at",
)


def iso_utc(moment: datetime | None) -> str | None:
    """Return ``moment`` as ISO 8601 in UTC with an offset (output edge only)."""
    if moment is None:
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    return moment.astimezone(UTC).isoformat()


def _instant(value: Any) -> datetime | None:
    """Return a published instant as an aware datetime, or ``None``."""
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=UTC)


def _first_armable_window(
    targets: Any, intent: str
) -> tuple[datetime, datetime | None, str] | None:
    """Return (start, end, campaign id) of the first armable row of ``intent``."""
    for target in targets:
        if target.get("intent") != intent:
            continue
        campaign_id = target.get("campaign_id")
        if not isinstance(campaign_id, str):
            continue
        opened: datetime | None = None
        closes: datetime | None = None
        for row in target.get("quarter_schedule") or ():
            if row.get("not_executable") is not None:
                continue
            start = _instant(row.get("start"))
            if start is None:
                continue
            if opened is None or start < opened:
                opened = start
            end = _instant(row.get("end"))
            if end is not None and (closes is None or end > closes):
                closes = end
        if opened is not None:
            return opened, closes, campaign_id
    return None


def lp_plan_projection(
    view: LpPlanView,
    targets: Any,
    limits: Any,
    floor_energy_kwh: float,
    now: datetime,
    *,
    purchase_blocks: Any = (),
) -> dict[str, Any]:
    """Return the projection payload read off the LP SoC trajectory.

    Same key set as the DP projection plus ``projection_basis``, ``plan_source``
    and ``basis``. ``StepPlan.soc_kwh`` is the DC SoC at the *end* of a step, so
    the energy before step ``k`` is ``soc0_kwh`` for ``k == 0`` and
    ``steps[k - 1].soc_kwh`` otherwise. The reserve floor is reached at the
    anchor when ``soc0_kwh`` is at the floor or within
    ``PROJECTION_FLOOR_REACHED_TOLERANCE_KWH`` above it (a start below it is reached
    at the end of the first step at or above the floor), else at the end of the
    first step at or below the floor plus that tolerance (never by crossing; the
    LP floor may sit a little above the write floor); otherwise
    ``reserve_floor_reason`` is ``not_reached_within_horizon``.
    ``purchase_blocks`` is the already computed
    ``(opens, closes)`` list.
    """
    payload: dict[str, Any] = dict.fromkeys(_LP_PROJECTION_KEYS)
    payload["projection_basis"] = PROJECTION_BASIS
    payload["projection_unavailable_reason"] = None
    payload["plan_source"] = PLAN_SOURCE_LP
    payload["basis"] = PLAN_BASIS_LP
    steps = tuple(getattr(view.plan, "steps", ()) or ())
    if not steps:
        payload["projection_unavailable_reason"] = PROJECTION_UNAVAILABLE_NO_PLAN
        return payload
    if limits is None:
        payload["projection_unavailable_reason"] = (
            PROJECTION_UNAVAILABLE_NO_BATTERY_STATE
        )
        return payload

    step_s = view.step_h * 3600.0
    for word, intent in _PROJECTION_INTENTS:
        window = _first_armable_window(targets, intent)
        if window is None or step_s <= 0:
            continue
        opened, closes, campaign_id = window
        offset = (opened - view.anchor).total_seconds() / step_s
        k = round(offset)
        if abs(offset - k) > 1e-6 or k < 0 or k >= len(steps):
            continue
        energy = view.soc0_kwh if k == 0 else float(steps[k - 1].soc_kwh)
        payload[f"battery_before_next_{word}_dc_kwh"] = round(energy, 3)
        payload[f"battery_before_next_{word}_soc_percent"] = round(
            limits.soc_for_energy(energy), 1
        )
        payload[f"next_{word}_projection_at"] = iso_utc(opened)
        payload[f"next_{word}_projection_end_at"] = iso_utc(closes)
        payload[f"next_{word}_campaign_id"] = campaign_id

    purchase = tuple(purchase_blocks)
    if purchase:
        opens, ends = purchase[0]
        payload["next_grid_purchase_at"] = iso_utc(opens)
        payload["next_grid_purchase_end_at"] = iso_utc(ends)

    reached_at: datetime | None = None
    if view.soc0_kwh < floor_energy_kwh - 1e-6:
        # Measured start below the floor: reached once a step ends at or above it.
        for k, step in enumerate(steps):
            if float(step.soc_kwh) >= floor_energy_kwh - 1e-6:
                reached_at = view.anchor + timedelta(seconds=(k + 1) * step_s)
                break
    elif view.soc0_kwh <= floor_energy_kwh + PROJECTION_FLOOR_REACHED_TOLERANCE_KWH:
        reached_at = view.anchor
    else:
        for k, step in enumerate(steps):
            if (
                float(step.soc_kwh)
                <= floor_energy_kwh + PROJECTION_FLOOR_REACHED_TOLERANCE_KWH
            ):
                reached_at = view.anchor + timedelta(seconds=(k + 1) * step_s)
                break
    if reached_at is None:
        payload["reserve_floor_reason"] = PROJECTION_REASON_NOT_REACHED
    else:
        payload["reserve_floor_reached_at"] = iso_utc(reached_at)
        payload["minutes_until_reserve_floor"] = max(
            0, round((reached_at - now).total_seconds() / 60.0)
        )
    return payload


#: What each power series key means; published as ``series_quantities``.
#: ``battery_kw`` is the battery AC power (positive = charging); ``import_kw``
#: and ``export_kw`` are the net grid import and export at the meter.
LP_SERIES_QUANTITIES: Final = {
    "battery_kw": {"quantity": "battery_ac_power", "unit": "kW"},
    "pv_kw": {"quantity": "pv_power", "unit": "kW"},
    "house_load_kw": {"quantity": "house_load", "unit": "kW"},
    "import_kw": {"quantity": "net_grid_import", "unit": "kW"},
    "export_kw": {"quantity": "net_grid_export", "unit": "kW"},
}

#: Quarter-series keys, in the published order (#530).
LP_SERIES_KEYS: Final = (
    "start",
    "soc_start_pct",
    "soc_start_kwh",
    "soc_pct",
    "soc_kwh",
    "battery_kw",
    "house_load_kw",
    "pv_kw",
    "import_kw",
    "export_kw",
    "import_price",
    "export_price",
    "action",
    "reason",
    "best_alternative",
    "best_alternative_benefit_eur",
    "benefit_reason",
    # Diagnostics evidence (#5536): what rewrote the row, and the LP step's own
    # battery energy before the rewrite. Both None for an untouched row.
    "clamp_reason",
    "battery_kwh_unclamped",
)

#: Number of leading ``LP_SERIES_KEYS`` before the three benefit keys.
_BENEFIT_KEYS_START: Final = 14


# Labels that carry no battery power in the series (the translated row is 0 kWh).
# ``self_consume`` keeps its (negative) power: the battery covers the house load,
# and the dashboard's "Upcoming actions" card reads it (#2328).
_ZERO_POWER_ACTIONS = frozenset({"hold"})


def advice_action(row_action: str) -> str:
    """Map a translated row label to the advice vocabulary (``NG_ACTION_OPTIONS``).

    ``export`` is a discharge to the grid; ``self_consume`` stays its own
    advice (the battery covers the house load); hold and every refused or
    unknown label show ``hold``. ``native`` (inverter own mode) never comes
    from a plan row: the sensor sets it while the LP does not steer.
    """
    if row_action in ("charge", "discharge", "curtail", "self_consume"):
        return row_action
    return "discharge" if row_action == "export" else "hold"


#: Row reason of a hold quarter kept at 0 kW because it sits on the executed floor.
REASON_RESERVE_FLOOR_HOLD: Final = "reserve_floor_hold"
#: Row reason of the current quarter the raised backup reserve holds at 0 kW.
REASON_RESERVE_HOLD: Final = "reserve_hold"
REASON_FINANCIAL_CAP: Final = "financial_cap"
#: Row reason of the current quarter shown with the modelled self-consume discharge.
REASON_SELF_CONSUME_ESTIMATE: Final = "self_consume_estimate"


def _modelled_discharge_kw(
    house_load_kw: float, pv_kw: float, max_discharge_kw: float | None
) -> float | None:
    """Native self_consume discharge (negative kW), or None without a usable cap."""
    if (
        max_discharge_kw is None
        or not math.isfinite(max_discharge_kw)
        or max_discharge_kw <= 0
    ):
        return None
    return -min(max(house_load_kw - pv_kw, 0.0), float(max_discharge_kw))


_LIMITED_TO_HOLD_ACTIONS: Final = frozenset({"self_consume", "export", "charge"})


def _row_benefit(
    view: LpPlanView, k: int, step: Any, plan_action: str, soc0_kwh: float
) -> tuple[str | None, float | None, str | None]:
    """Best rejected alternative, its benefit and the reason when there is none.

    Pure and display only: the same call the decision sensor makes for the
    first step, applied to step ``k`` of the plan (the plan's own action, not
    a display rewrite). Without wear or assessment on the view: no_cost_input.
    """
    wear = view.wear_eur_per_ac_kwh
    assessment = view.tariff_assessment
    if wear is None or assessment is None:
        return None, None, NO_COST_INPUT_REASON
    from .ems.insight.decision_text import explain_decision
    from .ems.insight.explain import Action

    explained = explain_decision(
        Action(advice_action(plan_action)),
        step,
        assessment,
        soc0_kwh=soc0_kwh,
        import_price=view.import_price[k],
        export_price=view.export_price[k],
        wear_eur_per_ac_kwh=wear,
    )
    benefit = explained.best_alternative_benefit_eur
    return (
        explained.best_alternative,
        benefit,
        None if benefit is not None else explained.best_alternative_reason,
    )


def lp_series_rows(
    view: LpPlanView | None,
    limits: Any,
    allow_grid_charging: bool = True,
    *,
    hold_execution: HoldExecutionRecord | None = None,
    not_executed: HoldExecutionRecord | None = None,
    max_discharge_kw: float | None = None,
    executed_floor_percent: float | None = None,
    effective_reserve_percent: float | None = None,
    financial_cap: bool = False,
    dwell_run_shift: bool = False,
    suppress_charge_near_full: bool = False,
    battery_capacity_kwh: float | None = None,
    near_full_previous: bool = False,
) -> list[dict[str, Any]]:
    """Return one compact dict per LP step, over the full solver horizon (#530).

    With ``suppress_charge_near_full`` (default off) a small grid_charge row a
    nearly full battery cannot take shows as a hold with the reason
    ``grid_charge_below_headroom`` (read-only; the state comes in as
    ``near_full_previous``).

    ``battery_kw`` is positive when charging and 0 for a hold quarter. House
    load, PV and both prices come from the view's series; ``action`` from
    ``plan_to_quarter_rows``. ``soc`` is the DC state at the end of the step
    (``soc_pct``/``soc_kwh``); ``soc_start_pct``/``soc_start_kwh`` are the
    state at its start (the measured start for row 0, else the previous end).
    Numbers are rounded to 3 decimals
    (prices 5). An absent view gives an empty list.

    A hold row that is not executed (``hold_execution`` is a
    ``model_self_consume`` record for exactly that quarter) is modelled as
    ``self_consume`` with the native discharge, capped at ``max_discharge_kw``.
    ``not_executed`` (a hold the write gate refused or that is worth nothing)
    does the same for every hold row inside its window (``quarter_start`` up to
    ``window_end``), with the record's reason. Without a usable cap the row
    stays ``hold`` at 0 kW. With ``limits`` and
    ``executed_floor_percent`` (the floor the inverter really stops at, display
    only) a quarter starting at or below that floor plus the floor-hold rearm
    margin stays ``hold`` at 0 kW with reason ``reserve_floor_hold``; above it
    the modelled discharge is capped to the energy above the executed floor.

    ``effective_reserve_percent`` (the resolved backup reserve, display only,
    applies to the overlay row only) tells whether the battery really holds
    through the reserve: when the overlay row starts at or below it, the row
    stays ``hold`` at 0 kW with reason ``reserve_hold``; otherwise the modelled
    discharge keeps its row and gets reason ``self_consume_estimate``. Without
    it (None) the overlay behaves as before.

    ``financial_cap`` (the desired reserve is above the realised one and no
    financial write is left) turns a modelled hold that is not really held into
    ``self_consume`` with reason ``financial_cap``.

    The rows this function rewrites (modelled overlay, dwell-smoothed hold,
    floor hold) stay consistent: ``import_kw``/``export_kw`` come from
    ``load - pv + battery_kw`` and ``soc`` is the start SoC plus
    ``battery_kw * step_h`` (start = ``view.soc0_kwh`` for the first row, else
    the previous row's SoC). Rows after a rewritten row keep their LP action, power
    and grid flows; only their SoC is carried: each emitted SoC is the LP step's
    SoC plus the constant shift ``delta`` (emitted minus LP SoC of the last
    rewritten row), so a row starts at the previous row's end SoC. A shifted SoC
    is never clamped. Instead the row's ``battery_kw`` is limited to the energy
    above the executed floor (the rounded write floor; 0 % without one) for a
    discharge and to the energy up to the max SoC for a charge. A limited row
    gets ``import_kw``/``export_kw`` from ``load - pv + battery_kw`` and its SoC
    is the start SoC plus ``battery_kw * step_h``; one limited to 0 kW becomes
    ``hold`` (reason ``reserve_floor_hold`` when it sat at the floor), one that
    still discharges keeps its action. ``delta`` is then recomputed from the
    emitted SoC. Without a rewrite ``delta`` is 0 and the rows are the LP's.

    An ``export`` row below the minimum delivery is published as
    ``self_consume`` (``battery_kw`` unchanged, negative); ``reason`` carries the
    row's ``not_executable`` reason, else None.
    """
    steps = () if view is None else tuple(getattr(view.plan, "steps", ()) or ())
    if view is None or not steps or view.step_h <= 0:
        return []
    # Imported here: the translation layer is not needed by the rest of this module.
    from .ems.execution.translate import (
        BELOW_MINIMUM,
        DWELL_GAP_FILLED,
        DWELL_SMOOTHED,
        GRID_CHARGE_BELOW_HEADROOM,
        plan_to_quarter_rows,
    )

    soc_pct = (
        float(view.soc0_kwh) / battery_capacity_kwh * 100.0
        if battery_capacity_kwh
        else None
    )
    rows = plan_to_quarter_rows(
        view.plan,
        view.anchor,
        allow_grid_charging,
        dwell_run_shift=dwell_run_shift,
        suppress_charge_near_full=suppress_charge_near_full,
        soc_pct=soc_pct,
        battery_capacity_kwh=battery_capacity_kwh,
        previous_suppressed=near_full_previous,
    )
    h = view.step_h
    out: list[dict[str, Any]] = []
    floor_kwh: float | None = None
    band_kwh = 0.0
    if limits is not None and executed_floor_percent is not None:
        floor_kwh = float(limits.energy_for_soc(executed_floor_percent))
        band_kwh = float(
            limits.energy_for_soc(
                executed_floor_percent + FLOOR_HOLD_REARM_MARGIN_PERCENT
            )
        )
    prev_soc_kwh = float(view.soc0_kwh)
    delta_kwh = 0.0
    min_kwh = max_kwh = None
    if callable(getattr(limits, "energy_for_soc", None)):
        # The shifted series may not end below the executed floor when one is
        # known; without a floor the clamp stays at 0 %.
        min_kwh = (
            floor_kwh if floor_kwh is not None else float(limits.energy_for_soc(0.0))
        )
        max_kwh = float(
            limits.energy_for_soc(getattr(limits, "max_soc_percent", 100.0))
        )
    for k, (step, row) in enumerate(zip(steps, rows, strict=True)):
        soc = float(step.soc_kwh)
        # Energy before this step: the view's start for k=0, else the previous
        # emitted row's (unrounded) SoC.
        start_kwh = prev_soc_kwh
        hold_reason: str | None = None
        clamp_reason: str | None = None
        start = iso_utc(view.anchor + timedelta(hours=h * k))
        action = row.action
        modelled_kw: float | None = None
        window_hold = (
            not_executed is not None
            and not_executed.decision == DECISION_MODEL_SELF_CONSUME
            and not_executed.covers(start)
        )
        if action == "hold" and (
            financial_cap
            or window_hold
            or (
                hold_execution is not None
                and hold_execution.decision == DECISION_MODEL_SELF_CONSUME
                and hold_execution.quarter_start == start
            )
        ):
            modelled_kw = _modelled_discharge_kw(
                view.load_kwh[k] / h, view.pv_kwh[k] / h, max_discharge_kw
            )
            if modelled_kw is not None and floor_kwh is not None:
                if start_kwh <= band_kwh:
                    modelled_kw = None
                    hold_reason = REASON_RESERVE_FLOOR_HOLD
                else:
                    modelled_kw = max(modelled_kw, -(start_kwh - floor_kwh) / h)
            if modelled_kw is not None:
                if (
                    effective_reserve_percent is not None
                    and limits is not None
                    and limits.soc_for_energy(start_kwh) <= effective_reserve_percent
                ):
                    modelled_kw = None
                    hold_reason = REASON_RESERVE_HOLD
                else:
                    action = "self_consume"
                    hold_reason = (
                        REASON_FINANCIAL_CAP
                        if financial_cap
                        else not_executed.reason
                        if window_hold
                        and not (
                            hold_execution is not None
                            and hold_execution.decision == DECISION_MODEL_SELF_CONSUME
                            and hold_execution.quarter_start == start
                        )
                        else REASON_SELF_CONSUME_ESTIMATE
                    )
        # A sub-minimum export trades nothing (execution skips it): show the
        # battery covering the house, with the reason, not a sale.
        if action == "export" and row.not_executable == BELOW_MINIMUM:
            action = "self_consume"
        load_kw = view.load_kwh[k] / h
        pv_kw = view.pv_kwh[k] / h
        lp_battery_kwh = float(step.charge_ac_kwh) - float(step.discharge_ac_kwh)
        battery_kw = (
            round(modelled_kw, 3) + 0.0
            if modelled_kw is not None
            else 0.0
            if row.action in _ZERO_POWER_ACTIONS
            else round(
                (float(step.charge_ac_kwh) - float(step.discharge_ac_kwh)) / h,
                3,
            )
        )
        import_kw = round(float(step.import_kwh) / h, 3)
        export_kw = round(float(step.export_kwh) / h, 3)
        # Rewritten rows (overlay, dwell-smoothed hold, floor hold) show one
        # energy flow: grid and SoC follow the rewritten battery power ``m``.
        rewritten_kw: float | None = None
        if modelled_kw is not None:
            rewritten_kw = modelled_kw
            clamp_reason = "financial_cap" if financial_cap else "self_consume_overlay"
        elif row.gap_filled:
            # The LP held this quarter; the translation moved the energy of the
            # next (smoothed) charge quarter into it.
            rewritten_kw = float(row.battery_kwh) / h
            battery_kw = round(rewritten_kw, 3) + 0.0
            clamp_reason = "dwell_shift"
        elif hold_reason is not None or row.not_executable in (
            DWELL_SMOOTHED,
            GRID_CHARGE_BELOW_HEADROOM,
        ):
            rewritten_kw = 0.0
            if hold_reason == REASON_RESERVE_HOLD:
                clamp_reason = "reserve_hold"
            elif hold_reason == REASON_RESERVE_FLOOR_HOLD:
                clamp_reason = "floor_hold"
            elif row.not_executable == GRID_CHARGE_BELOW_HEADROOM:
                clamp_reason = "grid_charge_below_headroom"
            elif row.not_executable == DWELL_SMOOTHED:
                clamp_reason = "dwell_shift"
        if rewritten_kw is not None:
            net = load_kw - pv_kw + rewritten_kw
            import_kw = round(max(net, 0.0), 3) + 0.0
            export_kw = round(max(-net, 0.0), 3) + 0.0
            soc = start_kwh + rewritten_kw * h
        elif delta_kwh:
            soc += delta_kwh
            if min_kwh is not None and max_kwh is not None:
                # Limit the power to the energy the carried SoC really has
                # (above the floor, up to the maximum) instead of clamping the
                # SoC: power, grid flows and SoC stay one energy flow.
                low_kw = -max(start_kwh - min_kwh, 0.0) / h
                high_kw = max(max_kwh - start_kwh, 0.0) / h
                limited_kw = min(max(battery_kw, low_kw), high_kw)
                # A shifted SoC outside the range (LP efficiency losses, or a
                # step whose SoC moves without power) counts as limited too.
                out_of_range = not (min_kwh - 1e-6 <= soc <= max_kwh + 1e-6)
                if abs(limited_kw - battery_kw) > 1e-6 or out_of_range:
                    discharge_cut = battery_kw < 0.0
                    clamp_reason = (
                        "floor_hold" if discharge_cut or soc < min_kwh else "max_soc"
                    )
                    battery_kw = round(limited_kw, 3) + 0.0
                    net = load_kw - pv_kw + battery_kw
                    import_kw = round(max(net, 0.0), 3) + 0.0
                    export_kw = round(max(-net, 0.0), 3) + 0.0
                    soc = start_kwh + battery_kw * h
                    if battery_kw == 0.0 and action in _LIMITED_TO_HOLD_ACTIONS:
                        action = "hold"
                        if discharge_cut:
                            hold_reason = REASON_RESERVE_FLOOR_HOLD
        delta_kwh = soc - float(step.soc_kwh)
        prev_soc_kwh = soc
        out.append(
            {
                "start": start,
                "soc_start_pct": (
                    None
                    if limits is None
                    else round(limits.soc_for_energy(start_kwh), 3)
                ),
                "soc_start_kwh": round(start_kwh, 3),
                "soc_pct": (
                    None if limits is None else round(limits.soc_for_energy(soc), 3)
                ),
                "soc_kwh": round(soc, 3),
                "battery_kw": battery_kw,
                "house_load_kw": round(load_kw, 3),
                "pv_kw": round(pv_kw, 3),
                "import_kw": import_kw,
                "export_kw": export_kw,
                "import_price": round(view.import_price[k], 5),
                "export_price": round(view.export_price[k], 5),
                "action": action,
                "reason": hold_reason
                or (DWELL_GAP_FILLED if row.gap_filled else row.not_executable),
                **dict(
                    zip(
                        LP_SERIES_KEYS[_BENEFIT_KEYS_START : _BENEFIT_KEYS_START + 3],
                        _row_benefit(view, k, step, row.action, start_kwh),
                        strict=True,
                    )
                ),
                "clamp_reason": clamp_reason,
                "battery_kwh_unclamped": (
                    None if clamp_reason is None else round(lp_battery_kwh, 3) + 0.0
                ),
            }
        )
    return out


#: Most flagged quarter starts listed (diagnostics lists stay short).
MAX_CEILING_STARTS: Final = 16


def charge_ceiling_report(
    view: LpPlanView | None,
    ceiling_kw: Any,
    allow_grid_charging: bool = True,
    dwell_run_shift: bool = False,
) -> dict[str, Any]:
    """Admitted charge quarters planned at or above the margin-adjusted ceiling.

    ``ceiling_kw`` is the planner's charge bound (margin already applied). Only
    quarters the translation admits as ``charge`` count. Reads only; the series
    rows of :func:`lp_series_rows` are unchanged.
    """
    steps = () if view is None else tuple(getattr(view.plan, "steps", ()) or ())
    usable = (
        isinstance(ceiling_kw, int | float)
        and not isinstance(ceiling_kw, bool)
        and math.isfinite(ceiling_kw)
        and ceiling_kw > 0
    )
    if view is None or not steps or view.step_h <= 0 or not usable:
        return {"ceiling_kw": None, "quarters_at_ceiling": 0, "starts": []}
    from .ems.execution.translate import plan_to_quarter_rows

    rows = plan_to_quarter_rows(
        view.plan, view.anchor, allow_grid_charging, dwell_run_shift=dwell_run_shift
    )
    starts = [
        iso_utc(view.anchor + timedelta(hours=view.step_h * k))
        for k, (step, row) in enumerate(zip(steps, rows, strict=True))
        if row.action == "charge"
        and float(row.battery_kwh if row.gap_filled else step.charge_ac_kwh)
        / view.step_h
        >= ceiling_kw - 1e-6
    ]
    return {
        "ceiling_kw": round(float(ceiling_kw), 3),
        "quarters_at_ceiling": len(starts),
        "starts": starts[:MAX_CEILING_STARTS],
    }
