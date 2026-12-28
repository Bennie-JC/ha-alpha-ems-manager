"""Simulation harness core: bundle loader, assumptions, privacy guard, fixture."""

from __future__ import annotations

import importlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
FIXTURE = ROOT / "tests" / "fixtures" / "simulation" / "bundle.csv"
BENCH_RESULTS = ROOT / "benchmarks" / "2026-under-2027" / "results"

from tools.simulation import assumptions as asm  # noqa: E402
from tools.simulation import bundle as bnd  # noqa: E402
from tools.simulation import fixture as fx  # noqa: E402
from tools.simulation import privacy as prv  # noqa: E402


def _private_result(name: str) -> Path:
    """A private benchmark result (not in git, sha256 in results/MANIFEST.md).

    Read from ``BENCH_PRIVATE_RESULTS`` or the git-ignored copy in the benchmark's
    ``results/`` folder; the test skips when the file is absent.
    """
    env = os.environ.get("BENCH_PRIVATE_RESULTS")
    base = Path(env) if env else BENCH_RESULTS
    path = base / name
    if not path.is_file():
        pytest.skip(f"private benchmark result {name} is not in git")
    return path


def _write(tmp_path: Path, lines: list[str]) -> Path:
    p = tmp_path / "b.csv"
    p.write_text("\n".join([",".join(bnd.COLUMNS), *lines]) + "\n", encoding="utf-8")
    return p


def _row(ts: str, *vals: str) -> str:
    vals = vals or ("1", "0", "0.2", "0.05", "1", "0")
    return ",".join((ts, *vals))


# ------------------------------------------------------------------ AC-1


def test_loader_accepts_fixture():
    b = bnd.load_bundle(FIXTURE)
    assert len(b.rows) == 96
    assert re.fullmatch(r"[0-9a-f]{64}", b.sha256)


@pytest.mark.parametrize(
    ("lines", "message"),
    [
        (
            [
                "2026-01-01T00:00:00Z" + ",1,0,0.2,0.05,1,0",
                "2026-01-01T02:00:00Z,1,0,0.2,0.05,1,0",
            ],
            "gap",
        ),
        (["2026-01-01T00:00:00Z,1,0,0.2,0.05,1,0"] * 2, "duplicate"),
        (
            [
                "2026-01-01T01:00:00Z,1,0,0.2,0.05,1,0",
                "2026-01-01T00:00:00Z,1,0,0.2,0.05,1,0",
            ],
            "not increasing",
        ),
        (["2026-01-01T00:00:00Z,nan,0,0.2,0.05,1,0"], "not finite"),
        (["2026-01-01T00:00:00Z,1,inf,0.2,0.05,1,0"], "not finite"),
        (["2026-01-01T00:00:00Z,1,0,abc,0.05,1,0"], "not a number"),
        (["2026-01-01T00:00:00Z,1,0,0.2,0.05,1"], "wrong number of columns"),
        (["2026-01-01T00:00:00Z,-1,0,0.2,0.05,1,0"], "negative"),
        (["2026-01-01T00:00:00,1,0,0.2,0.05,1,0"], "no timezone"),
        (["yesterday,1,0,0.2,0.05,1,0"], "unreadable timestamp"),
        ([], "no rows"),
    ],
)
def test_loader_rejects(tmp_path, lines, message):
    with pytest.raises(bnd.BundleError, match=message):
        bnd.load_bundle(_write(tmp_path, lines))


def test_loader_rejects_bad_header_and_missing_file(tmp_path):
    p = tmp_path / "b.csv"
    p.write_text("a,b\n1,2\n", encoding="utf-8")
    with pytest.raises(bnd.BundleError, match="header"):
        bnd.load_bundle(p)
    with pytest.raises(bnd.BundleError, match="cannot read"):
        bnd.load_bundle(tmp_path / "missing.csv")


# ------------------------------------------------------------------ AC-2, AC-3


