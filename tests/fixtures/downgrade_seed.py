"""Seed for the upgrade, downgrade, upgrade round trip (synthetic, round numbers).

Built with the CURRENT code, as the release writes it: role series ``ra``/``rb``
with ``None`` quarters, hold-gate days with ``recent`` rows, and a learned
``thermal.heating`` block with 13 valid days.
"""

from __future__ import annotations

from datetime import date
from typing import Any

from custom_components.alpha_ems_manager.ems.forecast.state import LearnedState
from custom_components.alpha_ems_manager.ems.insight import hold_gate_comparison as hg
from custom_components.alpha_ems_manager.storage import DayRecord

DAY = date(2026, 6, 1)
TZ = "Europe/Amsterdam"
#: Quarter indexes that carry no measurement (must stay ``None``).
AIRCO_NONE = (3, 40, 41)
BOILER_NONE = (0, 57)
HEATING_DAYS = 13
HOLD_DAYS = ("2026-06-01", "2026-06-02", "2026-06-03")


def day_record() -> DayRecord:
    rec = DayRecord(day=DAY, tz_key=TZ, interval_count=96)
    for i in range(96):
        rec.record_interval(
            i,
            measured_kwh=1.0,
            ev_kwh=None,
            ev_expected=False,
            role_kwh={
                "airco": None if i in AIRCO_NONE else 0.125 * (i % 4),
                "boiler": None if i in BOILER_NONE else 0.25,
            },
        )
    return rec


def hold_gate_days() -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for n, key in enumerate(HOLD_DAYS):
        rec = hg.new_day(key)
        rec["recent"] = [
            {"ts": f"{key}T{h:02d}:00:00+00:00", "differs": h % 2 == 0, "n": n}
            for h in range(4)
        ]
        rec.update(
            decisions=4,
            differing=2,
            settled_old_eur=1.5 + n,
            settled_new_eur=1.0 + n,
            settled_holds=2,
            unsettled_holds=1,
            discharge_kwh_hold=0.5 * (n + 1),
            min_soc_pct=12.0 + n,
            below_reserve_minutes=5 * n,
            last_sample_ts=f"{key}T12:00:00+00:00",
        )
        out[key] = hg.encode_day(rec)
    return out


def learned_state_dict() -> dict[str, Any]:
    state = LearnedState(
        thermal={
            "heating": {
                "status": "ok",
                "slope_kwh_per_k": 0.5,
                "t_heat": 15.0,
                "days": HEATING_DAYS,
            }
        }
    )
    return state.to_dict()


def build() -> dict[str, Any]:
    """The seed documents: day record payload, hold-gate days, learned state."""
    return {
        "day": day_record().to_dict(),
        "hold_gate": hold_gate_days(),
        "learned": learned_state_dict(),
    }
