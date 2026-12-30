"""Net-return accumulator: metered flows to day and month totals.

Moved out of ``ems_runner`` unchanged; ``ems_runner`` re-imports the names.
This module must not import ``ems_runner``.
"""

from __future__ import annotations

import logging
import math
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, timedelta, tzinfo
from typing import Any

from .const import MIN_QUARTER_COVERAGE
from .ems.assets.battery import BatterySpec
from .ems.insight.accounting import (
    NetReturn,
    StepFlow,
    aggregate,
    battery_throughput_dc_kwh,
    step_flow_from_dict,
    step_flow_to_dict,
    stored_value_eur_kwh,
    throughput_from_soc_step,
)
from .ems.insight.baseline import BaselineDay, self_consumption_realised_by_day
from .ems.insight.battery_flow_meter import MeasuredQuarter

_LOGGER = logging.getLogger(__name__)

_STEP = timedelta(minutes=15)


def _quarter_floor(now: datetime) -> datetime:
    """The UTC start of the quarter hour that contains ``now``."""
    now_utc = now.astimezone(UTC)
    return now_utc - (now_utc - datetime(1970, 1, 1, tzinfo=UTC)) % _STEP


def _finite(x: Any) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


#: Longest gap between two refreshes that is still integrated into the totals.
_MAX_FLOW_GAP_H = 0.5


def _quarter_parts(start: datetime, end: datetime) -> list[tuple[datetime, datetime]]:
    """Split ``[start, end]`` at quarter-hour boundaries (aware datetimes)."""
    parts = []
    cursor = start
    while cursor < end:
        boundary = min(end, _quarter_floor(cursor) + _STEP)
        parts.append((cursor, boundary))
        cursor = boundary
    return parts


def _iso(moment: datetime | None) -> str | None:
    return None if moment is None else moment.isoformat()


def _aware(raw: Any) -> datetime | None:
    """Parse a saved ISO moment; ``None`` stays ``None``, naive is an error."""
    if raw is None:
        return None
    moment = datetime.fromisoformat(raw)
    if moment.tzinfo is None:
        raise ValueError("moment has no timezone")
    return moment


#: Number of sealed LP days kept in the net-return document.
SEALED_DAYS_KEPT = 400
#: Consecutive refreshes a finished day's seal waits for the cycles-per-year
#: estimate (``wear_inputs.cpy_known``) before it is sealed with the fallback.
SEAL_DEFER_MAX_REFRESHES = 12


#: Optional measured day sums of a ``SealedDay`` (kWh).
DAY_FLOW_FIELDS = (
    "import_kwh",
    "export_kwh",
    "load_kwh",
    "pv_kwh",
    "charge_dc_kwh",
    "discharge_dc_kwh",
)


def discharge_value_eur(
    flows: Sequence[StepFlow], prices: Sequence[tuple[float, float]]
) -> float | None:
    """Value of the DC energy discharged, at each step's import price (EUR).

    The prices are those ``net_return`` uses for the same steps. ``None`` when
    there are no steps, the lengths differ or any step has no measured discharge:
    a partial sum is never a value. Information only; the wear rate and the
    efficiency are not applied here.
    """
    if not flows or len(flows) != len(prices):
        return None
    if any(f.discharge_dc_kwh is None for f in flows):
        return None
    return math.fsum(
        f.discharge_dc_kwh * p[0] for f, p in zip(flows, prices, strict=True)
    )


def discharge_saving_parts(
    value_eur: float | None,
    discharge_dc_kwh: float | None,
    wear_eur_per_dc_kwh: float | None,
) -> tuple[float | None, float | None, float | None]:
    """``(value, wear, saving)`` of the discharge; wear is a positive cost.

    Wear is the sealed wear rate times the discharged DC kWh (``net_return``'s
    wear basis); saving is value minus wear. Any unknown input gives ``None``
    for the wear and the saving, never 0.
    """
    if value_eur is None or discharge_dc_kwh is None or wear_eur_per_dc_kwh is None:
        return value_eur, None, None
    wear = wear_eur_per_dc_kwh * discharge_dc_kwh
    return value_eur, wear, value_eur - wear


def day_flow_sums(
    flows: Iterable[StepFlow], incomplete_minutes: float
) -> dict[str, float | None]:
    """Measured sums of one day's steps; ``None`` for a day with a gap.

    A day with unmeasured minutes, or a step without a discharge figure, gives
    ``None`` for the affected sums: a partial sum is never reported as a day.
    """
    steps = list(flows)
    if incomplete_minutes > 0 or not steps:
        return dict.fromkeys(DAY_FLOW_FIELDS)
    out: dict[str, float | None] = {
        "import_kwh": sum(f.grid_import_kwh for f in steps),
        "export_kwh": sum(f.grid_export_kwh for f in steps),
        "load_kwh": sum(f.load_kwh for f in steps),
        "pv_kwh": sum(f.pv_kwh for f in steps),
        "charge_dc_kwh": None,
        "discharge_dc_kwh": None,
    }
    if all(f.discharge_dc_kwh is not None for f in steps):
        discharge = sum(f.discharge_dc_kwh for f in steps)
        out["discharge_dc_kwh"] = discharge
        out["charge_dc_kwh"] = max(
            0.0, sum(f.throughput_dc_kwh for f in steps) - discharge
        )
    return out


def _reasons_from_raw(raw: Any) -> dict[str, float] | None:
    """A valid cause-to-minutes mapping, else ``None`` (absent or invalid)."""
    if not isinstance(raw, Mapping):
        return None
    out: dict[str, float] = {}
    for cause, minutes in raw.items():
        if not isinstance(cause, str) or not _finite(minutes) or minutes < 0:
            return None
        out[cause] = float(minutes)
    return out


