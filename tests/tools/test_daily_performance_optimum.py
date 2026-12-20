"""daily_performance hindsight optimum (synthetic data only)."""

from __future__ import annotations

import json
import re
import subprocess
import sys
import textwrap
from datetime import UTC, datetime
from pathlib import Path

import pytest
from daily_performance_lib import optimum
from daily_performance_lib.bootstrap import import_integration
from daily_performance_lib.window import STEP, Window

from custom_components.alpha_ems_manager.ems.assets.battery import BatterySpec
from custom_components.alpha_ems_manager.ems.assets.pv import InverterSpec
from custom_components.alpha_ems_manager.ems.optimizer.model import Problem
from custom_components.alpha_ems_manager.ems.optimizer.result import solve_plan
from custom_components.alpha_ems_manager.ems.optimizer.solver import (
    highspy_available,
)

from .helpers import REPO, TOOL, argv, load_tool, standard_flows, write_case

pytestmark = pytest.mark.skipif(not highspy_available(), reason="highspy not installed")

tool = load_tool()
WIN = "2027-03-10"
SPEC = {"max_charge_kw": 2.0, "max_discharge_kw": 2.0}


def small_window(n: int = 4) -> Window:
    start = datetime(2027, 3, 10, 16, 0, tzinfo=UTC)
    quarters = tuple(start + STEP * i for i in range(n))
    return Window(start=start, end=start + STEP * n, quarters=quarters)


def opt(**kw):
    """compute_optimum on 4 quarters: price .10 .10 .40 .40, load 0.4 kWh each."""
    base = {
        "window": small_window(),
        "import_price": [0.10, 0.10, 0.40, 0.40],
        "export_price": [0.0] * 4,
        "load_kwh": [0.4] * 4,
        "pv_kwh": [0.0] * 4,
        "capacity_kwh": 10.0,
        "spec_file": dict(SPEC),
        "overrides": {},
        "reserve": None,
        "start_soc_percent": 50.0,
        "end_soc_percent": 50.0,
        "terminal_value": None,
        "no_export": False,
        "no_grid_charge": False,
        "actual_dc_discharge_kwh": 0.0,
        "actual_cash": [0.0] * 4,
        "soc_percent": [50.0] * 4,
        "actual_load_kw": [1.6] * 4,
        "plan_rows": {},
    }
    base.update(kw)
    return optimum.compute_optimum(**base)


# Hand computation (eta 0.97 each way, one band at 2 kW): discharge 0.4 AC in
# each of the two dear quarters = 0.8 / 0.97 DC; recharge that DC in a cheap
# quarter costs 0.8 / 0.97 / 0.97 AC x 0.10. Loads of the cheap quarters 0.8 x 0.10.
HAND = 0.8 * 0.10 + (0.8 / 0.97 / 0.97) * 0.10


def test_ac1_optimum_equals_hand_value():
    out = opt()
    assert out["optimum_status"] == "ok"
    assert out["optimum_cash_eur"] == pytest.approx(HAND, abs=1e-4)
    assert out["optimum_eur"] == pytest.approx(HAND, abs=1e-4)  # wear 0


def _problem(floor):
    n = len(floor)
    return Problem(
        steps=n,
        step_h=0.25,
        import_price=[0.05] * 2 + [0.50] * (n - 2),
        export_price=[0.0] * n,
        load_kwh=[1.0] * n,
        pv_kwh=[0.0] * n,
        battery=BatterySpec(capacity_kwh=10.0, max_charge_kw=2.0),
        inverter=InverterSpec(max_ac_kw=4.0, curtail_supported=False),
        soc0_kwh=8.0,
        emergency_floor_frac=tuple(floor),
    )


@pytest.mark.parametrize(
    "floor",
    [
        [0.30] * 8,
        [0.20, 0.25, 0.30, 0.35, 0.40, 0.45, 0.50, 0.55],
    ],
    ids=["flat", "rising"],
)
def test_ac2_plan_never_below_floor_in_any_quarter(floor):
    plan = solve_plan(_problem(floor))
    assert len(plan.steps) == len(floor)
    for step, frac in zip(plan.steps, floor, strict=True):
        assert step.soc_kwh >= frac * 10.0 - 1e-6


def test_ac2_floor_actually_binds():
    plan = solve_plan(_problem([0.30] * 8))
    assert min(s.soc_kwh for s in plan.steps) == pytest.approx(3.0, abs=1e-6)


def test_ac3_write_floor_drives_the_optimum_not_effective_min_soc():
    reserve = {
        "write_floor_percent": 40.0,
        "protection_floor_percent": 15.0,
        "effective_min_soc_percent": 15.0,
    }
    out = opt(
        reserve=reserve,
        start_soc_percent=80.0,
        end_soc_percent=None,
        terminal_value=0.0,
        import_price=[0.40] * 4,
        load_kwh=[1.2] * 4,
        spec_file={**SPEC, "max_discharge_kw": 5.0},
    )
    assert out["reserve_profile"] == "constant"
    assert out["floor_percent"] == 40.0
    assert out["optimum_min_soc_percent"] >= 40.0 - 1e-6
    assert out["optimum_min_soc_percent"] == pytest.approx(40.0, abs=1e-3)


