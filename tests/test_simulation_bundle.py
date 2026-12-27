"""Simulation harness core: bundle loader, assumptions, privacy guard, fixture."""

from __future__ import annotations

import importlib
import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
FIXTURE = ROOT / "tests" / "fixtures" / "simulation" / "bundle.csv"

from tools.simulation import assumptions as asm  # noqa: E402
from tools.simulation import bundle as bnd  # noqa: E402
from tools.simulation import fixture as fx  # noqa: E402
from tools.simulation import privacy as prv  # noqa: E402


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
