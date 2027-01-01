"""Learn the base and airco load models from the stored days (coordinator glue)."""

from __future__ import annotations

import dataclasses
import logging
import math
from collections.abc import Mapping, Sequence
from datetime import date, datetime, timedelta, tzinfo
from typing import Any

from ..const import (
    AIRCO_LEARNED_A_MAX,
    AIRCO_LEARNED_A_MIN,
    AIRCO_THERMAL_B,
    BOILER_HEATUP_BANDS_KEY,
    BOILER_LEGIONELLA_LEARNED_CYCLES,
    BOILER_LEGIONELLA_LEARNED_KEY,
    BOILER_LEGIONELLA_LEARNED_MAX_KWH,
    BOILER_LEGIONELLA_LEARNED_MIN_KWH,
    BOILER_POWER_LEVELS_KEY,
    BOILER_THERMAL_KEY,
)
from ..ems.assets.boiler_legionella import in_window, learn_legionella_kwh
from ..ems.energy.load_flow import LoadFlow, quarter_base_kwh, separate
from ..ems.forecast.boiler_power_levels import (
    count_quarters,
    element_peak_kw,
    learn_boiler_power_levels,
)
from ..ems.forecast.boiler_thermal import (
    BOILER_BAND_SPLIT_C,
    fit_heat_bands,
    learn_boiler_thermal,
)
from ..ems.forecast.cop_learn import CopSample
from ..ems.forecast.device_demand import learn_device_demand
from ..ems.forecast.device_roles import resolve_device_roles
from ..ems.forecast.indoor_obs import IndoorBuffer
from ..ems.forecast.load_components import fit_heating
from ..ems.forecast.load_metric import double_count_verdict
from ..ems.forecast.rc_fit import fit_rc
from ..ems.forecast.signature_features import daily_rows
from ..ems.forecast.signature_roles import BaseDay, LoadDay, learn_load_models
from ..ems.forecast.weather_obs import ObsBuffer
from ..ems_bridge import entry_options
from ..ems_history import base_quarter_kwh, flex_roles
from ..storage import DayRecord, interval_start_utc
from ..storage_reader import all_days, learned_days
from .role_backfill_overlay import merge_overlay

_LOGGER = logging.getLogger(__name__)


def _day_sums(
    record: DayRecord, flex: frozenset[str]
) -> tuple[float | None, float | None]:
    """Base and airco kWh of one day; ``None`` when any quarter lacks a sample."""
    base: float | None = 0.0
    airco: float | None = 0.0 if "airco" in flex else None
    for i in range(record.interval_count):
        roles = {r: _sample(record, r, i) for r in flex}
        value = base_quarter_kwh(
            record.measured[i], record.ev[i], record.ev_expected[i], roles, flex
        )
        base = None if value is None or base is None else base + value
        if airco is not None:
            sample = roles["airco"]
            airco = None if sample is None else airco + sample
    return base, airco


MAX_MISSING_ROLE_QUARTERS = 4


@dataclasses.dataclass(frozen=True)
class TolerantDay:
    """Base and airco kWh of a day, with the role quarters that were filled."""

    base_kwh: float
    airco_kwh: float | None
    filled_role_quarters: int


def _filled_series(series: Sequence[float | None], count: int) -> list[float] | None:
    """The role series with each gap set to the mean of its nearest neighbours."""
    values = [series[i] if i < len(series) else None for i in range(count)]
    if all(v is None for v in values):
        return None
    out: list[float] = []
    for i, value in enumerate(values):
        if value is not None:
            out.append(value)
            continue
        before = [values[j] for j in range(i - 1, -1, -1) if values[j] is not None]
        after = [values[j] for j in range(i + 1, count) if values[j] is not None]
        near = before[:1] + after[:1]
        out.append(sum(near) / len(near))  # type: ignore[arg-type]
    return out