def test_assumptions_round_trip_and_every_field(tmp_path):
    a = asm.Assumptions(
        capacity_kwh=10.0,
        tariff_regime="flat",
        wear_eur_per_kwh=0.03,
        efficiency_one_way=0.93,
        reserve_kind="constant_floor",
        reserve_frac=0.3,
        horizon_h=36,
        forecast_source="persistence",
        seed=7,
        max_charge_kw=4.0,
        max_discharge_kw=3.0,
        min_soc=0.12,
        max_soc=0.9,
        start_soc=0.4,
    )
    out = tmp_path / "assumptions.json"
    asm.write_assumptions(a, out)
    data = json.loads(out.read_text())
    assert data == {
        "schema_version": 1,
        "end_soc_value_eur_kwh": 0.1,
        "price_known_until_hour": 13,
        "capacity_kwh": 10.0,
        "tariff_regime": "flat",
        "wear_eur_per_kwh": 0.03,
        "warranty_cycles": 10000,
        "efficiency_one_way": 0.93,
        "reserve_rule": {"kind": "constant_floor", "reserve_frac": 0.3},
        "horizon_h": 36,
        "forecast_source": "persistence",
        "seed": 7,
        "max_charge_kw": 4.0,
        "max_discharge_kw": 3.0,
        "min_soc": 0.12,
        "max_soc": 0.9,
        "start_soc": 0.4,
    }
    assert asm.read_assumptions(out) == a


def test_defaults_follow_production():
    const = (ROOT / "custom_components/alpha_ems_manager/const.py").read_text()
    for name, value in (
        ("DEFAULT_BATTERY_WARRANTY_CYCLES", asm.DEFAULT_WARRANTY_CYCLES),
        ("DEFAULT_BATTERY_INVESTMENT_EUR", asm.DEFAULT_INVESTMENT_EUR),
        ("DEFAULT_BATTERY_SUBSIDY_EUR", asm.DEFAULT_SUBSIDY_EUR),
    ):
        m = re.search(rf"^{name}: Final = ([\d.]+)", const, re.M)
        assert m is not None
        assert float(m.group(1)) == value
    a = asm.parse_args(["--capacity-kwh", "10"])
    assert a.wear_eur_per_kwh == pytest.approx(9750 / 100000)
    assert a.reserve_kind == "production"
    assert a.min_soc >= 0.10


def test_unsupported_schema_version(tmp_path):
    p = tmp_path / "a.json"
    p.write_text(json.dumps({"schema_version": 99}))
    with pytest.raises(asm.AssumptionsError, match="schema_version"):
        asm.read_assumptions(p)


@pytest.mark.parametrize("min_soc", [0.0, 0.05, 0.0999])
def test_min_soc_below_floor_rejected(min_soc):
    with pytest.raises(asm.AssumptionsError, match="min_soc"):
        asm.Assumptions(capacity_kwh=10.0, min_soc=min_soc)
    with pytest.raises(SystemExit):
        asm.parse_args(["--capacity-kwh", "10", "--min-soc", str(min_soc)])


def test_min_soc_at_floor_accepted():
    assert asm.parse_args(["--capacity-kwh", "10", "--min-soc", "0.10"]).min_soc == 0.10


def test_floor_reserve_below_min_soc_rejected():
    with pytest.raises(asm.AssumptionsError, match="constant_floor"):
        asm.Assumptions(
            capacity_kwh=10.0, reserve_kind="constant_floor", reserve_frac=0.05
        )


# ------------------------------------------------------------------ AC-4, AC-5


def test_out_path_inside_git_tree_refused():
    with pytest.raises(prv.PrivacyError):
        asm.write_assumptions(
            asm.Assumptions(capacity_kwh=10.0), ROOT / "assumptions.json"
        )
    assert not (ROOT / "assumptions.json").exists()


def test_privacy_refusals():
    prv.check_sim_output({"assumptions": {"seed": 1}, "2026-01": {"rows": 3}})
    with pytest.raises(prv.PrivacyError):
        prv.check_sim_output({"not_allowed": 1})
    with pytest.raises(prv.PrivacyError):
        prv.check_sim_output({"tool": "sensor.house_power"})
    with pytest.raises(prv.PrivacyError):
        prv.check_sim_output({"rows": [{"nested": 1}]})


