"""Persistent store of the sealed daily finance rows (one row per local day).

One ``.storage`` document per entry, ``{"days": {day: row}}``, where a row is
the dict of ``ems.insight.day_history.encode_row``. A row is written once, when
the day is sealed, and is never replaced: a different row for a sealed date is
ignored and counted. Rows are kept permanently: a row more than
``FINANCE_DAY_RETENTION_DAYS`` days behind the newest stored date only loses its
``cycle_details`` (compaction); every financial field stays.

A document that cannot be read, or that carries a newer version than this code
knows, loads empty and read-only: nothing is written and the file on disk stays
untouched. Rows stay in Home Assistant storage and diagnostics only.
"""

from __future__ import annotations

import copy
import logging
import math
from collections.abc import Mapping
from datetime import date, timedelta
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .const import (
    FINANCE_DAY_RETENTION_DAYS,
    FINANCE_DAY_SAVE_DELAY,
    FINANCE_DAY_STORAGE_KEY,
    FINANCE_DAY_STORAGE_VERSION,
)
from .ems.insight.correction_overlay import (
    Overlay,
    overlay_to_list,
    parse_entries,
)
from .ems.insight.day_history import (
    BACKFILL_PREFIX,
    BENEFIT_FIELDS,
    CYCLE_FIELDS,
    DICT_EXTRA_FIELDS,
    EVALUATION_FIELDS,
    EXTRA_FIELDS,
    FLOW_FIELDS,
    IDLE_RESIDUAL_FIELDS,
    LIST_EXTRA_FIELDS,
    REASON_NO_INPUT,
    REASON_SUM_CHECK_FAILED,
    SUM_CHECK_FAILED,
    _clean_causes,
    build_month_records,
    build_year_records,
    decode_row,
    delta_basis_gap,
    idle_residual,
    sum_check,
)

#: Split fields completed after the seal, from the regret of the day close.
SPLIT_FIELDS = ("missed_execution_eur", "missed_planning_eur", "missed_forecast_eur")

#: Wear fields (and the sealed-LP components that stay null with them) completed
#: once after the seal, when the day's wear figures become available.
WEAR_COMPLETION_FIELDS = (
    "wear_eur",
    "cycles",
    "wear_rate_eur_per_dc_kwh",
    "wear_cpy_known",
    "cash_saving_eur",
    "stored_value_eur",
    "net_result_eur",
    "soc_start_kwh",
    "soc_end_kwh",
    "stored_value_rate_eur_kwh",
    "price_revaluation_eur",
    "discharge_value_eur",
    "discharge_wear_eur",
    "discharge_saving_eur",
)

#: Every field that may differ between the sealed row and a completed row.
#: Flows a statistics repair may fill on an existing row (never ev/boiler/loss).
REPAIR_FLOW_FIELDS = (
    "import_kwh",
    "export_kwh",
    "charge_dc_kwh",
    "discharge_dc_kwh",
    "pv_kwh",
    "load_kwh",
)
#: ``reasons`` key and value that record a finished statistics repair of a row.
REPAIR_MARKER = "statistics_backfill"
REPAIR_MARKER_VALUE = "repaired"
#: Idempotence marker of the EV-energy repair (separate from ``REPAIR_MARKER``).
EV_REPAIR_MARKER = "ev_statistics_backfill"
#: Reasons a repair may replace by the specific statistics reason.
_GENERIC_FLOW_REASONS = ("no_input", "missing")
_LATE_FIELDS = (
    "shadow_missed",
    "regime",
    "data_source",
    "tax_year",
    "planned_net_cost_eur",
    *CYCLE_FIELDS,
    *SPLIT_FIELDS,
    *WEAR_COMPLETION_FIELDS,
    "sum_check",
    "sum_check_diff_eur",
    "baseline_gap_eur",
    "delta_basis_gap_eur",
    "load_basis_offset_eur",
    "meter_basis_diff_kwh",
    "meter_basis_diff_eur",
    "meter_basis_source",
    "meter_basis_day_reason",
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
    *FLOW_FIELDS,
    *IDLE_RESIDUAL_FIELDS,
)

#: Keys the version 3 migration adds as ``None`` to every stored row.
V3_FIELDS = (*BENEFIT_FIELDS, "regime", "data_source", "coverage")