def tolerant_day_sums(
    record: DayRecord,
    flex: frozenset[str],
    max_missing: int = MAX_MISSING_ROLE_QUARTERS,
) -> TolerantDay | None:
    """Base and airco kWh of one day, tolerating up to ``max_missing`` gaps.

    One role quarter is one role in one quarter, counted over all roles in
    ``flex``. A gap takes the mean of the nearest present previous and next
    quarter of that role (one neighbour at the day edge). ``None`` when a role
    has no series, more role quarters are missing, or a household reading is
    missing. Live only through ``load_days`` with ``tolerate_gaps`` (option on).
    """
    count = record.interval_count
    series: dict[str, list[float]] = {}
    missing = 0
    for role in sorted(flex):
        raw = record.role_kwh.get(role)
        if raw is None:
            return None
        missing += sum(1 for i in range(count) if _sample(record, role, i) is None)
        if missing > max_missing:
            return None
        filled = _filled_series(raw, count)
        if filled is None:
            return None
        series[role] = filled
    base = 0.0
    airco: float | None = 0.0 if "airco" in flex else None
    for i in range(count):
        roles: dict[str, float | None] = {r: series[r][i] for r in flex}
        value = base_quarter_kwh(
            record.measured[i], record.ev[i], record.ev_expected[i], roles, flex
        )
        if value is None:
            return None
        base += value
        if airco is not None:
            airco += series["airco"][i]
    return TolerantDay(base, airco, missing)


def base_airco_day_sums(
    record: DayRecord,
) -> tuple[float, float, float] | None:
    """EV-only base, base without airco and airco kWh of one day (shadow figure).

    Both bases come from ``quarter_base_kwh`` (the single derivation); the day is
    ``None`` unless every quarter is valid in both calls and has an airco sample.
    """
    ev_only = without = airco = 0.0
    for i in range(record.interval_count):
        sample = _sample(record, "airco", i)
        only = quarter_base_kwh(
            record.measured[i], record.ev[i], record.ev_expected[i], None, ()
        )
        cut = quarter_base_kwh(
            record.measured[i],
            record.ev[i],
            record.ev_expected[i],
            {"airco": sample},
            ("airco",),
        )
        if only is None or cut is None or sample is None:
            return None
        ev_only += only
        without += cut
        airco += sample
    return ev_only, without, airco


def learned_base_airco_shadow(
    records: Sequence[DayRecord],
    today: date,
    role_overlay: Mapping[tuple[str, datetime], float] | None = None,
) -> dict[str, Any]:
    """Learned base per day, EV-only versus without airco (read-only diagnostics).

    Days from ``today`` on are ignored. ``reason`` is ``no_airco_role`` when no
    record carries an airco series, ``no_valid_days`` when no day is complete.
    Never mutates a record and nothing the planner reads depends on it.
    ``role_overlay`` (recorder back-fill) is merged into copies of the records.
    """
    days = merge_overlay([r for r in records if r.day < today], role_overlay)
    per_day: list[dict[str, Any]] = []
    for record in days:
        sums = base_airco_day_sums(record)
        if sums is not None:
            per_day.append(
                {
                    "day": record.day.isoformat(),
                    "ev_only": round(sums[0], 4),
                    "without_airco": round(sums[1], 4),
                    "airco": round(sums[2], 4),
                }
            )
    n = len(per_day)

    def mean(key: str) -> float | None:
        return round(sum(d[key] for d in per_day) / n, 4) if n else None

    reason = None
    if not any("airco" in r.role_kwh for r in days):
        reason = "no_airco_role"
    elif not n:
        reason = "no_valid_days"
    return {
        "days_valid": n,
        "days_requested": len(days),
        "mean_kwh_per_day_ev_only": mean("ev_only"),
        "mean_kwh_per_day_without_airco": mean("without_airco"),
        "airco_kwh_per_day_mean": mean("airco"),
        "per_day": per_day,
        "reason": reason,
    }