def _s3_shaped() -> dict:
    """Same keys and nesting as benchmarks/2026-under-2027/results/s3.json."""
    row = {
        "total_cost_eur": 1.0,
        "variable_cost_eur": 1.0,
        "wear_eur": 0.1,
        "import_kwh": 2.0,
        "export_kwh": 1.0,
        "import_cost_eur": 1.5,
        "export_revenue_eur": 0.5,
        "cycles": 0.1,
        "start_soc_kwh": 5.0,
        "end_soc_kwh": 5.0,
        "min_soc_kwh": 3.0,
        "battery_loss_kwh": 0.2,
    }
    return {
        "schema_version": 1,
        "tariff_regime": "2027",
        "planner": {
            "ref": "79cf2ef",
            "sha": "79cf2ef2c0fb174cd135291f45f1716f094a6711",
            "forecast": "profile",
            "horizon_h": 48,
            "cadence_q": 4,
            "replans": 10,
            "solve_failures": 0,
            "failure_kinds": {},
            "dropped_fields": [],
            "runtime_s": 1.0,
        },
        "assumptions": {
            "calibration_file": "config/calibration.2026.json",
            "calibration_sha256": "0" * 64,
            "tariff_module": "tariffs_2027",
            "tariff_module_sha256": "0" * 64,
            "tariff_registry_sha256": "0" * 64,
            "tariff_commit": "0" * 40,
            "reserve_frac_winter_nov_mar": 0.4,
        },
        "monthly": [{"month": "2026-01", "modelled": True, "strategies": {"S3": row}}],
        "annual": {
            "measured_only": {"S3": {"months": 0}},
            "modelled": {"S3": {"months": 1}},
            "full_year": {"S3": {"months": 1}},
            "totals": {"S3": row},
        },
    }


def test_privacy_accepts_s3_shaped_output_and_benchmark_strategy_keys():
    prv.check_sim_output(_s3_shaped())
    for name in ("S3", "S4", "S5-h24", "S5-m005", "R", "J_causal"):
        prv.check_sim_output({"strategies": {name: {"total_cost_eur": 1.0}}})


JOINT_KEYS = (
    "label",
    "theoretical",
    "causal",
    "net_cost_eur",
    "boiler_kwh",
    "flexible_shifted_kwh",
    "comfort_shortfall_kwh_th",
    "tank_start_th",
    "tank_end_th",
    "tank_min_th",
    "tank_max_th",
    "tank_capacity_th",
    "tank_residual_value_eur",
    "legionella_weeks_done",
    "base_clipped_kwh",
    "boiler_from",
    "ev_modelled",
    "flex",
    "reserve_frac_winter",
    "reserve_frac_other",
    "wear_convention",
    "end_condition",
    "end_soc_target_kwh",
    "terminal_fallbacks",
    "tank_residual_kwh_th",
    "soc_equal_tank_equal",
    "soc_equal_tank_min",
    "soc_min_tank_min",
)


@pytest.mark.parametrize("key", JOINT_KEYS)
def test_privacy_accepts_each_joint_key(key):
    prv.check_sim_output({"strategies": {"J_causal": {key: 1.0}}})


def test_privacy_accepts_the_private_joint_result():
    path = _private_result("joint.json")
    prv.check_sim_output(json.loads(path.read_text(encoding="utf-8")))


@pytest.mark.parametrize(
    "bad",
    [
        {"strategies": {"J_causal": {"house_load_profile": [1.0]}}},
        {"flex": {"ev_charging_profile": [1.0]}},
        {"label": "sensor.house_power"},
        {"tank_note": 1.0},
    ],
)
def test_privacy_still_rejects_unknown_and_entity_shaped_joint_fields(bad):
    with pytest.raises(prv.PrivacyError):
        prv.check_sim_output(bad)


def test_privacy_accepts_the_private_s3_result():
    path = _private_result("s3.json")
    prv.check_sim_output(json.loads(path.read_text(encoding="utf-8")))


def test_privacy_accepts_the_private_s4_result():
    path = _private_result("s4.json")
    prv.check_sim_output(json.loads(path.read_text(encoding="utf-8")))


def test_privacy_rejects_an_unknown_key_next_to_the_equivalence_block():
    with pytest.raises(prv.PrivacyError):
        prv.check_sim_output({"equivalence": {"identical": True, "house_kwh_x": 1}})