_LOGGER = logging.getLogger(__name__)

# Reasons of a sealed row's ``planned_net_cost_eur`` the repair pass may redo, and
# the ``reasons`` key that keeps the first one (no new column, no schema bump).
REPAIRABLE_PLANNED_COST_REASONS = (
    "no_input",
    "no_issued_plan",
    "issued_coverage_below_min",
)
# Reasons (``None`` = no reason stored) that ``complete_planned_cost`` replaces
# without the repair pass; a row open only on these is completed at startup.
OPEN_PLANNED_COST_REASONS = (None, "no_input", "regret_not_stored")
PLANNED_COST_PREVIOUS_KEY = "planned_net_cost_eur_previous"


class _FinanceBackend(Store[dict[str, Any]]):
    """Store whose migration hook refuses a newer version."""

    async def _async_migrate_func(
        self,
        old_major_version: int,
        old_minor_version: int,
        old_data: dict[str, Any],
    ) -> dict[str, Any]:
        if old_major_version > FINANCE_DAY_STORAGE_VERSION:
            raise ValueError(f"finance store version {old_major_version} is newer")
        if old_major_version < 2:
            # Version 2 adds the charge-cycle fields: old rows carry ``None``
            # (unknown), never 0.
            days = old_data.get("days") if isinstance(old_data, dict) else None
            if isinstance(days, dict):
                for row in days.values():
                    if isinstance(row, dict):
                        for name in CYCLE_FIELDS:
                            row.setdefault(name, None)
        if old_major_version < 3:
            # Version 3 adds the benefit, source and coverage fields: old rows
            # carry ``None`` (unknown), never 0. ``regime`` already exists.
            days = old_data.get("days") if isinstance(old_data, dict) else None
            if isinstance(days, dict):
                for row in days.values():
                    if isinstance(row, dict):
                        for name in V3_FIELDS:
                            row.setdefault(name, None)
        return old_data