def _tolerant_airco_block(records: Sequence[DayRecord], today: date) -> dict[str, Any]:
    """``learned_base_airco_shadow`` keys, with days tolerating up to 4 airco gaps."""
    days = [r for r in records if r.day < today]
    per_day: list[dict[str, Any]] = []
    for record in days:
        tolerant = tolerant_day_sums(record, frozenset({"airco"}))
        if tolerant is None or tolerant.airco_kwh is None:
            continue
        ev_only = 0.0
        for i in range(record.interval_count):
            value = quarter_base_kwh(
                record.measured[i], record.ev[i], record.ev_expected[i], None, ()
            )
            if value is None:
                break
            ev_only += value
        else:
            per_day.append(
                {
                    "day": record.day.isoformat(),
                    "ev_only": round(ev_only, 4),
                    "without_airco": round(tolerant.base_kwh, 4),
                    "airco": round(tolerant.airco_kwh, 4),
                }
            )
    n = len(per_day)

    def mean(key: str) -> float | None:
        return round(sum(d[key] for d in per_day) / n, 4) if n else None

    reason = None
    if not any("airco" in r.role_kwh for r in days):
        reason = "no_airco_role"
    elif not n:
        reason = "no_valid_days"
    return {
        "days_valid": n,
        "days_requested": len(days),
        "mean_kwh_per_day_ev_only": mean("ev_only"),
        "mean_kwh_per_day_without_airco": mean("without_airco"),
        "airco_kwh_per_day_mean": mean("airco"),
        "per_day": per_day,
        "reason": reason,
    }


def tolerant_shadow(
    records: Sequence[DayRecord],
    flex: frozenset[str],
    today: date,
    *,
    obs: ObsBuffer,
    now: datetime,
    tz: tzinfo,
    alignment_rows: Sequence[Mapping[str, Any]],
    rejections: Sequence[Mapping[str, Any]] | None,
    live_airco_block: Mapping[str, Any] | None,
) -> dict[str, Any]:
    """What day validity, heating fit and double-count would be with tolerance.

    Shadow and display only (option ``tolerate_role_gaps`` on): works on local
    copies, assigns nothing to the learner, ``LearnedState`` or the plan input
    and never mutates a record. Live values are echoed next to the tolerant ones.
    """
    closed = [r for r in records if r.day < today]
    extra: list[dict[str, Any]] = []
    live_days = load_days(closed, obs, now, tz, flex)
    by_day = {r.day: r for r in closed}
    tolerant_days: list[BaseDay] = []
    for day in live_days:
        base = day.base_kwh
        if base is None:
            tolerant = tolerant_day_sums(by_day[day.row.day], flex)
            if tolerant is not None:
                base = tolerant.base_kwh
                extra.append(
                    {
                        "day": day.row.day.isoformat(),
                        "filled_role_quarters": tolerant.filled_role_quarters,
                    }
                )
        tolerant_days.append(BaseDay(day.row, base))
    live_fit = fit_heating([BaseDay(d.row, d.base_kwh) for d in live_days])
    tolerant_fit = fit_heating(tolerant_days)
    airco_block = _tolerant_airco_block(closed, today)
    return {
        "max_missing_role_quarters": MAX_MISSING_ROLE_QUARTERS,
        "extra_valid_days": extra,
        "heating_fit_live": {
            "status": live_fit.get("status"),
            "days": live_fit.get("days"),
        },
        "heating_fit_tolerant": {
            "status": tolerant_fit.get("status"),
            "days": tolerant_fit.get("days"),
        },
        "learned_base_airco_live_days_valid": (live_airco_block or {}).get(
            "days_valid"
        ),
        "learned_base_airco_tolerant": airco_block,
        "double_count_tolerant": double_count_verdict(
            alignment_rows, rejections=rejections, airco_block=airco_block
        ),
    }


ROLE_GAP_ROLES = ("airco", "boiler")
ROLE_GAP_MAX_DAYS = 30