@pytest.mark.parametrize(
    ("reserve", "expected"),
    [
        ({"write_floor_percent": 5.0, "protection_floor_percent": 5.0}, 10.0),
        ({"write_floor_percent": 20.0, "protection_floor_percent": 30.0}, 30.0),
        ({"write_floor_percent": 35.0, "protection_floor_percent": None}, 35.0),
    ],
)
def test_ac3_effective_floor_never_below_physical_or_protection(reserve, expected):
    pct, flags = optimum.effective_floor_percent(reserve, 0.10)
    assert pct == expected
    assert flags == []


@pytest.mark.parametrize("reserve", [None, {}, {"write_floor_percent": None}, "x"])
def test_ac4_missing_write_floor_is_physical_floor_and_flagged(reserve):
    pct, flags = optimum.effective_floor_percent(reserve, 0.10)
    assert pct == 10.0
    assert flags == ["reserve_unknown"]
    assert "reserve_unknown" in opt(reserve=reserve)["_flags"]


@pytest.mark.parametrize(
    ("block", "expected"),
    [
        # emergency reserve off: the write floor is the user's protection floor
        (
            {
                "enabled": False,
                "protection_floor_percent": 12.0,
                "write_floor_percent": 12.0,
            },
            12.0,
        ),
        # on, not raised above protection
        (
            {
                "enabled": True,
                "percent": 10.0,
                "protection_floor_percent": 20.0,
                "write_floor_percent": 20.0,
            },
            20.0,
        ),
        # on and raised
        (
            {
                "enabled": True,
                "percent": 45.0,
                "protection_floor_percent": 20.0,
                "write_floor_percent": 45.0,
            },
            45.0,
        ),
    ],
    ids=["off", "on_not_raised", "on_raised"],
)
def test_ac5_reserve_states_give_expected_floors(block, expected):
    pct, flags = optimum.effective_floor_percent(block, 0.10)
    assert (pct, flags) == (expected, [])
    assert optimum.floor_profile(pct, 3) == (expected / 100.0,) * 3
    assert opt(reserve=block)["floor_percent"] == expected


def test_ac4_cli_flags_reserve_change_between_diagnostics(tmp_path, capsys):
    block = {"write_floor_percent": 20.0, "protection_floor_percent": 10.0}
    paths = write_case(
        tmp_path, WIN, flows=standard_flows(), soc=FEASIBLE_SOC, reserve=block
    )
    end = tmp_path / "end.json"
    end.write_text(
        json.dumps({"emergency_reserve": {**block, "write_floor_percent": 30.0}})
    )
    assert tool.main(argv(paths, "--end-diagnostics", str(end))) == 0
    rec = _history(paths)[0]
    assert "reserve_changed_in_window" in rec["quality"]
    assert rec["floor_percent"] == 20.0
    # same floor in both: no flag
    paths2 = (
        write_case(
            tmp_path / "x", WIN, flows=standard_flows(), soc=FEASIBLE_SOC, reserve=block
        )
        if (tmp_path / "x").mkdir() is None
        else None
    )
    end.write_text(json.dumps({"emergency_reserve": block}))
    assert tool.main(argv(paths2, "--end-diagnostics", str(end))) == 0
    assert "reserve_changed_in_window" not in _history(paths2)[0]["quality"]


def _history(paths):
    return [json.loads(x) for x in Path(paths["history"]).read_text().splitlines()]


def test_ac6_capacity_from_diagnostics_then_flag_then_none(tmp_path, capsys):
    p = write_case(
        tmp_path, WIN, flows=standard_flows(), soc=FEASIBLE_SOC, capacity=10.0
    )
    assert tool.main(argv(p)) == 0
    assert _history(p)[0]["optimum_status"] == "ok"

    (tmp_path / "b").mkdir()
    p = write_case(
        tmp_path / "b", WIN, flows=standard_flows(), soc=FEASIBLE_SOC, capacity=None
    )
    assert tool.main(argv(p)) == 0
    assert _history(p)[0]["optimum_status"] == "no_capacity"
    assert _history(p)[0]["optimum_eur"] is None
    assert tool.main(argv(p, "--battery-capacity-kwh", "12")) == 0
    assert _history(p)[1]["optimum_status"] == "ok"
    capsys.readouterr()


def test_ac6_diagnostics_capacity_wins_over_flag(tmp_path, capsys):
    p = write_case(
        tmp_path, WIN, flows=standard_flows(), soc=(50.0, 50.0), capacity=10.0
    )
    # the synthetic day is not about the optimum check: --allow-mismatch keeps exit 0
    assert tool.main(argv(p, "--battery-capacity-kwh", "99", "--allow-mismatch")) == 0
    assert _history(p)[0]["start_soc_kwh"] == pytest.approx(5.0)


