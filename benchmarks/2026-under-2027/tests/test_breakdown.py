"""Tests of the cost breakdown on a synthetic, seeded fixture (no household data).

The calibration is the generic example file; no clock is read (all timestamps are
fixed inputs); the 2027 tariff comes from the bundled registry.
"""

from __future__ import annotations

import datetime as dt
import json
import random
import sys
from pathlib import Path

import pytest

_BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_BASE / "scripts"))

import breakdown as bd  # noqa: E402
import private_results  # noqa: E402
import strategies as st  # noqa: E402
import tariffs_2027 as t27  # noqa: E402

CAL = st.load_calibration(_BASE / "config" / "calibration.example.json")
START = dt.datetime(2025, 12, 31, 23, 0, tzinfo=dt.UTC)  # 2026-01-01 00:00 local
DAYS = 75  # Jan, Feb, Mar (31+28+16): month sizes in quarters below


def synthetic(seed: int = 7) -> dict:
    rng = random.Random(seed)
    sizes = [("2026-01", 31), ("2026-02", 28), ("2026-03", DAYS - 59)]
    n = DAYS * 96
    starts = [START + dt.timedelta(minutes=15 * i) for i in range(n)]
    market = [rng.uniform(-0.05, 0.25) for _ in range(n)]
    traces = {}
    for name in ("S0", "S3", "J_causal", "S3-pvoracle"):
        tr = {k: [] for k in ("imp", "exp", "charge", "discharge")}
        for _ in range(n):
            tr["imp"].append(rng.choice([0.0, rng.uniform(0, 1.2)]))
            tr["exp"].append(0.0 if tr["imp"][-1] else rng.uniform(0, 0.9))
            tr["charge"].append(rng.uniform(0, 0.5) if name != "S0" else 0.0)
            tr["discharge"].append(rng.uniform(0, 0.5) if name != "S0" else 0.0)
        traces[name] = tr
    months, pos = [], 0
    for month, d in sizes:
        months.append(
            {
                "month": month,
                "start": pos,
                "n": d * 96,
                "modelled_quarters": d * 96 if month == "2026-01" else 0,
            }
        )
        pos += d * 96
    return {
        "starts": [s.isoformat() for s in starts],
        "market": market,
        "months": months,
        "traces": traces,
    }


@pytest.fixture(scope="module")
def result():
    return bd.analyse(synthetic(), CAL)


def independent_total(tr, payload, mode) -> float:
    """Total from the runner's own pieces, not from the breakdown items."""
    regime = t27.load_regime()
    starts = [dt.datetime.fromisoformat(s).astimezone(bd.TZ) for s in payload["starts"]]
    prices = t27.price_quarters(payload["market"], starts, regime)
    variable = t27.variable_cost_eur(tr["imp"], tr["exp"], prices)
    fixed = t27.fixed_items(regime).cost_eur(len(starts) / 96.0)
    return variable + bd.wear_eur(CAL, tr["charge"], tr["discharge"], mode) + fixed


def test_items_sum_to_the_strategy_total(result):
    payload = synthetic()
    for name, s in result["strategies"].items():
        a = s["annual"]
        signed = sum(
            (-1 if k in ("feed_in_revenue", "tax_reduction") else 1) * a[k]
            for k in bd.ITEMS
        )
        assert signed == pytest.approx(a["total"], abs=0.01)
        want = independent_total(payload["traces"][name], payload, s["wear_convention"])
        assert a["total"] == pytest.approx(want, abs=0.01), name


def test_months_and_seasons_add_up_to_the_annual_total(result):
    for s in result["strategies"].values():
        total = s["annual"]["total"]
        assert sum(m["total"] for m in s["months"].values()) == pytest.approx(
            total, abs=0.01
        )
        assert sum(x["total"] for x in s["seasons"].values()) == pytest.approx(
            total, abs=0.01
        )
        assert s["sum_of_months_total"] == pytest.approx(total, abs=0.01)
    # January and February are winter, March is spring in this fixture
    assert set(result["strategies"]["S0"]["seasons"]) == {"winter", "spring"}


def test_tax_reduction_carries_the_vat_surcharge(result):
    fixed = t27.fixed_items(t27.load_regime())
    year = result["strategies"]["S0"]["annual"]["tax_reduction"] * 365 / DAYS
    assert fixed.tax_reduction_eur_year == pytest.approx(628.69, abs=0.01)
    assert year == pytest.approx(628.69, abs=0.01)


def test_s0_has_no_wear_and_joint_uses_discharge_only(result):
    assert result["strategies"]["S0"]["annual"]["wear"] == 0.0
    payload = synthetic()
    tr = payload["traces"]["J_causal"]
    want = CAL.wear_eur_per_dc_kwh * sum(tr["discharge"]) / CAL.eff_discharge
    assert result["strategies"]["J_causal"]["annual"]["wear"] == pytest.approx(want)