def role_gap_report(
    records: Sequence[DayRecord], flex: frozenset[str], today: date
) -> dict[str, Any]:
    """Per closed day: quarters lacking a role measurement (read-only diagnostics).

    Today and later days are ignored; the newest 30 days are kept, newest last.
    ``reason`` comes from the stored record alone: ``role_absent`` (no series that
    day), ``quarters_not_recorded`` (series with a ``None`` quarter) or ``none``.
    ``base_valid`` reuses ``_day_sums`` so it cannot disagree with the live rule.
    Never mutates a record and nothing the planner reads depends on it.
    """
    days = sorted((r for r in records if r.day < today), key=lambda r: r.day)
    per_day: list[dict[str, Any]] = []
    for record in days[-ROLE_GAP_MAX_DAYS:]:
        roles: dict[str, dict[str, Any]] = {}
        for role in ROLE_GAP_ROLES:
            missing = [
                i
                for i in range(record.interval_count)
                if _sample(record, role, i) is None
            ]
            if role not in record.role_kwh:
                reason = "role_absent"
            elif missing:
                reason = "quarters_not_recorded"
            else:
                reason = "none"
            roles[role] = {
                "missing_quarters": len(missing),
                "reason": reason,
                "first_missing_slot": missing[0] if missing else None,
                "last_missing_slot": missing[-1] if missing else None,
            }
        household = sum(
            1 for v in record.measured[: record.interval_count] if v is None
        )
        per_day.append(
            {
                "day": record.day.isoformat(),
                "interval_count": record.interval_count,
                "household_missing_quarters": household,
                "base_valid": _day_sums(record, flex)[0] is not None,
                "roles": roles,
            }
        )
    histogram: dict[int, int] = {}
    for entry in per_day:
        key = max(r["missing_quarters"] for r in entry["roles"].values())
        histogram[key] = histogram.get(key, 0) + 1
    return {
        "days_total": len(per_day),
        "days_base_invalid": sum(1 for d in per_day if not d["base_valid"]),
        "days_invalid_by_role_gaps_only": sum(
            1
            for d in per_day
            if not d["base_valid"] and d["household_missing_quarters"] == 0
        ),
        "missing_quarters_histogram": {str(k): histogram[k] for k in sorted(histogram)},
        "per_day": per_day,
    }


def _sample(record: DayRecord, role: str, index: int) -> float | None:
    series = record.role_kwh.get(role)
    if series is None or not 0 <= index < len(series):
        return None
    return series[index]


def load_days(
    records: list[DayRecord],
    obs: ObsBuffer,
    now: datetime,
    tz: tzinfo,
    flex: frozenset[str],
    tolerate_gaps: bool = False,
) -> list[LoadDay]:
    """Daily temperature rows joined with the per-day base and airco kWh.

    With ``tolerate_gaps`` a day whose base is ``None`` (role gaps) takes the
    base of ``tolerant_day_sums`` (at most 4 missing role quarters). The airco
    kWh always stays as ``_day_sums`` gives it.
    """
    quarters = [
        (interval_start_utc(r.day, i, tz), r.measured[i])
        for r in records
        for i in range(r.interval_count)
    ]
    rows = {row.day: row for row in daily_rows(quarters, obs.hourly(), now, tz)}
    by_day = {r.day: r for r in records}
    out: list[LoadDay] = []
    for day, row in sorted(rows.items()):
        base, airco = _day_sums(by_day[day], flex)
        if base is None and tolerate_gaps:
            tolerant = tolerant_day_sums(by_day[day], flex)
            if tolerant is not None:
                base = tolerant.base_kwh
        out.append(LoadDay(row, base, airco))
    return out


def cop_samples(days: list[LoadDay]) -> tuple[CopSample, ...]:
    """One COP sample per day with finite airco kWh and outdoor temperature."""
    return tuple(
        CopSample(d.row.day, d.row.mean_temp_c, d.airco_kwh)
        for d in days
        if d.airco_kwh is not None
        and math.isfinite(d.airco_kwh)
        and math.isfinite(d.row.mean_temp_c)
    )


#: Key of the learned per-device demand in ``LearnedState.extra``.
DEVICE_DEMAND_KEY = "device_demand"
#: Newest day the device demand was learned from; keeps it to once per day.
DEVICE_DEMAND_DAY_KEY = "device_demand_day"


