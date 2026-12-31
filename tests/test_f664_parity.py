"""Parity: one planned window energy and one self-consumption saving everywhere.

Every consumer gets the same synthetic fixture (``tests/fixtures/
f664_parity_fixture.py``) and must report the same capped planned energy
(1.8 kWh, raw 8.0) and the same self-consumption saving (3.5 EUR over seven
days). The counter-proof reverts one call site at a time and the parity
assertions must then fail. Synthetic data only.
"""

from __future__ import annotations

import inspect
import json
import re
import sys
from pathlib import Path

import pytest

from custom_components.alpha_ems_manager import sensor_provider as sp_mod
from custom_components.alpha_ems_manager.ems.insight import decision_row as dr_mod
from custom_components.alpha_ems_manager.ems.insight import (
    negative_prices as np_mod,
)
from custom_components.alpha_ems_manager.ems.insight import (
    plan_execution as pe_mod,
)
from custom_components.alpha_ems_manager.ems.insight import (
    practice_evidence as pev_mod,
)
from custom_components.alpha_ems_manager.ems.insight import (
    return_levels as rl_mod,
)
from custom_components.alpha_ems_manager.ems.insight.self_consumption_saving import (
    savings_vs_self_consumption,
)
from tests.fixtures import f664_parity_fixture as fx

ROOT = Path(__file__).resolve().parents[1]


def assert_energy_parity() -> None:
    for name, build in fx.CONSUMERS.items():
        figures = build()
        assert figures["capped"] == pytest.approx(fx.CAPPED_KWH), name
        assert figures["raw"] == pytest.approx(fx.RAW_KWH), name


def assert_saving_parity() -> None:
    assert fx.sensor_value() == pytest.approx(fx.SAVING_7_DAYS_EUR)
    levels = fx.return_levels_figures()
    assert levels["month"] == pytest.approx(fx.SAVING_7_DAYS_EUR)
    assert levels["last_7_days"] == pytest.approx(fx.SAVING_7_DAYS_EUR)


def assert_parity() -> None:
    assert_energy_parity()
    assert_saving_parity()


# --- AC-1 -----------------------------------------------------------------------


def test_every_consumer_reports_the_capped_window_energy() -> None:
    assert_energy_parity()


def test_decision_row_keeps_capped_and_raw_and_flags_the_day() -> None:
    row = fx.decision_row_of(fx._swing_sections())
    assert row["planned_discharge_kwh"] == pytest.approx(1.8)
    assert row["planned_discharge_raw_kwh"] == pytest.approx(8.0)
    assert row["planned_over_feasible"] is True


def test_sensor_and_return_levels_report_the_same_saving_over_seven_days() -> None:
    assert_saving_parity()
    levels = fx.return_levels_figures()
    # The day-row figure is a different, named definition (0.20 a day).
    assert levels["evaluation_7_days"] == pytest.approx(7 * 0.20)
    assert levels["evaluation_7_days"] != pytest.approx(levels["last_7_days"])


def test_learning_gate_excludes_only_the_flagged_day_when_the_option_is_on() -> None:
    assert fx.gate_decisions(option_on=True) == {
        "2026-03-02": True,
        "2026-03-03": False,
    }
    assert fx.gate_decisions(option_on=False) == {
        "2026-03-02": False,
        "2026-03-03": False,
    }


# --- AC-3: the benchmark path carries no definition of its own -------------------


def _benchmark():
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        "benchmark_fixed_f664", ROOT / "scripts/benchmark_fixed.py"
    )
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_benchmark_results_shape_is_annual_totals_only(tmp_path: Path) -> None:
    bench = _benchmark()
    results = tmp_path / "results.json"
    results.write_text(
        json.dumps(
            {
                "calibration_sha256": "abc",
                "annual": {
                    "totals": {
                        "plain": {
                            "total_cost_eur": 100.0,
                            "cycles": 0.0,
                            "wear_eur": 0.0,
                        },
                        "lp": {"total_cost_eur": 90.0, "cycles": 50.0, "wear_eur": 4.0},
                    }
                },
            }
        )
    )
    assert bench.read_results(results, "abc") == {
        "plain": (100.0, 0.0, 0.0),
        "lp": (90.0, 50.0, 4.0),
    }
    source = inspect.getsource(bench.read_results)
    assert set(re.findall(r'entry\["(\w+)"\]', source)) == {
        "total_cost_eur",
        "cycles",
        "wear_eur",
    }
    text = (ROOT / "scripts/benchmark_fixed.py").read_text()
    for forbidden in (
        "planned_capped_kwh",
        "planned_battery_kwh",
        "window_energy",
        "self_consumption_saving",
        "savings_vs_self_consumption",
    ):
        assert forbidden not in text, forbidden


# --- AC-2: counter-proof, one call site reverted at a time -----------------------


def _revert_cap(monkeypatch, module, callers: set[str]) -> None:
    """Make ``window_energy`` return the raw sum as the capped one for ``callers``."""
    real = module.window_energy

    def raw_for_callers(quarters, spec):
        result = real(quarters, spec)
        if sys._getframe(1).f_code.co_name in callers:
            for key in ("charge", "discharge"):
                result[key] = {
                    **result[key],
                    "planned_capped_kwh": result[key]["planned_raw_kwh"],
                }
        return result

    monkeypatch.setattr(module, "window_energy", raw_for_callers)


def _revert_saving(monkeypatch, module) -> None:
    """Back to the old definition: the day-row saving (0.20) per qualifying day."""

    def old(days):
        result = savings_vs_self_consumption(days)
        if result["eur"] is not None:
            result["eur"] = round(
                result["days_used"] * fx.DAY_ROW_SAVING_PER_DAY_EUR, 6
            )
        return result

    monkeypatch.setattr(module, "savings_vs_self_consumption", old)


def _revert(monkeypatch, site: str) -> None:
    if site == "decision_row":
        _revert_cap(monkeypatch, dr_mod, {"_planned_fields"})
    elif site == "practice_evidence":
        _revert_cap(monkeypatch, pev_mod, {"_block_planned"})
    elif site == "planned_vs_ceiling":
        _revert_cap(monkeypatch, pe_mod, {"planned_vs_ceiling"})
    elif site == "daily_not_executed":
        _revert_cap(monkeypatch, pe_mod, {"daily_not_executed"})
    elif site == "negative_prices":
        _revert_cap(monkeypatch, np_mod, {"_cap_estimated_only"})
    elif site == "sensor_provider":
        _revert_saving(monkeypatch, sp_mod)
    elif site == "return_levels":
        _revert_saving(monkeypatch, rl_mod)
    else:  # pragma: no cover
        raise AssertionError(site)


SITES = (
    "decision_row",
    "practice_evidence",
    "planned_vs_ceiling",
    "daily_not_executed",
    "negative_prices",
    "sensor_provider",
    "return_levels",
)


@pytest.mark.parametrize("site", SITES)
def test_counter_proof_reverting_one_site_breaks_the_parity(monkeypatch, site) -> None:
    assert_parity()
    _revert(monkeypatch, site)
    with pytest.raises(AssertionError):
        assert_parity()