def test_import_price_decomposition_is_checked(result):
    payload = synthetic()
    regime = t27.load_regime()
    parts = bd.price_parts(regime)
    starts = [dt.datetime.fromisoformat(s).astimezone(bd.TZ) for s in payload["starts"]]
    prices = t27.price_quarters(payload["market"], starts, regime)
    tr = payload["traces"]["S0"]
    fixed = t27.fixed_items(regime)
    assert parts["purchase_fee_excl"] == pytest.approx(0.01815 / 1.21, abs=1e-6)
    bad = list(prices)
    bad[5] = t27.QuarterPrice(starts[5], 0.0, prices[5].import_price + 0.01, 0.0)
    with pytest.raises(ValueError, match="decomposition"):
        bd.decompose(tr, payload["market"], bad, parts, fixed, CAL, "runner")
    with pytest.raises(ValueError, match="same quarters"):
        bd.decompose(tr, payload["market"][:-1], prices, parts, fixed, CAL, "runner")
    with pytest.raises(ValueError, match="wear mode"):
        bd.wear_eur(CAL, [1.0], [1.0], "nope")


def test_negative_price_effect_is_the_floored_difference(result):
    q = result["strategies"]["S3"]["negative_prices"]
    payload = synthetic()
    assert q["negative_quarters"] == sum(1 for m in payload["market"] if m < 0)
    assert q["negative_quarters"] > 0
    assert q["effect_eur"] == pytest.approx(
        q["variable_cost_in_negative_quarters_eur"]
        - q["variable_cost_if_market_floored_at_zero_eur"]
    )
    # no negative quarter: zero effect
    regime = t27.load_regime()
    starts = [dt.datetime.fromisoformat(s).astimezone(bd.TZ) for s in payload["starts"]]
    pos = [abs(m) for m in payload["market"]]
    ps = t27.price_quarters(pos, starts, regime)
    zero = bd.negative_price_effect(payload["traces"]["S3"], pos, ps, ps)
    assert zero["negative_quarters"] == 0
    assert zero["effect_eur"] == 0.0


def test_pv_forecast_error_effect_splits_modelled_months(result):
    pe = result["pv_forecast_error"]
    by = {p["month"]: p for p in pe["months"]}
    assert by["2026-01"]["kind"].startswith("modelled")
    assert by["2026-02"]["kind"] == "measured"
    s3, pvo = result["strategies"]["S3"], result["strategies"]["S3-pvoracle"]
    assert pe["whole_trace_effect_eur"] == pytest.approx(
        s3["annual"]["total"] - pvo["annual"]["total"]
    )
    assert pe["measured_months_effect_eur"] + pe[
        "modelled_months_effect_eur"
    ] == pytest.approx(pe["whole_trace_effect_eur"], abs=0.01)


def test_uncertainty_effects_signs_and_size():
    regime = t27.load_regime()
    parts, fixed = bd.price_parts(regime), t27.fixed_items(regime)
    e = bd.uncertainty_effects(1000.0, 500.0, 365.0, parts, fixed)
    assert e["purchase_fee_is_excl_vat"] == pytest.approx(
        1000 * 0.0182 * 0.21 + 1000 * (0.0182 - 0.01815), abs=0.01
    )
    assert e["fixed_fee_7.00_instead_of_7.25"] == pytest.approx(-3.0)
    # no per-kWh feed-in cost effect: it would reveal the yearly export (D-0488)
    assert not any(k.startswith("feed_in_costs") for k in e)
    assert e["tax_reduction_without_vat"] == pytest.approx(109.11, abs=0.01)


def test_render_and_guard_keep_private_things_out(result):
    result = dict(result)
    result["official_check"] = {
        n: {"official_total_eur": 0.0, "diff_eur": 0.0} for n in result["strategies"]
    }
    meta = dict.fromkeys(
        ("calibration_sha256", "prices_sha256", "bundle_sha256", "planner_sha"), "x"
    )
    meta["end_soc_frac"] = 0.5
    text = bd.render(result, meta)
    assert "| S3 |" in text
    bd.guard(result)
    with pytest.raises(ValueError, match="private identifier"):
        bd.guard({"x": "sensor.some_private_id"})
    with pytest.raises(ValueError, match="energy keys"):
        bd.guard({"import_kwh": 1.0})
    with pytest.raises(ValueError, match="private identifier"):
        bd.guard({"p": "/scratch/private"})
    json.dumps(result)


def test_committed_breakdown_has_no_energy_keys_and_matches_official():
    data = json.loads(private_results.path("breakdown/breakdown.json").read_text())
    bd.guard(data)
    assert data["max_abs_diff_to_official_eur"] <= 0.01
    assert max(data["items_sum_check"].values()) <= 0.01
