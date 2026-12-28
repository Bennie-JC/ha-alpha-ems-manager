"""Rule-based strategies S6-night, S7-hold, S8-export (``scripts/rules.py``).

Synthetic seeded fixture only (``fixtures/make_synthetic.py``, seed 7) and the
generic example calibration; the real run's committed aggregates are checked
for shape, privacy and reproducibility of the markdown.
"""

from __future__ import annotations

import dataclasses
import json
import math
import sys
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest

_BASE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_BASE / "scripts"))
sys.path.insert(0, str(_BASE / "fixtures"))

import build_bundle as bb  # noqa: E402
import make_synthetic as ms  # noqa: E402
import private_results  # noqa: E402
import rules  # noqa: E402
import run_benchmark as rb  # noqa: E402
import run_continuous as rc  # noqa: E402
import strategies as st  # noqa: E402

from tools.simulation.privacy import PrivacyError, check_sim_output  # noqa: E402

EXAMPLE = _BASE / "config" / "calibration.example.json"
CAL = st.load_calibration(EXAMPLE)
TZ = CAL.tz
# Crosses 1 Nov: the reserve rises from reserve_frac to the winter reserve.
FIX_START = date(2026, 10, 28)
FIX_DAYS = 6
# the example's end SoC fraction (the CLI default reads it from the calibration)
END = rules.EndParams(json.loads(EXAMPLE.read_text())["end_soc_frac"])
# Private group files the comparison reads (sha256 in results/MANIFEST.md).
COMPARE_FILES = tuple(rules.COMPARE.values())
OFFICIAL_SHA = "1c265280e210803767d3c1f2f32da7a43cc945d39ea6d0833dc0cf3ea40638ff"