@pytest.mark.parametrize(
    "bad",
    [
        # entity-id shaped strings, as a value and as a strategy-like key
        {"planner": {"ref": "sensor.house_power"}},
        {"strategies": {"S3": {"forecast": "sensor.pv_energy"}}},
        {"strategies": {"sensor.s3": {}}},
        {"strategies": {"S5-m0.02": {}}},
        # keys outside the allow-list, also next to and inside an S3 row
        {"not_allowed": 1},
        {"strategies": {"S3": {"house_load_profile": [1.0]}}},
        {"strategies": {"s3": {}}},
        {"strategies": {"S3x": {}}},
        {"strategies": {"S3_house": {}}},
        {"strategies": {"Jx": {}}},
        {"strategies": {"S123": {}}},
    ],
)
def test_privacy_still_rejects_entity_ids_and_unknown_keys(bad):
    with pytest.raises(prv.PrivacyError):
        prv.check_sim_output(bad)


def _variants_shaped() -> dict:
    """Same keys and nesting as benchmarks/2026-under-2027/results/variants.json."""
    row = {"total_cost_eur": 1.0, "cycles": 0.1, "min_soc_kwh": 3.0}
    return {
        "calibration_file": "benchmarks/2026-under-2027/config/calibration.2026.json",
        "calibration_sha256": "0" * 64,
        "planner": {"ref": "79cf2ef", "sha": "0" * 40},
        "variants": {
            "S5-m002": {
                "label": "planner variant",
                "settings": {
                    "horizon_h": 48,
                    "cadence_q": 4,
                    "hurdle_eur_kwh": 0.02,
                    "forecast": "noisy",
                    "sigma": 0.25,
                    "seed": 20261227,
                    "end_soc_frac": 0.5,
                },
                "replans": 10,
                "solve_failures": 0,
                "failure_kinds": {},
                "dropped_fields": [],
                "seconds": 1.0,
            }
        },
        "monthly": [
            {"month": "2026-01", "modelled": True, "strategies": {"S5-m002": row}}
        ],
        "annual": {"totals": {"S5-m002": row}},
        "assumptions": {"end_soc_frac": 0.5},
        "end_soc_check": {
            "S5-m002": {
                "start_soc_kwh": 5.0,
                "end_soc_kwh": 5.0,
                "end_soc_diff_kwh": 0.0,
                "cost_before_correction_eur": 1.0,
                "cost_after_correction_eur": 1.0,
                "correction_price_eur_kwh": 0.28,
            }
        },
        "superseded_free_end": {
            "variants": {"S5-m002": {"label": "planner variant"}},
            "monthly": [{"month": "2026-01", "strategies": {"S5-m002": row}}],
            "annual": {"totals": {"S5-m002": row}},
        },
    }


def test_privacy_accepts_variants_shaped_output_and_the_private_result():
    prv.check_sim_output(_variants_shaped())
    path = _private_result("variants.json")
    prv.check_sim_output(json.loads(path.read_text(encoding="utf-8")))


def _with(path: tuple, value) -> dict:
    out = _variants_shaped()
    node = out
    for key in path[:-1]:
        node = node[key]
    node[path[-1]] = value
    return out


@pytest.mark.parametrize(
    "bad",
    [
        # a variant label or setting that looks like an entity id
        _with(("variants", "S5-m002", "label"), "sensor.house_power"),
        # dotted or upper-case variant names (the old S5-m0.02 spelling)
        _with(("annual", "totals", "S5-m0.02"), {"cycles": 1.0}),
        _with(("annual", "totals", "S5-M002"), {"cycles": 1.0}),
        # new keys stay narrow: nothing household-shaped passes next to them
        _with(("variants", "S5-m002", "house_load_profile"), [1.0]),
        _with(("variants", "S5-m002", "settings", "load_kwh"), 1.0),
        # the superseded block stays as narrow as the rest
        _with(("superseded_free_end", "house_load_profile"), [1.0]),
        _with(("superseded_free_end", "variants", "S5-m0.02"), {}),
    ],
)
def test_privacy_variants_fields_stay_narrow(bad):
    with pytest.raises(prv.PrivacyError):
        prv.check_sim_output(bad)


def test_bundle_sha256_in_record():
    import hashlib

    b = bnd.load_bundle(FIXTURE)
    rec = bnd.bundle_record(b)
    assert rec["bundle_sha256"] == hashlib.sha256(FIXTURE.read_bytes()).hexdigest()
    prv.check_sim_output({"bundle": rec})