def device_demand_flows(
    records: list[DayRecord],
    flex: frozenset[str],
    legionella_windows: Sequence[dict[str, object]] | None = None,
    tz: tzinfo | None = None,
) -> tuple[list[LoadFlow], dict[str, str]]:
    """Per-day ``LoadFlow`` of the boiler and EV plus their role map.

    A device counts when it has at least one sample on any day (the boiler
    only when also classified); a device without samples is left out rather
    than dropping every quarter. With ``legionella_windows`` and ``tz`` a
    boiler quarter whose UTC start lies inside a run window is left out, so a
    legionella run is not counted as normal demand; without them nothing
    changes.
    """
    masked = bool(legionella_windows) and tz is not None
    names = [
        r
        for r in ("boiler",)
        if r in flex
        and any(v is not None for rec in records for v in (rec.role_kwh.get(r) or ()))
    ]
    if any(v is not None for rec in records for v in rec.ev):
        names.append("ev")
    flows: list[LoadFlow] = []
    for rec in records:
        comps: dict[str, list[float | None]] = {}
        for name in names:
            series = rec.ev if name == "ev" else rec.role_kwh.get(name)
            comps[name] = [
                series[i] if series is not None and i < len(series) else None
                for i in range(rec.interval_count)
            ]
            if name == "boiler" and masked:
                for i in range(rec.interval_count):
                    if in_window(
                        legionella_windows, interval_start_utc(rec.day, i, tz)
                    ):
                        comps[name][i] = None
        flows.append(separate(rec.measured[: rec.interval_count], comps))
    return flows, {n: n for n in names}


def teach_device_demand(
    coord: Any,
    records: list[DayRecord],
    flex: frozenset[str],
    day: str | None = None,
    tz: tzinfo | None = None,
) -> None:
    """Store ``{role: {kwh_per_day, share, confidence}}`` in the learned extra.

    ``day`` is the newest record day; it is stored too, so a second call for
    the same day is a no-op. With ``tz`` the tracker's legionella run windows
    are kept out of the boiler demand.
    """
    state = coord.ems_learned
    if day is not None and state.extra.get(DEVICE_DEMAND_DAY_KEY) == day:
        return
    windows = getattr(getattr(coord, "legionella_tracker", None), "windows", None)
    flows, roles = device_demand_flows(records, flex, windows, tz)
    learned = learn_device_demand(flows, roles) if flows and roles else {}
    entry = {
        role: {
            "kwh_per_day": d.kwh_per_day,
            "share_of_house_load": d.share_of_house_load,
            "confidence": d.confidence,
        }
        for role, d in learned.items()
    }
    extra = {**state.extra, DEVICE_DEMAND_KEY: entry}
    if day is not None:
        extra[DEVICE_DEMAND_DAY_KEY] = day
    if extra != state.extra:
        coord.ems_learned = dataclasses.replace(state, extra=extra)


def teach_boiler_power_levels(
    coord: Any,
    records: list[DayRecord],
    tz: tzinfo | None = None,
    current: Sequence[DayRecord] = (),
) -> None:
    """Store the learned heat-pump and element level in the learned extra.

    Only measured boiler quarters count; quarters inside a legionella run
    window are left out of the levels but count for ``element_peak_kw``, the
    highest quarter average above the split (the element only runs in a
    legionella cycle in practice). ``current`` holds the in-progress day: its
    quarters count for the peak only. The stored peak is never lowered. The
    entry also keeps the quarter counts that explain a missing peak.
    Nothing is stored without any boiler energy series.
    """
    state = coord.ems_learned
    stored = state.extra.get(BOILER_POWER_LEVELS_KEY)
    stored = stored if isinstance(stored, dict) else {}
    windows = getattr(getattr(coord, "legionella_tracker", None), "windows", None)
    masked = bool(windows) and tz is not None
    quarters: list[float | None] = []
    all_quarters: list[float | None] = []
    days_seen = 0
    for rec, counts_for_levels in [(r, True) for r in records] + [
        (r, False) for r in current
    ]:
        series = rec.role_kwh.get("boiler")
        if not series:
            continue
        days_seen += 1
        for i in range(min(rec.interval_count, len(series))):
            all_quarters.append(series[i])
            if not counts_for_levels:
                continue
            if masked and in_window(windows, interval_start_utc(rec.day, i, tz)):
                continue
            quarters.append(series[i])
    if not all_quarters:
        return
    seen, above = count_quarters(all_quarters)
    peak = element_peak_kw(all_quarters)
    old = stored.get("element_peak_kw")
    if (
        isinstance(old, (int, float))
        and not isinstance(old, bool)
        and math.isfinite(old)
        and old > 0
        and (peak is None or old > peak)
    ):
        peak = float(old)
    if quarters or not stored:
        lv = learn_boiler_power_levels(quarters)
        levels = {
            "heat_pump_kw": lv.heat_pump_kw,
            "element_kw": lv.element_kw,
            "heat_pump_quarters": lv.heat_pump_quarters,
            "element_quarters": lv.element_quarters,
        }
    else:
        # Only the in-progress day has data: keep the stored levels.
        levels = {
            k: stored.get(k)
            for k in (
                "heat_pump_kw",
                "element_kw",
                "heat_pump_quarters",
                "element_quarters",
            )
        }
    entry = {
        **levels,
        "element_peak_kw": peak,
        "quarters_seen": seen,
        "quarters_above_split": above,
        "days_seen": days_seen,
    }
    if stored != entry:
        coord.ems_learned = dataclasses.replace(
            state, extra={**state.extra, BOILER_POWER_LEVELS_KEY: entry}
        )


