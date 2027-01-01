"""Daily financial row and its week/month/year/version aggregates (pure).

One ``FinanceDay`` per local day with eleven fields. No storage here: the module
only builds a row from stored inputs and sums rows.

Sign convention (same as ``daily_evaluation``): every ``*_eur`` figure is a
COST, so positive means money paid and negative means money earned. ``missed_eur``
is the regret (realised cost minus hindsight cost), so positive is money left on
the table. ``wear_eur`` is a positive cost.

A figure that is unavailable is ``None`` with a reason in ``reasons[field]``,
never 0. In an aggregate, a field is summed over the rows that have it and is
``None`` when no row has it; ``complete_days`` counts the days with every money
field present.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field, replace
from datetime import date as date_type
from datetime import timedelta
from typing import Any

SCHEMA = 3
BY_WEEK = "week"
BY_MONTH = "month"
BY_YEAR = "year"
BY_VERSION = "version"
AGGREGATE_BY = (BY_WEEK, BY_MONTH, BY_YEAR, BY_VERSION)

#: Numeric fields in row order (``cycles`` is not money).
NUMERIC_FIELDS = (
    "actual_net_cost_eur",
    "cost_without_battery_eur",
    "plain_self_consumption_cost_eur",
    "planned_net_cost_eur",
    "wear_eur",
    "cycles",
    "missed_eur",
    "hindsight_cost_eur",
)
#: Fields that decide whether a day is complete. ``hindsight_cost_eur`` is left
#: out on purpose: rows sealed before schema 2 stay complete without it.
REQUIRED_FIELDS = (
    "actual_net_cost_eur",
    "cost_without_battery_eur",
    "plain_self_consumption_cost_eur",
    "planned_net_cost_eur",
    "wear_eur",
    "cycles",
    "missed_eur",
)
#: Day benefit figures (EUR) of the overview: panel benefit (a), battery benefit
#: (b), extra EMS benefit (c) and export revenue. ``None`` (never 0) until a
#: caller supplies them.
BENEFIT_FIELDS = (
    "pv_benefit_eur",
    "battery_benefit_eur",
    "ems_extra_eur",
    "export_revenue_eur",
)
#: Text fields of the v3 row: where the figures came from and how complete they are.
DATA_SOURCE_SEALED = "sealed"
DATA_SOURCE_RECONSTRUCTED = "reconstructed"
#: Row written from the net-return ledger because no sealed row existed.
DATA_SOURCE_LEDGER_BACKFILL = "ledger_backfill"
#: Extra fields that ``aggregate()`` also sums (None when no day has a value).
AGGREGATE_EXTRA_FIELDS = (
    "cash_saving_eur",
    "stored_value_eur",
    "net_result_eur",
    "conversion_loss_eur",
    "price_revaluation_eur",
    *BENEFIT_FIELDS,
)
#: Measured day flows (kWh); stored on the row, never summed or required.
FLOW_FIELDS = (
    "import_kwh",
    "export_kwh",
    "load_kwh",
    "pv_kwh",
    "charge_dc_kwh",
    "discharge_dc_kwh",
    "ev_kwh",
    "conversion_loss_kwh",
)
#: Battery flow allocation day totals (kWh, label ``estimated``): summed from the
#: day's ``battery_allocation`` quarter records. Stored on the row, never summed
#: over periods, never required and never in ``FLOW_FIELDS`` (the idle residual
#: reads ``FLOW_FIELDS[:4]``). ``None`` with a reason when no quarter has a value.
ALLOCATION_FIELDS = (
    "grid_charge_kwh",
    "pv_charge_kwh",
    "battery_to_grid_kwh",
    "battery_to_house_kwh",
)
#: Number of quarter records the allocation totals were summed from.
ALLOCATION_COUNT_FIELD = "allocation_quarters_recorded"
REASON_NO_ALLOCATION = "no_allocation"
#: Measured battery (DC) side loss of the day (kWh): the sum of the known quarter
#: ``loss_dc_kwh`` (signed, unclamped) and the number of quarters it came from.
#: Record only, ``None`` when no quarter is known; the ``conversion_loss_*``
#: figures stay a model estimate.
LOSS_MEASURED_FIELD = "loss_dc_kwh_measured"
LOSS_COUNT_FIELD = "loss_quarters_recorded"
#: Information-only discharge figures; stored on the row, never summed or
#: required. Like the flows they name a reason only on a row sealed with flows.
DISCHARGE_FIELDS = (
    "discharge_value_eur",
    "discharge_wear_eur",
    "discharge_saving_eur",
)
#: Idle-day residuals (EUR and kWh); stored on the row, never summed or required.
IDLE_RESIDUAL_FIELDS = ("idle_residual_eur", "idle_residual_kwh")
#: Charge-cycle fields of a day row (additive; ``None`` on rows older than them).
CYCLE_FIELDS = (
    "cycle_count",
    "cycle_charged_kwh",
    "cycle_discharged_kwh",
    "cycle_net_yield_eur",
    "cycle_details",
    "cycle_carry",
)
#: Information and check fields of the row. They are not part of
#: ``NUMERIC_FIELDS`` or ``REQUIRED_FIELDS``, so they never change ``complete``.
#: Five of them are summed in the aggregates (``AGGREGATE_EXTRA_FIELDS``) so a
#: week total reconciles with the sensor sums; that still never changes
#: ``complete``. ``conversion_loss_eur`` is not added to anything else; the loss
#: is already inside the realised grid flows, so ``cash_saving_eur`` is net of it.
#: ``gross_cash_saving_eur`` is
#: ``cash_saving_eur + conversion_loss_eur`` and makes the identity readable:
#: ``net = gross - conversion_loss - wear + stored`` (``wear_eur`` and
#: ``conversion_loss_eur`` are positive costs; the loss is not subtracted
#: twice, ``net_result_eur`` is unchanged). A row written before they existed
#: decodes them as ``None``.
#: Closing-inventory comparison of the hindsight optimum and the realised day.
END_INVENTORY_FIELDS = (
    "end_soc_hindsight_kwh",
    "end_inventory_gap_kwh",
    "end_inventory_unequal",
    "regret_equal_inventory_eur",
)
#: Two closing SoC values further apart than this (kWh) count as unequal.
END_INVENTORY_TOLERANCE_KWH = 0.05
#: Label prefix of an ``efficiency_source`` filled after the seal from today's
#: resolution (``backfill:last_trusted``); the day was sealed without a source.
BACKFILL_PREFIX = "backfill:"
#: ``efficiency_source`` of a day sealed while the efficiency resolver failed.
UNRESOLVED_EFFICIENCY_SOURCE = "unresolved"
EXTRA_FIELDS = (
    "conversion_loss_eur",
    # Cost of buying the whole AC load from the grid with no solar and no
    # battery (``no_solar_no_battery_cost``). Information only, in no sum; not
    # required, so an older row stays complete.
    "cost_no_solar_no_battery_eur",
    "cash_saving_eur",
    "gross_cash_saving_eur",
    # Legacy mixed-basis gap ``cash_saving - (cost_without_battery -
    # actual_net_cost)``: stored rows keep it, new rows write ``None`` (see
    # ``baseline_gap``).
    "baseline_gap_eur",
    # ``cash_saving + actual_net_cost``: a delta against a delta (see
    # ``delta_basis_gap``).
    "delta_basis_gap_eur",
    # ``net_result + actual_net_cost``: the two day results of one day on one
    # basis, named (see ``day_path_gap``).
    "day_path_gap_eur",
    "stored_value_eur",
    "net_result_eur",
    # Sealed opening/closing SoC (kWh) and the stored-energy rate (EUR/kWh) that
    # valued ``stored_value_eur``.
    "soc_start_kwh",
    "soc_end_kwh",
    "stored_value_rate_eur_kwh",
    # Hindsight optimum's closing SoC (kWh), the end-inventory gap ``soc_end_kwh -
    # end_soc_hindsight_kwh``, the flag set above ``END_INVENTORY_TOLERANCE_KWH`` and
    # the regret restated on the sealed closing SoC. Information only.
    *END_INVENTORY_FIELDS,
    # Revaluation of the opening stock at today's rate vs the previous day's:
    # soc_start_kwh * (rate - previous day's rate). Information only.
    "price_revaluation_eur",
    # Value of the DC discharge at the import prices it displaced, the wear on
    # that discharge (positive cost) and their difference. Information only:
    # in no sum and no part of ``net_result_eur`` (the same wear is already
    # inside it once; never add these to it).
    *DISCHARGE_FIELDS,
    # No-battery net cash on the house load minus the same on the AC load.
    # Information only, in no sum.
    "load_basis_offset_eur",
    # Day sum of the per-quarter P1 minus inverter-grid difference (kWh, priced
    # EUR). Information only, in no sum and not in ``sum_check``.
    "meter_basis_diff_kwh",
    "meter_basis_diff_eur",
    # Where the day figure came from (``quarters`` or ``counters``) and, when
    # it is None, why. Text, information only.
    "meter_basis_source",
    "meter_basis_day_reason",
    # P1 cumulative import/export counter deltas of the day (kWh), read once at
    # sealing. Record-only: in no sum, no cost and no plan. None plus a reason
    # under ``reasons`` when the counter was unreadable, never 0; None on a row
    # sealed before schema 3.
    "p1_import_delta_kwh",
    "p1_export_delta_kwh",
    # Day sum of the raw battery energy of the quarters without an EMS command:
    # signed net kWh (charge minus discharge) and its EUR at each quarter's own
    # price (positive = cost, like ``conversion_loss_eur``). Information only:
    # already inside the P1-basis ``cash_saving_eur``, never subtracted again.
    "battery_standby_kwh",
    "battery_standby_eur",
    "battery_standby_negative_net_kwh",
    "battery_standby_negative_net_eur",
    "battery_standby_unknown_quarters",
    "battery_standby_unknown_kwh",
    "battery_standby_unknown_reason",
    "sum_check",
    "sum_check_diff_eur",
    # Price coverage of the evaluation, written when the day is closed.
    "priced_quarters",
    "expected_quarters",
    "price_source",
    "tariff",
    # Tariff regime and tax year the day was closed under (local date). Text and
    # count; ``None`` (never a default) on an old row. In no sum.
    "regime",
    "tax_year",
    # Shadow signal: rolling missed value per regime (nothing reads it).
    "shadow_missed",
    # Missed value split (regret ladder): planned but not executed, and the
    # structural hindsight gap (forecast + model threshold).
    "missed_execution_eur",
    "missed_planning_eur",
    # Forecast part of the split alone (information only, in no sum).
    "missed_forecast_eur",
    # Measured boiler energy of the day and its cost (see ``boiler_cost``);
    # information only, in no sum.
    "boiler_kwh",
    "boiler_cost_eur",
    "boiler_flat_cost_eur",
    # Planned against measured boiler kWh and EUR of the day (dict, see
    # ``boiler_settlement``); information only, in no sum.
    "boiler_settlement",
    "boiler_kwh_by_kind",
    # Measured surplus export a connected car or short-supplied boiler could
    # have absorbed (dict, see ``surplus_export_missed``); information only.
    "surplus_export_missed",
    # Measured energy flows of the day (kWh): grid, house load, PV, EV, the
    # battery on its DC side, and the modelled inverter conversion loss. They
    # stay out of the required set, so ``complete`` never depends on them.
    *FLOW_FIELDS,
    # Battery flow allocation day totals and their quarter count (additive, label
    # ``estimated``); ``None`` on an old or reconstructed row.
    *ALLOCATION_FIELDS,
    ALLOCATION_COUNT_FIELD,
    LOSS_MEASURED_FIELD,
    LOSS_COUNT_FIELD,
    # Modelled minus measured conversion loss and the flag for a negative measured
    # DC-side loss; information only, ``None`` (never 0) when an input is missing.
    "conversion_loss_gap_kwh",
    "efficiency_above_100",
    # Idle-day measurement (see ``idle_residual``); information only.
    *IDLE_RESIDUAL_FIELDS,
    # Settled charge cycles that ended on the day (see ``cycle_detection``):
    # count, measured kWh, summed net yield and one dict per cycle, plus the
    # cycle still open at the day end. ``None`` (never 0) on an old row or
    # when no detector ran; the net yield is ``None`` when any cycle's is.
    *CYCLE_FIELDS,
    # Day benefit figures (version 3): ``None`` until a caller supplies them, then
    # where the row came from (``sealed`` or ``reconstructed``) and its coverage.
    *BENEFIT_FIELDS,
    "data_source",
    "coverage",
)
#: Extra fields that hold a small dict (decoded as stored, never summed).
DICT_EXTRA_FIELDS = (
    "shadow_missed",
    "cycle_carry",
    "boiler_settlement",
    "boiler_kwh_by_kind",
    "surplus_export_missed",
)
#: Extra fields that hold a flag (decoded as a bool, else ``None``).
BOOL_EXTRA_FIELDS = ("end_inventory_unequal", "efficiency_above_100")
#: Extra fields that hold a list of small dicts.
LIST_EXTRA_FIELDS = ("cycle_details",)
#: Extra fields that hold text; the integer counts are ``COUNT_EXTRA_FIELDS``.
TEXT_EXTRA_FIELDS = (
    "sum_check",
    "price_source",
    "tariff",
    "regime",
    "data_source",
    "coverage",
    "meter_basis_source",
    "meter_basis_day_reason",
    "battery_standby_unknown_reason",
)
COUNT_EXTRA_FIELDS = (
    "priced_quarters",
    "battery_standby_unknown_quarters",
    "expected_quarters",
    "cycle_count",
    "tax_year",
    ALLOCATION_COUNT_FIELD,
    LOSS_COUNT_FIELD,
)
#: Tolerance of the sum check, in EUR.
SUM_CHECK_TOLERANCE_EUR = 0.01
SUM_CHECK_OK = "ok"
SUM_CHECK_FAILED = "failed"
REASON_SUM_CHECK_FAILED = "sum_check_failed"
REASON_NO_INPUT = "no_input"
#: Reasons of an open ``planned_net_cost_eur`` (the regret ``issued`` step).
REASON_REGRET_NOT_STORED = "regret_not_stored"
REASON_ISSUED_STEP_MISSING = "issued_step_missing"
#: Extras that carry no ``no_input`` reason when absent (a ``None`` is simply old).
_NO_REASON_EXTRAS = (
    "battery_standby_negative_net_kwh",  # information only, None is normal
    "battery_standby_negative_net_eur",
    "conversion_loss_gap_kwh",  # information only, None without both inputs
    "efficiency_above_100",
    "battery_standby_unknown_quarters",
    "battery_standby_unknown_kwh",
    "battery_standby_unknown_reason",
    *ALLOCATION_FIELDS,  # the reasons are set from the ``allocation`` keyword
    ALLOCATION_COUNT_FIELD,
    LOSS_MEASURED_FIELD,
    LOSS_COUNT_FIELD,
    *END_INVENTORY_FIELDS,  # the reasons are set by ``end_inventory``
    "baseline_gap_eur",
    "day_path_gap_eur",
    "sum_check_diff_eur",
    "soc_start_kwh",
    "soc_end_kwh",
    "stored_value_rate_eur_kwh",
    "price_revaluation_eur",
    "load_basis_offset_eur",
    "cost_no_solar_no_battery_eur",  # the reason is set from the builder keyword
    "meter_basis_diff_kwh",
    "meter_basis_diff_eur",
    # Where the day figure came from (``quarters`` or ``counters``) and, when
    # it is None, why. Text, information only.
    "meter_basis_source",
    "meter_basis_day_reason",
    "p1_import_delta_kwh",  # the reason is set from ``p1_delta_reasons``
    "p1_export_delta_kwh",
    "battery_standby_kwh",
    "battery_standby_eur",
    "battery_standby_negative_net_kwh",
    "battery_standby_negative_net_eur",
    "battery_standby_unknown_quarters",
    "battery_standby_unknown_kwh",
    "battery_standby_unknown_reason",
    "boiler_kwh",
    "boiler_cost_eur",
    "boiler_flat_cost_eur",
    "boiler_settlement",
    "boiler_kwh_by_kind",
    "surplus_export_missed",
    *DISCHARGE_FIELDS,
    *FLOW_FIELDS,
    *CYCLE_FIELDS,
    "data_source",
    "coverage",
)
REASON_MISSING = "missing"
#: ``reasons[field]`` of a field that a read-only view rebuilt from other stored
#: fields of the same row (never written back to the store).
REASON_RECONSTRUCTED = "reconstructed"


@dataclass
class FinanceDay:
    """One financial day row; ``None`` means unavailable (see ``reasons``)."""

    date: str
    version: str | None = None
    #: The NEGATIVE of a net return (savings + export gain - wear + stored-value
    #: change), not a cash expense; compare with ``net_result_eur``, not with
    #: ``cost_without_battery_eur``.
    actual_net_cost_eur: float | None = None
    #: Pure cash on the AC load without a battery (no wear, no stored value).
    cost_without_battery_eur: float | None = None
    #: Simulated plain self-consumption baseline, also the negative of a net
    #: return (not a cash expense).
    plain_self_consumption_cost_eur: float | None = None
    planned_net_cost_eur: float | None = None
    wear_eur: float | None = None
    cycles: float | None = None
    missed_eur: float | None = None
    #: Theoretical cost (hindsight optimum, perfect prices and forecasts).
    hindsight_cost_eur: float | None = None
    efficiency_source: str | None = None
    #: Sealed wear rate (EUR per DC kWh) the day was booked at; not summed.
    wear_rate_eur_per_dc_kwh: float | None = None
    #: Whether that rate came from a known cycles-per-year basis.
    wear_cpy_known: bool | None = None
    #: Sealed opening/closing SoC (kWh) and the stored-energy rate (EUR/kWh) that
    #: valued the day's SoC change; information only, never summed.
    soc_start_kwh: float | None = None
    soc_end_kwh: float | None = None
    stored_value_rate_eur_kwh: float | None = None
    #: Closing SoC of the hindsight optimum (kWh, from the evaluation record).
    end_soc_hindsight_kwh: float | None = None
    #: ``soc_end_kwh - end_soc_hindsight_kwh``: positive when the battery ended
    #: fuller than the optimum. ``None`` with a reason when either is unknown.
    end_inventory_gap_kwh: float | None = None
    #: ``abs(end_inventory_gap_kwh) > END_INVENTORY_TOLERANCE_KWH``.
    end_inventory_unequal: bool | None = None
    #: ``missed_eur - (soc_end_kwh - evaluation realised end SoC) *
    #: stored_value_rate_eur_kwh``: the regret restated on the sealed closing SoC;
    #: equals ``missed_eur`` when both realised readings agree. Information only.
    regret_equal_inventory_eur: float | None = None
    #: ``soc_start_kwh * (stored_value_rate_eur_kwh - previous day's rate)``: the
    #: price revaluation of the opening stock, a return like ``stored_value_eur``
    #: (positive: the opening stock became worth more). Information only, in no
    #: sum and not in ``net_result_eur``; ``None`` without the previous day's rate.
    price_revaluation_eur: float | None = None
    #: No-battery net cash on the house load minus the same on the AC load (the
    #: two zero-lines of ``cash_saving_eur`` and ``cost_without_battery_eur``).
    #: Information only, in no sum and not in ``net_result_eur``; ``None`` when
    #: either window is unavailable or the row is older than the field.
    load_basis_offset_eur: float | None = None
    #: Day sum of the quarters' P1 minus inverter-grid net import (kWh) and its
    #: priced value (EUR). Information only, in no sum and not in
    #: ``net_result_eur``; ``None`` when no quarter has a value or the row is old.
    meter_basis_diff_kwh: float | None = None
    meter_basis_diff_eur: float | None = None
    #: ``quarters`` or ``counters`` (the source of the two figures above) and, when
    #: they are None, the reason; ``None`` on an old row. Information only.
    meter_basis_source: str | None = None
    meter_basis_day_reason: str | None = None
    #: P1 import/export counter deltas of the day (kWh) read at sealing; None
    #: (with a reason) when unreadable and on a row sealed before schema 3.
    p1_import_delta_kwh: float | None = None
    p1_export_delta_kwh: float | None = None
    #: Standby battery energy of the quarters without an EMS command: net kWh
    #: (charge minus discharge) and EUR (positive = cost). Information only, in
    #: no sum; ``None`` without raw values or the row is old.
    battery_standby_kwh: float | None = None
    battery_standby_eur: float | None = None
    #: Standby net is never negative: a negative net is clamped to 0.0 and the
    #: raw value kept here. Quarters without battery flow data are not in the
    #: sum: their count, the gap (kWh, ``None`` when unknown) and a reason.
    battery_standby_negative_net_kwh: float | None = None
    #: EUR of that raw negative net (each quarter at its own price).
    battery_standby_negative_net_eur: float | None = None
    battery_standby_unknown_quarters: int | None = None
    battery_standby_unknown_kwh: float | None = None
    battery_standby_unknown_reason: str | None = None
    #: Modelled inverter conversion loss at the import price; information only.
    conversion_loss_eur: float | None = None
    #: Cost of the whole AC load bought from the grid with no solar and no
    #: battery (EUR, positive = cost); ``None`` with a reason when a quarter is
    #: unpriced. Information only.
    cost_no_solar_no_battery_eur: float | None = None
    #: Sealed LP day: import saving plus export gain (a saving, not a cost).
    cash_saving_eur: float | None = None
    #: ``cash_saving_eur + conversion_loss_eur`` (None when either is unknown).
    gross_cash_saving_eur: float | None = None
    #: Legacy field, written by rows sealed before ``delta_basis_gap_eur``
    #: existed; new rows hold ``None``. ``cash_saving_eur -
    #: (cost_without_battery_eur - actual_net_cost_eur)``. It mixes a cash saving
    #: on the house load with a row
    #: difference whose ``actual_net_cost_eur`` is the negative of a net return,
    #: so it contains the wear term, the stored-value term and the AC-versus-house-
    #: load difference. It is not the difference of two zero-measurements.
    baseline_gap_eur: float | None = None
    #: ``cash_saving_eur + actual_net_cost_eur`` (None when unknown): both are
    #: deltas on the same basis, ``cash_saving_eur - net_return_evaluation``,
    #: because ``actual_net_cost_eur`` is the negative of the evaluation-path net
    #: return. It collects the wear term, the stored-value term and the
    #: house-load versus evaluation-path difference.
    delta_basis_gap_eur: float | None = None
    #: ``net_result_eur + actual_net_cost_eur`` (None when either is unknown): the
    #: sealed LP day minus the evaluation path, both as a net return. Deliberate
    #: terms only: the wear basis (sealed wear on the battery meter, evaluation
    #: wear on the SoC steps) and the stored-value rate (live price while the day
    #: is open, sealed rate after). Information only, in no sum; rows written
    #: before the field decode ``None``.
    day_path_gap_eur: float | None = None
    #: Sealed LP day: value of the change in stored energy.
    stored_value_eur: float | None = None
    #: Sealed LP day total (a return, not a cost).
    net_result_eur: float | None = None
    #: ``ok`` or ``failed`` (cash saving - wear + stored value against net).
    sum_check: str | None = None
    #: Signed difference of that check (computed minus net), EUR.
    sum_check_diff_eur: float | None = None
    #: Quarters of the day with both prices, the quarters the day has, where the
    #: prices came from and the tariff identifier (``supplier:contract``).
    priced_quarters: int | None = None
    expected_quarters: int | None = None
    price_source: str | None = None
    tariff: str | None = None
    #: Regime (``netting`` or ``post_netting_2027``) and tax year of the local
    #: date the day was closed under; ``None`` on an old row.
    regime: str | None = None
    tax_year: int | None = None
    #: ``rolling_missed`` result: 7d and 30d sums per regime; information only.
    shadow_missed: dict[str, Any] | None = None
    #: Missed value split: planned but not executed, and the hindsight gap.
    missed_execution_eur: float | None = None
    missed_planning_eur: float | None = None
    missed_forecast_eur: float | None = None
    #: Measured boiler energy (kWh), its REALISED cost at the quarter import
    #: prices, and the THEORETICAL flat-price reference (same kWh at the day's
    #: mean import price). Information only, in no sum; ``None`` below coverage.
    boiler_kwh: float | None = None
    boiler_cost_eur: float | None = None
    boiler_flat_cost_eur: float | None = None
    #: Planned against measured boiler kWh and EUR (``boiler_settlement``).
    boiler_settlement: dict[str, Any] | None = None
    #: Measured boiler kWh by kind (``boiler_kwh_by_kind``); sums to ``boiler_kwh``.
    boiler_kwh_by_kind: dict[str, Any] | None = None
    #: Surplus export a car or boiler could have used (``surplus_export_missed``).
    surplus_export_missed: dict[str, Any] | None = None
    #: Value of the DC discharge at the import prices it displaced, its wear
    #: (positive cost) and value minus wear. Information only, in no sum.
    discharge_value_eur: float | None = None
    discharge_wear_eur: float | None = None
    discharge_saving_eur: float | None = None
    #: Measured flows of the day (kWh): grid import and export, house load, PV,
    #: EV, battery charge and discharge on the DC side, and the modelled
    #: conversion loss. ``None`` (with a reason) when not measured: never 0.
    import_kwh: float | None = None
    export_kwh: float | None = None
    load_kwh: float | None = None
    pv_kwh: float | None = None
    charge_dc_kwh: float | None = None
    discharge_dc_kwh: float | None = None
    ev_kwh: float | None = None
    conversion_loss_kwh: float | None = None
    #: Battery flow allocation day totals (kWh, estimated) and the number of
    #: quarter records behind them (``ALLOCATION_FIELDS``). ``None`` with a reason.
    grid_charge_kwh: float | None = None
    pv_charge_kwh: float | None = None
    battery_to_grid_kwh: float | None = None
    battery_to_house_kwh: float | None = None
    allocation_quarters_recorded: int | None = None
    #: Measured DC-side loss of the day and its quarter count (additive).
    loss_dc_kwh_measured: float | None = None
    loss_quarters_recorded: int | None = None
    #: Modelled ``conversion_loss_kwh`` minus measured ``loss_dc_kwh_measured``, and
    #: true when the measured DC-side loss is negative. Information only.
    conversion_loss_gap_kwh: float | None = None
    efficiency_above_100: bool | None = None
    #: Idle-day residual (``idle_residual``): EUR and kWh, ``None`` with a reason.
    idle_residual_eur: float | None = None
    idle_residual_kwh: float | None = None
    #: Charge cycles that ended on the day: count, measured charged/discharged
    #: kWh, summed net yield (``None`` when any cycle is unsettled), one dict per
    #: cycle and the cycle still open at the day end. ``None`` on an old row.
    cycle_count: int | None = None
    cycle_charged_kwh: float | None = None
    cycle_discharged_kwh: float | None = None
    cycle_net_yield_eur: float | None = None
    cycle_details: list[dict[str, Any]] | None = None
    cycle_carry: dict[str, Any] | None = None
    #: Day benefit in EUR (``BENEFIT_FIELDS``): panels (a), battery (b), extra
    #: EMS benefit (c) and export revenue. ``None`` (never 0) when not supplied.
    pv_benefit_eur: float | None = None
    battery_benefit_eur: float | None = None
    ems_extra_eur: float | None = None
    export_revenue_eur: float | None = None
    #: ``sealed`` or ``reconstructed``, and a free coverage label; ``None`` if unknown.
    data_source: str | None = None
    coverage: str | None = None
    #: Execution cost per fault cause (EUR); empty when none or unavailable.
    fault_causes: dict[str, float] = field(default_factory=dict)
    reasons: dict[str, str] = field(default_factory=dict)
    schema: int = SCHEMA

    @property
    def complete(self) -> bool:
        return all(getattr(self, name) is not None for name in REQUIRED_FIELDS)


def reconstruct_net_result(row: FinanceDay) -> FinanceDay:
    """Read-only copy with ``net_result_eur`` rebuilt from its own documented parts.

    ``net_result_eur = cash_saving_eur - wear_eur + stored_value_eur``. Only a
    row that lacks ``net_result_eur`` while all three parts are stored is
    rebuilt; the copy flags it in ``reasons`` as ``reconstructed``. Any other
    row is returned unchanged, and the stored row is never touched.
    """
    if row.net_result_eur is not None:
        return row
    cash = _finite(row.cash_saving_eur)
    wear = _finite(row.wear_eur)
    stored = _finite(row.stored_value_eur)
    if cash is None or wear is None or stored is None:
        return row
    return replace(
        row,
        net_result_eur=round(cash - wear + stored, 6),
        reasons={**row.reasons, "net_result_eur": REASON_RECONSTRUCTED},
    )


def _finite(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if math.isfinite(value) else None


#: Cause of a quarter disrupted by a restart, install, update or reload. Record
#: only: its EUR is kept apart from the execution faults; no control path reads it.
EXTERNAL_INSTALLATION = "external_installation"
#: Fixed fault cause codes of ``execution_gap`` (evidence_sections) plus
#: ``external_installation`` (the ``external_installation`` flag of a quarter).
FAULT_CAUSES = (
    "not_commanded",
    "not_executed",
    "discharged_instead",
    "hold_leak",
    EXTERNAL_INSTALLATION,
)
REASON_SPLIT_UNAVAILABLE = "split_unavailable"


def is_external(quarter: Any) -> bool:
    """Whether a stored quarter entry carries the ``external_installation`` tag.

    Pure; only the exact flag ``True`` counts, anything else is False.
    """
    return isinstance(quarter, Mapping) and quarter.get(EXTERNAL_INSTALLATION) is True


def _clean_causes(raw: Any) -> dict[str, float]:
    """Only known cause codes with finite values; anything else is dropped."""
    if not isinstance(raw, Mapping):
        return {}
    out: dict[str, float] = {}
    for code in FAULT_CAUSES:
        value = _finite(raw.get(code))
        if value is not None:
            out[code] = value
    return out


def fault_causes_from_sections(
    sections: Mapping[str, Any] | None,
) -> tuple[dict[str, float], str]:
    """Execution cost per fault cause from the stored evidence of a day.

    For each quarter label whose ``execution`` entry carries an
    ``execution_gap`` code (or the ``external_installation`` flag, which wins
    over the gap code), the quarter's execution value of the regret
    ladder split (``regret.quarters[label].execution``) is added to that code,
    WITH its sign. The result is therefore not required to equal the day
    execution component: quarters without a gap code count in the day
    component but in no cause. Quarters without a computed value add nothing.

    Returns ``(causes, reason)``. When the evidence is pruned or the ladder
    split is unavailable the mapping is empty with reason
    ``split_unavailable`` (never a fabricated 0). A day without gaps gives an
    empty mapping and an empty reason.
    """
    regret = sections.get("regret") if isinstance(sections, Mapping) else None
    if not isinstance(regret, Mapping) or regret.get("split") != "computed":
        return {}, REASON_SPLIT_UNAVAILABLE
    ladder_quarters = regret.get("quarters")
    execution = sections.get("execution")  # type: ignore[union-attr]
    exec_quarters = (
        execution.get("quarters") if isinstance(execution, Mapping) else None
    )
    if not isinstance(ladder_quarters, Mapping) or not isinstance(
        exec_quarters, Mapping
    ):
        return {}, ""
    causes: dict[str, float] = {}
    for label, entry in exec_quarters.items():
        code = entry.get("execution_gap") if isinstance(entry, Mapping) else None
        if isinstance(entry, Mapping) and entry.get(EXTERNAL_INSTALLATION) is True:
            # A disrupted quarter replaces its gap code, whatever it was.
            code = EXTERNAL_INSTALLATION
        if code not in FAULT_CAUSES:
            continue
        quarter = ladder_quarters.get(label)
        value = (
            _finite(quarter.get("execution")) if isinstance(quarter, Mapping) else None
        )
        if value is not None:
            causes[code] = causes.get(code, 0.0) + value
    return causes, ""


def sum_check(
    cash_saving: float | None,
    wear: float | None,
    stored_value: float | None,
    net: float | None,
    cost_without_battery: float | None = None,
    actual_net_cost: float | None = None,
    baseline_gap_eur: float | None = None,
    delta_basis_gap_eur: float | None = None,
    gross_cash_saving: float | None = None,
    conversion_loss: float | None = None,
) -> tuple[str | None, float | None]:
    """Compare two routes of the day result and the loss leg within 0.01 EUR.

    ``wear`` is the positive cost. Works on the unrounded values.

    * Route 1: ``cash_saving - wear + stored_value`` against ``net``.
    * Route 2, new row: ``(-actual_net_cost) + delta_basis_gap - wear +
      stored_value`` against ``net``.
    * Route 2, legacy row (no ``delta_basis_gap``): ``(cost_without_battery -
      actual_net_cost) + baseline_gap - wear + stored_value`` against ``net``.
    * Loss leg: ``gross_cash_saving - conversion_loss`` against ``cash_saving``.

    The first four inputs are required: when one is unavailable the result is
    ``(None, None)``. Route 2 and the loss leg run only when all of their own
    inputs are present (legacy rows lack them and keep the route-1 result).
    Returns ``("ok", diff)`` or ``("failed", diff)`` where ``diff`` is the
    largest absolute difference of the legs run, with its sign.
    """
    parts = [_finite(v) for v in (cash_saving, wear, stored_value, net)]
    if any(v is None for v in parts):
        return None, None
    cash, cost, stored, total = parts
    diffs = [cash - cost + stored - total]
    delta_gap = _finite(delta_basis_gap_eur)
    actual_cost = _finite(actual_net_cost)
    route2 = [
        _finite(v) for v in (cost_without_battery, actual_net_cost, baseline_gap_eur)
    ]
    if delta_gap is not None and actual_cost is not None:
        diffs.append((-actual_cost) + delta_gap - cost + stored - total)
    elif all(v is not None for v in route2):
        without, actual, gap = route2
        diffs.append((without - actual) + gap - cost + stored - total)
    loss = [_finite(v) for v in (gross_cash_saving, conversion_loss)]
    if all(v is not None for v in loss):
        diffs.append(loss[0] - loss[1] - cash)
    diff = max(diffs, key=abs)
    # The tiny margin keeps a difference of exactly 0.01 passing despite float
    # representation; 0.011 still fails.
    ok = abs(diff) <= SUM_CHECK_TOLERANCE_EUR + 1e-9
    return (SUM_CHECK_OK if ok else SUM_CHECK_FAILED), diff


def _eval_value(
    evaluation: Mapping[str, Any] | None, key: str
) -> tuple[float | None, str]:
    """A ``{"value", "label"}`` figure of the stored evaluation, else its reason."""
    item = (evaluation or {}).get(key)
    if not isinstance(item, Mapping):
        return None, "no_evaluation"
    value = _finite(item.get("value"))
    if value is None:
        return None, str(item.get("reason") or REASON_MISSING)
    return value, ""


#: Row field to the evaluation key it comes from.
EVALUATION_FIELDS = (
    ("actual_net_cost_eur", "realised_cost_eur"),
    ("plain_self_consumption_cost_eur", "baseline_cost_eur"),
    ("missed_eur", "regret_eur"),
    ("hindsight_cost_eur", "hindsight_cost_eur"),
)


def evaluation_fields(
    evaluation: Mapping[str, Any] | None,
) -> tuple[dict[str, float | None], dict[str, str]]:
    """The evaluation-derived row figures and their reasons (``""`` when present)."""
    values: dict[str, float | None] = {}
    reasons: dict[str, str] = {}
    for name, key in EVALUATION_FIELDS:
        values[name], reasons[name] = _eval_value(evaluation, key)
    return values, reasons


def end_inventory(
    evaluation: Mapping[str, Any] | None,
    soc_end_kwh: float | None,
    missed_eur: float | None,
    stored_value_rate_eur_kwh: float | None,
) -> tuple[dict[str, Any], dict[str, str]]:
    """The end-inventory comparison figures and their reasons.

    The realised end SoC stays ``soc_end_kwh`` (sealed). The evaluation holds its
    own realised reading (history record) and the hindsight closing SoC. The
    regret restated on the sealed reading is
    ``missed_eur - (soc_end_kwh - evaluation realised) * stored_value_rate``.
    An unknown input gives ``None`` with a reason, never 0. An evaluation record
    without an ``end_soc_kwh`` block (an old day) is simply old: no reasons.
    """
    raw_item = (evaluation or {}).get("end_soc_kwh")
    soc_item = raw_item if isinstance(raw_item, Mapping) else {}
    hindsight, hindsight_reason = _eval_value({"v": soc_item.get("hindsight")}, "v")
    eval_realised, _ = _eval_value({"v": soc_item.get("realised")}, "v")
    sealed = _finite(soc_end_kwh)
    rate = _finite(stored_value_rate_eur_kwh)
    missed = _finite(missed_eur)
    values: dict[str, Any] = dict.fromkeys(END_INVENTORY_FIELDS)
    values["end_soc_hindsight_kwh"] = hindsight
    reasons: dict[str, str] = {}
    if hindsight is None:
        reasons["end_soc_hindsight_kwh"] = hindsight_reason
    if sealed is None or hindsight is None:
        reasons["end_inventory_gap_kwh"] = reasons["end_inventory_unequal"] = (
            REASON_NO_INPUT
        )
    else:
        gap = sealed - hindsight
        values["end_inventory_gap_kwh"] = gap
        values["end_inventory_unequal"] = abs(gap) > END_INVENTORY_TOLERANCE_KWH
    if None in (sealed, eval_realised, rate, missed):
        reasons["regret_equal_inventory_eur"] = REASON_NO_INPUT
    else:
        values["regret_equal_inventory_eur"] = missed - (sealed - eval_realised) * rate
    if not soc_item:
        reasons = {}
    return values, reasons


def baseline_gap(
    cash_saving: float | None,
    cost_without_battery: float | None,
    actual_net_cost: float | None,
) -> float | None:
    """``cash_saving - (cost_without_battery - actual_net_cost)``, else ``None``.

    ``cash_saving_eur`` is a cash saving from the net-return baseline (house load
    minus PV); ``cost_without_battery_eur`` is pure cash on the AC load;
    ``actual_net_cost_eur`` is the negative of a net return (savings + export
    gain - wear + stored-value change). So the gap equals
    ``(cash_saving - cost_without_battery) + actual_net_cost`` and, with
    ``actual_net_cost = -(cash_saving' - wear + stored)`` of the evaluation path,
    it collects the wear term, the stored-value term and the AC-versus-house-load
    difference. It is not the difference of two zero-measurements. It changes no
    other field; the two-route sum check uses it.
    """
    if cash_saving is None or cost_without_battery is None or actual_net_cost is None:
        return None
    return cash_saving - (cost_without_battery - actual_net_cost)


def delta_basis_gap(
    cash_saving: float | None,
    actual_net_cost: float | None,
) -> float | None:
    """``cash_saving + actual_net_cost``, else ``None``.

    ``actual_net_cost_eur`` is the negative of the evaluation-path net return, so
    the result is ``cash_saving - net_return_evaluation``: both sides are deltas
    on the same basis (no cash level is subtracted). It collects the wear term,
    the stored-value term and the house-load versus evaluation-path difference.
    """
    if cash_saving is None or actual_net_cost is None:
        return None
    return cash_saving + actual_net_cost


#: A day with battery DC throughput below this (kWh) is an idle day.
IDLE_THROUGHPUT_KWH = 0.5
REASON_NOT_IDLE = "not_idle_day"
REASON_ESTIMATED_QUARTERS = "estimated_quarters"
#: The named battery-standby line is missing: the EUR residual stays raw.
REASON_STANDBY_NOT_NETTED = "standby_not_netted"
#: The named meter-difference line is missing: the kWh residual stays raw.
REASON_METER_DIFF_NOT_NETTED = "meter_diff_not_netted"


def idle_residual(
    cash_saving: float | None,
    conversion_loss_eur: float | None,
    wear_eur: float | None,
    import_kwh: float | None,
    export_kwh: float | None,
    load_kwh: float | None,
    pv_kwh: float | None,
    charge_dc_kwh: float | None,
    discharge_dc_kwh: float | None,
    conversion_loss_kwh: float | None,
    estimated_quarters: float | None = None,
    battery_standby_eur: float | None = None,
    meter_basis_diff_kwh: float | None = None,
) -> tuple[float | None, float | None, str, str]:
    """Measure what an idle battery day leaves above the named lines.

    Returns ``(eur, kwh, eur_reason, kwh_reason)``. Only on a day with DC
    throughput (charge + discharge) below ``IDLE_THROUGHPUT_KWH``; otherwise, or
    when an input is ``None``, both values are ``None`` with a reason code.

    * EUR: ``|cash_saving + conversion_loss_eur + wear_eur + battery_standby_eur|``.
      ``cash_saving`` is a saving (negative = loss); the loss, wear and standby
      are positive costs, and the standby is already inside the P1-basis saving.
    * kWh (grid-flow identity): ``import - export - (load - pv) + ac_net_out -
      meter_basis_diff_kwh`` with ``ac_net_out = discharge_dc - charge_dc -
      conversion_loss_kwh``. A positive value is grid import that neither the
      house load, the battery nor the meter offset explains. The standby is
      already inside the SoC-derived DC flows, so it is not subtracted.

    A missing (``None``) line is never treated as 0: that field stays raw with
    ``standby_not_netted`` (EUR) or ``meter_diff_not_netted`` (kWh). Otherwise
    the reason is ``""`` or ``estimated_quarters`` when the day has estimated
    quarters. A not-netted code wins over ``estimated_quarters``.
    """
    inputs = (
        cash_saving,
        conversion_loss_eur,
        wear_eur,
        import_kwh,
        export_kwh,
        load_kwh,
        pv_kwh,
        charge_dc_kwh,
        discharge_dc_kwh,
        conversion_loss_kwh,
    )
    if any(_finite(v) is None for v in inputs):
        return None, None, REASON_NO_INPUT, REASON_NO_INPUT
    if charge_dc_kwh + discharge_dc_kwh >= IDLE_THROUGHPUT_KWH:
        return None, None, REASON_NOT_IDLE, REASON_NOT_IDLE
    est = _finite(estimated_quarters)
    default_reason = REASON_ESTIMATED_QUARTERS if est and est > 0 else ""
    eur = abs(cash_saving + conversion_loss_eur + wear_eur)
    eur_reason = default_reason
    standby = _finite(battery_standby_eur)
    if standby is None:
        eur_reason = REASON_STANDBY_NOT_NETTED
    else:
        eur = abs(cash_saving + conversion_loss_eur + wear_eur + standby)
    ac_net_out = discharge_dc_kwh - charge_dc_kwh - conversion_loss_kwh
    kwh = import_kwh - export_kwh - (load_kwh - pv_kwh) + ac_net_out
    kwh_reason = default_reason
    meter_diff = _finite(meter_basis_diff_kwh)
    if meter_diff is None:
        kwh_reason = REASON_METER_DIFF_NOT_NETTED
    else:
        kwh -= meter_diff
    return eur, kwh, eur_reason, kwh_reason


def day_path_gap(
    net_result: float | None,
    actual_net_cost: float | None,
) -> float | None:
    """``net_result + actual_net_cost``, else ``None``.

    ``actual_net_cost_eur`` is the negative of the evaluation-path net return, so
    the result is ``net_result - net_return_evaluation``. Cash flows and the
    conversion loss are identical in both paths and cancel; what remains is the
    wear-basis term and the stored-value-rate term (FINANCIAL_DEFINITIONS.md).
    """
    if net_result is None or actual_net_cost is None:
        return None
    return net_result + actual_net_cost


def planned_cost_from_regret(
    regret: Mapping[str, Any] | None,
) -> tuple[float | None, str]:
    """The regret ``issued`` step value and, when absent, why (never 0).

    ``regret_not_stored``: the day has no regret section yet (it is written
    after the day closes, so the row may be sealed first).
    ``issued_step_missing``: the section has no usable ``issued`` step.
    Otherwise the stored reason of the step (for example ``no_issued_plan``).
    """
    if not isinstance(regret, Mapping):
        return None, REASON_REGRET_NOT_STORED
    steps = regret.get("steps")
    step = steps.get("issued") if isinstance(steps, Mapping) else None
    if not isinstance(step, Mapping):
        return None, REASON_ISSUED_STEP_MISSING
    value = _finite(step.get("value"))
    if value is not None:
        return value, ""
    return None, str(step.get("reason") or REASON_ISSUED_STEP_MISSING)


def _count(raw: Any) -> int | None:
    """A non-negative whole count, else ``None``."""
    if isinstance(raw, bool) or not isinstance(raw, int) or raw < 0:
        return None
    return raw


def sum_allocation_day(section: Mapping[str, Any] | None) -> dict[str, Any]:
    """Sum one day's ``battery_allocation`` section into the row inputs.

    Per field only quarters with a known (finite, non-negative) figure count; a
    field without any known figure is ``None`` with a reason (never 0), so an
    unrecorded quarter is a gap and not a zero. ``allocation_quarters_recorded``
    is the number of quarter entries, which makes a short day visible.
    """
    quarters = section.get("quarters") if isinstance(section, Mapping) else None
    entries = [q for q in (quarters or {}).values() if isinstance(q, Mapping)]
    out: dict[str, Any] = {
        ALLOCATION_COUNT_FIELD: len(entries),
        "reasons": {},
    }
    losses = [
        v for v in (_finite(q.get("loss_dc_kwh")) for q in entries) if v is not None
    ]
    out[LOSS_MEASURED_FIELD] = round(sum(losses), 6) if losses else None
    out[LOSS_COUNT_FIELD] = len(losses) if losses else None
    for name in ALLOCATION_FIELDS:
        known = [
            v
            for v in (_finite(q.get(name)) for q in entries)
            if v is not None and v >= 0
        ]
        out[name] = round(sum(known), 6) if known else None
        if not known:
            out["reasons"][name] = (
                REASON_NO_ALLOCATION
                if not entries
                else (
                    next(
                        (str(q["reason"]) for q in entries if q.get("reason")),
                        REASON_NO_ALLOCATION,
                    )
                )
            )
    return out


def build_day_row(
    date: date_type | str,
    version: str | None,
    evaluation: Mapping[str, Any] | None,
    no_battery_cost: float | None,
    no_battery_reason: str,
    plan_cost: float | None,
    wear: float | None,
    cycles: float | None,
    assumptions: Mapping[str, Any] | None = None,
    wear_rate: float | None = None,
    wear_cpy_known: bool | None = None,
    soc_start_kwh: float | None = None,
    soc_end_kwh: float | None = None,
    stored_value_rate_eur_kwh: float | None = None,
    price_revaluation_eur: float | None = None,
    load_basis_offset_eur: float | None = None,
    meter_basis_diff_kwh: float | None = None,
    meter_basis_diff_eur: float | None = None,
    meter_basis_source: str | None = None,
    meter_basis_day_reason: str | None = None,
    p1_import_delta_kwh: float | None = None,
    p1_export_delta_kwh: float | None = None,
    p1_delta_reasons: Mapping[str, str] | None = None,
    battery_standby_kwh: float | None = None,
    battery_standby_eur: float | None = None,
    battery_standby_negative_net_kwh: float | None = None,
    battery_standby_negative_net_eur: float | None = None,
    battery_standby_unknown_quarters: int | None = None,
    battery_standby_unknown_kwh: float | None = None,
    battery_standby_unknown_reason: str | None = None,
    conversion_loss_eur: float | None = None,
    cash_saving_eur: float | None = None,
    stored_value_eur: float | None = None,
    net_result_eur: float | None = None,
    fault_causes: Mapping[str, Any] | None = None,
    fault_causes_reason: str = "",
    plan_cost_reason: str = "",
    boiler_kwh: float | None = None,
    boiler_cost_eur: float | None = None,
    boiler_flat_cost_eur: float | None = None,
    boiler_settlement: Mapping[str, Any] | None = None,
    boiler_kwh_by_kind: Mapping[str, Any] | None = None,
    surplus_export_missed: Mapping[str, Any] | None = None,
    flows: Mapping[str, float | None] | None = None,
    cycle_fields: Mapping[str, Any] | None = None,
    discharge_value_eur: float | None = None,
    discharge_wear_eur: float | None = None,
    discharge_saving_eur: float | None = None,
    pv_benefit_eur: float | None = None,
    battery_benefit_eur: float | None = None,
    ems_extra_eur: float | None = None,
    export_revenue_eur: float | None = None,
    no_solar_no_battery_cost: float | None = None,
    no_solar_no_battery_reason: str = "",
    export_revenue_reason: str = "",
    allocation: Mapping[str, Any] | None = None,
) -> FinanceDay:
    """The row of one day.

    ``allocation`` is ``sum_allocation_day`` of the day's quarter records; a row
    built without it keeps the allocation fields ``None`` and names no reason.

    ``evaluation`` is the stored ``daily_evaluation`` record (realised, baseline
    and regret). ``no_battery_cost`` is the measured
    no-battery counterfactual net cost of the realised window (import cost minus
    export revenue of the same load and PV without a battery), or ``None`` with
    ``no_battery_reason``. ``plan_cost`` is the planned net cost at window
    start. ``assumptions`` may carry ``efficiency_source`` or, as
    ``settlement_assumptions`` emits it, ``round_trip_source``. ``wear_rate`` and
    ``wear_cpy_known`` record the sealed wear rate and its basis (optional).
    The SoC endpoints and the stored-value rate are optional information.
    The last four are the sealed LP day's components and the information-only
    conversion loss; ``sum_check`` runs on them with the row's wear.
    ``flows`` carries the measured day flows named in ``FLOW_FIELDS``; when given,
    an open one gets the reason ``no_input``.
    ``discharge_value_eur``, ``discharge_wear_eur`` and ``discharge_saving_eur``
    (value minus wear) are information only: in no sum, and not to be added to
    ``net_result_eur``, which already carries that wear. ``None`` with the reason
    ``no_input`` when unknown, never 0.
    ``fault_causes`` (see ``fault_causes_from_sections``) is kept as the known
    codes with finite values; ``fault_causes_reason`` is recorded when empty.
    ``plan_cost_reason`` (see ``planned_cost_from_regret``) replaces ``no_input``
    for an open ``planned_net_cost_eur``.
    """
    values, reasons = evaluation_fields(evaluation)
    nb = _finite(no_battery_cost)
    values["cost_without_battery_eur"] = nb
    reasons["cost_without_battery_eur"] = (
        "" if nb is not None else (no_battery_reason or REASON_MISSING)
    )
    for name, raw in (
        ("planned_net_cost_eur", plan_cost),
        ("wear_eur", wear),
        ("cycles", cycles),
    ):
        values[name] = _finite(raw)
        reasons[name] = "" if values[name] is not None else "no_input"
    if values["planned_net_cost_eur"] is None and plan_cost_reason:
        reasons["planned_net_cost_eur"] = plan_cost_reason

    inventory, inventory_reasons = end_inventory(
        evaluation,
        soc_end_kwh,
        values["missed_eur"],
        stored_value_rate_eur_kwh,
    )
    reasons.update(inventory_reasons)
    extras: dict[str, Any] = {
        **inventory,
        "conversion_loss_eur": _finite(conversion_loss_eur),
        "cost_no_solar_no_battery_eur": _finite(no_solar_no_battery_cost),
        "cash_saving_eur": _finite(cash_saving_eur),
        "stored_value_eur": _finite(stored_value_eur),
        "net_result_eur": _finite(net_result_eur),
        "gross_cash_saving_eur": None,
        # Legacy field: new rows never write it.
        "baseline_gap_eur": None,
        "delta_basis_gap_eur": delta_basis_gap(
            _finite(cash_saving_eur), values["actual_net_cost_eur"]
        ),
        "day_path_gap_eur": day_path_gap(
            _finite(net_result_eur), values["actual_net_cost_eur"]
        ),
        "soc_start_kwh": _finite(soc_start_kwh),
        "soc_end_kwh": _finite(soc_end_kwh),
        "stored_value_rate_eur_kwh": _finite(stored_value_rate_eur_kwh),
        "price_revaluation_eur": _finite(price_revaluation_eur),
        "load_basis_offset_eur": _finite(load_basis_offset_eur),
        "meter_basis_diff_kwh": _finite(meter_basis_diff_kwh),
        "meter_basis_diff_eur": _finite(meter_basis_diff_eur),
        "meter_basis_source": meter_basis_source or None,
        "meter_basis_day_reason": meter_basis_day_reason or None,
        "p1_import_delta_kwh": _finite(p1_import_delta_kwh),
        "p1_export_delta_kwh": _finite(p1_export_delta_kwh),
        "battery_standby_kwh": _finite(battery_standby_kwh),
        "battery_standby_eur": _finite(battery_standby_eur),
        "battery_standby_negative_net_kwh": _finite(battery_standby_negative_net_kwh),
        "battery_standby_negative_net_eur": _finite(battery_standby_negative_net_eur),
        "battery_standby_unknown_quarters": (
            battery_standby_unknown_quarters
            if isinstance(battery_standby_unknown_quarters, int)
            and not isinstance(battery_standby_unknown_quarters, bool)
            else None
        ),
        "battery_standby_unknown_kwh": _finite(battery_standby_unknown_kwh),
        "battery_standby_unknown_reason": battery_standby_unknown_reason or None,
        "boiler_kwh": _finite(boiler_kwh),
        "boiler_cost_eur": _finite(boiler_cost_eur),
        "boiler_flat_cost_eur": _finite(boiler_flat_cost_eur),
        "boiler_settlement": dict(boiler_settlement) if boiler_settlement else None,
        "boiler_kwh_by_kind": (
            dict(boiler_kwh_by_kind) if boiler_kwh_by_kind else None
        ),
        "surplus_export_missed": (
            dict(surplus_export_missed) if surplus_export_missed else None
        ),
        "discharge_value_eur": _finite(discharge_value_eur),
        "discharge_wear_eur": _finite(discharge_wear_eur),
        "discharge_saving_eur": _finite(discharge_saving_eur),
        **{name: _finite((flows or {}).get(name)) for name in FLOW_FIELDS},
        **{name: _finite((allocation or {}).get(name)) for name in ALLOCATION_FIELDS},
        ALLOCATION_COUNT_FIELD: _count((allocation or {}).get(ALLOCATION_COUNT_FIELD)),
        LOSS_MEASURED_FIELD: _finite((allocation or {}).get(LOSS_MEASURED_FIELD)),
        LOSS_COUNT_FIELD: _count((allocation or {}).get(LOSS_COUNT_FIELD)),
    }
    if (
        extras["cash_saving_eur"] is not None
        and extras["conversion_loss_eur"] is not None
    ):
        extras["gross_cash_saving_eur"] = (
            extras["cash_saving_eur"] + extras["conversion_loss_eur"]
        )
    status, diff = sum_check(
        extras["cash_saving_eur"],
        values["wear_eur"],
        extras["stored_value_eur"],
        extras["net_result_eur"],
        nb,
        values["actual_net_cost_eur"],
        extras["baseline_gap_eur"],
        extras["delta_basis_gap_eur"],
        extras["gross_cash_saving_eur"],
        extras["conversion_loss_eur"],
    )
    extras["sum_check"] = status
    extras["sum_check_diff_eur"] = diff
    for name in (*extras,):
        if name not in _NO_REASON_EXTRAS and extras[name] is None:
            reasons[name] = REASON_NO_INPUT
    # A missing P1 delta carries its reason (``no_counter`` when the caller gave
    # reasons but none for it). A row built without a read names no reason.
    for name in ("p1_import_delta_kwh", "p1_export_delta_kwh"):
        if extras[name] is None and p1_delta_reasons is not None:
            reasons[name] = str(p1_delta_reasons.get(name) or "no_counter")
    if extras["cost_no_solar_no_battery_eur"] is None:
        reasons["cost_no_solar_no_battery_eur"] = (
            no_solar_no_battery_reason or REASON_MISSING
        )
    if status == SUM_CHECK_FAILED:
        reasons["sum_check"] = REASON_SUM_CHECK_FAILED
    if flows is not None:
        # A row sealed with flow sources names the open ones; an old row has none.
        for name in (*FLOW_FIELDS, *DISCHARGE_FIELDS, "boiler_kwh"):
            if extras[name] is None:
                reasons[name] = REASON_NO_INPUT

    if allocation is not None:
        given_reasons = allocation.get("reasons")
        for name in ALLOCATION_FIELDS:
            if extras[name] is None:
                reasons[name] = str(
                    (given_reasons or {}).get(name) or REASON_NO_ALLOCATION
                )

    idle_eur, idle_kwh, idle_eur_reason, idle_kwh_reason = idle_residual(
        extras["cash_saving_eur"],
        extras["conversion_loss_eur"],
        values["wear_eur"],
        *(extras[name] for name in FLOW_FIELDS[:4]),
        extras["charge_dc_kwh"],
        extras["discharge_dc_kwh"],
        extras["conversion_loss_kwh"],
        (flows or {}).get("estimated_quarters"),
        extras["battery_standby_eur"],
        extras["meter_basis_diff_kwh"],
    )
    measured_loss = extras[LOSS_MEASURED_FIELD]
    modelled_loss = extras["conversion_loss_kwh"]
    extras["conversion_loss_gap_kwh"] = (
        None
        if measured_loss is None or modelled_loss is None
        else round(modelled_loss - measured_loss, 6)
    )
    extras["efficiency_above_100"] = (
        None if measured_loss is None else measured_loss < 0
    )
    extras["idle_residual_eur"] = idle_eur
    extras["idle_residual_kwh"] = idle_kwh
    for name, idle_reason in zip(
        IDLE_RESIDUAL_FIELDS, (idle_eur_reason, idle_kwh_reason), strict=True
    ):
        # Like the flows: a row built without flow sources names no reason.
        if idle_reason and (flows is not None or idle_reason != REASON_NO_INPUT):
            reasons[name] = idle_reason

    for name in CYCLE_FIELDS:
        extras[name] = (cycle_fields or {}).get(name)
    # Benefit figures: stored only when a caller passes them; else None + reason.
    for name, raw in zip(
        BENEFIT_FIELDS,
        (pv_benefit_eur, battery_benefit_eur, ems_extra_eur, export_revenue_eur),
        strict=True,
    ):
        extras[name] = _finite(raw)
        if extras[name] is None:
            reasons[name] = REASON_NO_INPUT
            if name == "export_revenue_eur" and export_revenue_reason:
                # The caller names why (no_prices / incomplete_quarters).
                reasons[name] = export_revenue_reason

    causes = _clean_causes(fault_causes)
    if not causes and fault_causes_reason:
        reasons["fault_causes"] = fault_causes_reason

    given = assumptions or {}
    source = given.get("efficiency_source") or given.get("round_trip_source")
    return FinanceDay(
        date=date.isoformat() if isinstance(date, date_type) else str(date),
        version=version,
        efficiency_source=str(source) if source else None,
        wear_rate_eur_per_dc_kwh=_finite(wear_rate),
        wear_cpy_known=wear_cpy_known if isinstance(wear_cpy_known, bool) else None,
        reasons={k: v for k, v in reasons.items() if v},
        fault_causes=causes,
        **values,
        **extras,
    )


def encode_row(row: FinanceDay) -> dict[str, Any]:
    """The row as a plain dict."""
    return {
        "schema": row.schema,
        "date": row.date,
        "version": row.version,
        **{name: getattr(row, name) for name in NUMERIC_FIELDS},
        "efficiency_source": row.efficiency_source,
        "wear_rate_eur_per_dc_kwh": row.wear_rate_eur_per_dc_kwh,
        "wear_cpy_known": row.wear_cpy_known,
        **{name: getattr(row, name) for name in EXTRA_FIELDS},
        "fault_causes": _clean_causes(row.fault_causes),
        "reasons": dict(row.reasons),
    }


def decode_row(data: Mapping[str, Any]) -> FinanceDay | None:
    """A row from a dict; missing fields become None, extra fields are ignored.

    Returns None when there is no usable ``date``.
    """
    date = data.get("date") if isinstance(data, Mapping) else None
    if not isinstance(date, str) or not date:
        return None
    reasons = data.get("reasons")
    schema = data.get("schema")
    version = data.get("version")
    source = data.get("efficiency_source")
    cpy_known = data.get("wear_cpy_known")
    values = {name: _finite(data.get(name)) for name in NUMERIC_FIELDS}
    extras: dict[str, Any] = {}
    for name in EXTRA_FIELDS:
        raw = data.get(name)
        if name in TEXT_EXTRA_FIELDS:
            extras[name] = raw if isinstance(raw, str) else None
        elif name in DICT_EXTRA_FIELDS:
            extras[name] = dict(raw) if isinstance(raw, Mapping) else None
        elif name in BOOL_EXTRA_FIELDS:
            extras[name] = raw if isinstance(raw, bool) else None
        elif name in LIST_EXTRA_FIELDS:
            extras[name] = (
                [dict(x) for x in raw if isinstance(x, Mapping)]
                if isinstance(raw, list)
                else None
            )
        elif name in COUNT_EXTRA_FIELDS:
            count = _finite(raw)
            extras[name] = None if count is None else int(count)
        else:
            extras[name] = _finite(raw)
    row_reasons = {
        str(k): str(v)
        for k, v in (reasons if isinstance(reasons, Mapping) else {}).items()
    }
    for name, value in values.items():
        if value is None:
            row_reasons.setdefault(name, REASON_MISSING)
    return FinanceDay(
        date=date,
        version=str(version) if version is not None else None,
        efficiency_source=str(source) if source is not None else None,
        wear_rate_eur_per_dc_kwh=_finite(data.get("wear_rate_eur_per_dc_kwh")),
        wear_cpy_known=cpy_known if isinstance(cpy_known, bool) else None,
        reasons=row_reasons,
        fault_causes=_clean_causes(data.get("fault_causes")),
        schema=schema
        if isinstance(schema, int) and not isinstance(schema, bool)
        else SCHEMA,
        **values,
        **extras,
    )


REASON_NOT_COMPUTED = "not_computed"


def missed_split_fields(
    regret: Mapping[str, Any] | None,
) -> tuple[dict[str, float | None], dict[str, str]]:
    """The execution/planning split of the stored ``regret`` section of a day.

    Parts are taken as the ladder rounded them (never rounded again). When the
    split is not computed both are ``None`` and ``reasons`` carries the stored
    failure reason of the failed step (never a guess).
    """
    empty: dict[str, float | None] = {
        "missed_execution_eur": None,
        "missed_planning_eur": None,
        "missed_forecast_eur": None,
    }
    if not isinstance(regret, Mapping):
        return empty, {}
    try:
        if regret.get("split") == "computed":
            comps = regret["components"]
            values = {
                "missed_execution_eur": _finite(comps["execution"]["value"]),
                "missed_planning_eur": None,
                "missed_forecast_eur": None,
            }
            fc = _finite(comps["forecast"]["value"])
            mt = _finite(comps["model_threshold"]["value"])
            if fc is not None and mt is not None:
                values["missed_planning_eur"] = fc + mt
                values["missed_forecast_eur"] = fc
            if None not in values.values():
                return values, {}
    except (KeyError, TypeError):
        pass
    reasons = regret.get("failure_reasons")
    step = regret.get("failed_step")
    reason = (
        reasons.get(step) if isinstance(reasons, Mapping) and step is not None else None
    )
    text = str(reason or REASON_NOT_COMPUTED)
    return empty, {"missed_execution_eur": text, "missed_forecast_eur": text}


#: Rolling windows of the shadow signal, in local days up to and including the day.
ROLLING_WINDOWS = (("7d", 7), ("30d", 30))


def rolling_missed(
    rows: Iterable[Mapping[str, Any]],
    day: date_type | str,
    regime_of: Callable[[date_type], str],
) -> dict[str, dict[str, dict[str, Any]]]:
    """Missed value summed over the last 7 and 30 local days, per regime.

    Reads stored rows with a finite ``missed_eur`` dated within the window
    (``day`` included, ``day - N`` excluded). Negatives count, order is
    irrelevant, a gap shortens ``days`` and is never extrapolated.
    Returns ``{'7d': {regime: {'eur': x, 'days': n}}, '30d': {...}}``.
    """
    end = day if isinstance(day, date_type) else date_type.fromisoformat(day)
    result: dict[str, dict[str, dict[str, Any]]] = {k: {} for k, _n in ROLLING_WINDOWS}
    seen: set[date_type] = set()
    for data in rows:
        decoded = decode_row(data)
        if decoded is None or decoded.missed_eur is None:
            continue
        try:
            d = date_type.fromisoformat(decoded.date)
        except ValueError:
            continue
        age = (end - d).days
        if age < 0 or age >= 30 or d in seen:
            continue
        seen.add(d)
        regime = regime_of(d)
        for key, length in ROLLING_WINDOWS:
            if age < length:
                bucket = result[key].setdefault(regime, {"eur": 0.0, "days": 0})
                bucket["eur"] += decoded.missed_eur
                bucket["days"] += 1
    for windows in result.values():
        for bucket in windows.values():
            bucket["eur"] = round(bucket["eur"], 4)
    return result


def _calendar_regime(day: date_type) -> str:
    """Tariff regime of a local date (lazy import keeps this module light)."""
    from ..tariffs.gate import REGIME_NETTING, REGIME_POST_NETTING
    from ..tariffs.rules import DUTCH_RULES, netting_active_at

    return (
        REGIME_NETTING if netting_active_at(day, DUTCH_RULES) else REGIME_POST_NETTING
    )


def _key(row: FinanceDay, by: str) -> str:
    if by == BY_VERSION:
        return row.version or "unknown"
    day = date_type.fromisoformat(row.date)
    if by == BY_WEEK:
        iso = day.isocalendar()
        key = f"{iso.year}-W{iso.week:02d}"
        monday = day - timedelta(days=day.weekday())
        if _calendar_regime(monday) == _calendar_regime(monday + timedelta(days=6)):
            return key
        # The week spans two tariff regimes: one cell per regime, same prefix.
        return f"{key}:{row.regime or _calendar_regime(day)}"
    if by == BY_MONTH:
        return f"{day.year}-{day.month:02d}"
    return f"{day.year}"


def aggregate(rows: Iterable[FinanceDay], by: str) -> dict[str, dict[str, Any]]:
    """Sums per ``week`` (ISO), ``month``, ``year`` or ``version``, keyed by period.

    Each group has the summed numeric and aggregate extra fields (None when
    no day has it), ``days`` (every row), ``days_with_data`` and ``days_empty``
    (no euro value at all, reason ``no_input``) and ``complete_days``.
    ``field_days`` counts per
    contributing days than ``days`` is a partial total (never read as complete).
    """
    if by not in AGGREGATE_BY:
        raise ValueError(f"unknown aggregate: {by!r}")
    groups: dict[str, dict[str, Any]] = {}
    for row in rows:
        group = groups.setdefault(
            _key(row, by),
            {
                **dict.fromkeys(NUMERIC_FIELDS),
                **dict.fromkeys(AGGREGATE_EXTRA_FIELDS),
                "days": 0,
                "days_with_data": 0,
                "days_empty": 0,
                "complete_days": 0,
                "field_days": dict.fromkeys(
                    (*NUMERIC_FIELDS, *AGGREGATE_EXTRA_FIELDS), 0
                ),
            },
        )
        group["days"] += 1
        if all(getattr(row, n) is None for n in _PERIOD_EURO_FIELDS):
            group["days_empty"] += 1
        else:
            group["days_with_data"] += 1
        group["complete_days"] += int(row.complete)
        for name in (*NUMERIC_FIELDS, *AGGREGATE_EXTRA_FIELDS):
            value = getattr(row, name)
            if value is not None:
                group[name] = (group[name] or 0.0) + value
                group["field_days"][name] += 1
    return dict(sorted(groups.items()))


#: Decimals kept in a stored period record (stable sums, idempotent rebuilds).
PERIOD_DECIMALS = 6
#: The price revaluation is summed by ``aggregate()`` only; the stored period
#: records keep their field set and their ``unknown_days`` rule.
_PERIOD_EXTRA_FIELDS = tuple(
    n for n in AGGREGATE_EXTRA_FIELDS if n != "price_revaluation_eur"
)
#: Euro fields and measured flows a month or year record sums.
PERIOD_SUM_FIELDS = (*NUMERIC_FIELDS, *_PERIOD_EXTRA_FIELDS, *FLOW_FIELDS)
#: Euro fields that decide whether a day carries any financial data at all.
_PERIOD_EURO_FIELDS = (*NUMERIC_FIELDS, *_PERIOD_EXTRA_FIELDS)


def _period_round(value: float | None) -> float | None:
    return None if value is None else round(value, PERIOD_DECIMALS)


def _empty_period() -> dict[str, Any]:
    return {
        **dict.fromkeys(PERIOD_SUM_FIELDS),
        "days": 0,
        "complete_days": 0,
        "unknown_days": 0,
        "regimes": [],
        "sources": [],
    }


def _finish_period(record: dict[str, Any], regimes: set[str], sources: set[str]):
    for name in PERIOD_SUM_FIELDS:
        record[name] = _period_round(record[name])
    record["regimes"] = sorted(regimes)
    record["sources"] = sorted(sources)
    return record


def build_month_records(rows: Iterable[FinanceDay]) -> dict[str, dict[str, Any]]:
    """Month records ``{YYYY-MM: record}`` summed from the day rows.

    A field stays ``None`` when no day has a value (never 0). ``unknown_days``
    counts days with no euro value at all; ``days`` counts every row and
    ``complete_days`` the rows with every required field. ``regimes`` and
    ``sources`` list the distinct non-None regimes and data sources seen.
    """
    groups: dict[str, dict[str, Any]] = {}
    regimes: dict[str, set[str]] = {}
    sources: dict[str, set[str]] = {}
    for row in rows:
        key = _key(row, BY_MONTH)
        group = groups.setdefault(key, _empty_period())
        group["days"] += 1
        group["complete_days"] += int(row.complete)
        if all(getattr(row, n) is None for n in _PERIOD_EURO_FIELDS):
            group["unknown_days"] += 1
        for name in PERIOD_SUM_FIELDS:
            value = getattr(row, name)
            if value is not None:
                group[name] = (group[name] or 0.0) + value
        if row.regime is not None:
            regimes.setdefault(key, set()).add(row.regime)
        if row.data_source is not None:
            sources.setdefault(key, set()).add(row.data_source)
    return {
        key: _finish_period(rec, regimes.get(key, set()), sources.get(key, set()))
        for key, rec in sorted(groups.items())
    }


def build_year_records(
    months: Mapping[str, Mapping[str, Any]],
    today: date_type | None = None,
) -> dict[str, dict[str, Any]]:
    """Year records ``{YYYY: record}`` summed from month records, never from rows.

    ``days_with_value`` is the sum of ``days - unknown_days`` over the months.
    ``days_total`` is the calendar days of the year up to and including
    yesterday of ``today`` (the full year for past years, 0 for a future year);
    ``None`` when ``today`` is not given.

    A month whose field is ``None`` contributes nothing to that field (the year
    field stays ``None`` when no month has it); the days of such a month are
    already in its ``unknown_days``, which the year adds up.
    """
    groups: dict[str, dict[str, Any]] = {}
    regimes: dict[str, set[str]] = {}
    sources: dict[str, set[str]] = {}
    for month_key in sorted(months):
        month = months[month_key]
        key = month_key[:4]
        group = groups.setdefault(key, _empty_period())
        for name in ("days", "complete_days", "unknown_days"):
            group[name] += int(month.get(name) or 0)
        for name in PERIOD_SUM_FIELDS:
            value = month.get(name)
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                group[name] = (group[name] or 0.0) + value
        regimes.setdefault(key, set()).update(month.get("regimes") or ())
        sources.setdefault(key, set()).update(month.get("sources") or ())
    out: dict[str, dict[str, Any]] = {}
    for key, rec in sorted(groups.items()):
        rec["days_with_value"] = max(0, rec["days"] - rec["unknown_days"])
        rec["days_total"] = year_days_total(key, today)
        out[key] = _finish_period(rec, regimes[key], sources[key])
    return out


def year_days_total(year: str, today: date_type | None) -> int | None:
    """Calendar days of ``year`` up to and including yesterday of ``today``."""
    if today is None:
        return None
    end = min(date_type(int(year), 12, 31), today - timedelta(days=1))
    return max(0, (end - date_type(int(year), 1, 1)).days + 1)


def build_period_records(rows: Iterable[FinanceDay]) -> dict[str, dict[str, Any]]:
    """``{"months": {...}, "years": {...}}`` derived from the day rows (pure)."""
    months = build_month_records(rows)
    return {"months": months, "years": build_year_records(months)}