@pytest.fixture(scope="module")
def fx(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("rules")
    ms.make(tmp / "data", seed=7, start=FIX_START, days=FIX_DAYS)
    bb.build(tmp / "data", tmp / "data" / "ids.json", tmp / "bundle")
    bundle = tmp / "bundle" / "bundle_15min.csv"
    whole, month_jobs = rules.whole_job(bundle, CAL, rb.DEFAULT_PRICES, 13)
    winter = rc.winter_rule(EXAMPLE)
    return {
        "tmp": tmp,
        "bundle": bundle,
        "whole": whole,
        "month_jobs": month_jobs,
        "winter": winter,
        "local": [s.astimezone(TZ) for s in whole["starts"]],
    }


@pytest.fixture(scope="module")
def doc(fx):
    return rules.run(fx["bundle"], EXAMPLE, results_dir=None)


ALL = {**rules.HEADLINE, **rules.SENSITIVITY}


def _sim(fx, name, params=None, end=END, whole=None):
    return rules.simulate(
        name,
        ALL[name] if params is None else params,
        fx["whole"] if whole is None else whole,
        CAL,
        end,
        fx["winter"],
    )


def _pos(fx, day: date, hour: int, minute: int = 0) -> int:
    ts = datetime(day.year, day.month, day.day, hour, minute, tzinfo=TZ)
    return fx["whole"]["idx"].index(fx["whole"]["starts"].index(ts.astimezone(UTC)))


def _steer_from(fx) -> int:
    return len(fx["whole"]["idx"]) - END.window_q


# ---------------------------------------------------------------- invariants


def test_fixture_crosses_the_winter_reserve_step(fx):
    _, reserve = _sim(fx, "S7-hold")
    assert min(reserve) == pytest.approx(CAL.reserve_frac * CAL.capacity_kwh)
    assert max(reserve) == pytest.approx(fx["winter"][0] * CAL.capacity_kwh)
    assert [j["month"] for j in fx["month_jobs"]] == ["2026-10", "2026-11"]


@pytest.mark.parametrize("name", sorted(ALL))
def test_end_soc_equals_start_and_reserve_floor_hold(fx, name):
    tr, reserve = _sim(fx, name)
    target = END.end_soc_frac * CAL.capacity_kwh
    assert tr.start_soc == pytest.approx(target)
    assert tr.soc[-1] == pytest.approx(target, abs=1e-6)
    prev = tr.start_soc
    for soc, d, lo in zip(tr.soc, tr.discharge, reserve, strict=True):
        assert CAL.floor_kwh - 1e-6 <= soc <= CAL.capacity_kwh + 1e-6
        if d > 0:
            assert soc >= min(lo, prev) - 1e-6
        prev = soc
    assert rules.check_reserve_and_floor(tr, reserve, CAL) == 0


@pytest.mark.parametrize("name", sorted(ALL))
def test_run_records_the_checks(doc, name):
    c = doc["end_soc_check"][name]
    assert c["end_soc_equal"] is True
    assert c["end_soc_frac"] == pytest.approx(c["start_soc_frac"], abs=1e-6)
    assert c["quarters_differing"] == 0
    # Reserve and floor fractions are installation values: never in the output.
    assert "min_soc_frac" not in c and "floor_frac" not in c


def test_reserve_check_counts_a_violation(fx):
    tr, reserve = _sim(fx, "S7-hold")
    bad = dataclasses.replace(tr, soc=list(tr.soc), discharge=list(tr.discharge))
    k = next(i for i, d in enumerate(bad.discharge) if d > 0)
    bad.soc[k] = reserve[k] - 0.5
    assert rules.check_reserve_and_floor(bad, reserve, CAL) == 1
    bad.soc[k] = CAL.floor_kwh - 0.5
    assert rules.check_reserve_and_floor(bad, reserve, CAL) == 1


def test_end_condition_out_of_reach_raises(fx):
    # A night window of 24 h keeps the battery full; one quarter of steering
    # cannot bring the SoC from 100 % back to 50 %.
    always = rules.NightParams(night_end_hour=0, months=tuple(range(1, 13)))
    with pytest.raises(st.ConstraintViolation, match="end SoC"):
        rules.run(
            fx["bundle"],
            EXAMPLE,
            results_dir=None,
            end=rules.EndParams(window_q=1),
            strategies={"S6-night-full": always},
            sensitivity={},
        )


def test_end_soc_below_the_reserve_is_refused(fx):
    with pytest.raises(ValueError, match="end_soc_frac"):
        rules.run(fx["bundle"], EXAMPLE, results_dir=None, end=rules.EndParams(0.3))


# ---------------------------------------------------------------- the rules


def test_night_charge_uses_the_cheapest_night_quarters(fx):
    tr, _ = _sim(fx, "S6-night")
    whole, local = fx["whole"], fx["local"]
    p = rules.HEADLINE["S6-night"]
    charged_nights = 0
    for day in (FIX_START + timedelta(days=k) for k in range(1, FIX_DAYS - 1)):
        first = _pos(fx, day, p.night_start_hour)
        last = _pos(fx, day, p.night_end_hour)
        window = range(first, last)
        assert all(tr.discharge[k] == 0.0 for k in window)  # hold in the window
        charged = [k for k in window if tr.charge[k] > 1e-9]
        if not charged:
            continue
        charged_nights += 1
        # Grid charging: import covers load plus charge (no PV at night).
        for k in charged:
            assert tr.imp[k] >= tr.charge[k] - 1e-9
        # The charged quarters are among the cheapest of the window.
        price = {k: whole["imp"][whole["idx"][k]] for k in window}
        worst_charged = max(price[k] for k in charged)
        cheaper_idle = [
            k for k in window if k not in charged and price[k] < worst_charged - 1e-12
        ]
        assert cheaper_idle == [] or tr.soc[last - 1] >= (
            p.target_soc_frac * CAL.capacity_kwh - 1e-6
        )
        assert local[whole["idx"][charged[0]]].hour < p.night_end_hour
    assert charged_nights >= 3


def test_night_charge_reaches_its_target(fx):
    tr, _ = _sim(fx, "S6-night")
    p = rules.HEADLINE["S6-night"]
    day = FIX_START + timedelta(days=2)
    end = _pos(fx, day, p.night_end_hour) - 1
    assert tr.soc[end] == pytest.approx(p.target_soc_frac * CAL.capacity_kwh, abs=1e-6)


def test_night_charge_off_month_is_plain_self_consumption(fx):
    off = rules.NightParams(months=(6,))
    tr, _ = _sim(fx, "S6-night", params=off)
    s2 = rc.simulate_timevar(
        st.S2(),
        fx["whole"]["idx"],
        fx["whole"]["load"],
        fx["whole"]["pv"],
        rb.month_context(fx["whole"])["view"],
        CAL,
        rc.reserve_array(CAL, fx["whole"]["starts"], fx["whole"]["idx"], *fx["winter"]),
    )
    cut = _steer_from(fx)
    assert tr.charge[:cut] == s2.charge[:cut]
    assert tr.discharge[:cut] == s2.discharge[:cut]


def test_hold_never_discharges_before_the_evening(fx):
    tr, _ = _sim(fx, "S7-hold")
    p = rules.HEADLINE["S7-hold"]
    local, idx = fx["local"], fx["whole"]["idx"]
    outside = inside = 0
    for k in range(_steer_from(fx)):
        hour = local[idx[k]].hour
        if rules._in_window(hour, p.discharge_start_hour, p.discharge_end_hour):
            inside += tr.discharge[k] > 0
        else:
            assert tr.discharge[k] == 0.0, local[idx[k]]
            outside += 1
    assert outside > 0 and inside > 0
    assert sum(tr.charge) > 0  # PV surplus still charges
    # No grid charging before the end-steering window.
    cut = _steer_from(fx)
    load = fx["whole"]["load"][:cut]
    assert all(i <= ld + 1e-9 for i, ld in zip(tr.imp[:cut], load, strict=True))


def test_active_export_discharges_above_the_threshold(fx):
    whole = fx["whole"]
    exp_p = [whole["exp"][i] for i in whole["idx"]]
    th = sorted(exp_p)[int(0.9 * len(exp_p))]  # top decile of the fixture prices
    tr, reserve = _sim(fx, "S8-export", params=rules.ExportParams(th))
    cut = _steer_from(fx)
    load, pv = whole["load"], whole["pv"]
    triggered = exported = 0
    for k in range(cut):
        prev = tr.soc[k - 1] if k else tr.start_soc
        if exp_p[k] >= th and prev > reserve[k] + 1.0:
            triggered += 1
            assert tr.discharge[k] == pytest.approx(CAL.max_discharge_kw * st.DT_H)
            # Export whenever full power exceeds the own-use deficit.
            exported += tr.exp[k] > 0
            if tr.discharge[k] + pv[k] > load[k] + 1e-9:
                assert tr.exp[k] > 0
    assert triggered > 0 and exported > 0
    # Below the threshold it is S2 own use: never exports from the battery.
    for k in range(cut):
        if exp_p[k] < th and tr.discharge[k] > 0:
            assert tr.exp[k] == pytest.approx(0.0, abs=1e-9)


def test_rules_never_read_unpublished_prices(fx):
    whole = fx["whole"]
    day = FIX_START + timedelta(days=2)
    stop = _pos(fx, day, 12, 45) + 1  # decisions before 13:00 local of ``day``
    nxt = datetime(day.year, day.month, day.day, tzinfo=TZ) + timedelta(days=1)
    first_unpublished = whole["starts"].index(nxt.astimezone(UTC))
    dirty = dict(whole)
    dirty["imp"] = list(whole["imp"])
    dirty["exp"] = list(whole["exp"])
    for k in range(first_unpublished, len(dirty["imp"])):
        dirty["imp"][k] = dirty["exp"][k] = 5.0 * (1 + k % 3)
    for name in rules.HEADLINE:
        clean, _ = _sim(fx, name)
        poisoned, _ = _sim(fx, name, whole=dirty)
        assert poisoned.soc[:stop] == clean.soc[:stop], name
        assert poisoned.soc != clean.soc or name == "S7-hold"  # poison is effective


def test_end_soc_default_comes_from_the_calibration(fx, tmp_path):
    """No literal default: without --end-soc-frac the calibration's value is used."""
    raw = json.loads(EXAMPLE.read_text())
    raw["end_soc_frac"] = 0.6
    cal = tmp_path / "calibration"  # no dot: names are checked for entity ids
    cal.write_text(json.dumps(raw))
    one = {"S6-night": rules.HEADLINE["S6-night"]}
    d = rules.run(fx["bundle"], cal, results_dir=None, strategies=one, sensitivity={})
    assert d["assumptions"]["end_soc_frac"] == 0.6
    assert rules.EndParams().end_soc_frac is None


def test_end_steering_lands_from_above_and_below():
    class Fixed(st.Strategy):
        def __init__(self, c, d):
            self.c, self.d = c, d

        def act(self, ctx):
            return self.c, self.d

    target = 5.0
    # The inner rule pulls the wrong way; every quarter is inside the window.
    for soc0, inner in ((9.0, Fixed(1.0, 0.0)), (2.5, Fixed(0.0, 1.0))):
        n = 4
        steer = rules.EndSoC(
            inner=inner,
            pos={t: t for t in range(n)},
            n=n,
            target_kwh=target,
            window_q=4,
        )
        soc = soc0
        for t in range(n):
            ctx = st.Context(t, soc, 0.5, 0.0, None, CAL)
            c, d = steer.act(ctx)
            assert c >= 0 and d >= 0
            assert c <= CAL.max_charge_kw * st.DT_H + 1e-9
            assert d <= CAL.max_discharge_kw * st.DT_H + 1e-9
            soc += c * CAL.eff_charge - d / CAL.eff_discharge
        assert soc == pytest.approx(target, abs=1e-9)


# ---------------------------------------------------------------- accounting


def test_totals_are_the_runner_rows(fx, doc):
    mc = rb.month_context(fx["whole"])
    for name in rules.HEADLINE:
        tr, _ = _sim(fx, name)
        row = rb.strategy_row(
            tr,
            mc["cal"],
            mc["t27"],
            mc["prices"],
            mc["fixed_eur"],
            mc["avg_import"],
            mc["tax_rate_incl_vat"],
            mc["tax_reduction_eur"],
        )
        got = doc["annual"]["totals"][name]
        for key in rules.EURO_KEYS:
            if key in row:
                assert got[key] == pytest.approx(row[key]), key
        assert got["import_cost_eur"] - got["export_revenue_eur"] == pytest.approx(
            got["variable_cost_eur"]
        )
        # Hard end: nothing to correct.
        assert got["adjusted_cost_eur"] == pytest.approx(got["total_cost_eur"])
        months = sum(m["strategies"][name]["total_cost_eur"] for m in doc["monthly"])
        assert months == pytest.approx(got["total_cost_eur"])


def test_tax_reduction_includes_vat(fx, doc):
    t27 = rb._tariffs()
    regime = t27.load_regime()
    fixed = t27.fixed_items(regime, None)
    days = len(fx["whole"]["idx"]) / 96.0
    got = doc["annual"]["totals"]["S6-night"]["tax_reduction_eur"]
    assert got == pytest.approx(fixed.tax_reduction_eur_year * days / 365.0)
    assert fixed.tax_reduction_eur_year == pytest.approx(519.58 * (1 + regime.vat))


def test_comparison_reads_the_official_group_files():
    ref = rules.load_comparison(private_results.results_dir(*COMPARE_FILES))
    assert round(ref["S0"]["total_cost_eur"], 2) == 1203.25
    assert round(ref["S3"]["total_cost_eur"], 2) == 827.42
    assert round(ref["J_causal"]["total_cost_eur"], 2) == 822.68
    for c in ref.values():
        assert len(c["monthly"]) == 12 and len(c["sha256"]) == 64


def test_deltas_on_the_fixture_months(fx):
    rdir = private_results.results_dir(*COMPARE_FILES)
    d = rules.run(fx["bundle"], EXAMPLE, results_dir=rdir)
    ref = rules.load_comparison(rdir)
    for m in d["monthly"]:
        for name, r in m["strategies"].items():
            for base in ("S0", "S3", "J_causal"):
                assert r["delta_vs_baseline"][base] == pytest.approx(
                    r["total_cost_eur"] - ref[base]["monthly"][m["month"]]
                ), (name, base)
    assert d["runner_comparison"]["S0"]["runner_total_cost_eur"] == pytest.approx(
        ref["S0"]["total_cost_eur"]
    )


# ---------------------------------------------------------------- privacy


def _keys(node):
    if isinstance(node, dict):
        for k, v in node.items():
            yield k
            yield from _keys(v)
    elif isinstance(node, list):
        for item in node:
            yield from _keys(item)


def test_output_is_euro_only_and_allow_listed(doc):
    check_sim_output(doc)
    rules.check_euro_only(doc)
    assert not [k for k in _keys(doc) if k.endswith("_kwh") and "eur" not in k]
    text = json.dumps(doc)
    assert "/scratch" not in text and "/inputs" not in text and "/tmp" not in text
    with pytest.raises(ValueError, match="energy amount"):
        rules.check_euro_only({"monthly": [{"import_kwh": 1.0}]})


def test_extra_inputs_record_only_label_and_hash(fx):
    d = rules.run(
        fx["bundle"],
        EXAMPLE,
        results_dir=None,
        extra_inputs=[("statistics-q1", fx["bundle"])],
        sensitivity={},
    )
    entry = next(i for i in d["inputs"] if i["label"] == "statistics-q1")
    assert set(entry) == {"label", "sha256"} and len(entry["sha256"]) == 64
    assert str(fx["tmp"]) not in json.dumps(d)


def test_out_inside_git_is_refused(fx):
    with pytest.raises(PrivacyError):
        rules.main(["--bundle", str(fx["bundle"]), "--out", str(_BASE / "out-test")])


def test_main_writes_both_files(fx, tmp_path_factory):
    rdir = private_results.results_dir(*COMPARE_FILES)
    out = tmp_path_factory.mktemp("rules-out")
    assert (
        rules.main(
            [
                "--bundle",
                str(fx["bundle"]),
                "--calibration",
                str(EXAMPLE),
                "--out",
                str(out),
                "--results-dir",
                str(rdir),
            ]
        )
        == 0
    )
    d = json.loads((out / "rules.json").read_text())
    assert (out / "rules.md").read_text() == rules.render_md(d)


# ---------------------------------------------------------------- private results


def test_private_results_shape_and_privacy():
    d = json.loads(private_results.path("rules/rules.json").read_text())
    check_sim_output(d)
    rules.check_euro_only(d)
    assert d["calibration_sha256"] == OFFICIAL_SHA
    assert d["assumptions"]["end_condition"] == "hard"
    assert d["assumptions"]["end_soc_frac"] == 0.5
    assert set(d["annual"]["totals"]) == set(rules.HEADLINE)
    assert len(d["monthly"]) == 12
    cmp_ = {n: c["total_cost_eur"] for n, c in d["comparison"].items()}
    assert {n: round(v, 2) for n, v in cmp_.items()} == {
        "S0": 1203.25,
        "S3": 827.42,
        "J_causal": 822.68,
    }
    for name, r in d["annual"]["totals"].items():
        for base, v in cmp_.items():
            assert r["delta_vs_baseline"][base] == pytest.approx(
                r["total_cost_eur"] - v
            )
        months = sum(m["strategies"][name]["total_cost_eur"] for m in d["monthly"])
        assert months == pytest.approx(r["total_cost_eur"])
        assert set(d["monthly"][0]["strategies"][name]["delta_vs_baseline"]) == set(
            cmp_
        )
    for name, c in d["end_soc_check"].items():
        assert c["end_soc_equal"] is True and c["quarters_differing"] == 0, name
    assert abs(d["runner_comparison"]["S0"]["total_cost_diff_eur"]) < 0.005
    labels = {i["label"] for i in d["inputs"]}
    assert {"bundle", "prices", "calibration"} <= labels
    assert all(len(i["sha256"]) == 64 for i in d["inputs"])
    assert all(
        math.isfinite(r["total_cost_eur"]) for r in d["annual"]["totals"].values()
    )


def test_private_markdown_is_rendered_from_the_json():
    d = json.loads(private_results.path("rules/rules.json").read_text())
    md = private_results.path("rules/rules.md").read_text()
    assert md == rules.render_md(d)