@dataclass(frozen=True)
class SealedDay:
    """One finished local day of the LP net return, sealed in the store.

    Persisted form (one entry of the optional ``sealed_days`` list of the
    net-return document, version 1): ``date`` (local ``YYYY-MM-DD``), the four
    components ``import_saving_eur``, ``export_gain_eur``, ``wear_eur`` and
    ``soc_adjust_eur``, ``total_eur`` (their sum, as ``aggregate(..., "day")``
    returns it), ``steps`` (flow steps of the day), ``incomplete_minutes`` and
    ``complete``. ``complete`` is ``False`` when ``incomplete_minutes > 0``:
    the day then misses flows that could not be integrated. A day is sealed
    once, with the wear rate and stored-energy value of the sealing refresh.

    ``wear_rate_eur_per_dc_kwh`` (optional, ``None`` in older documents) is
    that wear rate. Rule for sums over days: each day keeps its sealed rate,
    sums add the sealed ``wear_eur`` as stored (no re-rating of stored days),
    and the rate range over the summed days is published next to the sum.

    ``self_consumption_realized_eur`` (optional, absent in older documents) is
    the realised return, after wear, of plain self-consumption over the same
    measured flows (``ems.insight.baseline``); ``None`` when the battery could
    not be described at sealing time. It is never replaced by a guess.
    ``self_consumption_total_eur`` (optional, ``None`` in older documents,
    which are cash-only) is that baseline's cash plus the value of its change
    in battery content over the day (simulated end SoC minus measured start
    SoC) at the stored-energy value the system side uses.

    ``throughput_dc_kwh`` (DC charge plus discharge of the day, refresh-gap
    quarters included) and ``estimated_quarters`` (how many of those quarters
    were estimated) are optional too: absent in older documents, ``None``
    there. They let a finished day's equivalent cycles be computed later.

    ``wear_inputs`` (optional, ``None`` in older documents) holds the inputs
    behind the sealed wear rate, from the same resolution: ``cpy_est``,
    ``evidence_days``, ``marginal_factor``, ``average``, ``basis`` and
    ``cpy_known`` (``False`` when the day was sealed while the cycles-per-year
    estimate was unknown). Diagnostic only: it never changes the stored rate.

    ``soc_start_kwh``, ``soc_end_kwh`` and ``stored_value_rate_eur_kwh``
    (optional, ``None`` in older documents) make ``soc_adjust_eur`` reproducible:
    ``(soc_end_kwh - soc_start_kwh) * stored_value_rate_eur_kwh``. The start is
    the previous day's end within the sealing pass (the accumulator's start SoC
    for the first day). The rate is that of the day's own last known quarter price;
    a day without one uses the refresh price when it is the only day sealed in
    the pass, else its ``soc_adjust_eur``, ``total_eur`` and rate are ``None``
    (never 0).
    """

    date: str
    import_saving_eur: float
    export_gain_eur: float
    wear_eur: float
    soc_adjust_eur: float | None
    total_eur: float | None
    steps: int
    incomplete_minutes: float
    complete: bool
    self_consumption_realized_eur: float | None = None
    throughput_dc_kwh: float | None = None
    estimated_quarters: int | None = None
    self_consumption_total_eur: float | None = None
    wear_rate_eur_per_dc_kwh: float | None = None
    wear_inputs: Mapping[str, Any] | None = None
    soc_start_kwh: float | None = None
    soc_end_kwh: float | None = None
    stored_value_rate_eur_kwh: float | None = None
    # Measured energy sums of the day (kWh), from the day's flow steps. ``None``
    # in older documents and for a day with unmeasured minutes: never 0.
    import_kwh: float | None = None
    export_kwh: float | None = None
    load_kwh: float | None = None
    pv_kwh: float | None = None
    charge_dc_kwh: float | None = None
    discharge_dc_kwh: float | None = None
    # ``"p1"`` when the no-battery baseline of every step of the day was priced
    # on the P1 meter basis; ``None`` for a day sealed before that change.
    baseline_meter_basis: str | None = None
    # Value of the day's DC discharge at the import prices of its steps (EUR);
    # information only, ``None`` for an older document or a day with a gap.
    discharge_value_eur: float | None = None
    # Minutes of an incomplete day per cause (``measurement_gap``,
    # ``unpriced_quarter``). ``None`` for a day sealed before this field existed.
    incomplete_reasons: dict[str, float] | None = None

    @property
    def realized_eur(self) -> float:
        """The realized part of ``total_eur`` (without the SoC revaluation)."""
        return self.import_saving_eur + self.export_gain_eur + self.wear_eur

    def to_dict(self) -> dict[str, Any]:
        extra: dict[str, Any] = {}
        if self.self_consumption_realized_eur is not None:
            extra["self_consumption_realized_eur"] = self.self_consumption_realized_eur
        if self.self_consumption_total_eur is not None:
            extra["self_consumption_total_eur"] = self.self_consumption_total_eur
        if self.wear_rate_eur_per_dc_kwh is not None:
            extra["wear_rate_eur_per_dc_kwh"] = self.wear_rate_eur_per_dc_kwh
        if self.wear_inputs is not None:
            extra["wear_inputs"] = dict(self.wear_inputs)
        if self.throughput_dc_kwh is not None:
            extra["throughput_dc_kwh"] = self.throughput_dc_kwh
        if self.estimated_quarters is not None:
            extra["estimated_quarters"] = self.estimated_quarters
        for name in ("soc_start_kwh", "soc_end_kwh", "stored_value_rate_eur_kwh"):
            if getattr(self, name) is not None:
                extra[name] = getattr(self, name)
        for name in DAY_FLOW_FIELDS:
            if getattr(self, name) is not None:
                extra[name] = getattr(self, name)
        if self.baseline_meter_basis is not None:
            extra["baseline_meter_basis"] = self.baseline_meter_basis
        if self.discharge_value_eur is not None:
            extra["discharge_value_eur"] = self.discharge_value_eur
        if self.incomplete_reasons is not None:
            extra["incomplete_reasons"] = dict(self.incomplete_reasons)
        return {
            **extra,
            "date": self.date,
            "import_saving_eur": self.import_saving_eur,
            "export_gain_eur": self.export_gain_eur,
            "wear_eur": self.wear_eur,
            "soc_adjust_eur": self.soc_adjust_eur,
            "total_eur": self.total_eur,
            "steps": self.steps,
            "incomplete_minutes": self.incomplete_minutes,
            "complete": self.complete,
        }

    @classmethod
    def from_dict(cls, data: Any) -> SealedDay:
        """Rebuild a sealed day; raise ``ValueError`` or ``TypeError`` if invalid."""
        if not isinstance(data, Mapping):
            raise TypeError("sealed day must be a mapping")
        day = data["date"]
        if date.fromisoformat(day).isoformat() != day:
            raise ValueError("sealed day date is not ISO")
        numbers = []
        for name in (
            "import_saving_eur",
            "export_gain_eur",
            "wear_eur",
            "soc_adjust_eur",
            "total_eur",
            "incomplete_minutes",
        ):
            raw = data[name]
            if raw is None and name in ("soc_adjust_eur", "total_eur"):
                numbers.append(None)  # type: ignore[arg-type]
                continue
            if not _finite(raw):
                raise ValueError(f"sealed day {name} is not a finite number")
            numbers.append(float(raw))
        steps, complete = data["steps"], data["complete"]
        if isinstance(steps, bool) or not isinstance(steps, int) or steps < 0:
            raise ValueError("sealed day steps is not valid")
        if not isinstance(complete, bool) or numbers[5] < 0:
            raise ValueError("sealed day completeness is not valid")
        baseline = data.get("self_consumption_realized_eur")
        if baseline is not None and not _finite(baseline):
            raise ValueError("sealed day self-consumption return is not finite")
        baseline_total = data.get("self_consumption_total_eur")
        if baseline_total is not None and not _finite(baseline_total):
            raise ValueError("sealed day self-consumption total is not finite")
        wear_rate = data.get("wear_rate_eur_per_dc_kwh")
        if wear_rate is not None and (not _finite(wear_rate) or wear_rate < 0):
            raise ValueError("sealed day wear rate is not valid")
        wear_inputs = data.get("wear_inputs")
        if wear_inputs is not None and not isinstance(wear_inputs, Mapping):
            raise TypeError("sealed day wear inputs must be a mapping")
        throughput = data.get("throughput_dc_kwh")
        if throughput is not None and (not _finite(throughput) or throughput < 0):
            raise ValueError("sealed day throughput is not valid")
        quarters = data.get("estimated_quarters")
        if quarters is not None and (
            isinstance(quarters, bool) or not isinstance(quarters, int) or quarters < 0
        ):
            raise ValueError("sealed day estimated quarters is not valid")
        soc_fields = []
        for name in ("soc_start_kwh", "soc_end_kwh", "stored_value_rate_eur_kwh"):
            raw = data.get(name)
            if raw is not None and not _finite(raw):
                raise ValueError(f"sealed day {name} is not finite")
            soc_fields.append(None if raw is None else float(raw))
        flow_fields = []
        for name in DAY_FLOW_FIELDS:
            raw = data.get(name)
            if raw is not None and (not _finite(raw) or raw < 0):
                raise ValueError(f"sealed day {name} is not valid")
            flow_fields.append(None if raw is None else float(raw))
        basis = data.get("baseline_meter_basis")
        if basis is not None and not isinstance(basis, str):
            raise ValueError("sealed day baseline meter basis is not valid")
        dv = data.get("discharge_value_eur")
        if dv is not None and not _finite(dv):
            raise ValueError("sealed day discharge value is not finite")
        reasons = _reasons_from_raw(data.get("incomplete_reasons"))
        return cls(
            day,
            *numbers[:5],
            steps,
            numbers[5],
            complete,
            None if baseline is None else float(baseline),
            None if throughput is None else float(throughput),
            quarters,
            None if baseline_total is None else float(baseline_total),
            None if wear_rate is None else float(wear_rate),
            None if wear_inputs is None else dict(wear_inputs),
            *soc_fields,
            *flow_fields,
            basis,
            None if dv is None else float(dv),
            reasons,
        )