class FinanceDayStore:
    """Sealed finance rows of one config entry."""

    def __init__(self, hass: HomeAssistant, entry_id: str) -> None:
        self._store = _FinanceBackend(
            hass,
            FINANCE_DAY_STORAGE_VERSION,
            FINANCE_DAY_STORAGE_KEY.format(entry_id=entry_id),
            atomic_writes=True,
        )
        self._days: dict[str, dict[str, Any]] = {}
        self._dirty = False
        self._read_only = False
        self._ignored = 0
        self._cycle_doc: dict[str, Any] | None = None
        self._months: dict[str, dict[str, Any]] = {}
        self._years: dict[str, dict[str, Any]] = {}
        self._backfill: dict[str, Any] | None = None
        self._overlay: Overlay = {}

    @property
    def overlay(self) -> Overlay:
        """The stored correction overlay (separate from the raw rows)."""
        return dict(self._overlay)

    def set_overlay(self, overlay: Overlay) -> bool:
        """Keep the correction overlay; rows are never touched. False when refused."""
        if self._read_only:
            return False
        new = dict(overlay)
        if new != self._overlay:
            self._overlay = new
            self._dirty = True
            self.schedule_save()
        return True

    @property
    def backfill(self) -> dict[str, Any] | None:
        """The statistics backfill marker (``first``, ``last``), or None: never run."""
        return None if self._backfill is None else dict(self._backfill)

    def set_backfill(self, first: str, last: str) -> bool:
        """Record the date range the backfill covered; False when refused."""
        if self._read_only:
            return False
        date.fromisoformat(first)
        date.fromisoformat(last)
        new = {"first": first, "last": last}
        if new != self._backfill:
            self._backfill = new
            self._dirty = True
            self.schedule_save()
        return True

    @property
    def cycle_doc(self) -> dict[str, Any] | None:
        """The stored cycle detector state (``carry`` and ``by_day``), or None."""
        return None if self._cycle_doc is None else copy.deepcopy(self._cycle_doc)

    def set_cycle_doc(self, doc: Mapping[str, Any]) -> bool:
        """Keep the cycle detector state for the next start; False when refused."""
        if self._read_only:
            return False
        new = copy.deepcopy(dict(doc))
        if new == self._cycle_doc:
            return True
        self._cycle_doc = new
        self._dirty = True
        self.schedule_save()
        return True

    @property
    def read_only(self) -> bool:
        """Whether the stored document could not be read and is protected."""
        return self._read_only

    @property
    def ignored(self) -> int:
        """Rows refused because their date was already sealed."""
        return self._ignored

    async def async_load(self) -> None:
        """Load the document; an unreadable or newer one leaves the store read-only."""
        self._days = {}
        self._cycle_doc = None
        self._months = {}
        self._years = {}
        self._backfill = None
        self._overlay = {}
        self._dirty = False
        self._read_only = False
        try:
            raw = await self._store.async_load()
            if raw is None:
                return
            days = raw["days"]
            if not isinstance(days, dict) or any(
                not isinstance(k, str) or not isinstance(v, dict)
                for k, v in days.items()
            ):
                raise ValueError("malformed finance document")
            for key in days:
                date.fromisoformat(key)
        except Exception as err:
            self._read_only = True
            self._days = {}
            _LOGGER.warning(
                "Finance day store could not be read (%s: %s); starting empty and "
                "leaving the stored file untouched",
                type(err).__name__,
                err,
            )
            return
        self._days = {k: dict(v) for k, v in days.items()}
        self._prune()
        # Additive document key; anything unusable is ignored, never fatal.
        cycles = raw.get("cycles")
        by_day = cycles.get("by_day") if isinstance(cycles, dict) else None
        if isinstance(by_day, dict) and all(
            isinstance(k, str)
            and isinstance(v, list)
            and all(isinstance(x, dict) for x in v)
            for k, v in by_day.items()
        ):
            self._cycle_doc = copy.deepcopy(cycles)
        # Additive ``periods`` key (same version-3 document); unusable shape is
        # ignored and the records are rebuilt from the day rows when a month closes.
        marker = raw.get("backfill")
        if isinstance(marker, dict):
            try:
                first, last = str(marker["first"]), str(marker["last"])
                date.fromisoformat(first)
                date.fromisoformat(last)
                self._backfill = {"first": first, "last": last}
            except (KeyError, ValueError):
                self._backfill = None  # unusable marker: never run
        # Additive ``overlay`` key (same document, no version bump): a list of
        # correction entries kept apart from the rows; unusable entries are dropped.
        stored = raw.get("overlay")
        if isinstance(stored, list):
            self._overlay, _skipped = parse_entries(stored)
        periods = raw.get("periods")
        if isinstance(periods, dict):
            months, years = periods.get("months"), periods.get("years")
            if all(
                isinstance(sec, dict)
                and all(
                    isinstance(k, str) and isinstance(v, dict) for k, v in sec.items()
                )
                for sec in (months, years)
            ):
                self._months = copy.deepcopy(months)
                self._years = copy.deepcopy(years)

    def period_records(
        self, today: date | None = None
    ) -> dict[str, dict[str, dict[str, Any]]]:
        """Copy of the month and year records (``months``, ``years``).

        A month is ``closed`` only before the local current month, a year only
        before the local current year; the running ones are ``open`` even when
        a (backfilled) record is stored. The current month without a stored
        record and the current year are computed here from the stored rows.
        Computed on read, never stored:
        no dirty flag, no save. ``today`` defaults to the local date.
        """
        months = copy.deepcopy(self._months)
        years = copy.deepcopy(self._years)
        if today is None:
            today = dt_util.now().date()
        month = today.isoformat()[:7]
        year = month[:4]
        for key, rec in months.items():
            rec["status"] = "closed" if key < month else "open"
        for key, rec in years.items():
            rec["status"] = "closed" if key < year else "open"
            # Derived on read from the month records, never stored.
            year_months = {k: v for k, v in months.items() if k[:4] == key}
            derived = build_year_records(year_months, today).get(key)
            if derived is not None:
                rec["days_with_value"] = derived["days_with_value"]
                rec["days_total"] = derived["days_total"]
        if month not in months:
            decoded = []
            for day in sorted(self._days):
                if day[:7] == month:
                    row = decode_row(self._days[day])
                    if row is not None:
                        decoded.append(row)
            record = build_month_records(decoded).get(month)
            if record is not None:
                record["status"] = "open"
                months[month] = record
        year_months = {k: v for k, v in months.items() if k[:4] == year}
        year_record = build_year_records(year_months, today).get(year)
        if year_record is not None:
            year_record["status"] = "open"
            years[year] = year_record
        return {"months": months, "years": years}

    def rebuild_periods(self, month: str | None) -> bool:
        """Replace the record of ``YYYY-MM`` and its year from the stored rows.

        Always recomputed (never added on top of the earlier record): the month
        from its day rows, the year from its month records. ``None`` or a month
        without rows changes nothing. Returns whether a record changed.
        """
        if self._read_only or not month:
            return False
        decoded = []
        for day in sorted(self._days):
            if day[:7] == month:
                row = decode_row(self._days[day])
                if row is not None:
                    decoded.append(row)
        if not decoded:
            return False
        record = build_month_records(decoded).get(month)
        if record is None:
            return False
        changed = self._months.get(month) != record
        if changed:
            self._months[month] = record
        year = month[:4]
        year_record = build_year_records(
            {k: v for k, v in self._months.items() if k[:4] == year},
            dt_util.now().date(),
        ).get(year)
        if year_record is not None and self._years.get(year) != year_record:
            self._years[year] = year_record
            changed = True
        if changed:
            self._dirty = True
            self.schedule_save()
        return changed

    def has_month_record(self, month: str) -> bool:
        """Whether a month record is stored for ``YYYY-MM``."""
        return month in self._months

    def days(self) -> list[str]:
        """Return every stored day, oldest first."""
        return sorted(self._days)

    def get_row(self, day: str) -> dict[str, Any] | None:
        """Return the stored row of ISO ``day``, or None."""
        row = self._days.get(day)
        return None if row is None else dict(row)

    def rows(self) -> list[dict[str, Any]]:
        """Return every stored row, oldest first."""
        return [dict(self._days[d]) for d in sorted(self._days)]

    def put_row(self, day: str, row: dict[str, Any]) -> bool:
        """Seal ``row`` for ISO ``day``; return whether it was stored.

        A date that already has a row keeps it: an identical row is a no-op
        (True), a different one is ignored and counted (False). A read-only
        store is refused. Old dates are accepted; rows are never deleted by age.
        """
        date.fromisoformat(day)
        if self._read_only:
            return False
        existing = self._days.get(day)
        if existing is not None:
            # These fields are completed after the seal (set once).
            late = [name for name in _LATE_FIELDS if row.get(name) is None]
            masked = {**existing, **dict.fromkeys(late)}
            incoming = row
            # The sealed row carries ``no_input`` reasons for these keys; the
            # completed row dropped them, so compare without either.
            if isinstance(existing.get("reasons"), dict):
                masked["reasons"] = {
                    k: v for k, v in existing["reasons"].items() if k not in late
                }
            if isinstance(row.get("reasons"), dict):
                incoming = {
                    **row,
                    "reasons": {
                        k: v for k, v in row["reasons"].items() if k not in late
                    },
                }
            if existing == row or masked == incoming:
                return True
            self._ignored += 1
            return False
        self._days[day] = dict(row)
        self._dirty = True
        self._prune()
        self.schedule_save()
        return True

    def complete_row(
        self,
        day: str,
        values: Mapping[str, Any],
        reasons: Mapping[str, str] | None = None,
    ) -> bool:
        """Fill the open evaluation figures of an existing row.

        Only ``actual_net_cost_eur``, ``plain_self_consumption_cost_eur``,
        ``missed_eur`` and ``hindsight_cost_eur`` that are currently ``None`` and
        have a finite value in ``values`` are set (and their reason removed). A
        figure that already has a value, every other field, an unknown day and a
        read-only store stay untouched. Returns whether anything changed.
        """
        if self._read_only:
            return False
        row = self._days.get(day)
        if row is None:
            return False
        changed = False
        row_reasons = row.get("reasons")
        for name, _key in EVALUATION_FIELDS:
            value = values.get(name)
            if (
                row.get(name) is not None
                or isinstance(value, bool)
                or not isinstance(value, (int, float))
                or not math.isfinite(value)
            ):
                continue
            row[name] = float(value)
            if isinstance(row_reasons, dict):
                row_reasons.pop(name, None)
            changed = True
        if changed:
            self._dirty = True
            self.schedule_save()
        return changed

    def note_previous_planned_reason(self, day: str) -> bool:
        """Keep the open repairable reason of a row under ``..._previous`` (once).

        Only a row without a value whose reason is one of
        ``REPAIRABLE_PLANNED_COST_REASONS`` is marked, and only while the key is
        absent, so the first reason survives repeated repairs.
        """
        if self._read_only:
            return False
        row = self._days.get(day)
        if row is None or row.get("planned_net_cost_eur") is not None:
            return False
        reasons = row.setdefault("reasons", {})
        old = reasons.get("planned_net_cost_eur")
        if old not in REPAIRABLE_PLANNED_COST_REASONS:
            return False
        if PLANNED_COST_PREVIOUS_KEY in reasons:
            return False
        reasons[PLANNED_COST_PREVIOUS_KEY] = str(old)
        self._dirty = True
        self.schedule_save()
        return True

    def complete_planned_cost(
        self,
        day: str,
        value: float | None,
        reason: str = "",
        *,
        repair: bool = False,
    ) -> bool:
        """Complete ``planned_net_cost_eur`` of an existing row once the regret exists.

        A finite ``value`` is set only while the field is ``None`` (its reason is
        removed). Without a value the reason replaces ``regret_not_stored`` only;
        a figure already present and every other reason stay. Never writes 0.
        With ``repair`` (the gap-tolerant repair pass) the reasons
        ``no_issued_plan`` and ``issued_coverage_below_min`` are replaceable too.
        """
        if self._read_only:
            return False
        row = self._days.get(day)
        if row is None or row.get("planned_net_cost_eur") is not None:
            return False
        reasons = row.setdefault("reasons", {})
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            if not math.isfinite(value):
                return False
            row["planned_net_cost_eur"] = float(value)
            reasons.pop("planned_net_cost_eur", None)
        elif reason and reasons.get("planned_net_cost_eur") in (
            *OPEN_PLANNED_COST_REASONS,
            *(REPAIRABLE_PLANNED_COST_REASONS if repair else ()),
        ):
            if reasons.get("planned_net_cost_eur") == reason:
                return False
            reasons["planned_net_cost_eur"] = str(reason)
        else:
            return False
        self._dirty = True
        self.schedule_save()
        return True

    def complete_fault_causes(
        self,
        day: str,
        causes: Mapping[str, Any] | None,
        reason: str = "",
    ) -> bool:
        """Complete ``fault_causes`` of an existing row once the regret split exists.

        An empty ``{}`` counts as absent. Non-empty ``causes`` (known codes with
        finite values, via ``_clean_causes``) are set and ``reasons["fault_causes"]``
        is removed. Non-empty stored causes, an unknown day, a read-only store and
        empty causes (split still unavailable, or a day without gaps) leave the row
        untouched; nothing is ever fabricated as 0. ``reason`` is not stored.
        """
        if self._read_only:
            return False
        row = self._days.get(day)
        if row is None or _clean_causes(row.get("fault_causes")):
            return False
        cleaned = _clean_causes(causes)
        if not cleaned:
            return False
        row["fault_causes"] = cleaned
        reasons = row.get("reasons")
        if isinstance(reasons, dict):
            reasons.pop("fault_causes", None)
        self._dirty = True
        self.schedule_save()
        return True

    def complete_extra_fields(
        self,
        day: str,
        fields: Mapping[str, Any],
        reasons: Mapping[str, str] | None = None,
    ) -> bool:
        """Fill information fields of an existing row that are absent or ``None``.

        Only keys of ``EXTRA_FIELDS`` with a usable value (text, or a finite
        number that is not a bool) are set; a key that already has a value, every
        other field, an unknown day and a read-only store stay untouched.
        ``reasons`` are added only where the row has none for that key. Returns
        whether anything changed.
        """
        if self._read_only:
            return False
        row = self._days.get(day)
        if row is None:
            return False
        changed = False
        for name in EXTRA_FIELDS:
            value = fields.get(name)
            if row.get(name) is not None or value is None or isinstance(value, bool):
                continue
            if name in LIST_EXTRA_FIELDS:
                if not isinstance(value, list) or not value:
                    continue
                value = copy.deepcopy(value)
            elif name in DICT_EXTRA_FIELDS:
                if not isinstance(value, Mapping) or not value:
                    continue
                value = copy.deepcopy(dict(value))
            elif isinstance(value, str):
                if not value:
                    continue
            elif not isinstance(value, (int, float)) or not math.isfinite(value):
                continue
            row[name] = value
            old = row.get("reasons")
            if (
                name in FLOW_FIELDS
                and isinstance(old, dict)
                and old.get(name) == REASON_NO_INPUT
            ):
                del old[name]
            changed = True
        if reasons:
            row_reasons = row.setdefault("reasons", {})
            for name, reason in reasons.items():
                if name in EXTRA_FIELDS and name not in row_reasons:
                    row_reasons[name] = str(reason)
                    changed = True
        if self._complete_idle_residual(row):
            changed = True
        if changed:
            self._dirty = True
            self.schedule_save()
        return changed

    def repair_flow_fields(
        self,
        day: str,
        values: Mapping[str, Any],
        reasons: Mapping[str, str] | None = None,
    ) -> bool:
        """Fill ``None`` day kWh flows of an existing row from statistics, once.

        Only keys of ``REPAIR_FLOW_FIELDS`` that are ``None`` on the row and have
        a finite number in ``values`` are set (their ``no_input`` reason is
        removed); an existing value, every other field, an unknown day and a
        read-only store stay untouched. A flow that stays ``None`` keeps its
        reason, or gets the one in ``reasons`` when it has none. The row is then
        marked ``reasons[REPAIR_MARKER]`` so a later run skips it. Returns
        whether anything changed.
        """
        if self._read_only:
            return False
        row = self._days.get(day)
        if row is None:
            return False
        row_reasons = row.get("reasons")
        if not isinstance(row_reasons, dict):
            row_reasons = row["reasons"] = {}
        if REPAIR_MARKER in row_reasons:
            return False
        for name in REPAIR_FLOW_FIELDS:
            if row.get(name) is not None:
                continue
            value = (values or {}).get(name)
            if (
                isinstance(value, (int, float))
                and not isinstance(value, bool)
                and math.isfinite(value)
            ):
                row[name] = float(value)
                row_reasons.pop(name, None)
            elif (reasons or {}).get(name) and row_reasons.get(name) in (
                None,
                *_GENERIC_FLOW_REASONS,
            ):
                # The statistics reason is more specific than the sealed row's
                # generic one; it names why the one-shot repair stayed empty.
                row_reasons[name] = str((reasons or {})[name])
        row_reasons[REPAIR_MARKER] = REPAIR_MARKER_VALUE
        self._dirty = True
        self.schedule_save()
        return True

    def repair_ev_kwh(
        self, day: str, value: float | None, reason: str | None = None
    ) -> bool:
        """Fill a ``None`` ``ev_kwh`` of an existing row from statistics, once.

        Touches no other field and never overwrites a value. A finite ``value``
        sets ``ev_kwh``, drops its reason and marks the row with
        ``EV_REPAIR_MARKER`` (a row with that marker is skipped; the older
        ``REPAIR_MARKER`` is irrelevant). Without a value only ``reason`` is
        recorded for ``ev_kwh`` (no marker, so a later run may still fill it).
        Returns whether anything changed.
        """
        if self._read_only:
            return False
        row = self._days.get(day)
        if row is None or row.get("ev_kwh") is not None:
            return False
        row_reasons = row.get("reasons")
        if not isinstance(row_reasons, dict):
            row_reasons = row["reasons"] = {}
        if EV_REPAIR_MARKER in row_reasons:
            return False
        if (
            isinstance(value, (int, float))
            and not isinstance(value, bool)
            and math.isfinite(value)
        ):
            row["ev_kwh"] = float(value)
            row_reasons.pop("ev_kwh", None)
            row_reasons[EV_REPAIR_MARKER] = REPAIR_MARKER_VALUE
        elif reason and row_reasons.get("ev_kwh") != reason:
            row_reasons["ev_kwh"] = str(reason)
        else:
            return False
        self._dirty = True
        self.schedule_save()
        return True

    def annotate_flow_reasons(self, day: str, reasons: Mapping[str, str]) -> bool:
        """Name why a flow of an already repaired row is still ``None``.

        Reason-only and only for a row that carries ``REPAIR_MARKER``: a flow
        that is ``None`` and has no reason or a generic one (``no_input``,
        ``missing``) gets the given reason. No value, no marker and no other
        field changes. Returns whether anything changed.
        """
        if self._read_only:
            return False
        row = self._days.get(day)
        row_reasons = row.get("reasons") if row is not None else None
        if not isinstance(row_reasons, dict) or REPAIR_MARKER not in row_reasons:
            return False
        changed = False
        for name in REPAIR_FLOW_FIELDS:
            reason = (reasons or {}).get(name)
            if (
                row.get(name) is None
                and reason
                and row_reasons.get(name) in (None, *_GENERIC_FLOW_REASONS)
                and row_reasons.get(name) != reason
            ):
                row_reasons[name] = str(reason)
                changed = True
        if changed:
            self._dirty = True
            self.schedule_save()
        return changed

    def complete_efficiency_source(
        self, day: str, label: str | None, reason: str | None = None
    ) -> bool:
        """Label the ``efficiency_source`` of a row that has none (once).

        Only a text starting with ``BACKFILL_PREFIX`` is accepted, only when the
        stored source is ``None``; a row that has a source, an unknown day and a
        read-only store stay untouched. Without a ``label`` the row stays
        ``None`` and ``reason`` is kept in ``reasons`` (set once). Returns
        whether the source was set.
        """
        if self._read_only:
            return False
        row = self._days.get(day)
        if row is None or row.get("efficiency_source") is not None:
            return False
        if label is None:
            reasons = row.setdefault("reasons", {})
            if (
                reason
                and isinstance(reasons, dict)
                and "efficiency_source" not in reasons
            ):
                reasons["efficiency_source"] = str(reason)
                self._dirty = True
                self.schedule_save()
            return False
        if not isinstance(label, str) or not label.startswith(BACKFILL_PREFIX):
            return False
        if label == BACKFILL_PREFIX:
            return False
        row["efficiency_source"] = label
        reasons = row.get("reasons")
        if isinstance(reasons, dict):
            reasons.pop("efficiency_source", None)
        self._dirty = True
        self.schedule_save()
        return True

    def complete_wear_fields(
        self,
        day: str,
        fields: Mapping[str, Any],
        reasons: Mapping[str, str] | None = None,
    ) -> bool:
        """Fill the open wear fields of an existing row once.

        Only keys of ``WEAR_COMPLETION_FIELDS`` that are currently ``None`` and
        have a usable value (a finite number that is not a bool; a bool for
        ``wear_cpy_known``) are set; a value is never overwritten. Wear stays the
        positive cost. When the row's ``sum_check`` is still ``None``, it and
        ``sum_check_diff_eur`` are recomputed from the row. ``reasons`` are added
        only for a still open field without a reason. Returns whether anything
        changed.
        """
        if self._read_only:
            return False
        row = self._days.get(day)
        if row is None:
            return False
        changed = False
        row_reasons = row.get("reasons")
        for name in WEAR_COMPLETION_FIELDS:
            value = fields.get(name)
            if row.get(name) is not None:
                continue
            if name == "wear_cpy_known":
                if not isinstance(value, bool):
                    continue
            elif (
                isinstance(value, bool)
                or not isinstance(value, (int, float))
                or not math.isfinite(value)
            ):
                continue
            else:
                value = float(value)
            row[name] = value
            if isinstance(row_reasons, dict) and (
                row_reasons.get(name) == REASON_NO_INPUT
            ):
                del row_reasons[name]
            changed = True
        # A row that holds the legacy ``baseline_gap_eur`` stays legacy; the
        # legacy field is never written here.
        if (
            row.get("delta_basis_gap_eur") is None
            and row.get("baseline_gap_eur") is None
        ):
            gap = delta_basis_gap(
                row.get("cash_saving_eur"),
                row.get("actual_net_cost_eur"),
            )
            if gap is not None:
                row["delta_basis_gap_eur"] = gap
                if isinstance(row_reasons, dict):
                    row_reasons.pop("delta_basis_gap_eur", None)
                changed = True
        if row.get("sum_check") is None:
            status, diff = sum_check(
                row.get("cash_saving_eur"),
                row.get("wear_eur"),
                row.get("stored_value_eur"),
                row.get("net_result_eur"),
                row.get("cost_without_battery_eur"),
                row.get("actual_net_cost_eur"),
                row.get("baseline_gap_eur"),
                row.get("delta_basis_gap_eur"),
                row.get("gross_cash_saving_eur"),
                row.get("conversion_loss_eur"),
            )
            if status is not None:
                row["sum_check"] = status
                row["sum_check_diff_eur"] = diff
                if not isinstance(row_reasons, dict):
                    row_reasons = row.setdefault("reasons", {})
                if row_reasons.get("sum_check") == REASON_NO_INPUT:
                    del row_reasons["sum_check"]
                if status == SUM_CHECK_FAILED:
                    row_reasons["sum_check"] = REASON_SUM_CHECK_FAILED
                changed = True
        if reasons:
            row_reasons = row.setdefault("reasons", {})
            for name, reason in reasons.items():
                if (
                    name in WEAR_COMPLETION_FIELDS
                    and row.get(name) is None
                    and name not in row_reasons
                ):
                    row_reasons[name] = str(reason)
                    changed = True
        if self._complete_idle_residual(row):
            changed = True
        if changed:
            self._dirty = True
            self.schedule_save()
        return changed

    @staticmethod
    def _complete_idle_residual(row: dict[str, Any]) -> bool:
        """Fill the open idle-day residuals of ``row`` from its own fields once.

        Needs the flow and wear fields; a day that is not idle or lacks an input
        stays ``None`` with the reason of ``idle_residual``. Returns whether the
        row changed.
        """
        if all(row.get(name) is not None for name in IDLE_RESIDUAL_FIELDS):
            return False
        eur, kwh, eur_reason, kwh_reason = idle_residual(
            row.get("cash_saving_eur"),
            row.get("conversion_loss_eur"),
            row.get("wear_eur"),
            row.get("import_kwh"),
            row.get("export_kwh"),
            row.get("load_kwh"),
            row.get("pv_kwh"),
            row.get("charge_dc_kwh"),
            row.get("discharge_dc_kwh"),
            row.get("conversion_loss_kwh"),
            battery_standby_eur=row.get("battery_standby_eur"),
            meter_basis_diff_kwh=row.get("meter_basis_diff_kwh"),
        )
        changed = False
        row_reasons = row.get("reasons")
        for name, value, reason in zip(
            IDLE_RESIDUAL_FIELDS,
            (eur, kwh),
            (eur_reason, kwh_reason),
            strict=True,
        ):
            if row.get(name) is not None:
                continue
            if value is not None:
                row[name] = value
                changed = True
                if isinstance(row_reasons, dict):
                    row_reasons.pop(name, None)
                    if reason:
                        row_reasons[name] = reason
            elif (
                reason != REASON_NO_INPUT
                and isinstance(row_reasons, dict)
                and row_reasons.get(name) != reason
            ):
                row_reasons[name] = reason
                changed = True
        return changed

    def _cutoff(self, candidate: str | None = None) -> str:
        newest = max([*self._days, *([candidate] if candidate else [])], default=None)
        if newest is None:
            return ""
        return (
            date.fromisoformat(newest) - timedelta(days=FINANCE_DAY_RETENTION_DAYS - 1)
        ).isoformat()

    def _prune(self) -> None:
        """Compact old rows: drop ``cycle_details`` only, never delete a row."""
        cutoff = self._cutoff()
        for day, row in self._days.items():
            if day < cutoff and row.get("cycle_details") is not None:
                self._days[day] = {**row, "cycle_details": None}
                self._dirty = True

    def schedule_save(self) -> None:
        """Schedule a delayed save when something changed."""
        if self._dirty and not self._read_only:
            self._store.async_delay_save(self._data, FINANCE_DAY_SAVE_DELAY)

    def _data(self) -> dict[str, Any]:
        data: dict[str, Any] = {"days": self._days}
        if self._cycle_doc is not None:
            data["cycles"] = self._cycle_doc
        if self._months or self._years:
            data["periods"] = {"months": self._months, "years": self._years}
        if self._backfill is not None:
            data["backfill"] = self._backfill
        if self._overlay:
            data["overlay"] = overlay_to_list(self._overlay)
        return data

    async def async_flush(self) -> None:
        """Write pending rows immediately (stop and unload)."""
        if self._dirty and not self._read_only:
            await self._store.async_save(self._data())
            self._dirty = False

    async def async_remove(self) -> None:
        """Delete the stored document of this entry."""
        self._days = {}
        self._months = {}
        self._years = {}
        self._backfill = None
        self._overlay = {}
        self._dirty = False
        await self._store.async_remove()