def teach_boiler_legionella_energy(
    coord: Any, records: list[DayRecord], tz: tzinfo
) -> None:
    """Store the median boiler energy of the newest complete legionella windows.

    Sums the stored boiler quarters inside each tracker window (an upper
    estimate: normal heating in the window counts too). Windows with a missing
    quarter are not used. Without any complete window the stored value is kept.
    """
    windows = getattr(getattr(coord, "legionella_tracker", None), "windows", None)
    if not windows:
        return
    quarters: dict[datetime, float | None] = {}
    for rec in records:
        series = rec.role_kwh.get("boiler")
        if not series:
            continue
        for i in range(min(rec.interval_count, len(series))):
            quarters[interval_start_utc(rec.day, i, tz)] = series[i]
    got = learn_legionella_kwh(
        windows,
        quarters,
        cycles=BOILER_LEGIONELLA_LEARNED_CYCLES,
        min_kwh=BOILER_LEGIONELLA_LEARNED_MIN_KWH,
        max_kwh=BOILER_LEGIONELLA_LEARNED_MAX_KWH,
    )
    if got is None:
        return
    state = coord.ems_learned
    entry = {"kwh": got[0], "cycles": got[1]}
    if state.extra.get(BOILER_LEGIONELLA_LEARNED_KEY) != entry:
        coord.ems_learned = dataclasses.replace(
            state, extra={**state.extra, BOILER_LEGIONELLA_LEARNED_KEY: entry}
        )


def teach_boiler_thermal(
    coord: Any,
    records: list[DayRecord],
    tz: tzinfo | None = None,
) -> None:
    """Store the learned heat-up rate and standing loss in the learned extra.

    Reads the stored boiler quarter energy and water temperature over every
    given day (a pure function of them, so re-running is idempotent). Quarters
    inside a legionella run window and a missing day are unusable and break
    any episode. Nothing is stored without a boiler energy and temperature
    series.
    """
    state = coord.ems_learned
    windows = getattr(getattr(coord, "legionella_tracker", None), "windows", None)
    masked = bool(windows) and tz is not None
    series: list[tuple[float | None, float | None]] = []
    previous = None
    seen = False
    for rec in sorted(records, key=lambda r: r.day):
        energy = rec.role_kwh.get("boiler")
        temps = rec.boiler_temp_c
        if not energy or not any(t is not None for t in temps):
            continue
        seen = True
        if previous is not None and rec.day - previous != timedelta(days=1):
            series.append((None, None))
        previous = rec.day
        for i in range(rec.interval_count):
            kwh = energy[i] if i < len(energy) else None
            temp = temps[i] if i < len(temps) else None
            if masked and in_window(windows, interval_start_utc(rec.day, i, tz)):
                kwh = temp = None
            series.append((kwh, temp))
    if not seen:
        return
    res = learn_boiler_thermal(series)
    entry = {
        "heat_kwh_el_per_k": res.heat_kwh_el_per_k,
        "loss_per_step": res.loss_per_step,
        "heating_episodes": res.heating_episodes,
        "idle_stretches": res.idle_stretches,
        "idle_transitions": res.idle_transitions,
        "heat_confidence": res.heat_confidence,
        "loss_confidence": res.loss_confidence,
    }
    bands = {
        "split_c": BOILER_BAND_SPLIT_C,
        **{
            name: {
                "heat_kwh_el_per_k": band.heat_kwh_el_per_k,
                "episodes": band.episodes,
                "confidence": band.confidence,
            }
            for name, band in fit_heat_bands(series, res.loss_per_step).items()
        },
    }
    extra = dict(state.extra)
    extra[BOILER_THERMAL_KEY] = entry
    extra[BOILER_HEATUP_BANDS_KEY] = bands
    if extra != state.extra:
        coord.ems_learned = dataclasses.replace(state, extra=extra)