#: ``SealedDay.baseline_meter_basis`` of a day priced on the P1 meter.
BASELINE_BASIS_P1 = "p1"

#: Days of per-quarter flows kept for the campaign trade result.
LEDGER_DAYS = 7


class NetReturnAccumulator:
    """Net-return totals from metered flows; persisted by ``NetReturnStore``.

    The interval since the previous refresh is split at quarter-hour
    boundaries; each part becomes one ``StepFlow`` (power at the refresh times
    the part's duration) priced with its own quarter's price. An interval that
    cannot be integrated (a missing value or a long gap) is not invented: its
    minutes are recorded per local day in ``incomplete_minutes``. The totals
    are aggregated by the accounting module. Only the current local month is
    kept, so the day total resets at local midnight and the month total on the
    first of the month.

    Persisted document (``to_dict``/``from_dict``-style ``restore``), version 1:
    ``month``, ``flows``, ``prices``, ``soc_start``, ``last_at`` and
    ``last_reset_day`` / ``last_reset_month`` (ISO local start of the day and
    month of the last totals, timezone-aware; absent in older documents) and
    ``incomplete_minutes`` (``{"YYYY-MM-DD": float}``, local days of the
    current month; absent in older documents and then read as empty), ``day``
    (the last seen local date) and ``sealed_days`` (see ``SealedDay``; absent
    in older documents and then read as empty).

    Refresh gaps add no step, but their battery throughput is tallied per
    local day (optional keys ``gap_throughput`` and ``last_soc_kwh``; absent
    in older documents and then read as zero): the measured quarter where the
    meter has it, else the net SoC change of the whole gap (a lower bound)
    spread over the gap's other quarters, counted as estimated quarters.

    When the local day changes, every finished day that is still present in
    the flows is sealed (once, newest ``SEALED_DAYS_KEPT`` kept) BEFORE
    ``_drop_old_months`` discards the earlier months, so the last day of a
    month is sealed too. ``sealed_days`` are restored even when the saved
    month is not the current one (only the flows are dropped then); the SoC
    chain restarts per month. A day whose flows were gone before it could be
    sealed (a restart across a month change) is not sealed.
    """

    def __init__(self) -> None:
        self._flows: list[StepFlow] = []
        self._prices: list[tuple[float, float]] = []
        self._incomplete_minutes: dict[str, float] = {}
        # Day key to cause to minutes; explains ``_incomplete_minutes``.
        self._incomplete_reasons: dict[str, dict[str, float]] = {}
        #: Local day key to minutes before the first refresh of a fresh start.
        #: Counted only when the day is sealed (never in the live figures, the
        #: ledger windows or the flow sums), so a day that began mid-day is
        #: never sealed complete.
        self._before_first: dict[str, float] = {}
        #: Quarter prices seen so far (in memory only), so a refresh that
        #: started in an earlier quarter finds that quarter's price.
        self._known_prices: dict[datetime, tuple[float, float]] = {}
        #: Last valid price seen, to value stored energy through an unpriced refresh.
        self._last_price: tuple[float, float] | None = None
        self._round_trip_pct: float | None = None
        self._terminal_slope: float | None = None
        self._soc_start: float | None = None
        #: True while the last ``add`` had no SoC and no SoC start exists.
        self._no_soc_source = False
        self._last_at: datetime | None = None
        #: SoC at the previous refresh (kWh); the start of a gap's SoC bound.
        self._last_soc_kwh: float | None = None
        #: Battery throughput of refresh gaps per local day:
        #: ``{day: {"throughput_dc_kwh", "discharge_dc_kwh", "estimated_quarters"}}``.
        self._gap_tally: dict[str, dict[str, float]] = {}
        #: Last seen local date (ISO); a change triggers the sealing.
        self._day: str | None = None
        #: Last seal attempt (date, outcome, reason, count); no amounts. Shown
        #: in the diagnostics; ``None`` until the first attempt.
        self._last_seal: dict[str, Any] | None = None
        #: Consecutive refreshes the seal waited for a known wear estimate.
        self._seal_deferrals = 0
        self._sealed_days: list[SealedDay] = []
        #: Outcome of the last ``restore`` (counts, day, reason; no amounts);
        #: ``None`` until ``restore`` ran. Shown in the EMS diagnostics.
        self.restore_info: dict[str, Any] | None = None
        #: Per-quarter ledger for the campaign trade result:
        #: ``{quarter_start: [import_kwh, export_kwh, import_price, export_price]}``
        #: of the last ``LEDGER_DAYS`` days, the first moment it can vouch for
        #: (``_ledger_since``) and the local days with incomplete minutes.
        self._ledger: dict[datetime, list[float]] = {}
        self._ledger_since: datetime | None = None
        self._ledger_incomplete_days: set[str] = set()
        #: Reset moments and SoC revaluation of the last ``_totals`` call; they
        #: change in the same call as the values they belong to.
        self._last_reset_day: datetime | None = None
        self._last_reset_month: datetime | None = None
        self._soc_revaluation: tuple[float | None, float | None] = (None, None)
        #: Full day / month ``NetReturn`` of the last ``_totals`` call.
        self._net: tuple[NetReturn | None, NetReturn | None] = (None, None)
        #: Week / year realised cash, resets and incomplete minutes of the last
        #: ``_totals`` call (sealed days plus the open day).
        self._periods: dict[str, Any] = {}
        self.restored = False

    def to_dict(self, now: datetime, tz: tzinfo) -> dict[str, Any]:
        """Return the JSON-safe document that ``restore`` accepts."""
        return {
            "version": 1,
            "month": now.astimezone(tz).strftime("%Y-%m"),
            "flows": [step_flow_to_dict(f) for f in self._flows],
            "prices": [[p[0], p[1]] for p in self._prices],
            "soc_start": self._soc_start,
            "last_at": self._last_at.isoformat() if self._last_at else None,
            "last_soc_kwh": self._last_soc_kwh,
            "gap_throughput": {k: dict(v) for k, v in self._gap_tally.items()},
            "incomplete_minutes": dict(self._incomplete_minutes),
            "incomplete_reasons": {
                k: dict(v) for k, v in self._incomplete_reasons.items()
            },
            "before_first_refresh_minutes": dict(self._before_first),
            "day": self._day,
            "last_reset_day": _iso(self._last_reset_day),
            "last_reset_month": _iso(self._last_reset_month),
            "sealed_days": [d.to_dict() for d in self._sealed_days],
            "trade_ledger": {
                "since": _iso(self._ledger_since),
                "incomplete_days": sorted(self._ledger_incomplete_days),
                "quarters": [
                    [q.isoformat(), *vals] for q, vals in sorted(self._ledger.items())
                ],
            },
        }

    def snapshot_fields(self) -> dict[str, Any]:
        """Insight-snapshot fields of the last totals: resets, SoC revaluation."""
        return {
            "soc_revaluation_today_eur": self._soc_revaluation[0],
            "soc_revaluation_month_eur": self._soc_revaluation[1],
            "net_today_reset": self._last_reset_day,
            "net_month_reset": self._last_reset_month,
            "net_today": self._net[0],
            "net_month": self._net[1],
            **self._periods,
        }

    def sealed_days(self) -> tuple[SealedDay, ...]:
        """The sealed LP days, oldest first."""
        return tuple(self._sealed_days)

    def period_totals(
        self,
        now: datetime,
        tz: tzinfo,
        open_day_eur: float | None,
        open_day_incomplete: float = 0.0,
        open_day_soc_eur: float | None = None,
    ) -> dict[str, Any]:
        """Realised cash of the local week (from Monday) and year to date.

        The sum of ``realized_eur`` of the sealed days inside the period (each
        with its stored wear, no re-rating) plus the open day's realised cash
        ``open_day_eur`` (the value behind ``net_today``, counted once). The
        open day is never in ``sealed_days``. ``None`` when the period has no
        sealed day and the open day has no value. No SoC revaluation. Sealed
        days beyond retention are missing; their minutes are not guessed.
        """
        local = now.astimezone(tz)
        midnight = local.replace(hour=0, minute=0, second=0, microsecond=0)
        today = local.strftime("%Y-%m-%d")
        starts = {
            "week": midnight - timedelta(days=local.weekday()),
            "year": midnight.replace(month=1, day=1),
        }
        out: dict[str, Any] = {}
        for name, start in starts.items():
            first = start.strftime("%Y-%m-%d")
            days = [d for d in self._sealed_days if first <= d.date < today]
            total: float | None = None
            if days or open_day_eur is not None:
                total = sum(d.realized_eur for d in days) + (open_day_eur or 0.0)
            out[f"net_{name}_eur"] = total
            socs = [d.soc_adjust_eur for d in days]
            known = None not in socs and (
                open_day_eur is None or open_day_soc_eur is not None
            )
            out[f"soc_revaluation_{name}_eur"] = (
                sum(socs) + (open_day_soc_eur or 0.0)
                if known and total is not None
                else None
            )
            out[f"net_{name}_reset"] = start
            out[f"incomplete_minutes_{name}"] = float(
                sum(d.incomplete_minutes for d in days) + open_day_incomplete
            )
        return out

    def restore(self, data: Any, now: datetime, tz: tzinfo) -> bool:
        """Load a saved document of the current local month; never raises.

        A missing, corrupt or newer-version document leaves the accumulator
        empty and returns ``False``. A document of an earlier month restores
        its sealed days and its streams (so the unsealed last day is sealed by
        the next ``add``, before the old month is dropped), reports reason
        ``other_month`` and returns ``False``.
        """
        self.restored = True
        info: dict[str, Any] = {
            "document_loaded": data is not None,
            "sealed_days_restored": 0,
            "sealed_days_skipped": 0,
            "day": None,
            "reason": None,
        }
        self.restore_info = info
        if data is None:
            info["reason"] = "no_document"
            return False
        try:
            if not isinstance(data, Mapping) or data.get("version") != 1:
                raise ValueError("unknown version")
        except Exception:
            _LOGGER.warning("Net-return document unusable; starting empty")
            info["reason"] = "unknown_version"
            return False
        sealed: list[SealedDay] = []
        try:
            records = list(data.get("sealed_days") or [])
        except Exception:
            records = []
            info["reason"] = "sealed_days_invalid"
        for record in records:
            try:
                sealed.append(SealedDay.from_dict(record))
            except Exception:
                info["sealed_days_skipped"] += 1
        if info["sealed_days_skipped"]:
            _LOGGER.warning(
                "Net-return document: %d sealed day record(s) unusable; skipped",
                info["sealed_days_skipped"],
            )
        self._sealed_days = self._merge_sealed([], sealed)
        info["sealed_days_restored"] = len(self._sealed_days)
        current_month = now.astimezone(tz).strftime("%Y-%m")
        doc_month = data.get("month")
        other_month = doc_month != current_month
        if other_month and not (
            isinstance(doc_month, str) and doc_month < current_month
        ):
            info["reason"] = "other_month"
            return False
        try:
            ledger = self._ledger_from_dict(data.get("trade_ledger"))
            flows = [step_flow_from_dict(f) for f in data["flows"]]
            if any(f.discharge_dc_kwh is None for f in flows):
                raise ValueError("flow without discharge_dc_kwh")
            prices = []
            for pair in data["prices"]:
                imp, exp = pair
                if not (_finite(imp) and _finite(exp)):
                    raise ValueError("price is not finite")
                prices.append((float(imp), float(exp)))
            if len(prices) != len(flows):
                raise ValueError("flows and prices differ in length")
            soc_start = data.get("soc_start")
            if soc_start is not None and not _finite(soc_start):
                raise ValueError("soc_start is not finite")
            last_raw = data.get("last_at")
            last_at = datetime.fromisoformat(last_raw) if last_raw else None
            if last_at is not None and last_at.tzinfo is None:
                raise ValueError("last_at has no timezone")
            day = data.get("day")
            if day is not None:
                date.fromisoformat(day)
            reset_day = _aware(data.get("last_reset_day"))
            reset_month = _aware(data.get("last_reset_month"))
            incomplete = {}
            for day_key, minutes in (data.get("incomplete_minutes") or {}).items():
                date.fromisoformat(day_key)
                if not _finite(minutes) or minutes < 0:
                    raise ValueError("incomplete minutes are not valid")
                incomplete[day_key] = float(minutes)
            reasons: dict[str, dict[str, float]] = {}
            raw_reasons = data.get("incomplete_reasons")
            if isinstance(raw_reasons, Mapping):
                for day_key, causes in raw_reasons.items():
                    date.fromisoformat(day_key)
                    clean = _reasons_from_raw(causes)
                    if clean is None:
                        raise ValueError("incomplete reasons are not valid")
                    reasons[day_key] = clean
            before_first: dict[str, float] = {}
            for day_key, minutes in (
                data.get("before_first_refresh_minutes") or {}
            ).items():
                date.fromisoformat(day_key)
                if not _finite(minutes) or minutes < 0:
                    raise ValueError("before-first minutes are not valid")
                before_first[day_key] = float(minutes)
        except Exception:
            if other_month:
                info["reason"] = "other_month"
                return False
            _LOGGER.warning("Net-return document unusable; starting empty")
            info["reason"] = "flows_invalid"
            return False
        self._flows, self._prices = flows, prices
        self._last_soc_kwh, self._gap_tally = self._gap_from_dict(data)
        if ledger is not None and not other_month:
            self._ledger, self._ledger_since, self._ledger_incomplete_days = ledger
        self._soc_start = None if soc_start is None else float(soc_start)
        self._last_at = last_at
        self._incomplete_minutes = incomplete
        self._incomplete_reasons = reasons
        self._before_first = before_first
        self._day = day
        info["day"] = day
        self._last_reset_day, self._last_reset_month = reset_day, reset_month
        if other_month:
            # Earlier-month document: keep the streams so the first ``add``
            # seals the unsealed last day (``_seal_finished_days``) before
            # ``_drop_old_months`` discards them. Never dropped silently.
            info["reason"] = "other_month"
            sealed_keys = {d.date for d in self._sealed_days}
            info["unsealed_days_pending"] = sorted(
                {f.start.astimezone(tz).strftime("%Y-%m-%d") for f in flows}
                - sealed_keys
            )
            return False
        self._drop_old_months(now, tz)
        return True

    @staticmethod
    def _gap_from_dict(data: Mapping[str, Any]) -> tuple[float | None, dict]:
        """Optional gap keys of a document; anything unusable reads as zero."""
        last_soc = data.get("last_soc_kwh")
        last_soc = float(last_soc) if _finite(last_soc) else None
        tally: dict[str, dict[str, float]] = {}
        try:
            for day_key, rec in (data.get("gap_throughput") or {}).items():
                date.fromisoformat(day_key)
                values = [
                    rec["throughput_dc_kwh"],
                    rec["discharge_dc_kwh"],
                    rec["estimated_quarters"],
                ]
                if not all(_finite(v) and v >= 0 for v in values):
                    raise ValueError("gap tally is not valid")
                tally[day_key] = {
                    "throughput_dc_kwh": float(values[0]),
                    "discharge_dc_kwh": float(values[1]),
                    "estimated_quarters": float(values[2]),
                }
        except Exception:
            _LOGGER.warning("Net-return gap tally unusable; read as zero")
            tally = {}
        return last_soc, tally

    @staticmethod
    def _ledger_from_dict(
        raw: Any,
    ) -> tuple[dict[datetime, list[float]], datetime | None, set[str]] | None:
        """Parse the optional ``trade_ledger`` key; missing or unusable is ``None``.

        An unusable ledger never invalidates the rest of the document: the
        trade result is then ``None`` (not computable), nothing else changes.
        """
        if not isinstance(raw, Mapping):
            return None
        try:
            since = _aware(raw.get("since"))
            days = {str(d) for d in raw.get("incomplete_days") or []}
            for day_key in days:
                date.fromisoformat(day_key)
            quarters: dict[datetime, list[float]] = {}
            for row in raw.get("quarters") or []:
                start = datetime.fromisoformat(row[0])
                if start.tzinfo is None:
                    raise ValueError("quarter has no timezone")
                vals = [float(v) for v in row[1:5]]
                if len(vals) != 4 or not all(_finite(v) for v in vals):
                    raise ValueError("ledger row is not valid")
                quarters[start] = vals
        except Exception:
            _LOGGER.warning("Trade ledger unusable; campaign results unavailable")
            return None
        return quarters, since, days

    def trade_result_eur(
        self, start: datetime, end: datetime, tz: tzinfo
    ) -> float | None:
        """Money of the quarters from ``start`` to ``end``; ``None`` if not whole.

        ``sum(export_price * export_kwh - import_price * import_kwh)``. Never a
        partial sum: ``None`` when the ledger does not reach back to ``start``,
        a quarter of the window is missing, or a local day the window spans
        has incomplete minutes.
        """
        if end < start or self._ledger_since is None or self._ledger_since > start:
            return None
        day = start.astimezone(tz).date()
        last_day = end.astimezone(tz).date()
        while day <= last_day:
            key = day.isoformat()
            if key in self._ledger_incomplete_days or self._incomplete_minutes.get(key):
                return None
            day += timedelta(days=1)
        total = 0.0
        quarter = _quarter_floor(start)
        while quarter < end or quarter == _quarter_floor(start):
            row = self._ledger.get(quarter)
            if row is None:
                return None
            imp, exp, imp_price, exp_price = row
            total += exp_price * exp - imp_price * imp
            quarter += timedelta(minutes=15)
        return total

    def _record_ledger(
        self,
        seg_start: datetime,
        imp: float,
        exp: float,
        price: tuple[float, float],
    ) -> None:
        quarter = _quarter_floor(seg_start)
        row = self._ledger.setdefault(quarter, [0.0, 0.0, 0.0, 0.0])
        row[0] += imp
        row[1] += exp
        row[2], row[3] = price

    def _trim_ledger(self, now: datetime) -> None:
        horizon = _quarter_floor(now) - timedelta(days=LEDGER_DAYS)
        for key in [k for k in self._ledger if k < horizon]:
            del self._ledger[key]

    @staticmethod
    def _merge_sealed(
        current: list[SealedDay], new: Iterable[SealedDay]
    ) -> list[SealedDay]:
        """Sort by date, unique by date (``current`` wins), newest kept."""
        by_date = {d.date: d for d in (*new, *current)}
        ordered = [by_date[k] for k in sorted(by_date)]
        return ordered[-SEALED_DAYS_KEPT:]

    def _self_consumption_by_day(
        self,
        battery_fn: Callable[[], BatterySpec | None] | None,
        wear: float,
        tz: tzinfo,
        stored_value: float = 0.0,
        stored_value_by_key: Mapping[str, float] | None = None,
    ) -> dict[str, BaselineDay]:
        """Plain-self-consumption return per local day; empty without a battery."""
        if battery_fn is None or self._soc_start is None:
            return {}
        try:
            battery = battery_fn()
            if battery is None:
                return {}
            return self_consumption_realised_by_day(
                self._flows,
                self._prices,
                battery,
                self._soc_start,
                wear,
                tz,
                stored_value,
                stored_value_by_key,
            )
        except Exception:
            _LOGGER.debug("Self-consumption baseline failed", exc_info=True)
            return {}

    def _stored_value(self, price: tuple[float, float]) -> float:
        """The capped per-kWh value of stored energy at ``price``."""
        return stored_value_eur_kwh(
            price[1], self._round_trip_pct, self._terminal_slope
        )

    def stored_value_now(self) -> float:
        """The stored-energy value at the last fed price (0.0 before any price)."""
        if self._last_price is None:
            return 0.0
        return self._stored_value(self._last_price)

    def _seal_finished_days(
        self,
        now: datetime,
        tz: tzinfo,
        wear: float,
        price: tuple[float, float],
        battery_fn: Callable[[], BatterySpec | None] | None = None,
        wear_inputs: Mapping[str, Any] | None = None,
    ) -> None:
        """Seal each unsealed day before today that the flows still hold."""
        today = now.astimezone(tz).strftime("%Y-%m-%d")
        if self._day == today:
            return
        # ``_day`` is set only once the day was processed, so a skipped day
        # (SoC start or flows missing) is retried at the next refresh.
        if self._soc_start is None or not self._flows:
            self._last_seal = {
                "date": today,
                "outcome": "skipped",
                "reason": "soc_start_missing"
                if self._soc_start is None
                else "no_flows",
                "sealed_count": 0,
            }
            return
        sealed = {d.date for d in self._sealed_days}
        if (
            isinstance(wear_inputs, Mapping)
            and wear_inputs.get("cpy_known") is False
            and self._seal_deferrals < SEAL_DEFER_MAX_REFRESHES
        ):
            pending = {f.start.astimezone(tz).strftime("%Y-%m-%d") for f in self._flows}
            pending = {k for k in pending if k < today and k not in sealed}
            # Never defer a day of an earlier month: ``_drop_old_months`` runs
            # right after this and would delete its flows.
            if pending and all(k[:7] == today[:7] for k in pending):
                self._seal_deferrals += 1
                self._last_seal = {
                    "date": today,
                    "outcome": "deferred",
                    "reason": "wear_estimate_unknown",
                    "sealed_count": 0,
                    "deferrals": self._seal_deferrals,
                }
                return
        self._seal_deferrals = 0
        self._day = today
        # Each day is valued at the rate of its own last known quarter price,
        # not the rate of this refresh (which may lie in another price regime).
        flow_days = {f.start.astimezone(tz).strftime("%Y-%m-%d") for f in self._flows}
        to_seal = {k for k in flow_days if k < today and k not in sealed}
        last_known: dict[str, tuple[float, float]] = {}
        for quarter in sorted(self._known_prices):
            last_known[quarter.astimezone(tz).strftime("%Y-%m-%d")] = (
                self._known_prices[quarter]
            )
        stored_values: dict[str, float | None] = {}
        for key in to_seal:
            if key in last_known:
                stored_values[key] = self._stored_value(last_known[key])
            elif len(to_seal) == 1:
                stored_values[key] = self._stored_value(price)
            else:
                stored_values[key] = None
        stored_value = self._stored_value(price)
        by_key = {k: v if v is not None else 0.0 for k, v in stored_values.items()}
        days = aggregate(
            self._flows,
            self._prices,
            wear,
            self._soc_start,
            stored_value,
            tz,
            "day",
            by_key,
        )
        baseline = self._self_consumption_by_day(
            battery_fn, wear, tz, stored_value, by_key
        )
        last_soc: dict[str, float] = {}
        for flow in self._flows:
            last_soc[flow.start.astimezone(tz).strftime("%Y-%m-%d")] = flow.soc_end_kwh
        new = []
        soc_before = self._soc_start
        for key, period in days.items():
            soc_after = last_soc.get(key, soc_before)
            day_soc_start, soc_before = soc_before, soc_after
            if key >= today or key in sealed:
                continue
            missing = self._incomplete_minutes.get(key, 0.0)
            unseen = self._before_first.get(key, 0.0)
            # Wear and total carry the gap discharge, like the live day figure
            # (``_totals``); the throughput is added from the tally below.
            net = self._with_gap(period.net, [key], wear) or period.net
            gap = self._gap_tally.get(key, {})
            base = baseline.get(key)
            day_steps = [
                f
                for f in self._flows
                if f.start.astimezone(tz).strftime("%Y-%m-%d") == key
            ]
            sums = day_flow_sums(day_steps, missing)
            day_prices = [
                pr
                for f, pr in zip(self._flows, self._prices, strict=True)
                if f.start.astimezone(tz).strftime("%Y-%m-%d") == key
            ]
            discharge_value = (
                discharge_value_eur(day_steps, day_prices) if missing <= 0 else None
            )
            basis = (
                BASELINE_BASIS_P1
                if day_steps and all(f.baseline_load_kwh is not None for f in day_steps)
                else None
            )
            day_rate = stored_values[key]
            new.append(
                SealedDay(
                    key,
                    net.import_saving_eur,
                    net.export_gain_eur,
                    net.wear_eur,
                    None if day_rate is None else net.soc_adjust_eur,
                    None if day_rate is None else net.total_eur,
                    period.steps,
                    missing + unseen,
                    missing + unseen <= 0,
                    None if base is None else base.realized_eur,
                    (period.net.throughput_dc_kwh or 0.0)
                    + gap.get("throughput_dc_kwh", 0.0),
                    int(gap.get("estimated_quarters", 0.0)),
                    None if base is None or day_rate is None else base.total_eur,
                    wear,
                    None if wear_inputs is None else dict(wear_inputs),
                    day_soc_start,
                    soc_after,
                    day_rate,
                    **sums,
                    baseline_meter_basis=basis,
                    discharge_value_eur=discharge_value,
                    incomplete_reasons={
                        **self._incomplete_reasons.get(key, {}),
                        **({"before_first_refresh": unseen} if unseen > 0 else {}),
                    },
                )
            )
        if new:
            self._sealed_days = self._merge_sealed(self._sealed_days, new)
        self._last_seal = {
            "date": today,
            "outcome": "sealed" if new else "nothing_to_seal",
            "reason": None,
            "sealed_count": len(new),
        }

    def _note_reason(self, key: str, cause: str, minutes: float) -> None:
        """Add incomplete minutes of a day to the tally of their cause."""
        causes = self._incomplete_reasons.setdefault(key, {})
        causes[cause] = causes.get(cause, 0.0) + minutes

    def last_seal(self) -> dict[str, Any] | None:
        """Copy of the last seal attempt record, ``None`` before the first."""
        return None if self._last_seal is None else dict(self._last_seal)

    def incomplete_minutes(self, now: datetime, tz: tzinfo) -> tuple[float, float]:
        """``(today, month)`` minutes that could not be integrated."""
        local = now.astimezone(tz)
        today = self._incomplete_minutes.get(local.strftime("%Y-%m-%d"), 0.0)
        prefix = local.strftime("%Y-%m")
        month = sum(
            v for k, v in self._incomplete_minutes.items() if k.startswith(prefix)
        )
        return float(today), float(month)

    @property
    def first_day_in_progress(self) -> bool:
        """True while a day is being accumulated and no day has been sealed yet."""
        started = self._day is not None or self._last_seal is not None
        return started and not self._sealed_days

    @property
    def no_soc_source(self) -> bool:
        """True when the last refresh had no SoC and accounting cannot start."""
        return self._no_soc_source

    def add(
        self,
        now: datetime,
        flows: Any,
        soc_kwh: float | None,
        price: tuple[float, float] | None,
        tz: tzinfo,
        wear_eur_per_dc_kwh: float,
        quarter_prices: Mapping[datetime, tuple[float, float]] | None = None,
        baseline_battery: Callable[[], BatterySpec | None] | None = None,
        round_trip_efficiency_percent: float | None = None,
        terminal_slope_eur_kwh: float | None = None,
        measured_battery: Callable[[datetime], MeasuredQuarter | None] | None = None,
        wear_inputs: Mapping[str, Any] | None = None,
    ) -> tuple[float | None, float | None]:
        """Record one refresh and return ``(today_eur, month_eur)``.

        ``quarter_prices`` maps a quarter start to its ``(import, export)``
        price; a quarter missing there uses the price seen for it earlier.
        Without one (never the price of another quarter; the refresh price
        only when no map is passed at all) the interval counts as incomplete
        minutes instead of being dropped; the stored energy is then valued at
        the last price seen (else zero).

        ``measured_battery`` looks up the measured battery flow of a closed
        quarter by its UTC start. The closing segment of a quarter (the one
        that ends on the quarter end) takes the remainder of the measured
        throughput and discharge after the steps already stored for that
        quarter, when the coverage is at least ``MIN_QUARTER_COVERAGE``; the
        other segments keep the refresh snapshot values.
        """
        self._round_trip_pct = round_trip_efficiency_percent
        self._terminal_slope = terminal_slope_eur_kwh
        if price is not None and all(_finite(p) for p in price):
            self._last_price = (float(price[0]), float(price[1]))
        else:
            price = None
        value_price = price or self._last_price or (0.0, 0.0)
        previous, self._last_at = self._last_at, now
        if previous is not None and self._ledger_since is None:
            self._ledger_since = previous
        if previous is None and not self._flows and not self._sealed_days:
            # Fresh start (nothing restored): the local day before this first
            # refresh was never seen.
            local_now = now.astimezone(tz)
            midnight = local_now.replace(hour=0, minute=0, second=0, microsecond=0)
            unseen = (local_now - midnight).total_seconds() / 60.0
            if unseen > 0:
                self._before_first[local_now.strftime("%Y-%m-%d")] = unseen
        if quarter_prices:
            self._known_prices.update(quarter_prices)
            horizon = _quarter_floor(now) - timedelta(hours=2)
            for key in [k for k in self._known_prices if k < horizon]:
                del self._known_prices[key]
        self._no_soc_source = soc_kwh is None and self._soc_start is None
        if soc_kwh is not None and self._soc_start is None:
            self._soc_start = soc_kwh
        if previous is not None and soc_kwh is not None:
            dt_h = (now - previous).total_seconds() / 3600.0
            values = [
                getattr(flows, name, None)
                for name in (
                    "house_load_w",
                    "pv_w",
                    "grid_import_w",
                    "grid_export_w",
                    "battery_charge_w",
                    "battery_discharge_w",
                )
            ]
            if dt_h > 0 and not (
                dt_h <= _MAX_FLOW_GAP_H and all(_finite(v) for v in values)
            ):
                self._tally_gap(previous, now, soc_kwh, tz, measured_battery)
                for seg_start, seg_end in _quarter_parts(previous, now):
                    key = seg_start.astimezone(tz).strftime("%Y-%m-%d")
                    minutes = (seg_end - seg_start).total_seconds() / 60.0
                    self._ledger_incomplete_days.add(key)
                    self._incomplete_minutes[key] = (
                        self._incomplete_minutes.get(key, 0.0) + minutes
                    )
                    self._note_reason(key, "measurement_gap", minutes)
            elif dt_h > 0:
                for seg_start, seg_end in _quarter_parts(previous, now):
                    seg_price = self._known_prices.get(_quarter_floor(seg_start))
                    if seg_price is None and quarter_prices is None:
                        # Only a caller that feeds no price map at all (a
                        # bare unit-test call) values at the refresh price;
                        # the runner always passes a map, so a quarter
                        # missing there stays unpriced (incomplete).
                        seg_price = price
                    if seg_price is None:
                        key = seg_start.astimezone(tz).strftime("%Y-%m-%d")
                        self._ledger_incomplete_days.add(key)
                        minutes = (seg_end - seg_start).total_seconds() / 60.0
                        self._incomplete_minutes[key] = (
                            self._incomplete_minutes.get(key, 0.0) + minutes
                        )
                        self._note_reason(key, "unpriced_quarter", minutes)
                        continue
                    seg_h = (seg_end - seg_start).total_seconds() / 3600.0
                    load, pv, imp, exp, chg, dis = (v / 1000.0 * seg_h for v in values)
                    # Baseline on the P1 meter: raw AC battery flow, not the
                    # measured-remainder DC values below.
                    baseline_load = pv + imp - exp + dis - chg
                    throughput = battery_throughput_dc_kwh(chg, dis)
                    remainder = self._measured_remainder(
                        measured_battery, seg_start, seg_end
                    )
                    if remainder is not None:
                        throughput, dis = remainder
                    self._flows.append(
                        StepFlow(
                            seg_start,
                            seg_h,
                            load,
                            pv,
                            imp,
                            exp,
                            throughput,
                            soc_kwh,
                            discharge_dc_kwh=dis,
                            baseline_load_kwh=baseline_load,
                        )
                    )
                    self._prices.append(seg_price)
                    self._record_ledger(seg_start, imp, exp, seg_price)
        if soc_kwh is not None and _finite(soc_kwh):
            self._last_soc_kwh = float(soc_kwh)
        self._seal_finished_days(
            now, tz, wear_eur_per_dc_kwh, value_price, baseline_battery, wear_inputs
        )
        self._drop_old_months(now, tz)
        self._trim_ledger(now)
        keep_days = {
            (now - timedelta(days=i)).astimezone(tz).strftime("%Y-%m-%d")
            for i in range(LEDGER_DAYS + 2)
        }
        self._ledger_incomplete_days &= keep_days
        return self._totals(now, tz, wear_eur_per_dc_kwh, value_price)

    def _tally_gap(
        self,
        previous: datetime,
        now: datetime,
        soc_kwh: float,
        tz: tzinfo,
        lookup: Callable[[datetime], MeasuredQuarter | None] | None,
    ) -> None:
        """Add the battery throughput of a lost interval to the day tallies.

        A quarter wholly inside the gap with a measured value of enough
        coverage adds that value. Every other segment is estimated: the net SoC
        change of the whole gap (once, a lower bound) is spread over those
        segments by duration, each share going to the local day of its segment.
        Without the SoC of the previous refresh nothing is estimated.
        """
        estimated: list[tuple[str, float]] = []
        for seg_start, seg_end in _quarter_parts(previous, now):
            day = seg_start.astimezone(tz).strftime("%Y-%m-%d")
            quarter = _quarter_floor(seg_start)
            measured = None
            if (
                lookup is not None
                and seg_start == quarter
                and seg_end == quarter + _STEP
            ):
                try:
                    measured = lookup(quarter)
                except Exception:
                    _LOGGER.debug("Measured battery lookup failed", exc_info=True)
            if (
                measured is not None
                and _finite(measured.charge_kwh)
                and _finite(measured.discharge_kwh)
                and _finite(measured.coverage)
                and measured.coverage >= MIN_QUARTER_COVERAGE
            ):
                self._add_gap(
                    day,
                    measured.charge_kwh + measured.discharge_kwh,
                    measured.discharge_kwh,
                    0,
                )
            else:
                estimated.append((day, (seg_end - seg_start).total_seconds()))
        total = sum(seconds for _, seconds in estimated)
        if not estimated or total <= 0 or self._last_soc_kwh is None:
            return
        delta = soc_kwh - self._last_soc_kwh
        throughput = throughput_from_soc_step(self._last_soc_kwh, soc_kwh)
        discharge = max(-delta, 0.0)
        for day, seconds in estimated:
            share = seconds / total
            self._add_gap(day, throughput * share, discharge * share, 1)

    def _add_gap(self, day: str, throughput: float, discharge: float, quarters: int):
        tally = self._gap_tally.setdefault(
            day,
            {
                "throughput_dc_kwh": 0.0,
                "discharge_dc_kwh": 0.0,
                "estimated_quarters": 0.0,
            },
        )
        tally["throughput_dc_kwh"] += max(0.0, throughput)
        tally["discharge_dc_kwh"] += max(0.0, discharge)
        tally["estimated_quarters"] += quarters

    def _with_gap(
        self, net: NetReturn | None, days: Iterable[str], wear: float
    ) -> NetReturn | None:
        """``net`` plus the gap tallies of ``days``; wear and total move together."""
        tallies = [self._gap_tally[d] for d in days if d in self._gap_tally]
        if net is None or not tallies:
            return net
        throughput = sum(t["throughput_dc_kwh"] for t in tallies)
        discharge = sum(t["discharge_dc_kwh"] for t in tallies)
        quarters = int(sum(t["estimated_quarters"] for t in tallies))
        return replace(
            net,
            wear_eur=net.wear_eur - wear * discharge,
            total_eur=net.total_eur - wear * discharge,
            throughput_dc_kwh=(net.throughput_dc_kwh or 0.0) + throughput,
            estimated_quarters=quarters or None,
            discharge_dc_kwh=(net.discharge_dc_kwh or 0.0) + discharge,
        )

    def _with_sealed_wear(
        self,
        net: NetReturn,
        days: Mapping[str, Any],
        month_key: str,
        wear: float,
    ) -> NetReturn:
        """``net`` with each sealed day's stored wear instead of the current rate.

        The month aggregate rates every flow with the current wear rate. A
        sealed day keeps its own sealed ``wear_eur`` (gap discharge included),
        so only the unsealed days use the current rate. Wear and total move
        together; a month without a differing sealed day is returned unchanged.
        """
        sealed = {d.date: d for d in self._sealed_days if d.date.startswith(month_key)}
        delta = 0.0
        for key, period in days.items():
            day = sealed.get(key)
            if day is None:
                continue
            gap = self._gap_tally.get(key, {}).get("discharge_dc_kwh", 0.0)
            delta += day.wear_eur - (period.net.wear_eur - wear * gap)
        if not delta:
            return net
        return replace(
            net, wear_eur=net.wear_eur + delta, total_eur=net.total_eur + delta
        )

    def _measured_remainder(
        self,
        lookup: Callable[[datetime], MeasuredQuarter | None] | None,
        seg_start: datetime,
        seg_end: datetime,
    ) -> tuple[float, float] | None:
        """``(throughput, discharge)`` still to book for a closing segment.

        ``None`` unless the segment closes its quarter and the measured quarter
        has enough coverage. The stored steps of the same quarter are deducted,
        each remainder clamped at zero.
        """
        if lookup is None:
            return None
        quarter = _quarter_floor(seg_start)
        if seg_end != quarter + _STEP:
            return None
        try:
            measured = lookup(quarter)
        except Exception:
            _LOGGER.debug("Measured battery lookup failed", exc_info=True)
            return None
        if measured is None or not (
            _finite(measured.charge_kwh)
            and _finite(measured.discharge_kwh)
            and _finite(measured.coverage)
            and measured.coverage >= MIN_QUARTER_COVERAGE
        ):
            return None
        booked_tp = booked_dis = 0.0
        for flow in reversed(self._flows):
            if _quarter_floor(flow.start) != quarter:
                break
            booked_tp += flow.throughput_dc_kwh
            booked_dis += (
                flow.throughput_dc_kwh
                if flow.discharge_dc_kwh is None
                else flow.discharge_dc_kwh
            )
        total = measured.charge_kwh + measured.discharge_kwh
        throughput = max(0.0, total - booked_tp)
        discharge = min(max(0.0, measured.discharge_kwh - booked_dis), throughput)
        return throughput, discharge

    def _drop_old_months(self, now: datetime, tz: tzinfo) -> None:
        month = now.astimezone(tz).strftime("%Y-%m")
        keep = len(self._flows)
        for i, flow in enumerate(self._flows):
            if flow.start.astimezone(tz).strftime("%Y-%m") == month:
                keep = i
                break
        if keep:
            self._soc_start = self._flows[keep - 1].soc_end_kwh
            del self._flows[:keep], self._prices[:keep]
        for day_key in [k for k in self._incomplete_minutes if not k.startswith(month)]:
            del self._incomplete_minutes[day_key]
        for day_key in [k for k in self._incomplete_reasons if not k.startswith(month)]:
            del self._incomplete_reasons[day_key]
        for day_key in [k for k in self._before_first if not k.startswith(month)]:
            del self._before_first[day_key]
        for day_key in [k for k in self._gap_tally if not k.startswith(month)]:
            del self._gap_tally[day_key]

    def _totals(
        self,
        now: datetime,
        tz: tzinfo,
        wear: float,
        price: tuple[float, float],
    ) -> tuple[float | None, float | None]:
        """Realized ``(today_eur, month_eur)``; ``None`` for a period without data.

        Realized means import saving, export gain and wear. The revaluation of
        the stored energy is not part of the value: it is kept apart in
        ``snapshot_fields``. The reset moments are set in this same call.
        """
        local = now.astimezone(tz)
        midnight = local.replace(hour=0, minute=0, second=0, microsecond=0)
        self._last_reset_day = midnight
        self._last_reset_month = midnight.replace(day=1)
        self._soc_revaluation = (None, None)
        self._net = (None, None)
        self._periods = {}
        if self._soc_start is None:
            return None, None
        # Stored energy: export price x one-way efficiency, capped at the
        # plan's terminal value, never below zero.
        args = (self._prices, wear, self._soc_start, self._stored_value(price), tz)
        day = aggregate(self._flows, *args, "day").get(local.strftime("%Y-%m-%d"))
        month = aggregate(self._flows, *args, "month").get(local.strftime("%Y-%m"))
        day_key, month_key = local.strftime("%Y-%m-%d"), local.strftime("%Y-%m")
        day_net = None if day is None else self._with_gap(day.net, [day_key], wear)
        month_net = (
            None
            if month is None
            else self._with_gap(
                month.net,
                [k for k in self._gap_tally if k.startswith(month_key)],
                wear,
            )
        )
        if month_net is not None:
            month_net = self._with_sealed_wear(
                month_net, aggregate(self._flows, *args, "day"), month_key, wear
            )
        self._soc_revaluation = (
            None if day is None else day.net.soc_adjust_eur,
            None if month is None else month.net.soc_adjust_eur,
        )
        self._net = (day_net, month_net)
        self._periods = self.period_totals(
            now,
            tz,
            None if day_net is None else day_net.realized_eur,
            self._incomplete_minutes.get(day_key, 0.0),
            self._soc_revaluation[0],
        )
        return (
            None if day_net is None else day_net.realized_eur,
            None if month_net is None else month_net.realized_eur,
        )
