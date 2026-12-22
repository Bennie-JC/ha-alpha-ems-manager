"""Battery wear exposure counter (pure, no HA imports).

Wear cannot be learned from data, exposure can be measured: equivalent cycles,
C-rate (mean and p95), hours at a high and at a low SoC, and cell temperature
when a source exists. One closed quarter is recorded per call, into daily
buckets that are pruned to a fixed window. A quarter with a missing SoC or
power is counted as missing, never as zero exposure.

Sampling smooths peaks, so the C-rate statistics are labelled ``derived``.
The SoC bands here are exposure bands for the stress factor
(``ems.optimizer.wear_model``), not the inverter cutoff.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any

from .accounting import equivalent_cycles, throughput_from_soc_step

#: Hours at or above / at or below these SoC edges count as high / low dwell.
HIGH_SOC_PERCENT = 90.0
LOW_SOC_PERCENT = 20.0
#: Daily buckets kept (older ones are pruned on every record).
WINDOW_DAYS = 90
QUARTER_HOURS = 0.25
LABEL_DERIVED = "derived"
NOT_COMPUTED = "not computed"
REASON_NO_SOURCE = "no_source"
REASON_NO_DATA = "no_data"

_C_RATE_DIGITS = 4


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return float(value) if math.isfinite(value) else None


def _new_day() -> dict[str, Any]:
    return {
        "quarters": 0,
        "missing": 0,
        "step_quarters": 0,
        "throughput_kwh": 0.0,
        "high_soc_h": 0.0,
        "low_soc_h": 0.0,
        "c_rates": [],
        "temp_sum": 0.0,
        "temp_n": 0,
        # Capacity evidence (additive): measured battery energy and the absolute
        # SoC swing over the same step quarters.
        "energy_kwh": 0.0,
        "soc_step_pct": 0.0,
    }


#: ``source`` value of a day seeded from measured battery counters.
SOURCE_BACKFILL = "backfill"
#: A backfilled day above this many equivalent cycles is a counter artefact.
BACKFILL_MAX_DAY_CYCLES = 4.0
#: Step quarters credited per hour with measured data.
_QUARTERS_PER_HOUR = 4

#: Bucket fields an older stored day may lack; they restore as zero.
_OPTIONAL_DAY_FIELDS = ("energy_kwh", "soc_step_pct")


def percentile(values: list[float], fraction: float) -> float | None:
    """Nearest-rank percentile; ``None`` for an empty series."""
    if not values:
        return None
    ordered = sorted(values)
    rank = max(1, math.ceil(fraction * len(ordered)))
    return ordered[rank - 1]


def _day_before_oldest(days: dict[str, Any]) -> str | None:
    if not days:
        return None
    try:
        return (date.fromisoformat(min(days)) - timedelta(days=1)).isoformat()
    except ValueError:
        return None


@dataclass
class WearExposureState:
    """Daily exposure buckets and the previous SoC; round-trips as a section."""

    days: dict[str, dict[str, Any]] = field(default_factory=dict)
    last_soc_percent: float | None = None
    #: Lifetime counter: totals of days pruned from the window, folded once by
    #: date (``lifetime_last_folded_date`` is the newest folded day).
    lifetime_throughput_kwh: float = 0.0
    lifetime_days_observed: int = 0
    lifetime_last_folded_date: str | None = None
    #: Days dropped by the last restore (malformed); a plain counter, never persisted.
    dropped_on_restore: int = 0
    #: ISO date of the newest day the one-time measured backfill covered (None:
    #: the backfill has not run yet). Persisted, so it runs once.
    backfill_marker: str | None = None

    def record_quarter(
        self,
        day: str,
        soc_percent: float | None,
        battery_power_kw: float | None,
        capacity_kwh: float | None,
        temperature_c: float | None = None,
        measured_throughput_kwh: float | None = None,
    ) -> bool:
        """Add one closed quarter to ``day`` (``YYYY-MM-DD``); True when changed.

        ``battery_power_kw`` is a signed power, only its magnitude is used.
        Missing SoC, power or capacity counts the quarter as missing and adds
        no exposure; the SoC step chain restarts after it.

        ``measured_throughput_kwh`` (charge plus discharge of the quarter) replaces
        the net SoC step as the throughput increment when given; like the step it
        only counts once a previous SoC is known.
        """
        soc = _number(soc_percent)
        power = _number(battery_power_kw)
        capacity = _number(capacity_kwh)
        bucket = self.days.setdefault(day, _new_day())
        bucket["quarters"] += 1
        if soc is None or power is None or capacity is None or capacity <= 0:
            bucket["missing"] += 1
            self.last_soc_percent = None
            self._prune()
            return True
        if self.last_soc_percent is not None:
            bucket["step_quarters"] += 1
            bucket["energy_kwh"] += abs(power) * QUARTER_HOURS
            bucket["soc_step_pct"] += abs(soc - self.last_soc_percent)
            measured = _number(measured_throughput_kwh)
            bucket["throughput_kwh"] += (
                max(0.0, measured)
                if measured is not None
                else throughput_from_soc_step(
                    self.last_soc_percent / 100.0 * capacity, soc / 100.0 * capacity
                )
            )
        self.last_soc_percent = soc
        bucket["c_rates"].append(round(abs(power) / capacity, _C_RATE_DIGITS))
        if soc >= HIGH_SOC_PERCENT:
            bucket["high_soc_h"] += QUARTER_HOURS
        if soc <= LOW_SOC_PERCENT:
            bucket["low_soc_h"] += QUARTER_HOURS
        temp = _number(temperature_c)
        if temp is not None:
            bucket["temp_sum"] += temp
            bucket["temp_n"] += 1
        self._prune()
        return True

    def _prune(self) -> None:
        for old in sorted(self.days)[:-WINDOW_DAYS]:
            folded = self.lifetime_last_folded_date
            if folded is None or old > folded:
                self.lifetime_throughput_kwh += (
                    _number(self.days[old].get("throughput_kwh")) or 0.0
                )
                self.lifetime_days_observed += 1
                self.lifetime_last_folded_date = old
            del self.days[old]

    def lifetime(self) -> dict[str, Any]:
        """Published lifetime totals: the folded counter plus the window days."""
        window = sum(
            _number(d.get("throughput_kwh")) or 0.0 for d in self.days.values()
        )
        return {
            "lifetime_throughput_kwh": round(self.lifetime_throughput_kwh + window, 4),
            "lifetime_days_observed": self.lifetime_days_observed + len(self.days),
        }

    def summary(self, capacity_kwh: float | None) -> dict[str, Any]:
        """Exposure over the window; unknown parts say why they are unknown."""
        days = self.days.values()
        measured = sum(d["quarters"] - d["missing"] for d in days)
        missing = sum(d["missing"] for d in days)
        out: dict[str, Any] = {
            "window_days": WINDOW_DAYS,
            "days": len(self.days),
            "quarters_measured": measured,
            "quarters_missing": missing,
        }
        if measured == 0:
            out.update(
                status=NOT_COMPUTED,
                reason=REASON_NO_DATA,
                temperature_c=_temperature(days),
            )
            return out
        c_rates = [c for d in days for c in d["c_rates"]]
        cycles = equivalent_cycles(sum(d["throughput_kwh"] for d in days), capacity_kwh)
        out.update(
            status="computed",
            equivalent_cycles=None if cycles is None else round(cycles, 4),
            c_rate_mean=(
                round(sum(c_rates) / len(c_rates), _C_RATE_DIGITS) if c_rates else None
            ),
            c_rate_p95=percentile(c_rates, 0.95),
            c_rate_label=LABEL_DERIVED,
            high_soc_hours=round(sum(d["high_soc_h"] for d in days), 4),
            low_soc_hours=round(sum(d["low_soc_h"] for d in days), 4),
            high_soc_edge_percent=HIGH_SOC_PERCENT,
            low_soc_edge_percent=LOW_SOC_PERCENT,
            temperature_c=_temperature(days),
        )
        return out

    def to_dict(self) -> dict[str, Any]:
        """JSON-safe section."""
        return {
            "days": {
                k: dict(v, c_rates=list(v["c_rates"])) for k, v in self.days.items()
            },
            "last_soc_percent": self.last_soc_percent,
            "lifetime_throughput_kwh": self.lifetime_throughput_kwh,
            "lifetime_days_observed": self.lifetime_days_observed,
            "lifetime_last_folded_date": self.lifetime_last_folded_date,
            "backfill_marker": self.backfill_marker,
        }

    @classmethod
    def from_dict(cls, raw: Any) -> WearExposureState:
        """Restore a section; malformed days are dropped, never raised."""
        state = cls()
        if not isinstance(raw, dict):
            return state
        days = raw.get("days")
        for key, value in (days if isinstance(days, dict) else {}).items():
            bucket = _restore_day(value)
            if isinstance(key, str) and bucket is not None:
                state.days[key] = bucket
            else:
                state.dropped_on_restore += 1
        state.last_soc_percent = _number(raw.get("last_soc_percent"))
        marker = raw.get("backfill_marker")
        state.backfill_marker = marker if isinstance(marker, str) else None
        throughput = _number(raw.get("lifetime_throughput_kwh"))
        observed = raw.get("lifetime_days_observed")
        if (
            throughput is not None
            and throughput >= 0
            and isinstance(observed, int)
            and not isinstance(observed, bool)
            and observed >= 0
        ):
            state.lifetime_throughput_kwh = throughput
            state.lifetime_days_observed = observed
            folded = raw.get("lifetime_last_folded_date")
            state.lifetime_last_folded_date = (
                folded if isinstance(folded, str) else None
            )
        else:
            # Section from a release without the counter: the days present are
            # counted by the window sum, so mark the day before them as folded.
            state.lifetime_last_folded_date = _day_before_oldest(state.days)
        state._prune()
        return state


#: A day counts for the time-bound report with at least 75 % of its 96 quarters
#: carrying a measured SoC step.
TIME_BOUND_MIN_STEP_QUARTERS = 72
TIME_BOUND_MIN_DAYS = 30
DEFAULT_WARRANTY_YEARS = 10
EFC_DEFINITION = (
    "DC throughput (proxy from SoC steps) / (2 x nominal capacity), annualised"
    " over days with at least 72 measured quarters"
)


def _step_quarters(day: Any) -> float | None:
    """Step quarters of a day bucket, None when it is not a usable bucket."""
    if not isinstance(day, dict):
        return None
    return _number(day.get("step_quarters")) or 0


def _day_counts(day: Any) -> bool:
    """The one definition of a counted day (shared by the EFC and the breakdown)."""
    steps = _step_quarters(day)
    return steps is not None and steps >= TIME_BOUND_MIN_STEP_QUARTERS


def evidence_breakdown(days: dict[str, dict[str, Any]]) -> dict[str, int]:
    """Counts that explain ``days_of_data``; counts only, no dates or per-day keys.

    ``counted_days`` equals the day count of :func:`cycles_per_year_estimate`.
    ``no_step_data`` days have no measured SoC step at all, and
    ``below_min_step_quarters`` days have some but fewer than the minimum.
    Pure and total.
    """
    values = list(days.values()) if isinstance(days, dict) else []
    counted = sum(1 for d in values if _day_counts(d))
    none = sum(1 for d in values if _step_quarters(d) == 0)
    return {
        "window_days": len(values),
        "counted_days": counted,
        "below_min_step_quarters": len(values) - counted - none,
        "no_step_data": none,
        "min_step_quarters": TIME_BOUND_MIN_STEP_QUARTERS,
        "backfilled_days": sum(
            1
            for d in values
            if isinstance(d, dict) and d.get("source") == SOURCE_BACKFILL
        ),
    }


def _annualised_efc(
    days: dict[str, dict[str, Any]], capacity_kwh: float | None
) -> tuple[int, float | None]:
    """Counted days and equivalent cycles per year over them (None if unknown)."""
    counted = [d for d in days.values() if _day_counts(d)]
    n_days = len(counted)
    if not n_days:
        return 0, None
    cycles = equivalent_cycles(
        sum(_number(d.get("throughput_kwh")) or 0.0 for d in counted),
        _number(capacity_kwh),
    )
    return n_days, None if cycles is None else cycles * 365 / n_days


#: Days of observed use below which the prior fills the window.
CPY_PRIOR_DAYS = 14
#: Prior while data is short: one equivalent full cycle per day.
CPY_PRIOR_CYCLES_PER_DAY = 1.0


def cycles_per_year_estimate(
    days: dict[str, dict[str, Any]], capacity_kwh: float | None
) -> tuple[float | None, int]:
    """Equivalent full cycles per year, blended with a prior, and the days used.

    ``365 x (cycles + 1.0 x max(0, 14 - n)) / max(n, 14)`` over the ``n`` counted
    days: 365 with no data, observed cycles only from 14 days on. Same
    equivalent-cycle unit as :func:`usage_ratio` (throughput / (2 x capacity)).
    ``None`` for the estimate when days exist but the capacity is unusable.
    Pure and total.
    """
    n_days, rolling = _annualised_efc(days, capacity_kwh)
    if n_days and rolling is None:
        return None, n_days
    cycles = 0.0 if rolling is None else rolling * n_days / 365
    prior = CPY_PRIOR_CYCLES_PER_DAY * max(0, CPY_PRIOR_DAYS - n_days)
    return 365 * (cycles + prior) / max(n_days, CPY_PRIOR_DAYS), n_days


def _per_year_limit(
    warranty_cycles: float | None, warranty_years: float | None
) -> float | None:
    cycles_limit = _number(warranty_cycles)
    years = _number(warranty_years)
    if cycles_limit is not None and cycles_limit > 0 and years and years > 0:
        return cycles_limit / years
    return None


def usage_ratio(
    days: dict[str, dict[str, Any]],
    capacity_kwh: float | None,
    warranty_cycles: float | None,
    warranty_years: float = DEFAULT_WARRANTY_YEARS,
) -> float | None:
    """Expected cycles over the warranty years divided by the warranty cycles.

    Learned from the history window with the same equivalent-cycle definition
    as :func:`time_bound_report` (throughput / (2 x capacity), the same unit
    as the warranty cycle count). ``None`` below ``TIME_BOUND_MIN_DAYS`` counted
    days or with unusable capacity, cycles or years: the caller then uses the
    plain average. Pure and total.
    """
    n_days, rolling = _annualised_efc(days, capacity_kwh)
    cycles_limit = _number(warranty_cycles)
    years = _number(warranty_years)
    if (
        n_days < TIME_BOUND_MIN_DAYS
        or rolling is None
        or cycles_limit is None
        or cycles_limit <= 0
        or years is None
        or years <= 0
    ):
        return None
    return rolling * years / cycles_limit


def _expected_life(
    n_days: int,
    rolling: float | None,
    life_cycles: float | None,
    warranty_years: float | None,
) -> dict[str, Any]:
    years = _number(warranty_years)
    cycles = _number(life_cycles)
    time_years = years if years is not None and years > 0 else None
    cycles = cycles if cycles is not None and cycles > 0 else None
    out: dict[str, Any] = {
        "expected_life_years": None,
        "expected_life_binding_limit": None,
        "expected_life_status": "ok",
    }
    if time_years is None and cycles is None:
        out["expected_life_status"] = "no_limit"
        return out
    if n_days < TIME_BOUND_MIN_DAYS or rolling is None:
        out["expected_life_status"] = "insufficient_data"
        return out
    candidates = []
    if time_years is not None:
        candidates.append((time_years, "time"))
    if cycles is not None and rolling > 0:
        candidates.append((cycles / rolling, "throughput"))
    if not candidates:
        out["expected_life_status"] = "no_limit"
        return out
    value, limit = min(candidates, key=lambda c: c[0])
    out["expected_life_years"] = round(value, 2)
    out["expected_life_binding_limit"] = limit
    return out


def time_bound_report(
    days: dict[str, dict[str, Any]],
    capacity_kwh: float | None,
    warranty_cycles: float | None,
    warranty_years: float = DEFAULT_WARRANTY_YEARS,
    *,
    expected_life_cycles: float | None = None,
    lifetime: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Annualised equivalent cycles against the time-bound warranty limit.

    Also carries the lifetime totals (``lifetime``, from
    :meth:`WearExposureState.lifetime`) and the expected life in years: the
    smaller of the warranty years (``time``) and ``expected_life_cycles`` over
    the rolling cycles per year (``throughput``). Display only: nothing here
    feeds the wear value. Total, never raises.
    """
    n_days, rolling = _annualised_efc(days, capacity_kwh)
    limit = _per_year_limit(warranty_cycles, warranty_years)
    ratio = None if rolling is None or limit is None else rolling / limit
    life = _expected_life(n_days, rolling, expected_life_cycles, warranty_years)
    lifetime = lifetime if isinstance(lifetime, dict) else {}
    return {
        "lifetime_throughput_kwh": lifetime.get("lifetime_throughput_kwh"),
        "lifetime_days_observed": lifetime.get("lifetime_days_observed"),
        **life,
        "efc_per_year_rolling": None if rolling is None else round(rolling, 2),
        "efc_definition": EFC_DEFINITION,
        "time_bound_efc_per_year": None if limit is None else round(limit, 2),
        "ratio": None if ratio is None else round(ratio, 4),
        "days_of_data": n_days,
        "below_time_bound": bool(
            n_days >= TIME_BOUND_MIN_DAYS
            and rolling is not None
            and limit is not None
            and rolling < limit
        ),
    }


