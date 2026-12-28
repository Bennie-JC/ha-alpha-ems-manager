"""Hour-to-quarter disaggregation and its error margin.

PV follows a solar-position curve inside the hour; every load (house, EV, boiler,
airco, grid) is flat inside the hour. The split always conserves the hourly
energy: the four quarters sum to the hour (floating point rounding only).
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime, timedelta

QUARTERS_PER_HOUR = 4
QUARTER = timedelta(minutes=15)
# Default site: De Bilt, the station of the committed KNMI weather file.
DEFAULT_LAT = 52.10
DEFAULT_LON = 5.18


def sin_elevation(moment: datetime, lat: float, lon: float) -> float:
    """Sine of the solar elevation at an aware ``moment`` (NOAA low-precision)."""
    if moment.tzinfo is None:
        raise ValueError("moment must be timezone-aware")
    utc = moment.astimezone(UTC).utctimetuple()
    day = utc.tm_yday
    frac_h = utc.tm_hour + utc.tm_min / 60 + utc.tm_sec / 3600
    gamma = 2 * math.pi / 365 * (day - 1 + (frac_h - 12) / 24)
    eqtime = 229.18 * (
        0.000075
        + 0.001868 * math.cos(gamma)
        - 0.032077 * math.sin(gamma)
        - 0.014615 * math.cos(2 * gamma)
        - 0.040849 * math.sin(2 * gamma)
    )
    decl = (
        0.006918
        - 0.399912 * math.cos(gamma)
        + 0.070257 * math.sin(gamma)
        - 0.006758 * math.cos(2 * gamma)
        + 0.000907 * math.sin(2 * gamma)
        - 0.002697 * math.cos(3 * gamma)
        + 0.00148 * math.sin(3 * gamma)
    )
    solar_min = frac_h * 60 + eqtime + 4 * lon
    hour_angle = math.radians(solar_min / 4 - 180)
    phi = math.radians(lat)
    return math.sin(phi) * math.sin(decl) + math.cos(phi) * math.cos(decl) * math.cos(
        hour_angle
    )


def flat_weights() -> tuple[float, ...]:
    return (0.25,) * QUARTERS_PER_HOUR


def solar_weights(
    hour_start: datetime, lat: float = DEFAULT_LAT, lon: float = DEFAULT_LON
) -> tuple[float, ...]:
    """Normalised PV weights of the four quarters of the hour at ``hour_start``.

    Weight = max(0, sin elevation) at the quarter midpoint. A night hour (all
    weights zero) falls back to a flat split so the energy is never lost.
    """
    raw = [
        max(0.0, sin_elevation(hour_start + i * QUARTER + QUARTER / 2, lat, lon))
        for i in range(QUARTERS_PER_HOUR)
    ]
    total = sum(raw)
    if total <= 0:
        return flat_weights()
    return tuple(w / total for w in raw)


def split_hour(kwh: float, weights: Sequence[float]) -> tuple[float, ...]:
    """Split an hourly energy over quarters by ``weights`` (sum to 1)."""
    return tuple(kwh * w for w in weights)


def margin_report(
    hours: Mapping[str, Mapping[datetime, float]],
    truth: Mapping[str, Mapping[datetime, float]],
    weights_for: Mapping[str, object],
) -> dict:
    """Compare the disaggregation with 5-minute truth, per role.

    ``hours[role][hour_start]`` is the hourly kWh the bundle was built from,
    ``truth[role][five_min_start]`` the measured kWh per 5 minutes.
    ``weights_for[role]`` is a callable ``hour_start -> weights``. Only hours with
    all 12 five-minute samples are compared. Returns aggregates only.
    """
    series = []
    for role in sorted(truth):
        if role not in hours:
            continue
        five = truth[role]
        errs: list[float] = []
        actual: list[float] = []
        hours_compared = 0
        for hour_start, hour_kwh in sorted(hours[role].items()):
            slots = [hour_start + timedelta(minutes=5 * i) for i in range(12)]
            if any(s not in five for s in slots):
                continue
            hours_compared += 1
            weights = weights_for[role](hour_start)  # type: ignore[operator]
            est = split_hour(hour_kwh, weights)
            for q in range(QUARTERS_PER_HOUR):
                true_q = sum(five[s] for s in slots[3 * q : 3 * q + 3])
                errs.append(est[q] - true_q)
                actual.append(true_q)
        entry: dict = {"role": role, "hours_compared": hours_compared}
        if errs:
            n = len(errs)
            mean_actual = sum(actual) / n
            mae = sum(abs(e) for e in errs) / n
            entry.update(
                quarters_compared=n,
                mae_kwh=mae,
                rmse_kwh=math.sqrt(sum(e * e for e in errs) / n),
                max_abs_error_kwh=max(abs(e) for e in errs),
                mean_quarter_kwh=mean_actual,
                mae_pct=(100 * mae / mean_actual) if mean_actual > 0 else None,
            )
        else:
            entry["quarters_compared"] = 0
        series.append(entry)
    return {"status": "ok", "series": series}
