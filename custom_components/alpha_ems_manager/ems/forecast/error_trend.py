"""Rolling forecast-error trend per quantity and forecaster (pure Python).

Every completed forecast/actual comparison is handed in as the result of
``score.score()`` (nothing is recomputed here). Scores are aggregated per day
and per ISO week so the improvement over 24 h, 7 d, 30 d and the weekly trend
can be shown. The state is JSON-safe and bounded: at most ``MAX_WEEKS`` weeks
and ``MAX_DAYS`` days per (quantity, forecaster), at most ``MAX_FORECASTERS``
forecasters per quantity.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta, tzinfo
from typing import Any

from .score import ForecastScore
from .types import ForecastSeries

QUANTITIES = ("load", "pv", "cop")
MAX_WEEKS = 12
MAX_DAYS = 35
MAX_FORECASTERS = 8
#: Basis tag of a stored day that carries no tag (recorded before tags existed).
LEGACY_BASIS = "legacy"

LOAD_CHAMPION_ID = "load_champion"
LOAD_CHALLENGER_ID = "load_challenger"
# Observation-only split of the champion by learner maturity; nothing steers on it.
LOAD_CHAMPION_MATURE_ID = "load_champion_mature"
LOAD_CHAMPION_IMMATURE_ID = "load_champion_immature"
PV_CORRECTION_ID = "pv_correction"

# Bucket layout: [samples, sum of abs error, bias_pct * samples, samples with
# bias, sum of actual kWh, samples that carried an actual]. A stored 4-slot
# bucket loads with the last two at zero (no WAPE for it).
_N, _ABS, _BIAS, _BN, _ACT, _AN = range(6)
_SLOTS = 6


def _finite(value: Any) -> float | None:
    try:
        v = float(value)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) else None


def _week_key(day: date) -> str:
    iso = day.isocalendar()
    return f"{iso.year:04d}-W{iso.week:02d}"


def _week_start(key: str) -> date:
    year, week = key.split("-W")
    return date.fromisocalendar(int(year), int(week), 1)


def _merge(target: list[float], other: list[float]) -> None:
    for i in range(_SLOTS):
        target[i] += other[i]


def _view(bucket: list[float]) -> dict[str, Any] | None:
    n = int(bucket[_N])
    if n <= 0:
        return None
    full = int(bucket[_AN]) == n and bucket[_ACT] > 0
    return {
        "mae": bucket[_ABS] / n,
        "bias_pct": bucket[_BIAS] / bucket[_BN] if bucket[_BN] > 0 else None,
        "n": n,
        # WAPE only when every sample of the bucket carried an actual.
        "wape_pct": 100.0 * bucket[_ABS] / bucket[_ACT] if full else None,
    }


def _clean_bucket(raw: Any) -> list[float] | None:
    if not isinstance(raw, list) or len(raw) not in (4, _SLOTS):
        return None
    vals = [_finite(v) for v in raw]
    if any(v is None for v in vals) or vals[_N] <= 0 or vals[_ABS] < 0:  # type: ignore[operator]
        return None
    out = [float(v) for v in vals]  # type: ignore[arg-type]
    if len(out) == 4:
        return [*out, 0.0, 0.0]
    if out[_ACT] < 0 or out[_AN] < 0 or out[_AN] > out[_N]:
        return None
    return out


class ErrorTrend:
    """Bounded day/week error aggregates per quantity and forecaster id."""

    def __init__(self) -> None:
        # quantity -> forecaster -> {"days": {iso: bucket}, "weeks": {key: bucket}}
        self._data: dict[str, dict[str, dict[str, dict[str, list[float]]]]] = {}
        self._active: dict[str, str] = {}
        # quantity -> forecaster -> iso day -> basis tag (tagged days only)
        self._basis: dict[str, dict[str, dict[str, str]]] = {}

    def set_active(self, quantity: str, forecaster_id: str) -> None:
        """Remember which forecaster is in charge of ``quantity``."""
        if quantity in QUANTITIES and forecaster_id:
            self._active[quantity] = str(forecaster_id)

    def record(
        self,
        quantity: str,
        forecaster_id: str,
        day: date,
        score: ForecastScore,
        basis: str | None = None,
    ) -> bool:
        """Add one scored day; return False when it was ignored (bad input).

        ``basis`` tags the day (a day without one reads back as ``legacy``).
        """
        if quantity not in QUANTITIES or not forecaster_id:
            return False
        mae = _finite(score.mae_kwh)
        n = int(score.n)
        if mae is None or mae < 0 or n <= 0:
            return False
        bias = _finite(score.bias_pct)
        row = [float(n), mae * n, (bias * n) if bias is not None else 0.0]
        row.append(float(n) if bias is not None else 0.0)
        actual = _finite(score.actual_kwh)
        if actual is not None and actual >= 0:
            row += [actual, float(n)]
        else:
            row += [0.0, 0.0]
        forecasters = self._data.setdefault(quantity, {})
        if forecaster_id not in forecasters and len(forecasters) >= MAX_FORECASTERS:
            return False
        entry = forecasters.setdefault(forecaster_id, {"days": {}, "weeks": {}})
        _merge(entry["days"].setdefault(day.isoformat(), [0.0] * _SLOTS), row)
        _merge(entry["weeks"].setdefault(_week_key(day), [0.0] * _SLOTS), row)
        tags = self._basis.setdefault(quantity, {}).setdefault(forecaster_id, {})
        if basis:
            tags[day.isoformat()] = str(basis)
        else:
            tags.pop(day.isoformat(), None)
        self._prune(entry, tags)
        return True

    @staticmethod
    def _prune(
        entry: dict[str, dict[str, list[float]]], tags: dict[str, str] | None = None
    ) -> None:
        for name, limit in (("days", MAX_DAYS), ("weeks", MAX_WEEKS)):
            items = entry[name]
            for key in sorted(items)[:-limit]:
                del items[key]
        if tags is not None:
            for key in [k for k in tags if k not in entry["days"]]:
                del tags[key]

    def day_bias(self, quantity: str, forecaster_id: str, day: date) -> float | None:
        """Signed bias in percent of one recorded day (forecast - actual), or None."""
        entry = self._data.get(quantity, {}).get(forecaster_id)
        bucket = entry["days"].get(day.isoformat()) if entry else None
        view = _view(bucket) if bucket else None
        return None if view is None else view["bias_pct"]

    def day_biases(
        self, quantity: str, forecaster_id: str
    ) -> list[tuple[date, int, float]]:
        """Read-only ``(day, samples, bias_pct)`` per recorded day, oldest first.

        Days without a bias figure are left out. Nothing is stored or changed.
        """
        entry = self._data.get(quantity, {}).get(forecaster_id)
        out: list[tuple[date, int, float]] = []
        for key in sorted(entry["days"]) if entry else ():
            view = _view(entry["days"][key])
            if view is not None and view["bias_pct"] is not None:
                out.append((date.fromisoformat(key), view["n"], view["bias_pct"]))
        return out

    def day_actuals(
        self, quantity: str, forecaster_id: str
    ) -> list[tuple[date, int, float, int]]:
        """Read-only ``(day, n, actual_kwh, actual_n)`` per day, oldest first.

        ``actual_samples`` is 0 for a day stored before the sum was kept.
        """
        entry = self._data.get(quantity, {}).get(forecaster_id)
        return (
            [
                (date.fromisoformat(k), int(b[_N]), b[_ACT], int(b[_AN]))
                for k, b in sorted(entry["days"].items())
            ]
            if entry
            else []
        )

    def day_errors(
        self, quantity: str, forecaster_id: str
    ) -> list[tuple[date, int, float, float | None, float, int]]:
        """Read-only ``(day, n, abs_error_sum, bias_pct, actual_kwh, actual_n)``.

        Oldest first, one tuple per stored day; ``bias_pct`` is None without a
        bias figure and ``actual_n`` is 0 for a day stored before the sum was
        kept. Nothing is stored or changed.
        """
        entry = self._data.get(quantity, {}).get(forecaster_id)
        out: list[tuple[date, int, float, float | None, float, int]] = []
        for key in sorted(entry["days"]) if entry else ():
            b = entry["days"][key]
            if b[_N] <= 0:
                continue
            bias = b[_BIAS] / b[_BN] if b[_BN] > 0 else None
            out.append(
                (
                    date.fromisoformat(key),
                    int(b[_N]),
                    b[_ABS],
                    bias,
                    b[_ACT],
                    int(b[_AN]),
                )
            )
        return out

    def summary(self, now: date | datetime) -> dict[str, Any]:
        """Per quantity and forecaster: 24 h, 7 d, 30 d and weekly values.

        Windows are whole days ending at ``now``'s date: ``7d`` covers the 7
        days up to and including today, ``24h`` the latest recorded day of
        the last two (a day is recorded after it closed).
        """
        today = now.date() if isinstance(now, datetime) else now
        out: dict[str, Any] = {"active": dict(self._active), "quantities": {}}
        for quantity, forecasters in self._data.items():
            per: dict[str, Any] = {}
            for fid, entry in forecasters.items():
                days = {date.fromisoformat(k): v for k, v in entry["days"].items()}
                tags = self._basis.get(quantity, {}).get(fid, {})
                tag_of = {d: tags.get(d.isoformat(), LEGACY_BASIS) for d in days}
                current = tag_of[max(tag_of)] if tag_of else LEGACY_BASIS
                other = {d for d, t in tag_of.items() if t != current}
                own = {d: v for d, v in days.items() if d not in other}
                recent = [d for d in own if today - timedelta(days=1) <= d <= today]
                last = {max(recent): own[max(recent)]} if recent else {}
                per[fid] = {
                    "24h": self._window(last, excluded=self._excluded(other, today, 1)),
                    "7d": self._window(
                        own, today, 7, excluded=self._excluded(other, today, 7)
                    ),
                    "30d": self._window(
                        own, today, 30, excluded=self._excluded(other, today, 30)
                    ),
                    "weekly": [
                        {"week": key, **(_view(entry["weeks"][key]) or {})}
                        for key in sorted(entry["weeks"])
                        if _view(entry["weeks"][key])
                    ],
                }
            per_sorted = dict(sorted(per.items()))
            if per_sorted:
                out["quantities"][quantity] = per_sorted
        return out

    @staticmethod
    def _excluded(other: set[date], today: date, span: int) -> int:
        """Days of another basis inside the window (``24h`` uses the last two days)."""
        return sum(
            1 for d in other if today - timedelta(days=span + (span == 1)) < d <= today
        )

    @staticmethod
    def _window(
        days: Mapping[date, list[float]],
        today: date | None = None,
        span: int = 0,
        excluded: int = 0,
    ) -> dict[str, Any] | None:
        total = [0.0] * _SLOTS
        used: list[date] = []
        for day, bucket in days.items():
            if today is None or today - timedelta(days=span) < day <= today:
                _merge(total, bucket)
                used.append(day)
        view = _view(total)
        if view is None:
            return None
        # ``days`` counts the stored days behind the window; ``span_days`` is
        # the calendar span from the first to the last of them (gaps count).
        view["days"] = len(used)
        view["span_days"] = (max(used) - min(used)).days + 1
        # Days of another basis than the current one are left out of the window.
        view["days_excluded_other_basis"] = excluded
        return view

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "v": 1,
            "active": dict(self._active),
            "data": {
                q: {
                    f: {
                        "days": {k: list(v) for k, v in e["days"].items()},
                        "weeks": {k: list(v) for k, v in e["weeks"].items()},
                    }
                    for f, e in fs.items()
                }
                for q, fs in self._data.items()
            },
        }
        # Optional additive key: a reader that does not know it ignores it.
        basis = {
            q: {f: dict(t) for f, t in fs.items() if t} for q, fs in self._basis.items()
        }
        basis = {q: fs for q, fs in basis.items() if fs}
        if basis:
            out["basis"] = basis
        return out

    @classmethod
    def from_dict(cls, raw: Any) -> ErrorTrend:
        """Rebuild from a stored payload; a corrupt one gives an empty trend."""
        trend = cls()
        try:
            trend._load(raw)
        except Exception:
            return cls()
        return trend

    def _load(self, raw: Any) -> None:
        if not isinstance(raw, Mapping) or raw.get("v") != 1:
            return
        active = raw.get("active")
        for q, f in active.items() if isinstance(active, Mapping) else ():
            if isinstance(f, str):
                self.set_active(str(q), f)
        data = raw.get("data")
        for q, fs in data.items() if isinstance(data, Mapping) else ():
            if q not in QUANTITIES or not isinstance(fs, Mapping):
                continue
            for fid, e in list(fs.items())[:MAX_FORECASTERS]:
                if not isinstance(e, Mapping):
                    continue
                entry: dict[str, dict[str, list[float]]] = {"days": {}, "weeks": {}}
                for name, parse in (
                    ("days", date.fromisoformat),
                    ("weeks", _week_start),
                ):
                    items = e.get(name)
                    for key, bucket in (
                        items.items() if isinstance(items, Mapping) else ()
                    ):
                        parse(key)  # raises on a malformed key: whole payload resets
                        clean = _clean_bucket(bucket)
                        if clean is None:
                            raise ValueError("malformed bucket")
                        entry[name][key] = clean
                self._prune(entry)
                self._data.setdefault(q, {})[str(fid)] = entry
        self._load_basis(raw.get("basis"))

    def _load_basis(self, raw: Any) -> None:
        """Read the optional day tags; anything malformed drops the tags only."""
        try:
            parsed: dict[str, dict[str, dict[str, str]]] = {}
            for q, fs in raw.items() if isinstance(raw, Mapping) else ():
                for fid, tags in fs.items():
                    entry = self._data.get(q, {}).get(str(fid))
                    if entry is None:
                        continue
                    for key, tag in tags.items():
                        date.fromisoformat(key)
                        if not isinstance(tag, str) or not tag:
                            raise ValueError("malformed basis tag")
                        if key in entry["days"]:
                            parsed.setdefault(q, {}).setdefault(str(fid), {})[key] = tag
        except Exception:
            return
        self._basis = parsed


# --- bounded bias correction (load and PV) ---------------------------------

BIAS_QUANTITIES = ("load", "pv")
#: A day is eligible when its forecast component is the largest of the three
#: and at least this share of the summed absolute components.
BIAS_MIN_FORECAST_SHARE = 0.4
#: Eligible days with a scored bias needed before any correction is applied.
BIAS_MIN_EVIDENCE_DAYS = 5
#: Largest change of the factor per day.
BIAS_MAX_STEP = 0.01
#: The factor stays within 1 +/- this bound.
BIAS_MAX_DEVIATION = 0.15
#: No move while the target is closer to the factor than this (hysteresis).
BIAS_DEADBAND = 0.01
#: Consecutive days with the opposite direction needed to reverse.
BIAS_REVERSE_DAYS = 2
#: The correction lapses this many days after the last evidence day.
BIAS_TTL_DAYS = 14

BIAS_SOURCE = "bias_correction"
BIAS_INSUFFICIENT = "insufficient_evidence"


def forecast_day_eligible(regret: Any) -> bool:
    """Whether the forecast component dominates the day (the P-1156 split)."""
    if not isinstance(regret, Mapping) or regret.get("split") != "computed":
        return False
    comps = regret.get("components")
    if not isinstance(comps, Mapping):
        return False
    values: dict[str, float] = {}
    for name in ("execution", "forecast", "model_threshold"):
        cell = comps.get(name)
        v = _finite(cell.get("value")) if isinstance(cell, Mapping) else None
        if v is None:
            return False
        values[name] = abs(v)
    total = sum(values.values())
    mine = values["forecast"]
    if total <= 0 or mine < max(values.values()):
        return False
    if mine == values["execution"] or mine == values["model_threshold"]:
        return False  # a tie is not dominance
    return mine / total >= BIAS_MIN_FORECAST_SHARE


#: Evidence days kept for the passive flex-route collector (most recent).
BIAS_EVIDENCE_RETENTION = 30


def _forecast_share(regret: Any) -> float | None:
    """Share of the forecast component in the summed components, or None."""
    comps = regret.get("components") if isinstance(regret, Mapping) else None
    if not isinstance(comps, Mapping):
        return None
    values = []
    for name in ("execution", "forecast", "model_threshold"):
        cell = comps.get(name)
        v = _finite(cell.get("value")) if isinstance(cell, Mapping) else None
        if v is None:
            return None
        values.append(abs(v))
    total = sum(values)
    return round(values[1] / total, 4) if total > 0 else None


def collect_flex_evidence(regret: Any, day_bias: float | None) -> dict[str, Any]:
    """One evidence row of a closed day on the flex route (pure, never applied).

    ``day_bias`` is the champion-trend bias of the day (base series, in percent,
    forecast - actual). A day without a computed regret split, without a bias
    figure or with a non-dominant forecast component is not eligible.
    """
    share = _forecast_share(regret)
    bias = _finite(day_bias)
    reason: str | None = None
    if not isinstance(regret, Mapping):
        reason = "no_regret_record"
    elif regret.get("split") == "unavailable":
        reason = "regret_unavailable"  # attribution itself failed
    elif regret.get("split") != "computed":
        reason = "split_not_computed"
    elif not forecast_day_eligible(regret):
        reason = "forecast_not_dominant"
    elif bias is None:
        reason = "no_bias_figure"
    return {
        "eligible": reason is None,
        "forecast_share": share,
        "bias_pct": None if bias is None else round(bias, 3),
        **({"reason": reason} if reason else {}),
    }


@dataclass(frozen=True)
class BiasCorrection:
    """The correction of one quantity (pure, JSON-safe)."""

    factor: float = 1.0
    last_day: str | None = None  # last day handled (idempotence)
    evidence_days: int = 0
    evidence_day: str | None = None  # last eligible day with a scored bias
    direction: int = 0  # direction of the last move
    pending_direction: int = 0
    pending_days: int = 0

    def step_day(self, day: date, eligible: bool, bias_pct: float | None):
        """The state after one closed day; unchanged for a day already handled."""
        if self.last_day is not None and day.isoformat() <= self.last_day:
            return self
        base = replace(self, last_day=day.isoformat())
        bias = _finite(bias_pct)
        if not eligible or bias is None or bias <= -100.0:
            return base
        evidence = base.evidence_days + 1
        base = replace(base, evidence_days=evidence, evidence_day=day.isoformat())
        if evidence < BIAS_MIN_EVIDENCE_DAYS:
            return base
        target = min(
            max(1.0 / (1.0 + bias / 100.0), 1.0 - BIAS_MAX_DEVIATION),
            1.0 + BIAS_MAX_DEVIATION,
        )
        gap = target - base.factor
        if abs(gap) < BIAS_DEADBAND:
            return replace(base, pending_direction=0, pending_days=0)
        sign = 1 if gap > 0 else -1
        if base.direction not in (0, sign):
            consecutive = (
                base.pending_direction == sign
                and self.last_day is not None
                and date.fromisoformat(self.last_day) == day - timedelta(days=1)
            )
            days = base.pending_days + 1 if consecutive else 1
            if days < BIAS_REVERSE_DAYS:
                return replace(base, pending_direction=sign, pending_days=days)
        step = sign * min(BIAS_MAX_STEP, abs(gap))
        factor = min(
            max(base.factor + step, 1.0 - BIAS_MAX_DEVIATION),
            1.0 + BIAS_MAX_DEVIATION,
        )
        return replace(
            base,
            factor=round(factor, 6),
            direction=sign,
            pending_direction=0,
            pending_days=0,
        )

    def effective(
        self, today: date, *, flex_basis: bool = False
    ) -> tuple[float, str, str]:
        """``(factor, source, reason)`` that applies on ``today``.

        ``flex_basis`` (diagnostics only) says a classified flex role keeps the
        load route trend-only, so evidence cannot accumulate; the below-minimum
        reason is then reported as ``not_applied_by_design``.
        """
        if self.evidence_days < BIAS_MIN_EVIDENCE_DAYS or self.evidence_day is None:
            if flex_basis:
                return 1.0, BIAS_INSUFFICIENT, "not_applied_by_design"
            return 1.0, BIAS_INSUFFICIENT, "below_minimum_evidence"
        age = (today - date.fromisoformat(self.evidence_day)).days
        if age > BIAS_TTL_DAYS:
            return 1.0, BIAS_INSUFFICIENT, "expired"
        if self.factor == 1.0:
            return 1.0, BIAS_INSUFFICIENT, "no_correction_needed"
        return self.factor, BIAS_SOURCE, ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "factor": self.factor,
            "last_day": self.last_day,
            "evidence_days": self.evidence_days,
            "evidence_day": self.evidence_day,
            "direction": self.direction,
            "pending_direction": self.pending_direction,
            "pending_days": self.pending_days,
        }

    @classmethod
    def from_dict(cls, raw: Any) -> BiasCorrection:
        """Rebuild from a stored payload; a corrupt one gives the neutral state."""
        try:
            factor = _finite(raw["factor"])
            if factor is None:
                return cls()
            days: list[str | None] = []
            for key in ("last_day", "evidence_day"):
                text = raw.get(key)
                if text is not None:
                    date.fromisoformat(text)
                days.append(text)
            sign = lambda k: max(-1, min(1, int(raw.get(k, 0))))  # noqa: E731
            return cls(
                factor=min(
                    max(factor, 1.0 - BIAS_MAX_DEVIATION), 1.0 + BIAS_MAX_DEVIATION
                ),
                last_day=days[0],
                evidence_days=max(0, int(raw.get("evidence_days", 0))),
                evidence_day=days[1],
                direction=sign("direction"),
                pending_direction=sign("pending_direction"),
                pending_days=max(0, int(raw.get("pending_days", 0))),
            )
        except Exception:
            return cls()


class BiasCorrectionState:
    """The corrections of load and PV (the ``bias_correction`` runtime section)."""

    def __init__(self) -> None:
        self.items: dict[str, BiasCorrection] = {
            q: BiasCorrection() for q in BIAS_QUANTITIES
        }

    def step_day(
        self, quantity: str, day: date, eligible: bool, bias_pct: float | None
    ) -> bool:
        """Advance one quantity; return whether the state changed."""
        old = self.items[quantity]
        new = old.step_day(day, eligible, bias_pct)
        self.items[quantity] = new
        return new != old

    def reset(self, quantity: str) -> list[str]:
        """Clear one quantity or ``all``; return the quantities cleared."""
        chosen = BIAS_QUANTITIES if quantity == "all" else (quantity,)
        for q in chosen:
            if q not in self.items:
                raise ValueError(quantity)
            self.items[q] = BiasCorrection()
        return list(chosen)

    def effective(self, quantity: str, today: date) -> tuple[float, str, str]:
        return self.items[quantity].effective(today)

    def diagnostics(self, today: date, *, flex_load: bool = False) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for q, item in self.items.items():
            factor, source, reason = item.effective(
                today, flex_basis=flex_load and q == "load"
            )
            out[q] = {
                "applied_factor": factor,
                "source": source,
                "reason": reason,
                "stored_factor": item.factor,
                "evidence_days": item.evidence_days,
                "evidence_day": item.evidence_day,
            }
            if reason == "not_applied_by_design":
                out[q]["evidence_block"] = "bias_evidence"
                out[q]["note"] = FLEX_BASIS_NOTE
        return out

    def to_dict(self) -> dict[str, Any]:
        return {"v": 1, **{q: i.to_dict() for q, i in self.items.items()}}

    @classmethod
    def from_dict(cls, raw: Any) -> BiasCorrectionState:
        state = cls()
        if isinstance(raw, Mapping):
            for q in BIAS_QUANTITIES:
                if q in raw:
                    state.items[q] = BiasCorrection.from_dict(raw[q])
        return state


#: Diagnostics text for the flex route (the correction is not applied there).
FLEX_BASIS_NOTE = (
    "Not applied by design (flex route): the load bias correction stays off here. "
    "Evidence is collected passively in the bias_evidence block for a later shadow "
    "phase. bias_pct = 100 x (forecast - actual) / actual: positive means "
    "over-forecast."
)


def apply_bias_factor(series: ForecastSeries, factor: float) -> ForecastSeries:
    """The series with every percentile scaled by ``factor`` (1.0: unchanged)."""
    f = _finite(factor)
    if f is None or f == 1.0 or f <= 0:
        return series
    return replace(
        series,
        p10=tuple(v * f for v in series.p10),
        p50=tuple(v * f for v in series.p50),
        p90=tuple(v * f for v in series.p90),
    )


#: Intraday correction bands (local hours, start inclusive, end exclusive).
INTRADAY_BANDS: tuple[tuple[int, int], ...] = ((6, 12), (12, 18), (18, 24))
#: The intraday factor stays within 1 +/- this bound.
INTRADAY_MAX_DEVIATION = 0.15
#: A finished band with fewer realised quarters than this gives factor 1.
INTRADAY_MIN_EVIDENCE_QUARTERS = 8
#: Shrink weight is ``n / (n + INTRADAY_SHRINK_QUARTERS)``.
INTRADAY_SHRINK_QUARTERS = 16


def _band_of(local: datetime) -> int:
    """Index of the band holding the local time; -1 before the first band."""
    for index, (lo, hi) in enumerate(INTRADAY_BANDS):
        if lo <= local.hour < hi:
            return index
    return -1


def intraday_factors(
    quarters: Mapping[datetime, tuple[float, float]],
    day: date,
    now: datetime,
    tz: tzinfo,
) -> dict[int, float]:
    """Factor per finished band of ``day`` from the realised ``(actual, forecast)``.

    ``quarters`` maps a quarter start (aware) to the realised and the forecast
    kWh. Only finished bands with enough finite quarters get a factor; it is the
    actual/forecast ratio shrunk towards 1 and bounded by ``INTRADAY_MAX_DEVIATION``.
    """
    now_local = now.astimezone(tz)
    if now_local.date() != day:
        return {}
    current = _band_of(now_local)
    sums: dict[int, list[float]] = {}
    for start, pair in quarters.items():
        local = start.astimezone(tz)
        band = _band_of(local)
        if local.date() != day or band < 0 or band >= current:
            continue
        actual, forecast = _finite(pair[0]), _finite(pair[1])
        if actual is None or forecast is None or actual < 0 or forecast <= 0:
            continue
        bucket = sums.setdefault(band, [0.0, 0.0, 0.0])
        bucket[0] += actual
        bucket[1] += forecast
        bucket[2] += 1
    out: dict[int, float] = {}
    for band, (actual, forecast, n) in sums.items():
        if n < INTRADAY_MIN_EVIDENCE_QUARTERS:
            continue
        weight = n / (n + INTRADAY_SHRINK_QUARTERS)
        factor = 1.0 + weight * (actual / forecast - 1.0)
        out[band] = min(
            max(factor, 1.0 - INTRADAY_MAX_DEVIATION), 1.0 + INTRADAY_MAX_DEVIATION
        )
    return out


def apply_intraday_factors(
    series: ForecastSeries,
    quarters: Mapping[datetime, tuple[float, float]],
    day: date,
    now: datetime,
    tz: tzinfo,
) -> ForecastSeries:
    """Scale the quarters of today's later bands by the latest finished band's factor.

    A quarter in band ``b`` uses the factor of the nearest finished band before
    ``b``, so the band itself, earlier bands, a band still running as a source
    and other days never feed or receive a factor.
    """
    factors = intraday_factors(quarters, day, now, tz)
    if not factors:
        return series
    step = timedelta(minutes=series.step_minutes)
    scale: list[float] = []
    for i in range(len(series.p50)):
        local = (series.start + i * step).astimezone(tz)
        band = _band_of(local)
        f = 1.0
        if local.date() == day:
            earlier = [b for b in factors if b < band]
            if earlier:
                f = factors[max(earlier)]
        scale.append(f)
    if all(f == 1.0 for f in scale):
        return series
    return replace(
        series,
        p10=tuple(v * f for v, f in zip(series.p10, scale, strict=True)),
        p50=tuple(v * f for v, f in zip(series.p50, scale, strict=True)),
        p90=tuple(v * f for v, f in zip(series.p90, scale, strict=True)),
    )