def calendar_ageing_report(
    days: dict[str, dict[str, Any]],
    capacity_kwh: float | None,
    warranty_cycles: float | None,
    warranty_years: float | None,
    net_investment_eur: float | None,
    residual_percent: float | None,
    calendar_share: float | None,
) -> dict[str, Any]:
    """Calendar ageing per day and the expected remaining life.

    ``expected_remaining_years`` is the smaller of the warranty years (time
    limit) and the warranty cycles over the observed annualised cycles
    (throughput limit); ``binding_limit`` names which one. Both are ``None``
    below ``TIME_BOUND_MIN_DAYS`` counted days (same day filter as
    :func:`_annualised_efc`). ``calendar_eur_per_day`` is a calendar constant
    and does not depend on the day filter. Display only: it never feeds the
    wear value. Total, never raises.
    """
    n_days, rolling = _annualised_efc(days, capacity_kwh)
    years = _number(warranty_years)
    years = years if years is not None and years > 0 else None
    cycles_limit = _number(warranty_cycles)
    net = _number(net_investment_eur)
    residual = _number(residual_percent)
    share = _number(calendar_share)
    per_day = None
    if (
        years is not None
        and net is not None
        and net > 0
        and residual is not None
        and 0 <= residual <= 100
        and share is not None
        and 0 <= share <= 1
    ):
        per_day = net * (1 - residual / 100) * share / (years * 365)
    remaining = binding = None
    if n_days >= TIME_BOUND_MIN_DAYS and years is not None:
        remaining, binding = years, "time"
        if rolling is not None and rolling > 0 and cycles_limit and cycles_limit > 0:
            throughput_years = cycles_limit / rolling
            if throughput_years < years:
                remaining, binding = throughput_years, "throughput"
    return {
        "expected_remaining_years": None if remaining is None else round(remaining, 2),
        "binding_limit": binding,
        "calendar_eur_per_day": None if per_day is None else round(per_day, 4),
        "days_of_data": n_days,
    }


