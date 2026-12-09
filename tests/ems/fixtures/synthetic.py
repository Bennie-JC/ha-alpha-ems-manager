"""Seeded synthetic day generators (prices, PV, load). Generic, made-up values.

Everything is per quarter-hour step (96 per day); energies in kWh per step,
prices in EUR/kWh. No value here comes from a real installation.
"""

from __future__ import annotations

import math
import random

STEPS_PER_DAY = 96
STEP_H = 0.25


def prices(
    seed: int,
    days: int = 1,
    *,
    night: float = 0.05,
    day: float = 0.12,
    evening_peak: float = 0.22,
    negative_midday: float | None = None,
    noise: float = 0.01,
) -> list[float]:
    """Market prices: cheap night, dearer day, evening peak, optional midday dip."""
    rng = random.Random(seed)
    out: list[float] = []
    for _ in range(days):
        for i in range(STEPS_PER_DAY):
            hour = i * STEP_H
            if hour < 6 or hour >= 23:
                base = night
            elif 17 <= hour < 21:
                base = evening_peak
            else:
                base = day
            if negative_midday is not None and 11 <= hour < 15:
                base = negative_midday
            out.append(base + rng.uniform(-noise, noise))
    return out


def pv(
    seed: int,
    days: int = 1,
    *,
    peak_kwh: float = 1.0,
    cloud: float | list[float] = 0.0,
) -> list[float]:
    """PV energy per step: a sine bump 07:00-19:00 scaled by (1 - cloud) per day.

    ``cloud`` is a fraction in [0, 1] (one value, or one per day); small seeded
    jitter is added on cloudy days only, so clear days are exactly smooth.
    """
    rng = random.Random(seed)
    clouds = [cloud] * days if isinstance(cloud, (int, float)) else list(cloud)
    if len(clouds) != days:
        raise ValueError("cloud needs one value per day")
    out: list[float] = []
    for c in clouds:
        for i in range(STEPS_PER_DAY):
            hour = i * STEP_H
            if 7 <= hour < 19:
                shape = math.sin(math.pi * (hour - 7) / 12)
                jitter = rng.uniform(0.7, 1.0) if c > 0 else 1.0
                out.append(peak_kwh * shape * (1 - c) * jitter)
            else:
                out.append(0.0)
    return out


def load(
    seed: int, days: int = 1, *, base: float = 0.06, evening: float = 0.25
) -> list[float]:
    """Household-like load: flat base, morning and evening bumps, seeded noise."""
    rng = random.Random(seed)
    out: list[float] = []
    for _ in range(days):
        for i in range(STEPS_PER_DAY):
            hour = i * STEP_H
            bump = 0.0
            if 6.5 <= hour < 8.5:
                bump = evening / 2
            elif 17.5 <= hour < 21.5:
                bump = evening
            out.append(max(0.0, base + bump + rng.uniform(-0.02, 0.02)))
    return out


def toy_case(seed: int, steps: int = 6) -> dict[str, list[float] | float]:
    """Tiny brute-force case: all energies are multiples of 0.5 kWh.

    Export price never exceeds import price (otherwise the LP is unbounded).
    """
    rng = random.Random(seed)
    imp = [round(rng.uniform(-0.05, 0.40), 2) for _ in range(steps)]
    exp = [round(p - rng.uniform(0.0, 0.15), 2) for p in imp]
    return {
        "import_price": imp,
        "export_price": exp,
        "load_kwh": [0.5 * rng.randint(0, 3) for _ in range(steps)],
        "pv_kwh": [0.5 * rng.randint(0, 3) for _ in range(steps)],
        "soc0_kwh": 0.5 * rng.randint(0, 4),
        "slope": round(rng.uniform(0.0, 0.35), 2),
    }