def test_ac6_spec_defaults_and_wear_flag():
    out = opt(spec_file={}, overrides={})
    assert out["spec_defaults_used"] == list(optimum.SPEC_FIELDS)
    assert "wear_default_zero" in out["_flags"]
    out = opt(
        spec_file={"max_charge_kw": 2.0, "wear_eur_per_dc_kwh": 0.05},
        overrides={"max_discharge_kw": 2.0},
    )
    assert "wear_default_zero" not in out["_flags"]
    assert out["spec_defaults_used"] == ["min_soc_frac", "max_soc_frac", "standby_kw"]
    # override flags win over the file
    battery, _, _ = optimum.resolve_battery(
        10.0, {"max_charge_kw": 2.0}, {"max_charge_kw": 3.0, "max_discharge_kw": 4.0}
    )
    assert (battery.max_charge_kw, battery.max_discharge_kw) == (3.0, 4.0)


def test_ac6_inverter_from_file_is_not_assumed():
    battery, _, _ = optimum.resolve_battery(10.0, {}, {})
    inv, assumed = optimum.build_inverter(
        {"inverter": {"max_ac_kw": 6.0, "curtail_supported": True}}, battery
    )
    assert (inv.max_ac_kw, inv.curtail_supported, assumed) == (6.0, True, False)
    assert (
        "inverter_assumed"
        not in opt(
            spec_file={
                **SPEC,
                "inverter": {"max_ac_kw": 6.0, "curtail_supported": False},
            }
        )["_flags"]
    )


def test_ac6_inverter_derived_from_battery_limits():
    battery, _, _ = optimum.resolve_battery(
        10.0, {}, {"max_charge_kw": 3.0, "max_discharge_kw": 4.0}
    )
    inv, assumed = optimum.build_inverter({}, battery)
    assert (inv.max_ac_kw, inv.curtail_supported, assumed) == (7.0, False, True)
    out = opt(spec_file={"max_charge_kw": 3.0, "max_discharge_kw": 4.0})
    assert "inverter_assumed" in out["_flags"]
    assert out["optimum_status"] == "ok"
    # curtail flag missing next to a given AC limit is also an assumption
    _, assumed = optimum.build_inverter({"inverter": {"max_ac_kw": 6.0}}, battery)
    assert assumed is True


def test_ac6_invalid_inverter_spec_does_not_raise():
    out = opt(
        spec_file={**SPEC, "inverter": {"max_ac_kw": 0.0, "curtail_supported": False}}
    )
    assert out["optimum_eur"] is None
    assert out["optimum_status"].startswith("invalid_spec")


@pytest.mark.parametrize(
    ("optimum_dc", "expected"), [(2.0, 0.0), (4.0, 0.10), (1.0, 0.0)]
)
def test_ac7_extra_wear_formula(optimum_dc, expected):
    assert optimum.extra_wear_eur(0.05, optimum_dc, 2.0) == pytest.approx(expected)


def test_ac7_wear_is_added_to_the_optimum():
    free = opt()
    paid = opt(
        spec_file={**SPEC, "wear_eur_per_dc_kwh": 0.05}, actual_dc_discharge_kwh=0.0
    )
    assert paid["extra_wear_eur"] > 0
    assert paid["optimum_eur"] == pytest.approx(
        paid["optimum_cash_eur"] + 0.05 * paid["optimum_dc_discharge_kwh"]
    )
    assert paid["wear_rule"] == optimum.WEAR_RULE
    assert free["extra_wear_eur"] == 0.0
    covered = opt(
        spec_file={**SPEC, "wear_eur_per_dc_kwh": 0.05}, actual_dc_discharge_kwh=50.0
    )
    assert covered["extra_wear_eur"] == 0.0


def test_ac8_start_soc_is_used_and_end_soc_is_pinned():
    out = opt(start_soc_percent=60.0, end_soc_percent=45.0)
    assert out["start_soc_kwh"] == pytest.approx(6.0)
    assert out["end_soc_target_kwh"] == pytest.approx(4.5)
    assert out["optimum_end_soc_kwh"] == pytest.approx(4.5, abs=1e-4)
    other = opt(start_soc_percent=90.0, end_soc_percent=45.0)
    assert other["optimum_cash_eur"] < out["optimum_cash_eur"]


def test_ac8_terminal_value_replaces_the_end_pin():
    pinned = opt()
    free = opt(terminal_value=0.0)
    assert free["end_soc_target_kwh"] is None
    # no value on the leftover: the battery covers every quarter's load
    assert free["optimum_cash_eur"] == pytest.approx(0.0, abs=1e-4)
    assert free["optimum_cash_eur"] < pinned["optimum_cash_eur"]
    assert free["optimum_end_soc_kwh"] < 5.0 - 0.5