def backfill_days(
    state: WearExposureState,
    daily: dict[str, tuple[float, int]],
    capacity_kwh: float | None,
) -> int:
    """Seed measured days into ``state``; returns the number of days written.

    ``daily`` maps ``YYYY-MM-DD`` to ``(throughput_kwh, hours_with_data)``.
    Days already present or not later than ``lifetime_last_folded_date`` are
    never touched, so learned days survive and folded days are not folded twice.
    Backfilled days carry no SoC step evidence (``energy_kwh`` and
    ``soc_step_pct`` stay 0.0). A day above ``BACKFILL_MAX_DAY_CYCLES`` is
    skipped. ``backfill_marker`` becomes the newest day of ``daily`` that
    passed the clamps, or stays as it was when there is none.
    """
    capacity = _number(capacity_kwh)
    written = 0
    newest: str | None = None
    for day, (throughput, hours) in sorted(daily.items()):
        kwh = _number(throughput)
        if kwh is None or kwh < 0 or not isinstance(hours, int) or hours <= 0:
            continue
        if (
            capacity is not None
            and capacity > 0
            and kwh / (2 * capacity) > (BACKFILL_MAX_DAY_CYCLES)
        ):
            continue
        newest = day
        folded = state.lifetime_last_folded_date
        if day in state.days or (folded is not None and day <= folded):
            continue
        bucket = _new_day()
        bucket["quarters"] = bucket["step_quarters"] = (
            min(hours, 24) * _QUARTERS_PER_HOUR
        )
        bucket["throughput_kwh"] = float(kwh)
        bucket["source"] = SOURCE_BACKFILL
        state.days[day] = bucket
        written += 1
    if newest is not None:
        state.backfill_marker = newest
    state._prune()
    return written


def _restore_day(value: Any) -> dict[str, Any] | None:
    if not isinstance(value, dict):
        return None
    bucket = _new_day()
    for name, default in bucket.items():
        if name == "c_rates":
            rates = value.get(name)
            parsed = [_number(x) for x in rates] if isinstance(rates, list) else []
            bucket[name] = [r for r in parsed if r is not None]
            continue
        got = _number(value.get(name))
        if got is None:
            if name in _OPTIONAL_DAY_FIELDS and name not in value:
                continue
            return None
        bucket[name] = type(default)(got)
    if value.get("source") == SOURCE_BACKFILL:
        bucket["source"] = SOURCE_BACKFILL
    return bucket


def _temperature(days: Any) -> dict[str, Any]:
    n = sum(d["temp_n"] for d in days)
    if n == 0:
        return {"status": NOT_COMPUTED, "reason": REASON_NO_SOURCE}
    mean = sum(d["temp_sum"] for d in days) / n
    return {"status": "computed", "mean": round(mean, 2), "samples": n}
