"""Tests of the causal planner variants (horizon x trade margin).

Synthetic seeded fixture only (no household data): four January days of load, PV
and boiler energy and a synthetic price file; the fictional example calibration
(the canonical file is kept outside git; CLI runs use a stand-in canonical copy of
the example, ``fake_canonical``). No clock is read (all timestamps are
fixed inputs).
"""

from __future__ import annotations

import csv
import json
import random
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

_BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_BASE / "scripts"))
sys.path.insert(0, str(_BASE / "runners"))

import calibration_source as cs  # noqa: E402
import causal_variants as cv  # noqa: E402
import private_results  # noqa: E402
import run_joint as rj  # noqa: E402
from calibration_fixtures import REAL_CALIBRATION, install_fake_canonical  # noqa: E402

from tools.simulation.privacy import PrivacyError  # noqa: E402

CAL_FILE = cs.EXAMPLE  # fictional values; the canonical file is outside git
REAL_SHA = cs.CANONICAL_SHA256  # the pin, before any test replaces it
RESULTS = _BASE / "results"
COMMITTED = RESULTS / "causal_variants"
TZ = ZoneInfo("Europe/Amsterdam")
SEED = 20261227
START = datetime(2026, 1, 4, 23, 0, tzinfo=UTC)  # Mon 2026-01-05 00:00 local
DAYS = 4
COLS = (
    "timestamp,pv_kwh,house_load_kwh,house_metered_kwh,base_load_kwh,ev_kwh,"
    "boiler_kwh,airco_kwh,grid_import_kwh,grid_export_kwh,temp_c,simulated"
)
# the last local day (Thu 8 Jan) is published at 13:00 local on Wed 7 Jan
SPIKE_DAY = datetime(2026, 1, 8, tzinfo=TZ).date()
PUBLISHED = datetime(2026, 1, 7, 13, 0, tzinfo=TZ)


@pytest.fixture
def fake_canonical(tmp_path, monkeypatch) -> Path:
    """A copy of the example pinned as canonical and set in BENCH_CALIBRATION."""
    return install_fake_canonical(monkeypatch, tmp_path)


def _quarters():
    return [START + timedelta(minutes=15 * q) for q in range(DAYS * 96)]


def write_bundle(path: Path) -> None:
    rng = random.Random(SEED)
    rows = []
    for q, ts in enumerate(_quarters()):
        hour = ts.astimezone(TZ).hour
        pv = round(rng.uniform(0.05, 0.4), 4) if 10 <= hour < 15 else 0.0
        base = 0.25 + (0.35 if 17 <= hour < 21 else 0.0) + rng.uniform(0, 0.1)
        boiler = 0.05 if q >= 96 and 6 <= hour < 9 else 0.0
        vals = [pv, base + boiler, "", base, 0.0, boiler, 0.0, "", "", 5.0, 0]
        rows.append([ts.strftime("%Y-%m-%dT%H:%M:%SZ"), *vals])
    with path.open("w", newline="") as fh:
        fh.write(COLS + "\n")
        csv.writer(fh, lineterminator="\n").writerows(rows)


def write_prices(path: Path, spike: float = 0.0) -> None:
    """Seeded market prices with a varying daily spread; ``spike`` is added to
    every quarter of the last day (the day published on Wed 13:00)."""
    rng = random.Random(SEED + 1)
    day_spread = [rng.uniform(0.02, 0.12) for _ in range(DAYS + 1)]
    with path.open("w", newline="") as fh:
        w = csv.writer(fh, lineterminator="\n")
        w.writerow(["utc_start", "local_start", "price_eur_per_kwh_excl_vat", "source"])
        for ts in _quarters():
            local = ts.astimezone(TZ)
            d = (local.date() - START.astimezone(TZ).date()).days
            night = local.hour < 6
            evening = 17 <= local.hour < 21
            m = 0.08 + (day_spread[d] if evening else 0.0) - (0.03 if night else 0.0)
            m += rng.uniform(-0.005, 0.005)
            if local.date() == SPIKE_DAY:
                m += spike
            w.writerow(
                [ts.strftime("%Y-%m-%dT%H:%M:%SZ"), local.isoformat(), f"{m:.5f}", "x"]
            )