def test_ac8_no_grid_charge_binds():
    out = opt(no_grid_charge=True)
    assert out["optimum_cash_eur"] == pytest.approx(0.4, abs=1e-4)  # all load imported
    assert out["optimum_cash_eur"] > HAND


def test_ac8_no_export_binds():
    surplus = {
        "load_kwh": [0.0] * 4,
        "pv_kwh": [1.0] * 4,
        "import_price": [0.30] * 4,
        "export_price": [0.20] * 4,
        "actual_load_kw": [0.0] * 4,
    }
    exporting = opt(**surplus)
    assert exporting["optimum_cash_eur"] == pytest.approx(-0.8, abs=1e-4)
    gated = opt(no_export=True, **surplus)
    assert gated["optimum_cash_eur"] == pytest.approx(0.0, abs=1e-4)


@pytest.mark.parametrize(
    ("gap", "baseline", "optimum_eur", "expected", "flagged"),
    [
        (1.0, 5.0, 3.0, 50.0, False),
        (1.0, 3.005, 3.0, None, True),
        (1.0, 3.0, 3.0, None, True),
        (1.0, 2.0, 3.0, None, True),
        (None, 5.0, 3.0, None, False),
    ],
)
def test_ac9_gap_percent_and_tiny_denominator(
    gap, baseline, optimum_eur, expected, flagged
):
    flags: list[str] = []
    got = optimum.gap_percent(gap, baseline, optimum_eur, flags)
    assert got == (pytest.approx(expected) if expected is not None else None)
    assert ("saving_below_threshold" in flags) is flagged


def test_ac9_cli_reports_gap_in_eur_and_percent(tmp_path, capsys):
    p = write_case(tmp_path, WIN, flows=standard_flows(), soc=FEASIBLE_SOC)
    assert tool.main(argv(p, "--max-charge-kw", "2", "--max-discharge-kw", "2")) == 0
    rec = _history(p)[0]
    assert rec["actual_minus_optimum_eur"] == pytest.approx(
        rec["actual_eur"] - rec["optimum_eur"]
    )
    saving = rec["baseline_eur"] - rec["optimum_eur"]
    if saving >= 0.01:
        assert rec["actual_gap_pct_of_saving"] == pytest.approx(
            100 * rec["actual_minus_optimum_eur"] / saving
        )
    else:
        assert rec["actual_gap_pct_of_saving"] is None
        assert "saving_below_threshold" in rec["quality"]


def test_ac10_top_three_descending_with_causes():
    window = small_window(6)
    actual = [1.0, 0.5, 0.9, 0.2, 0.4, 0.0]
    best = [0.5, 0.5, 0.1, 0.1, 0.1, 0.1]  # diffs 0.5, 0, 0.8, 0.1, 0.3, -0.1
    top = optimum.top_missed(actual, best, window, ["other"] * 6)
    assert [t["missed_eur"] for t in top] == pytest.approx([0.8, 0.5, 0.3])
    assert [t["quarter_start"] for t in top] == [
        window.quarters[i].isoformat().replace("+00:00", "Z") for i in (2, 0, 4)
    ]
    assert {t["cause"] for t in top} <= set(optimum.CAUSES)


@pytest.mark.parametrize("n_positive", [0, 1, 2])
def test_ac10_fewer_than_three_quarters(n_positive):
    window = small_window(4)
    actual = [1.0 if i < n_positive else 0.0 for i in range(4)]
    top = optimum.top_missed(actual, [0.0] * 4, window, ["other"] * 4)
    assert len(top) == n_positive


BASE = {
    "soc_percent": 50.0,
    "floor_percent": 10.0,
    "max_soc_percent": 95.0,
    "plan_row": None,
    "actual_import_price": 0.30,
    "actual_load_kw": 1.0,
    "actual_pv_kw": 0.0,
}


@pytest.mark.parametrize(
    ("override", "label"),
    [
        (
            {"soc_percent": 10.5, "optimum_discharges": True},
            "reserve_or_gate_constrained",
        ),
        ({"soc_percent": 94.5, "optimum_charges": True}, "soc_headroom"),
        ({"plan_row": {"import_price": 0.10}}, "price_forecast_miss"),
        (
            {"plan_row": {"import_price": 0.30, "house_load_kw": 3.0, "pv_kw": 0.0}},
            "load_or_pv_forecast_miss",
        ),
        (
            {"plan_row": {"import_price": 0.30, "house_load_kw": 1.0, "pv_kw": 0.0}},
            "other",
        ),
        ({}, "other"),
    ],
)
def test_ac10_cause_rules(override, label):
    assert optimum.classify_quarter(**{**BASE, **override}) == label
    assert label in optimum.CAUSES


