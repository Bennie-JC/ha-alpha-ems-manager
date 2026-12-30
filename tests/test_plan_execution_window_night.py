"""Night comparison: a feasible synthetic night gives the pre-window-energy output.

The reference functions below are the plan_execution formulas before the move
onto ``window_energy`` (raw sums). On a night the battery can physically follow,
the capped results must equal them (shadow only: nothing executed changes).
"""

from datetime import UTC, datetime, timedelta

import pytest

from custom_components.alpha_ems_manager.ems.assets.battery import (
    BatterySpec,
    EfficiencyBand,
)
from custom_components.alpha_ems_manager.ems.insight import plan_execution as pe

T0 = datetime(2026, 1, 1, 0, 0, tzinfo=UTC)
SPEC = BatterySpec(
    capacity_kwh=10.0,
    min_soc_frac=0.10,
    max_soc_frac=0.95,
    bands=(EfficiencyBand(5.0, 0.9, 0.9),),
)
# (planned AC kWh, measured DC kWh, start SoC %): charge, hold gap, discharge, ...
NIGHT = [
    (2.0, 0.1, 20.0),
    (2.0, 0.0, 38.0),
    (0.0, 0.0, 56.0),
    (-1.5, -0.2, 56.0),
    (-1.5, 0.0, 42.0),
    (1.0, 0.1, 30.0),
    (-1.0, -0.9, 38.0),
]


def _night() -> list[pe.QuarterTrace]:
    return [
        pe.QuarterTrace(
            T0 + timedelta(minutes=15 * i),
            planned,
            measured,
            15,
            soc_start_pct=soc,
        )
        for i, (planned, measured, soc) in enumerate(NIGHT)
    ]


def _old_gap(traces: list[pe.QuarterTrace]) -> dict[str, float]:
    out = {"charge": 0.0, "discharge": 0.0}
    for t in traces:
        planned = abs(t.planned_battery_kwh)
        if planned < pe.NOT_EXECUTED_MIN_PLANNED_KWH or t.measured_battery_kwh is None:
            continue
        sign = 1.0 if t.planned_battery_kwh > 0 else -1.0
        done = max(0.0, sign * t.measured_battery_kwh)
        if done < pe.NOT_EXECUTED_FRACTION * planned:
            key = "charge" if sign > 0 else "discharge"
            out[key] = round(out[key] + planned - done, 4)
    return out


def test_daily_not_executed_matches_the_old_code_on_a_feasible_night() -> None:
    traces = _night()
    ring = pe.PlanExecutionTrace()
    ring.traces.extend(traces)
    ring._last_day, ring._tz = T0.date(), UTC
    ring.battery_spec = SPEC
    block = ring.summary()["daily_not_executed"]  # the runtime call path
    old = _old_gap(traces)
    for key in ("charge", "discharge"):
        assert block[key]["gap_kwh"] == pytest.approx(old[key])
        assert block[key]["gap_raw_kwh"] == pytest.approx(old[key])
        assert block[key]["gap_reason"] is None
    assert old["charge"] > 0 and old["discharge"] > 0


def test_planned_vs_ceiling_matches_the_old_code_on_a_feasible_night() -> None:
    traces = _night()
    out = pe.planned_vs_ceiling(traces, lambda _t, _d: 4.0, T0.date(), UTC, spec=SPEC)
    old = sum(
        abs(t.planned_battery_kwh) for t in traces if abs(t.planned_battery_kwh) > 1.0
    )
    assert out["planned_kwh_above_ceiling"] == pytest.approx(old)
    assert out["planned_kwh_above_ceiling_raw"] == pytest.approx(old)