# ------------------------------------------------------------------ AC-6


def test_fixture_reproduced_byte_for_byte(tmp_path):
    assert fx.generate_csv().encode() == FIXTURE.read_bytes()
    out = tmp_path / "x.csv"
    assert fx.main([str(out)]) == 0
    assert out.read_bytes() == FIXTURE.read_bytes()
    assert fx.generate_csv(seed=1) != fx.generate_csv()


# ------------------------------------------------------------------ AC-7


def test_namespace_package_import_and_allowlist_unchanged():
    assert not (ROOT / "tools" / "__init__.py").exists()
    before = (
        frozenset(sys.modules["strategy_sim"].ALLOWED_KEYS)
        if "strategy_sim" in sys.modules
        else None
    )
    for name in ("bundle", "assumptions", "privacy"):
        mod = importlib.import_module(f"tools.simulation.{name}")
        assert mod.__name__ == f"tools.simulation.{name}"
    import strategy_sim

    if before is not None:
        assert before == strategy_sim.ALLOWED_KEYS
    assert "schema_version" not in strategy_sim.ALLOWED_KEYS
    assert strategy_sim.ALLOWED_KEYS < prv.SIM_ALLOWED_KEYS


def test_namespace_import_from_clean_interpreter():
    code = (
        "import sys; sys.path.insert(0, '.')\n"
        "from tools.simulation import bundle, assumptions, privacy\n"
        "import strategy_sim\n"
        "assert 'schema_version' not in strategy_sim.ALLOWED_KEYS\n"
        "assert 'schema_version' in privacy.SIM_ALLOWED_KEYS\n"
    )
    r = subprocess.run(
        [sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True
    )
    assert r.returncode == 0, r.stderr


@pytest.mark.parametrize("name", ["split_proof.json", "sensitivity.json"])
def test_privacy_accepts_the_private_proof_and_sensitivity_results(name):
    path = _private_result(name)
    prv.check_sim_output(json.loads(path.read_text(encoding="utf-8")))


def test_privacy_accepts_split_proof_and_sensitivity_shapes():
    prv.check_sim_output(
        {
            "variants": {
                "split_0312": {
                    "parts": 2,
                    "bit_identical": True,
                    "max_abs_trace_diff_kwh": {"imp": 0.0, "soc": 0.0},
                    "end_state_equal": {"soc_kwh": True, "plan_t0": True},
                }
            },
            "runner_comparison": {"diff_vs_runner": {"total_cost_eur": 0.0}},
            "annual_eur": {"load_plus_1cv": {"R": 1.0, "S3": 2.0}},
            "range_eur": {"S3": {"min": 1.0, "max": 2.0}},
        }
    )


@pytest.mark.parametrize(
    "bad",
    [
        {"variants": {"split_0312": {"soc_series": [1.0]}}},
        {"annual_eur": {"load_plus_2cv": {"S3": 1.0}}},
        {"variants": {"split_0312": {"trace": [1.0, 2.0]}}},
        {"runner_comparison": {"path": "sensor.house_power"}},
        {"annual_eur": {"sensor.house_power": {"S3": 1.0}}},
    ],
)
def test_privacy_rejects_series_and_unknown_keys_next_to_proof_keys(bad):
    with pytest.raises(prv.PrivacyError):
        prv.check_sim_output(bad)


def test_privacy_accepts_the_private_combined_result():
    path = _private_result("combined.json")
    doc = json.loads(path.read_text(encoding="utf-8"))
    prv.check_sim_output(doc)
    assert doc["strategies"]["S3"]["status"] == "official"
    assert {r["status"] for r in doc["superseded_free_end"]} == {
        "SUPERSEDED / non-official (free end SoC)"
    }


@pytest.mark.parametrize(
    "bad",
    [
        {"strategies": {"S3": {"by_month": {"2026-01": 1.0}, "trace": [1.0]}}},
        {"strategies": {"S3": {"delta_vs_baseline": {"house": 1.0}}}},
        {"superseded_free_end": [{"label": "sensor.house_power"}]},
    ],
)
def test_privacy_rejects_series_and_entity_ids_in_the_combined_shape(bad):
    with pytest.raises(prv.PrivacyError):
        prv.check_sim_output(bad)
