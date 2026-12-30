"""Tests for the read-only benchmark execution model (synthetic values only)."""

from __future__ import annotations

import ast
import importlib.util
import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
DIR = ROOT / "benchmarks" / "execution-model"
SPEC = importlib.util.spec_from_file_location(
    "execution_model", DIR / "execution_model.py"
)
em = importlib.util.module_from_spec(SPEC)
sys.modules["execution_model"] = em
SPEC.loader.exec_module(em)

EXAMPLE = json.loads((DIR / "example_input.json").read_text(encoding="utf-8"))


def cfg(**kw):
    data = {k: v for k, v in EXAMPLE.items() if not k.startswith("_")}
    data.update(kw)
    return em.config_from_dict(data)


def night(n, kw=4.0, price=0.3):
    return [{"quarter": i, "battery_kw": kw, "price_eur_kwh": price} for i in range(n)]


def test_soc_never_below_floor_with_greedy_plan() -> None:
    # a low synthetic regime keeps the configured floor the binding one
    c = em.ModelConfig(
        capacity_kwh=10,
        max_charge_kw=4,
        max_discharge_kw=40,
        start_soc_pct=90,
        floor_pct=20,
        inverter_cutoff_pct=7,
        regime_levels=(10,),
        regime=10,
        replan_every_quarters=1,
        cooldown_quarters=0,
    )
    out = em.simulate(c, night(20, kw=40.0))
    assert out["effective_floor_pct"] == 20
    assert all(r["soc_pct"] >= 20 - 1e-9 for r in out["quarters"])
    assert out["quarters"][-1]["soc_pct"] == pytest.approx(20)
    assert "reserve_floor" in out["quarters"][-1]["limited_by"]
    assert out["label"] == "simulated"


def test_inverter_cutoff_is_a_floor_even_if_floor_is_lower() -> None:
    c = cfg(floor_pct=1.0, inverter_cutoff_pct=12.0, regime=3, regime_levels=[3, 30])
    assert c.effective_floor_pct == 12.0


@pytest.mark.parametrize("level", EXAMPLE["regime_levels"])
def test_each_regime_reserve_limits_discharge(level: int) -> None:
    c = cfg(
        regime=level, start_soc_pct=100.0, max_discharge_kw=40.0, cooldown_quarters=0
    )
    out = em.simulate(c, night(30, kw=40.0))
    assert out["effective_floor_pct"] >= level
    assert min(r["soc_pct"] for r in out["quarters"]) >= level - 1e-9
    # discharged energy equals the usable energy above the reserve
    assert out["total_executed_kwh"] == pytest.approx(10.0 * (100 - level) / 100)


def test_regime_must_be_in_levels() -> None:
    with pytest.raises(ValueError, match="regime"):
        cfg(regime=50)


def test_dispatch_limit_cut_is_reported_as_deviation() -> None:
    c = cfg(max_discharge_kw=2.0, regime=30, start_soc_pct=100.0)
    out = em.simulate(c, night(1, kw=4.0))
    row = out["quarters"][0]
    assert row["executed_kwh"] == pytest.approx(0.5)
    assert row["deviation_kwh"] == pytest.approx(0.5)
    assert row["limited_by"] == ["dispatch_limit"]
    assert row["cost_eur"] == pytest.approx(-0.5 * 0.3)


def test_cooldown_cuts_direction_change() -> None:
    c = cfg(cooldown_quarters=2, regime=30, start_soc_pct=60.0)
    plan = night(1, kw=-2.0) + night(1, kw=2.0) + night(1, kw=2.0) + night(1, kw=2.0)
    out = em.simulate(c, plan)
    ex = [r["executed_kwh"] for r in out["quarters"]]
    assert ex[0] < 0
    assert ex[1] == 0 and "cooldown" in out["quarters"][1]["limited_by"]
    assert out["quarters"][1]["deviation_kwh"] == pytest.approx(0.5)
    assert ex[2] > 0  # cooldown elapsed


def test_replan_cadence_holds_the_setpoint() -> None:
    c = cfg(
        replan_every_quarters=2, cooldown_quarters=0, regime=30, start_soc_pct=100.0
    )
    plan = [
        {"battery_kw": 1.0, "price_eur_kwh": 0.2},
        {"battery_kw": 3.0, "price_eur_kwh": 0.2},
        {"battery_kw": 2.0, "price_eur_kwh": 0.2},
    ]
    out = em.simulate(c, plan)
    ex = [r["executed_kwh"] for r in out["quarters"]]
    assert ex == pytest.approx([0.25, 0.25, 0.5])
    assert out["quarters"][1]["limited_by"] == ["replan_cadence"]
    assert out["quarters"][1]["deviation_kwh"] == pytest.approx(0.5)


def test_charge_is_capped_by_capacity_and_input_validation() -> None:
    c = cfg(start_soc_pct=95.0, max_charge_kw=40.0, regime=30)
    out = em.simulate(c, night(1, kw=-40.0))
    assert out["quarters"][0]["soc_pct"] == pytest.approx(100.0)
    assert "capacity" in out["quarters"][0]["limited_by"]
    with pytest.raises(ValueError, match="capacity"):
        cfg(capacity_kwh=0)
    with pytest.raises(ValueError, match="replan"):
        cfg(replan_every_quarters=0)
    with pytest.raises(KeyError):
        em.config_from_dict({"capacity_kwh": 1})
    assert em.simulate(cfg(), [])["quarters"] == []


def test_example_regime_levels_cover_backup_reserve_target_level() -> None:
    pytest.importorskip("homeassistant")
    from custom_components.alpha_ems_manager import backup_reserve

    for pct in (5, 30, 35, 55, 79, 100):
        level = backup_reserve.target_level(pct, 5)
        assert level in EXAMPLE["regime_levels"] or level < min(
            EXAMPLE["regime_levels"]
        )


def test_module_imports_no_service_caller_or_register_writer() -> None:
    forbidden = {
        "alphaess_adapter",
        "solcast_source",
        "easee_write",
        "ev_adapter",
        "boiler_write",
        "airco_write",
        "outage_write",
        "backup_reserve",
        "weather_source",
        "homeassistant",
        "custom_components",
    }
    tree = ast.parse((DIR / "execution_model.py").read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        names = []
        if isinstance(node, ast.Import):
            names = [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom):
            names = [node.module or ""] + [a.name for a in node.names]
        for name in names:
            assert not (set(name.split(".")) & forbidden), name


def test_no_literal_owner_floor_or_private_files() -> None:
    src = (DIR / "execution_model.py").read_text(encoding="utf-8")
    assert not re.search(r"(?<![\w.])10(\.0)?(?![\w.])", src)
    names = [p.name for p in DIR.iterdir() if p.is_file()]
    assert not [n for n in names if re.fullmatch(r"calibration\..*\.json", n)]
    assert sorted(names) == [
        "ASSUMPTIONS.md",
        "example_input.json",
        "execution_model.py",
    ] or set(names) <= {
        "ASSUMPTIONS.md",
        "example_input.json",
        "execution_model.py",
        "__pycache__",
    }


def test_cli_runs_on_private_style_paths(tmp_path: Path) -> None:
    plan = tmp_path / "plan.json"
    plan.write_text(json.dumps(night(2, kw=1.0)), encoding="utf-8")
    res = subprocess.run(
        [
            sys.executable,
            str(DIR / "execution_model.py"),
            "--input",
            str(DIR / "example_input.json"),
            "--plan",
            str(plan),
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    assert json.loads(res.stdout)["label"] == "simulated"