def learn_rc(coord: Any) -> bool:
    """Fit the room RC model and write ``thermal["rc"]``; ``True`` when written.

    Aligns the hourly indoor/airco series with the outdoor series by hour.
    Insufficient data or an ``a`` outside the accepted bounds leaves any
    existing entry untouched. ``b`` is the prior, not learned.
    """
    state = coord.ems_learned
    rows = IndoorBuffer.from_state(state.thermal.get("rc_obs")).hourly()
    if not rows:
        return False
    outdoor = dict(ObsBuffer.from_state(state.weather.get("obs")).hourly())
    fit = fit_rc(
        [r[1] for r in rows],
        [outdoor.get(r[0]) for r in rows],
        [r[2] for r in rows],
        1.0,
    )
    if fit is None or not (AIRCO_LEARNED_A_MIN <= fit.a <= AIRCO_LEARNED_A_MAX):
        return False
    rc = {"status": "learned", "a": fit.a, "b": AIRCO_THERMAL_B, "c": fit.c}
    coord.ems_learned = dataclasses.replace(state, thermal={**state.thermal, "rc": rc})
    return True


def teach_load_models(coord: Any, now: datetime, tz: tzinfo) -> None:
    """Refit the base and airco models once per new day; never raises."""
    # learned imports quality, which imports this module: import late
    from .learned import apply_cop_gate, persist_learned

    try:
        flex = flex_roles(resolve_device_roles(entry_options(coord)))
        thermal = coord.ems_learned.thermal
        today = now.astimezone(tz).date()
        records = learned_days(coord, before=today)
        current = [r for r in all_days(coord) if r.day == today]
        if not records:
            teach_boiler_power_levels(coord, records, tz, current)
            return
        newest = records[-1].day.isoformat()
        previous = thermal.get("base")
        if isinstance(previous, dict) and previous.get("last_day") == newest:
            teach_device_demand(coord, records, flex, newest, tz)
            teach_boiler_power_levels(coord, records, tz, current)
            teach_boiler_legionella_energy(coord, records, tz)
            teach_boiler_thermal(coord, records, tz)
            return
        obs = ObsBuffer.from_state(coord.ems_learned.weather.get("obs"))
        config = getattr(coord, "config", None)
        tolerate = getattr(config, "tolerate_role_gaps", False) is True
        days = load_days(records, obs, now, tz, flex, tolerate)
        updated = learn_load_models(days, flex, thermal)
        if updated != thermal:
            coord.ems_learned = dataclasses.replace(coord.ems_learned, thermal=updated)
        coord.ems_cop_samples = cop_samples(days)
        teach_device_demand(coord, records, flex, newest, tz)
        teach_boiler_power_levels(coord, records, tz, current)
        teach_boiler_legionella_energy(coord, records, tz)
        teach_boiler_thermal(coord, records, tz)
        apply_cop_gate(coord)
        if learn_rc(coord):
            persist_learned(coord)
    except Exception as err:
        _LOGGER.warning(
            "EMS load model update failed (%s: %s)", type(err).__name__, err
        )
