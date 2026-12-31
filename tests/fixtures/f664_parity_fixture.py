"""Synthetic fixture for the window-energy / self-consumption parity test.

Synthetic numbers only (no installation data). One builder per consumer, so a
failure names the consumer. The day is the P-2584 AC-1 swing: four planned
quarters of 2.0 kWh (raw 8.0) from a start SoC that allows 1.8 kWh at AC
(10 kWh battery, 10-95 % SoC, eta 0.9). The ledger holds ten sealed days: seven
carry the plain self-consumption baseline, each with a ledger saving of 0.50
(day-row saving 0.20, the old definition).
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace

from custom_components.alpha_ems_manager.const import (
    CONF_LEARNING_SKIP_INFEASIBLE_PLAN_DAYS,
)
from custom_components.alpha_ems_manager.ems.assets.battery import (
    BatterySpec,
    EfficiencyBand,
)
from custom_components.alpha_ems_manager.ems.insight import decision_row as dr
from custom_components.alpha_ems_manager.ems.insight import (
    negative_prices as np_,
)
from custom_components.alpha_ems_manager.ems.insight import (
    plan_execution as pe,
)
from custom_components.alpha_ems_manager.ems.insight import (
    practice_evidence as pev,
)
from custom_components.alpha_ems_manager.ems.insight.day_history import FinanceDay
from custom_components.alpha_ems_manager.ems.insight.plan_execution import (
    QuarterTrace,
)
from custom_components.alpha_ems_manager.ems.insight.return_levels import (
    return_levels,
)
from custom_components.alpha_ems_manager.ems.insight.window_energy import (
    QuarterEnergy,
    window_energy,
)
from custom_components.alpha_ems_manager.ems_runtime import learned as learned_mod
from custom_components.alpha_ems_manager.net_return import SealedDay
from custom_components.alpha_ems_manager.sensor_provider import (
    SAVINGS_SELF_CONSUMPTION_KEY,
    realised_savings,
)

RAW_KWH = 8.0
CAPPED_KWH = 1.8
SAVING_PER_DAY_EUR = 0.50
DAY_ROW_SAVING_PER_DAY_EUR = 0.20
SAVING_7_DAYS_EUR = 3.5

DAY = date(2026, 3, 2)
T0 = datetime(2026, 3, 2, 0, 0, tzinfo=UTC)
NOW = datetime(2026, 3, 2, 12, 0, tzinfo=UTC)

SPEC = BatterySpec(
    capacity_kwh=10.0,
    min_soc_frac=0.10,
    max_soc_frac=0.95,
    bands=(EfficiencyBand(5.0, 0.9, 0.9),),
)


def _slot(i: int) -> datetime:
    return T0 + timedelta(minutes=15 * i)


def _swing_soc(i: int) -> float | None:
    return 30.0 if i == 0 else None


# --- one builder per consumer: each returns the planned kWh it reports ---------


def window_energy_figures() -> dict[str, float]:
    rows = [QuarterEnergy(_slot(i), -2.0, None, _swing_soc(i)) for i in range(4)]
    d = window_energy(rows, SPEC)["discharge"]
    return {"capped": d["planned_capped_kwh"], "raw": d["planned_raw_kwh"]}


def decision_row_figures() -> dict[str, float]:
    row = decision_row_of(_swing_sections())
    return {
        "capped": row["planned_discharge_kwh"],
        "raw": row["planned_discharge_raw_kwh"],
    }


def decision_row_of(sections: dict) -> dict:
    """The decision row; the spec goes in ``external["battery_spec"]`` (P-2585)."""
    return dr.build_decision_row(
        DAY.isoformat(), sections, None, {"battery_spec": SPEC}
    )


def practice_evidence_figures() -> dict[str, float]:
    traces = [
        {
            "slot_start": _slot(i).isoformat(),
            "planned_action": "discharge",
            "planned_battery_kwh": -2.0,
            "measured_battery_kwh": None,
            "soc_start_pct": _swing_soc(i),
            "soc_end_pct": None,
            "measured_reason": "no_samples",
        }
        for i in range(4)
    ]
    # The practice evidence takes the spec as ``battery_spec`` (P-2585).
    (block,) = pev.build_practice_evidence({}, NOW, traces, None, SPEC)[
        "discharge_blocks"
    ]
    return {"capped": block["planned_kwh"], "raw": block["planned_raw_kwh"]}


def _traces() -> list[QuarterTrace]:
    return [
        QuarterTrace(
            slot_start=_slot(i),
            planned_battery_kwh=-2.0,
            measured_battery_kwh=0.0,
            samples=15,
            soc_start_pct=_swing_soc(i),
        )
        for i in range(4)
    ]


def planned_vs_ceiling_figures() -> dict[str, float]:
    out = pe.planned_vs_ceiling(_traces(), lambda _t, _d: 4.0, DAY, UTC, spec=SPEC)
    return {
        "capped": out["planned_kwh_above_ceiling"],
        "raw": out["planned_kwh_above_ceiling_raw"],
    }


def daily_not_executed_figures() -> dict[str, float]:
    out = pe.daily_not_executed(_traces(), DAY, UTC, SPEC)["discharge"]
    return {"capped": out["gap_kwh"], "raw": out["gap_raw_kwh"]}


def negative_prices_figures() -> dict[str, float]:
    """Estimated-only not-executed charge: start SoC 78.8 % allows 1.8 kWh AC."""
    quarters = {
        f"q{i}": {
            "price": -0.10,
            "export_price_eur_kwh": -0.10,
            "grid_net_kwh": 0.0,
            "price_estimated": True,
            "planned_action": "charge",
            "battery_held": None,
            "measured_battery_kwh": 0.0,
            "planned_battery_kwh": 2.0,
            "steering": "lp",
            "quarter_start": _slot(i).isoformat(),
            **({"soc_start_pct": 78.8} if i == 0 else {}),
        }
        for i in range(4)
    }
    execution = {k: {"execution_gap": "not_executed"} for k in quarters}
    cls = np_.day_negative_prices(quarters, execution, SPEC)["classes"][
        "estimated_only_not_executed"
    ]
    return {"capped": cls["kwh"], "raw": RAW_KWH}


CONSUMERS = {
    "window_energy": window_energy_figures,
    "decision_row": decision_row_figures,
    "practice_evidence": practice_evidence_figures,
    "planned_vs_ceiling": planned_vs_ceiling_figures,
    "daily_not_executed": daily_not_executed_figures,
    "negative_prices": negative_prices_figures,
}


# --- sealed days: sensor and return levels --------------------------------------


def ledger_days() -> list[SealedDay]:
    """Ten sealed days; days 4..10 carry the baseline (saving 0.50 each)."""
    out = []
    for n in range(1, 11):
        has_baseline = n >= 4
        out.append(
            SealedDay(
                date=f"2026-03-{n:02d}",
                import_saving_eur=1.0,
                export_gain_eur=0.5,
                wear_eur=0.0,
                soc_adjust_eur=0.0,
                total_eur=1.5,
                steps=96,
                incomplete_minutes=0.0,
                complete=True,
                self_consumption_realized_eur=1.0 if has_baseline else None,
                self_consumption_total_eur=1.0 if has_baseline else None,
            )
        )
    return out


def finance_days() -> list[FinanceDay]:
    """The day rows of the same ten days; their own saving is 0.20 per day."""
    return [
        FinanceDay(
            date=f"2026-03-{n:02d}",
            hindsight_cost_eur=2.0,
            planned_net_cost_eur=2.5,
            actual_net_cost_eur=2.8,
            plain_self_consumption_cost_eur=3.0,
            cash_saving_eur=1.0,
        )
        for n in range(1, 11)
    ]


def sensor_value() -> float | None:
    days = tuple(ledger_days())
    accumulator = SimpleNamespace(sealed_days=lambda: days, no_soc_source=False)
    coordinator = SimpleNamespace(
        ems_shadow=SimpleNamespace(net_return=accumulator, last_plan_view=None),
        lp_plan_view=lambda: None,
    )
    return realised_savings(coordinator, SAVINGS_SELF_CONSUMPTION_KEY).value


def return_levels_figures() -> dict[str, float | None]:
    out = return_levels(finance_days(), ledger_days=ledger_days())
    return {
        "month": out["month"]["saving_vs_plain_self_consumption_eur"],
        "last_7_days": out["last_7_days"]["saving_vs_plain_self_consumption_eur"],
        "evaluation_7_days": out["last_7_days"].get("evaluation_saving_eur"),
    }


# --- the learning gate (P-2587) -------------------------------------------------


class _Rows:
    def __init__(self, rows: dict) -> None:
        self.rows = rows

    def get_row(self, day: str):
        row = self.rows.get(day)
        return None if row is None else dict(row)


def gate_coordinator(rows: dict, *, option_on: bool) -> SimpleNamespace:
    return SimpleNamespace(
        entry=SimpleNamespace(
            data={}, options={CONF_LEARNING_SKIP_INFEASIBLE_PLAN_DAYS: option_on}
        ),
        decision_day_store=_Rows(rows),
    )


def gate_decisions(*, option_on: bool) -> dict[str, bool]:
    """Skip decision per day: the flagged swing day against a feasible day."""
    flagged = decision_row_of(_swing_sections())
    feasible_quarters = _swing_sections()["execution"]["quarters"]
    for entry in feasible_quarters.values():
        entry["planned_battery_kwh"] = {"value": -0.4, "label": "planned"}
    feasible = decision_row_of({"execution": {"quarters": feasible_quarters}})
    rows = {"2026-03-02": flagged, "2026-03-03": feasible}
    coord = gate_coordinator(rows, option_on=option_on)
    return {
        day: learned_mod.plan_infeasible_day_skipped(coord, date.fromisoformat(day))
        for day in rows
    }


def _swing_sections() -> dict:
    quarters = {}
    for i in range(4):
        entry = {
            "planned_battery_kwh": {"value": -2.0, "label": "planned"},
            "measured_battery_kwh": {"label": "not computed", "reason": "no_samples"},
            "execution_gap": None,
            "quarter_start": _slot(i).isoformat(),
        }
        if _swing_soc(i) is not None:
            entry["soc_start_pct"] = _swing_soc(i)
        quarters[_slot(i).strftime("%H:%M")] = entry
    return {"execution": {"quarters": quarters}}