def test_cli_top_missed_has_causes_from_the_fixed_set(tmp_path, capsys):
    p = write_case(tmp_path, WIN, flows=standard_flows(), soc=FEASIBLE_SOC)
    assert tool.main(argv(p)) == 0
    rec = _history(p)[0]
    top = rec["top_missed_quarters"]
    assert len(top) <= 3
    assert [t["missed_eur"] for t in top] == sorted(
        (t["missed_eur"] for t in top), reverse=True
    )
    assert all(t["cause"] in optimum.CAUSES for t in top)


def test_ac11_without_highspy_exit_zero_and_fields_intact(
    tmp_path, monkeypatch, capsys
):
    solver = import_integration("ems.optimizer.solver")
    monkeypatch.setattr(solver, "highspy_available", lambda: False)
    p = write_case(tmp_path, WIN, flows=standard_flows(), soc=(50.0, 20.0))
    assert tool.main(argv(p)) == 0
    out = capsys.readouterr().out
    rec = _history(p)[0]
    assert rec["optimum_status"] == "unavailable"
    assert rec["optimum_eur"] is None
    assert rec["actual_eur"] == pytest.approx(4.08)
    assert rec["baseline_eur"] == pytest.approx(5.28)
    assert rec["planned_eur"] == pytest.approx(4.0)
    assert "| Optimum (EUR) | n/a |" in out


def test_ac12_history_gains_fields_and_is_appended(tmp_path, capsys):
    p = write_case(tmp_path, WIN, flows=standard_flows(), soc=FEASIBLE_SOC)
    assert tool.main(argv(p)) == 0
    first = Path(p["history"]).read_bytes()
    assert tool.main(argv(p)) == 0
    assert Path(p["history"]).read_bytes().startswith(first)
    rec = _history(p)[1]
    assert rec["schema"] == 1
    for key in (
        "optimum_eur",
        "optimum_status",
        "actual_minus_optimum_eur",
        "actual_gap_pct_of_saving",
        "planned_gap_pct_of_saving",
        "top_missed_quarters",
        "spec_defaults_used",
        "reserve_profile",
        "wear_rule",
    ):
        assert key in rec
    assert not any(k.startswith("_") for k in rec)
    out = capsys.readouterr().out
    assert "Missed quarter" in out or "Optimum status: ok" in out


def test_ac13_cli_with_optimum_runs_without_homeassistant(tmp_path):
    p = write_case(tmp_path, WIN, flows=standard_flows(), soc=FEASIBLE_SOC)
    code = textwrap.dedent(
        f"""
        import runpy, sys
        sys.modules["homeassistant"] = None
        sys.argv = [{str(TOOL)!r}, *{argv(p)!r}]
        runpy.run_path({str(TOOL)!r}, run_name="__main__")
        """
    )
    res = subprocess.run(
        [sys.executable, "-I", "-c", code], capture_output=True, text=True, cwd=REPO
    )
    assert res.returncode == 0, res.stderr
    rec = _history(p)[0]
    assert rec["optimum_status"] == "ok"
    assert isinstance(rec["optimum_eur"], float)
    assert "homeassistant" not in res.stderr


def test_ac14_no_solver_availability_prefix_names():
    prefix = "high" + "s_"
    pattern = re.compile(rf"\b{prefix}\w*")
    files = [
        *REPO.joinpath("tools", "daily_performance_lib").glob("*.py"),
        REPO / "tools" / "daily_performance.py",
        *REPO.joinpath("tests", "tools").glob("*.py"),
    ]
    assert files
    for path in files:
        assert not pattern.findall(path.read_text(encoding="utf-8")), path