@pytest.fixture(scope="module")
def fixture_dir(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("cv")
    write_bundle(tmp / "bundle.csv")
    write_prices(tmp / "prices.csv")
    write_prices(tmp / "prices_spike.csv", spike=2.0)
    return tmp


def _env(fixture_dir, prices="prices.csv"):
    whole, spec, sub, jobs = cv.load_timeline(
        fixture_dir / "bundle.csv", CAL_FILE, fixture_dir / prices
    )
    return rj.Env(whole, spec, sub), spec, jobs, whole


def _run_recorded(fixture_dir, prices, horizon_h, margin=0.0):
    """Trace plus, per LP call, (decision time local, import prices it saw)."""
    env, _, _, whole = _env(fixture_dir, prices)
    view = env.mc["view"]
    bound = []
    original_bind = view.bind

    def bind(i):
        bound.append(whole["starts"][i].astimezone(TZ))
        return original_bind(i)

    view.bind = bind
    seen = []
    tr, meta = cv.run_variant_trace(env, horizon_h, margin, record=seen)
    # one bind per re-plan; a hard-end re-plan may solve more than once
    assert len(seen) >= meta["replans"] == len(bound)
    return tr, env, bound, seen


# ------------------------------------------------------------------ causality


@pytest.mark.parametrize("horizon_h", [24, 48])
def test_no_variant_sees_a_price_before_its_publication(fixture_dir, horizon_h):
    """Day 4 gets +2 EUR/kWh. Until it is published (Wed 13:00 local) no plan of
    either horizon may contain it, the plans and the executed trace must equal
    the run without the spike; after publication the plans must see it."""
    base_tr, env, bound_a, seen_a = _run_recorded(fixture_dir, "prices.csv", horizon_h)
    tr, _, bound, seen = _run_recorded(fixture_dir, "prices_spike.csv", horizon_h)
    assert bound == bound_a
    before = [i for i, t in enumerate(bound) if t < PUBLISHED]
    after = [i for i, t in enumerate(bound) if t >= PUBLISHED]
    assert before and after
    # the horizon reaches into the unpublished day before publication
    n_q = horizon_h * 4
    assert any(
        (PUBLISHED - bound[i]) < timedelta(minutes=15 * n_q) - timedelta(hours=11)
        for i in before
    )
    for i in before:
        assert max(seen[i]) < 1.0, f"unpublished price seen at {bound[i]}"
        assert seen[i] == seen_a[i]
    assert any(max(seen[i]) > 2.0 for i in after), "published spike never planned"
    cut = sum(1 for s in env.starts if s.astimezone(TZ) < PUBLISHED)
    assert tr.charge[:cut] == base_tr.charge[:cut]
    assert tr.discharge[:cut] == base_tr.discharge[:cut]
    assert tr.boiler[:cut] == base_tr.boiler[:cut]


def test_a_price_lookup_beyond_publication_raises(fixture_dir):
    env, *_ = _env(fixture_dir)
    bp = env.mc["view"].bind(env.job["idx"][0])
    with pytest.raises(cv.st.LookaheadError):
        bp.import_price(env.job["idx"][-1])


# ------------------------------------------------------------------ margin


@pytest.fixture(scope="module")
def margin_runs(fixture_dir):
    out = {}
    for m in cv.MARGINS_EUR_KWH:
        env, *_ = _env(fixture_dir)
        tr, meta = cv.run_variant_trace(env, 48, m)
        out[m] = (tr, env, meta)
    return out


def test_margin_zero_trades_at_least_as_often_as_005(margin_runs):
    """Trading = equivalent full charges from the grid (charge - PV used)."""
    gc = {
        m: cv.grid_charge_cycles(tr, env.pv, env.cal)
        for m, (tr, env, _) in margin_runs.items()
    }
    assert gc[0.0] >= gc[0.02] >= gc[0.05]
    # the margin is wired into the plan: 0.05 trades strictly less on this fixture
    assert gc[0.0] > gc[0.05] + 0.1
    assert gc[0.05] >= 0.0
    # the battery's total throughput follows
    cyc = {m: sum(tr.discharge) for m, (tr, _, _) in margin_runs.items()}
    assert cyc[0.0] >= cyc[0.05]


def test_grid_charge_cycles_counts_only_charge_pv_does_not_cover():
    tr = rj.JointTrace(charge=[1.0, 0.5, 0.0], curtail=[0.0, 0.2, 0.0])
    cal = SimpleNamespace(capacity_kwh=10.0, eff_charge=1.0)
    # quarter 1: PV 1.0 covers it; quarter 2: PV used 0.3 of 0.5, 0.2 from the grid
    assert cv.grid_charge_cycles(tr, [1.0, 0.5, 0.0], cal) == pytest.approx(0.02)


def test_every_variant_ends_at_the_start_soc_within_reserve_and_floor(margin_runs):
    for tr, env, _ in margin_runs.values():
        assert tr.soc[-1] == pytest.approx(env.cal.start_soc_kwh, abs=1e-6)
        rj.check_battery(tr, env.cal, env.reserve, env.pv)
        assert min(tr.soc) >= env.cal.floor_kwh - 1e-6


def test_margin_zero_is_j_causal_itself(fixture_dir, margin_runs):
    env, *_ = _env(fixture_dir)
    ref, _ = rj.run_causal(env, horizon_h=48, hard_end=True)
    tr = margin_runs[0.0][0]
    assert tr.charge == ref.charge and tr.discharge == ref.discharge
    assert cv.lp_for(0.0) is rj.joint_lp


def test_planner_lp_is_restored_after_a_run(fixture_dir):
    original = rj.joint_lp
    inside = []

    def fail():
        with cv.planner_lp(0.05):
            inside.append(rj.joint_lp)
            raise RuntimeError("boom")

    with pytest.raises(RuntimeError, match="boom"):
        fail()
    assert inside and inside[0] is not original
    assert rj.joint_lp is original


def test_negative_margin_is_refused():
    with pytest.raises(ValueError, match="margin must be >= 0"):
        cv.lp_for(-0.01)


def _lp_inputs(fixture_dir, steps=96):
    env, spec, *_ = _env(fixture_dir)
    imp = env.imp_p[:steps]
    return env, {
        "pv": env.pv[:steps],
        "base": env.base[:steps],
        "imp_p": imp,
        "exp_p": env.exp_p[:steps],
        "soc0": env.cal.start_soc_kwh,
        "lo_soc": env.reserve[:steps],
        "cal": env.cal,
        "spec": spec,
        "tank0": env.tank0,
        "tank_end": env.tank0,
        "tank_on": env.tank_on[:steps],
        "draw": env.draw[:steps],
        "weeks": [],
        "soc_terminal": ("slope", 0.1),
        "tank_terminal": "min",
    }


def _cash(sol, kw):
    cal = kw["cal"]
    return (
        sum(i * g for i, g in zip(kw["imp_p"], sol["imp"], strict=True))
        - sum(e * x for e, x in zip(kw["exp_p"], sol["exp"], strict=True))
        + cal.wear_eur_per_dc_kwh / cal.eff_discharge * sum(sol["d"])
        + sum(
            i * (b + la)
            for i, b, la in zip(kw["imp_p"], sol["B"], sol["L"], strict=True)
        )
        - kw["soc_terminal"][1] * sol["soc"][-1]
    )


def test_margin_lp_at_zero_equals_the_joint_lp(fixture_dir):
    _, kw = _lp_inputs(fixture_dir)
    a = rj.joint_lp(**kw)
    b = cv.margin_lp(margin=0.0, **kw)
    assert _cash(b, kw) == pytest.approx(_cash(a, kw), abs=1e-5)


def test_margin_lp_charges_the_margin_on_grid_charge_only(fixture_dir):
    _, kw = _lp_inputs(fixture_dir)
    sol = cv.margin_lp(margin=0.02, **kw)
    for c, p, u, g in zip(sol["c"], kw["pv"], sol["cur"], sol["gc"], strict=True):
        assert g >= c - (p - u) - 1e-7
        assert g == pytest.approx(max(0.0, c - (p - u)), abs=1e-6)
    base = rj.joint_lp(**kw)
    # the margin never makes the plan cheaper in cash, and costs margin x gc
    assert _cash(sol, kw) >= _cash(base, kw) - 1e-6


# ------------------------------------------------------------------ outputs


def test_check_output_refuses_energy_entity_ids_and_paths():
    cv.check_output({"variants": {"h24-m002": {"total_cost_eur": 1.0}}})
    cv.check_output({"margin_eur_kwh": 0.02})
    for bad in (
        {"import_kwh": 1.0},
        {"house_kwh": 1.0},
        {"note": "sensor.some_meter"},
        {"note": "/scratch/private/bundle"},
        {"unknown_key": 1},
    ):
        with pytest.raises(PrivacyError):
            cv.check_output(bad)


def test_run_refuses_out_inside_git_and_another_calibration(
    fixture_dir, tmp_path, monkeypatch
):
    bundle = str(fixture_dir / "bundle.csv")
    with pytest.raises(PrivacyError):
        cv.main(["run", "--bundle", bundle, "--out", str(_BASE / "out-test")])
    other = tmp_path / "cal.json"
    other.write_text(CAL_FILE.read_text().replace("10.0", "20.0"))
    args = ["--calibration", str(other), "--out", str(tmp_path / "o")]
    with pytest.raises(SystemExit, match=r"not the canonical"):
        cv.main(["run", "--bundle", bundle, *args])
    monkeypatch.delenv(cs.ENV_VAR, raising=False)
    with pytest.raises(SystemExit, match=r"no calibration file given"):
        cv.main(["run", "--bundle", bundle, "--out", str(tmp_path / "o")])


def test_run_and_table_end_to_end_on_the_fixture(
    fixture_dir, tmp_path, fake_canonical, monkeypatch
):
    """The real CLI path: two parallel batches (calibration from
    ``BENCH_CALIBRATION``, hash checked), then the table."""
    runs = tmp_path / "runs"
    for batch in ("h24-m000,h24-m002,h24-m005", "h48-m000,h48-m002,h48-m005"):
        assert (
            cv.main(
                [
                    "run",
                    "--bundle",
                    str(fixture_dir / "bundle.csv"),
                    "--prices",
                    str(fixture_dir / "prices.csv"),
                    "--out",
                    str(runs),
                    "--variants",
                    batch,
                    "--jobs",
                    "3",
                ]
            )
            == 0
        )
    rep = json.loads((runs / "h48-m000.json").read_text())
    assert "import_kwh" not in json.dumps(rep)
    assert rep["inputs_sha256"]["calibration"] == cv.sha256(fake_canonical)
    # The table checks the runs against the pin and the committed official
    # sources: restore the real pin and relabel the runs as canonical runs.
    monkeypatch.setattr(cs, "CANONICAL_SHA256", REAL_SHA)
    for f in runs.glob("*.json"):
        r = json.loads(f.read_text())
        r["inputs_sha256"]["calibration"] = REAL_SHA
        f.write_text(json.dumps(r))
    rdir = private_results.results_dir("joint.json", "s3.json")
    table = tmp_path / "t"
    args = ["--runs", str(runs), "--out", str(table), "--results-dir", str(rdir)]
    assert cv.main(["table", *args]) == 0
    res = json.loads((table / "causal_variants.json").read_text())
    assert list(res["variants"]) == list(cv.VARIANTS)
    assert (table / "causal_variants.md").read_text() == cv.render_md(res)
    one = dict(json.loads((runs / "h24-m000.json").read_text()))
    one["inputs_sha256"] = {**one["inputs_sha256"], "bundle": "0" * 64}
    all_runs = {p.stem: json.loads(p.read_text()) for p in runs.glob("*.json")}
    with pytest.raises(ValueError, match="different inputs"):
        cv.build_table({**all_runs, "h24-m000": one}, rdir)
    del all_runs["h24-m005"]
    with pytest.raises(ValueError, match="missing"):
        cv.build_table(all_runs, rdir)


def _fake_runs():
    """Six runs on the official months with known totals (synthetic numbers)."""
    joint = json.loads(private_results.path("joint.json").read_text())
    months = [m["month"] for m in joint["monthly"]]
    inputs = {
        "bundle": "b" * 64,
        "prices": "p" * 64,
        "calibration": REAL_SHA,
        "planner_code": {"run_joint": "r" * 64, "causal_variants": "c" * 64},
    }
    runs = {}
    for i, (key, (h, m)) in enumerate(cv.VARIANTS.items()):
        runs[key] = {
            "horizon_h": h,
            "margin_eur_kwh": m,
            "inputs_sha256": inputs,
            "price_known_until_hour": 13,
            "monthly": [
                {
                    "month": mo,
                    "total_cost_eur": 10.0 + i,
                    "adjusted_cost_eur": 10.0,
                    "wear_eur": 1.0,
                    "cycles": 2.0,
                }
                for mo in months
            ],
            "totals": {
                "total_cost_eur": 800.0 + i,
                "adjusted_cost_eur": 800.0 + i,
                "wear_eur": 150.0,
                "cycles": 150.0,
                "end_soc_deviation": 0.0,
                "grid_charge_cycles": 50.0 - i,
                "replans": 8657,
                "terminal_fallbacks": {
                    "soc_equal_tank_equal": 1,
                    "soc_equal_tank_min": 0,
                    "soc_min_tank_min": 0,
                },
            },
        }
    return runs


def _keys(node):
    if isinstance(node, dict):
        for k, v in node.items():
            yield k
            yield from _keys(v)
    elif isinstance(node, list):
        for v in node:
            yield from _keys(v)


def test_table_differences_to_the_official_figures():
    rdir = private_results.results_dir("joint.json", "s3.json")
    res = cv.build_table(_fake_runs(), rdir)
    joint = json.loads((rdir / "joint.json").read_text())["annual"]["totals"]
    s3 = json.loads((rdir / "s3.json").read_text())["annual"]["totals"]["S3"]
    j = joint["J_causal"]["total_cost_eur"]
    v = res["variants"]["h24-m002"]["totals"]
    assert v["vs_J_causal_eur"] == pytest.approx(v["total_cost_eur"] - j)
    assert v["vs_S3_eur"] == pytest.approx(v["total_cost_eur"] - s3["total_cost_eur"])
    assert v["vs_J_perfect_eur"] == pytest.approx(
        v["total_cost_eur"] - joint[cv.J_PERFECT]["total_cost_eur"]
    )
    assert list(res["variants"]) == list(cv.VARIANTS)
    md = cv.render_md(res)
    assert "Not official figures" in md
    assert not [k for k in _keys(res) if "kwh" in k and k != "margin_eur_kwh"]


def test_table_refuses_a_run_that_does_not_end_at_the_start_soc():
    runs = _fake_runs()
    runs["h48-m005"]["totals"]["end_soc_deviation"] = 0.5
    rdir = private_results.results_dir("joint.json", "s3.json")
    with pytest.raises(ValueError, match="start SoC"):
        cv.build_table(runs, rdir)


# ------------------------------------------------------------------ committed


def test_committed_table_is_private_safe_and_complete():
    path = COMMITTED / "causal_variants.json"
    res = json.loads(path.read_text())
    cv.check_output(res)
    assert list(res["variants"]) == list(cv.VARIANTS)
    assert res["calibration_sha256"] == REAL_SHA
    assert abs(res["baseline_check"]["J_causal"]) < 0.005
    for r in res["variants"].values():
        assert abs(r["totals"]["end_soc_deviation"]) < 1e-4
    md = (COMMITTED / "causal_variants.md").read_text()
    assert md == cv.render_md(res)


def test_committed_table_names_the_current_official_sources():
    """``official_sources`` holds the sha256 the manifest records for the private
    ``joint.json`` and ``s3.json`` (no stale hash of an earlier byte version)."""
    res = json.loads((COMMITTED / "causal_variants.json").read_text())
    pinned = private_results.manifest()
    assert res["official_sources"] == {
        "J_causal": pinned[cv.OFFICIAL["J_causal"]],
        "S3": pinned[cv.OFFICIAL["S3"]],
    }
    md = (COMMITTED / "causal_variants.md").read_text()
    for sha in res["official_sources"].values():
        assert sha in md


def test_no_private_strings_in_the_new_files():
    files = [_BASE / "scripts" / "causal_variants.py", *sorted(COMMITTED.glob("*"))]
    for f in files:
        text = f.read_text()
        for marker in ("sensor.", "/in" + "puts/", "/scratch/private"):
            assert marker not in text, (f, marker)


def test_committed_outputs_hold_no_installation_values():
    """No calibration value or its name in the published table (lesson 7b6072b6).

    Key names come from the example (same structure); the values only from the
    real file when ``BENCH_CALIBRATION`` provides it (never written in a test).
    """
    names = [
        k for k in json.loads(CAL_FILE.read_text()) if k not in ("flex", "_comment")
    ]
    assert "reserve_frac" in names  # the guard reads the real key names
    values = []
    if REAL_CALIBRATION is not None:
        real = json.loads(REAL_CALIBRATION.read_text())
        values = [
            str(real["capacity_kwh"]),
            str(real["eff_charge"]),
            str(real["wear_eur_per_dc_kwh"]),
            f"{real['grid_limit_kw']:.1f} kW",
            f"{real['max_charge_kw']:g} kW",
        ]
    for f in sorted(COMMITTED.glob("causal_variants.*")):
        text = f.read_text()
        for name in names:
            assert name not in text, (f, name)
        for value in values:
            assert value not in text, (f, value)


def test_cli_help_runs():
    out = subprocess.run(
        [sys.executable, str(_BASE / "scripts" / "causal_variants.py"), "--help"],
        capture_output=True,
        text=True,
        check=False,
        cwd=_BASE.parent.parent,
    )
    assert out.returncode == 0