def _gapped(n, **kw):
    price = [0.10] * (n // 2) + [0.40] * (n - n // 2)
    base = {
        "window": small_window(n),
        "import_price": price,
        "export_price": [0.0] * n,
        "load_kwh": [0.4] * n,
        "pv_kwh": [0.0] * n,
        "actual_cash": [0.0] * n,
        "soc_percent": [50.0] * n,
        "actual_load_kw": [1.6] * n,
    }
    base.update(kw)
    return opt(**base)


def test_gaps_one_missing_load_quarter_is_filled_and_flagged():
    out = opt(load_kwh=[0.4, None, 0.4, 0.4])
    assert out["optimum_status"] == "ok"
    assert "gaps_filled:1" in out["_flags"]
    assert out["optimum_eur"] == pytest.approx(opt()["optimum_eur"])


def test_gaps_complete_window_unchanged_and_unflagged():
    out = opt()
    assert out["optimum_status"] == "ok"
    assert not any(f.startswith("gaps_filled") for f in out["_flags"])


def test_gaps_longer_than_max_fill_is_incomplete():
    out = _gapped(12, load_kwh=[0.4] * 4 + [None] * 3 + [0.4] * 5)
    assert out["optimum_status"] == "incomplete_data"


def test_gaps_more_than_threshold_is_incomplete():
    load = [0.4, None, 0.4, None, 0.4, None, 0.4, None, 0.4, None, 0.4, 0.4]
    assert _gapped(12, load_kwh=load)["optimum_status"] == "ok"
    pv = [0.0, None, 0.0, None, 0.0, None, 0.0, None] + [0.0] * 4
    out = _gapped(12, load_kwh=load, pv_kwh=pv)
    assert out["optimum_status"] == "incomplete_data"


def test_fill_gaps_rule():
    assert optimum.fill_gaps([1.0, None, None, 4.0], 2, interpolate=True) == (
        [1.0, 2.0, 3.0, 4.0],
        2,
    )
    assert optimum.fill_gaps([1.0, None, 4.0], 2, interpolate=False) == (
        [1.0, 1.0, 4.0],
        1,
    )
    assert optimum.fill_gaps([None, 2.0, None], 2, interpolate=True) == (
        [2.0, 2.0, 2.0],
        2,
    )
    assert optimum.fill_gaps([None, None, None], 3, interpolate=True) is None


def test_gaps_price_gap_is_carried_forward():
    out = opt(import_price=[0.10, None, 0.40, 0.40])
    assert out["optimum_status"] == "ok"
    assert "gaps_filled:1" in out["_flags"]


@pytest.mark.parametrize("n", [92, 100])
def test_gaps_dst_length_windows_work_with_one_gap(n):
    load = [0.4] * n
    load[n // 2] = None
    out = _gapped(n, load_kwh=load)
    assert out["optimum_status"] == "ok"
    assert "gaps_filled:1" in out["_flags"]


# --- Basis fields: actual and optimum on one cost basis (issue #3225) -------------

FEASIBLE_SOC = (80.0, 56.0)  # actual flows fit the 10 % floor and the end SoC
WEAR_ARGS = ("--wear-eur-per-dc-kwh", "0.05")
PRIVATE_KEYS = ("_opt_import", "_opt_export", "_opt_dc")


def _basis_rec(tmp_path, day, *extra, flows=None, **case):
    p = write_case(tmp_path, day, flows=flows or standard_flows(), **case)
    # These days test the basis formulas, not the optimum check (the optimum
    # may be worse with netting or flows that do not fit): --allow-mismatch.
    assert tool.main(argv(p, "--allow-mismatch", *extra)) == 0
    return _history(p)[-1], p


def test_basis_2026_has_netting_credit_on_both_sides(tmp_path):
    rec, _ = _basis_rec(tmp_path, "2026-06-10", *WEAR_ARGS, soc=FEASIBLE_SOC)
    assert rec["actual_basis_netting_eur"] > 0
    assert rec["optimum_basis_netting_eur"] >= 0
    assert rec["actual_basis_eur"] == pytest.approx(
        rec["actual_basis_cash_eur"]
        - rec["actual_basis_netting_eur"]
        + rec["wear_actual_eur"]
    )
    assert rec["optimum_basis_eur"] == pytest.approx(
        rec["optimum_basis_cash_eur"]
        - rec["optimum_basis_netting_eur"]
        + rec["wear_opt_eur"]
    )


def test_basis_2027_has_no_netting_credit(tmp_path):
    rec, _ = _basis_rec(tmp_path, WIN, *WEAR_ARGS, soc=FEASIBLE_SOC)
    assert rec["actual_basis_netting_eur"] == 0.0
    assert rec["optimum_basis_netting_eur"] == 0.0
    assert rec["actual_netting_credit_eur"] == 0.0


def test_basis_wear_is_rate_times_dc_discharge(tmp_path):
    rec, _ = _basis_rec(tmp_path, WIN, *WEAR_ARGS, soc=FEASIBLE_SOC)
    # standard_flows: 48 quarters x 0.1 kWh discharge
    assert rec["wear_actual_eur"] == pytest.approx(0.05 * 4.8)
    assert rec["wear_opt_eur"] == pytest.approx(0.05 * rec["optimum_dc_discharge_kwh"])
    assert rec["wear_opt_eur"] > 0


@pytest.mark.parametrize("day", ["2026-06-10", WIN])
def test_basis_difference_identity_with_export_above_import(tmp_path, day):
    # export price above import price: the actual side must be clamped
    rec, _ = _basis_rec(
        tmp_path,
        day,
        *WEAR_ARGS,
        soc=FEASIBLE_SOC,
        import_price=0.20,
        export_price=0.35,
    )
    raw_actual_cash = rec["actual_eur"] + rec["actual_netting_credit_eur"]
    clamp = rec["actual_basis_cash_eur"] - raw_actual_cash
    assert clamp > 0  # lower export price: the clamp really changes the cash
    assert rec["optimum_basis_cash_eur"] == pytest.approx(rec["optimum_cash_eur"])
    netting = rec["actual_netting_credit_eur"] - rec["actual_basis_netting_eur"]
    netting_opt = rec["optimum_basis_netting_eur"]
    diff_old = rec["actual_eur"] - rec["optimum_eur"]
    wear = rec["wear_actual_eur"] - (rec["wear_opt_eur"] - rec["extra_wear_eur"])
    # the optimum already carries extra_wear_eur; the basis charges both sides
    expected = diff_old + clamp + netting + netting_opt + wear
    assert rec["actual_basis_eur"] - rec["optimum_basis_eur"] == pytest.approx(
        expected, abs=1e-6
    )
    assert rec["wear_actual_eur"] > 0


def test_basis_keeps_old_fields_and_hides_private_keys(tmp_path):
    rec, _ = _basis_rec(tmp_path, WIN, soc=FEASIBLE_SOC)
    assert rec["actual_minus_optimum_eur"] == pytest.approx(
        rec["actual_eur"] - rec["optimum_eur"]
    )
    assert not any(k in rec for k in PRIVATE_KEYS)
    assert not any(k.startswith("_") for k in rec)


@pytest.mark.parametrize("day", ["2027-03-27", "2026-10-24"])
def test_basis_dst_day_matches_normal_day_per_quarter(tmp_path, day):
    flows = {
        "load": lambda i: 0.4,
        "pv": lambda i: 0.0,
        "battery_discharge": lambda i: 0.1,
        "battery_charge": lambda i: 0.0,
        "grid_import": lambda i: 0.3,
        "grid_export": lambda i: 0.0,
    }
    ref, _ = _basis_rec(
        _mk(tmp_path / "ref"), "2027-03-10", *WEAR_ARGS, flows=flows, soc=FEASIBLE_SOC
    )
    dst, _ = _basis_rec(
        _mk(tmp_path / "dst"), day, *WEAR_ARGS, flows=flows, soc=FEASIBLE_SOC
    )
    assert dst["quarters"] != ref["quarters"]
    for key in ("actual_basis_cash_eur", "wear_actual_eur", "actual_basis_eur"):
        assert dst[key] / dst["quarters"] == pytest.approx(
            ref[key] / ref["quarters"], rel=1e-6
        )


def _mk(path):
    path.mkdir(parents=True, exist_ok=True)
    return path


# --- Self-check: optimum worse than actual (issue #3226) --------------------------


def _worsen_optimum(monkeypatch, delta):
    """Make the optimum cost `delta` EUR more than it really does on the basis."""
    real = tool._add_basis

    def fake(rec, *a, **kw):
        real(rec, *a, **kw)
        rec["optimum_basis_eur"] += delta

    monkeypatch.setattr(tool, "_add_basis", fake)


def test_worse_optimum_exits_2_after_writing_output(tmp_path, capsys, monkeypatch):
    _worsen_optimum(monkeypatch, 5.0)
    p = write_case(tmp_path, WIN, flows=standard_flows(), soc=FEASIBLE_SOC)
    assert tool.main(argv(p, *WEAR_ARGS)) == 2
    cap = capsys.readouterr()
    assert "optimum_worse_than_actual" in cap.err
    for part in ("cash", "netting", "wear"):
        assert part in cap.err
    assert "Optimum" in cap.out  # markdown was written first
    rec = _history(p)[-1]
    assert "optimum_worse_than_actual" in rec["quality"]
    assert not any(k.startswith("_") for k in rec)


def test_worse_optimum_allow_mismatch_downgrades_to_flag(tmp_path, capsys, monkeypatch):
    _worsen_optimum(monkeypatch, 5.0)
    p = write_case(tmp_path, WIN, flows=standard_flows(), soc=FEASIBLE_SOC)
    assert tool.main(argv(p, *WEAR_ARGS, "--allow-mismatch")) == 0
    assert capsys.readouterr().err == ""
    assert "optimum_worse_than_actual" in _history(p)[-1]["quality"]


def _seed_and_spy(monkeypatch):
    """Seed a hugely worse optimum before the real check runs; count the calls."""
    real = tool._check_optimum_not_worse
    calls = []

    def fake(rec, flags):
        rec.update(
            actual_basis_eur=1.0,
            optimum_basis_eur=100.0,
            actual_basis_cash_eur=1.0,
            optimum_basis_cash_eur=100.0,
            actual_basis_netting_eur=0.0,
            optimum_basis_netting_eur=0.0,
            wear_actual_eur=0.0,
            wear_opt_eur=0.0,
        )
        calls.append(1)
        real(rec, flags)

    monkeypatch.setattr(tool, "_check_optimum_not_worse", fake)
    return calls


def test_worse_basis_is_not_checked_when_optimum_status_not_ok(
    tmp_path, capsys, monkeypatch
):
    calls = _seed_and_spy(monkeypatch)
    p = write_case(
        tmp_path, WIN, flows=standard_flows(), soc=FEASIBLE_SOC, capacity=None
    )
    assert tool.main(argv(p)) == 0
    rec = _history(p)[-1]
    assert rec["optimum_status"] == "no_capacity"
    assert calls == []  # the check sits behind the status guard
    assert "optimum_worse_than_actual" not in rec["quality"]
    assert capsys.readouterr().err == ""


def test_seeded_worse_basis_is_flagged_when_optimum_status_ok(
    tmp_path, capsys, monkeypatch
):
    """Positive control for the test above: the same seed fails on an ok status."""
    calls = _seed_and_spy(monkeypatch)
    p = write_case(tmp_path, WIN, flows=standard_flows(), soc=FEASIBLE_SOC)
    assert tool.main(argv(p)) == 2
    assert calls == [1]
    assert "optimum_worse_than_actual" in capsys.readouterr().err


def test_worse_optimum_within_tolerance_is_not_flagged(tmp_path, monkeypatch):
    p = write_case(tmp_path, WIN, flows=standard_flows(), soc=FEASIBLE_SOC)
    assert tool.main(argv(p, *WEAR_ARGS)) == 0
    rec = _history(p)[-1]
    gap = rec["actual_basis_eur"] - rec["optimum_basis_eur"]
    (tmp_path / "b").mkdir()
    p2 = write_case(tmp_path / "b", WIN, flows=standard_flows(), soc=FEASIBLE_SOC)
    _worsen_optimum(monkeypatch, gap + 0.009)
    assert tool.main(argv(p2, *WEAR_ARGS)) == 0
    assert "optimum_worse_than_actual" not in _history(p2)[-1]["quality"]


# --- Regression: optimum <= actual on the same basis (issue #3227) ----------------

TOL = 0.01
SMALL_BATTERY_KWH = 2.0
SMALL_BATTERY_SOC = (80.0, 44.0)  # the actual 0.72 kWh of discharge fits 2 kWh


def _two_tariff_flows():
    """Dear first half with a little battery use, cheap second half with PV export."""
    first = lambda i: i < 48  # noqa: E731
    return {
        "load": lambda i: 0.4 if first(i) else 0.2,
        "pv": lambda i: 0.0 if first(i) else 0.3,
        "battery_discharge": lambda i: 0.015 if first(i) else 0.0,
        "battery_charge": lambda i: 0.0,
        "grid_import": lambda i: 0.385 if first(i) else 0.0,
        "grid_export": lambda i: 0.0 if first(i) else 0.1,
    }


def _tariff_rec(tmp_path, day, *, imp, exp, extra=()):
    """One synthetic day: price (import, export) per half of the day."""
    p = write_case(
        tmp_path,
        day,
        flows=_two_tariff_flows(),
        soc=SMALL_BATTERY_SOC,
        capacity=SMALL_BATTERY_KWH,
    )
    prices = json.loads(Path(p["prices"]).read_text())
    for i, row in enumerate(prices):
        half = 0 if i < 48 else 1
        row["import_eur_kwh"], row["export_eur_kwh"] = imp[half], exp[half]
    Path(p["prices"]).write_text(json.dumps(prices))
    assert tool.main(argv(p, *WEAR_ARGS, *extra)) == 0  # exit 2 = optimum worse
    return _history(p)[-1]


def _assert_not_worse(rec):
    assert rec["optimum_status"] == "ok"
    assert rec["optimum_basis_eur"] <= rec["actual_basis_eur"] + TOL
    assert "optimum_worse_than_actual" not in rec["quality"]
    assert rec["wear_actual_eur"] > 0  # 0.72 kWh discharged at 0.05 EUR/kWh
    assert rec["wear_opt_eur"] > 0


def test_optimum_not_worse_2026_with_netting_and_wear(tmp_path):
    rec = _tariff_rec(tmp_path, "2026-06-10", imp=(0.40, 0.10), exp=(0.05, 0.05))
    _assert_not_worse(rec)
    assert rec["actual_basis_netting_eur"] > 0
    assert rec["optimum_basis_netting_eur"] > 0


def test_optimum_not_worse_2027_without_netting(tmp_path):
    rec = _tariff_rec(tmp_path, "2027-03-10", imp=(0.40, 0.10), exp=(0.05, 0.05))
    _assert_not_worse(rec)
    assert rec["actual_basis_netting_eur"] == 0.0
    assert rec["optimum_basis_netting_eur"] == 0.0


@pytest.mark.parametrize("day", ["2026-06-10", "2027-03-10"])
def test_optimum_not_worse_with_export_above_import(tmp_path, day):
    rec = _tariff_rec(tmp_path, day, imp=(0.30, 0.20), exp=(0.40, 0.40))
    _assert_not_worse(rec)
    # actual side: the export price is clamped to the import price (0.20)
    imported = 0.385 * 48 * 0.30
    exported = 4.8 * 0.20
    assert rec["actual_basis_cash_eur"] == pytest.approx(imported - exported)
    # optimum side: the basis cash is the optimum's own clamped cash
    assert rec["optimum_basis_cash_eur"] == pytest.approx(rec["optimum_cash_eur"])
