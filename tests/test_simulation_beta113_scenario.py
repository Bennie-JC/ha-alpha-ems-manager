"""Scenario beta.113 vs beta.112: shadow replay pinned to the production code."""

from __future__ import annotations

import copy
import json
import re
from pathlib import Path

import pytest

from custom_components.alpha_ems_manager.ems.forecast.backtest import (
    BacktestDay,
    champion_as_issued_forecast,
    legacy_forecast,
    run_backtest,
)
from custom_components.alpha_ems_manager.ems.forecast.flex_shadow import shadow_day_row
from tools.simulation import run
from tools.simulation.assumptions import Assumptions
from tools.simulation.bundle import Bundle, BundleError, load_bundle, load_shadow_days
from tools.simulation.privacy import check_sim_output
from tools.simulation.replan import run_replan
from tools.simulation.scenarios import beta113_vs_beta112 as scn

ROOT = Path(__file__).resolve().parent.parent
FIXTURE = ROOT / "tests" / "fixtures" / "simulation" / "shadow_days.json"
README = ROOT / "tools" / "simulation" / "README.md"


@pytest.fixture(scope="module")
def shadow():
    return load_shadow_days(FIXTURE)


def _write(tmp_path: Path, days: list[dict]) -> Path:
    p = tmp_path / "s.json"
    p.write_text(json.dumps({"shadow_days": days}), encoding="utf-8")
    return p


def _raw() -> list[dict]:
    return json.loads(FIXTURE.read_text())["shadow_days"]


def test_ac1_scenario_equals_direct_production_calls(shadow):
    out = scn.run_scenario(shadow, commit="c")["results"]
    rows: list[dict] = []
    for d in shadow.days:
        row = shadow_day_row(d.alignment_row(), evidence_rows=[], prior_rows=rows)
        assert row is not None
        rows.append(row)
    assert out["daily_rows"] == rows
    assert len(rows) == len(shadow.days)
    days = [
        BacktestDay(
            d.day,
            tuple(p[1] for p in d.base_quarters),
            None,
            tuple(d.legacy_total_quarters),
        )
        for d in shadow.days
        if d.base_quarters
    ]
    assert len(days) == len(shadow.days) - 1  # the quarter-less day is skipped
    direct = run_backtest(
        days,
        builders={
            "champion_as_issued": champion_as_issued_forecast,
            "legacy": legacy_forecast,
        },
        windows=(7, 28),
    )
    assert out["backtest_baseline"] == direct
    assert set(direct["sources"]) == {"champion_as_issued", "legacy"}


def test_ac1_growing_prior_rows_are_used(shadow):
    """A mutation guard: replaying with empty priors gives different ratios."""
    rows = scn.shadow_rows(shadow.days)
    no_prior = [shadow_day_row(d.alignment_row(), [], []) for d in shadow.days]
    assert [r["ratio_factor"] for r in rows] != [r["ratio_factor"] for r in no_prior]


def test_ac2_variant_metrics_and_quarter_fields(shadow):
    res = scn.run_scenario(shadow, commit="c")["results"]
    rows = res["daily_rows"]
    n = len(rows)
    for name, field in scn.VARIANTS.items():
        m = res["variants"][name]
        errs = [r[field] - r["target_kwh"] for r in rows]
        assert m["days"] == n
        assert m["mae_kwh_per_day"] == pytest.approx(
            sum(abs(e) for e in errs) / n, abs=1e-3
        )
        assert m["bias_kwh_per_day"] == pytest.approx(sum(errs) / n, abs=1e-3)
    assert res["variants"]["baseline"]["improvement_kwh_per_day"] == 0.0
    ratio_impr = sum(
        abs(r["lp_kwh"] - r["target_kwh"])
        - abs(r["ratio_shadow_kwh"] - r["target_kwh"])
        for r in rows
    )
    assert res["variants"]["ratio"]["improvement_kwh_per_day"] == pytest.approx(
        ratio_impr / n, abs=1e-3
    )
    assert set(res["quarter_metrics"]) == set(scn._QUARTER_KEYS)
    assert "horizon_split" not in json.dumps(res)
    # the absence report counts the production flags
    flagged = [r for r in rows if r["absence_flag"]]
    assert res["absence"]["flagged_days"] == len(flagged) > 0
    assert res["absence"]["baseline_mae_kwh_unflagged"] is not None


def test_ac2_no_quarters_means_no_quarter_metrics():
    days = [
        {
            "day": f"2026-02-0{i}",
            "lp_load_kwh": 10,
            "addback_kwh": 0,
            "actual_base_kwh": 11,
        }
        for i in range(1, 6)
    ]
    from tools.simulation.bundle import ShadowDays, _shadow_day

    sd = ShadowDays(tuple(_shadow_day(d, i) for i, d in enumerate(days)), "x")
    res = scn.run_scenario(sd, commit="c")["results"]
    assert res["quarter_metrics"] == {}
    assert res["variants"]["baseline"]["days"] == 5


def test_ac3_causality(tmp_path):
    base = _raw()
    k = 10
    alt = copy.deepcopy(base)
    for e in alt[k:]:
        e["actual_base_kwh"] *= 3
        e["lp_load_kwh"] *= 2
        if "base_quarters" in e:
            e["base_quarters"] = [[a * 2, b * 3] for a, b in e["base_quarters"]]
    r1 = scn.shadow_rows(load_shadow_days(_write(tmp_path, base)).days)
    sub = tmp_path / "x"
    sub.mkdir()
    r2 = scn.shadow_rows(load_shadow_days(_write(sub, alt)).days)
    # forecast values of days before k are untouched; day k itself keeps its
    # forecasts (only its own actuals/lp enter the target and lp-based values)
    for a, b in zip(r1[:k], r2[:k], strict=True):
        assert a == b
    for key in ("ratio_factor", "ratio2_factor", "absence_flag", "factor"):
        assert r1[k][key] == r2[k][key]
    assert r1[k + 1]["ratio_factor"] != r2[k + 1]["ratio_factor"]


def test_ac3_later_days_do_not_change_earlier_scenario_rows(tmp_path):
    base = _raw()
    full = scn.shadow_rows(load_shadow_days(_write(tmp_path, base)).days)
    sub = tmp_path / "t"
    sub.mkdir()
    cut = scn.shadow_rows(load_shadow_days(_write(sub, base[:9])).days)
    assert full[:9] == cut


def test_ac4_deterministic_and_assumptions(tmp_path):
    outs = []
    for name in ("a", "b"):
        out = tmp_path / name
        assert (
            run.main(
                [
                    "beta113_vs_beta112",
                    "--shadow-days",
                    str(FIXTURE),
                    "--out",
                    str(out),
                    "--seed",
                    "7",
                ]
            )
            == 0
        )
        outs.append(out)
    assert (outs[0] / "results.json").read_bytes() == (
        outs[1] / "results.json"
    ).read_bytes()
    assump = json.loads((outs[0] / "assumptions.json").read_text())
    assert re.fullmatch(r"[0-9a-f]{40}", assump["code_commit"])
    assert assump["shadow_modules"] == ["flex_shadow", "backtest"]
    assert assump["evidence_rows"] == "empty"
    res = json.loads((outs[0] / "results.json").read_text())
    assert res["seed"] == 7
    check_sim_output(res)
    # the scenario really passes empty evidence rows
    assert all(
        r["factor"] == 1.0 and r["shadow_kwh"] == r["lp_kwh"]
        for r in res["results"]["daily_rows"]
    )


def test_cli_refuses_bad_input(tmp_path, capsys):
    bad = tmp_path / "bad.json"
    bad.write_text("{}")
    assert (
        run.main(
            [
                "beta113_vs_beta112",
                "--shadow-days",
                str(bad),
                "--out",
                str(tmp_path / "o"),
            ]
        )
        == 2
    )
    assert "shadow_days" in capsys.readouterr().err


@pytest.mark.parametrize(
    "mutate",
    [
        lambda d: d[1].update(day=d[0]["day"]),
        lambda d: d[0].update(lp_load_kwh=-1),
        lambda d: d[0].update(actual_base_kwh="x"),
        lambda d: d[0].update(base_quarters=[[1, 1]] * 95),
        lambda d: d[0].update(base_quarters=[[1]] * 96),
        lambda d: d[0].update(legacy_total_quarters=[1] * 95),
        lambda d: d[0].update(day="nope"),
    ],
)
def test_loader_rejects_malformed(tmp_path, mutate):
    days = _raw()
    mutate(days)
    with pytest.raises(BundleError):
        load_shadow_days(_write(tmp_path, days))


def test_ac5_readme_scope():
    text = README.read_text()
    for n in (4339, 4340, 4341, 4342, 4343, 4344, 4347, 4348):
        assert f"#{n}" in text
    assert "Included and replayed" in text
    assert "not replayed" in text
    assert "48 h horizon" in text and "LP" in text


def test_ac6_fixture_is_synthetic_and_small():
    raw = FIXTURE.read_text()
    assert len(raw) < 200_000
    allowed = {
        "day",
        "lp_load_kwh",
        "addback_kwh",
        "actual_base_kwh",
        "base_quarters",
        "legacy_total_quarters",
    }
    assert {k for e in _raw() for k in e} <= allowed
    assert re.search(r"[a-z]+\.[a-z_]+", raw.replace("kwh", "")) is None


# --- cost comparison on the hourly re-plan loop (#4363) ----------------------

BUNDLE = ROOT / "tests" / "fixtures" / "simulation" / "bundle.csv"
#: A short window keeps the solve count low (3 variants x HOURS solves).
HOURS = 12
#: Window of the oracle check: 12 h is too short, the end-SoC effect of the
#: 48 h horizon still dominates there (the oracle is 0.10 EUR behind).
ORACLE_HOURS = 24
#: Tolerance of the oracle-vs-biased check (EUR on the SoC-corrected net). The
#: oracle only knows the load, not future PV or prices, so it is not the global
#: minimum. On this fixture over ORACLE_HOURS the oracle is about 0.31 EUR ahead
#: of the 0.5x forecast; 0.15 EUR is about 10 % of the oracle's |net| (1.41 EUR),
#: i.e. slack for solver and rounding noise, not a margin that hides a loss.
ORACLE_TOLERANCE_EUR = 0.15


def _asm(**kw) -> Assumptions:
    return Assumptions(capacity_kwh=10.0, horizon_h=48, **kw)


def _bundle() -> Bundle:
    return load_bundle(BUNDLE)


def _rows(**ratios: float) -> list[dict]:
    """Synthetic P-2160 rows for the fixture's first two days."""
    return [
        {
            "day": "2026-01-02",
            "lp_kwh": 10.0,
            "ratio_shadow_kwh": 12.0,
            "ratio2_shadow_kwh": 9.0,
        },
        {
            "day": "2026-01-03",
            "lp_kwh": 0.0,  # no usable base: scale stays 1.0
            "ratio_shadow_kwh": 5.0,
            "ratio2_shadow_kwh": 5.0,
        },
    ]


def test_ac3_variant_forecast_load_scales_only_the_row_day():
    b = _bundle()
    col = [r.forecast_load_kwh for r in b.rows]
    assert scn.variant_forecast_load(b, _rows(), "baseline") == col
    out = scn.variant_forecast_load(b, _rows(), "ratio")
    for r, v, c in zip(b.rows, out, col, strict=True):
        s = 1.2 if r.timestamp.date().isoformat() == "2026-01-02" else 1.0
        assert v == pytest.approx(c * s)
    assert out[24:48] != col[24:48]
    out2 = scn.variant_forecast_load(b, _rows(), "ratio2")
    assert out2[24] == pytest.approx(col[24] * 0.9)
    assert out2[:24] == col[:24] and out2[48:] == col[48:]


def test_ac1_ac2_variants_share_inputs_and_report_the_cost_fields(monkeypatch):
    calls: list[tuple] = []
    real = scn.run_replan

    def spy(bundle, assumptions, **kw):
        calls.append((bundle, assumptions, kw))
        return real(bundle, assumptions, **kw)

    monkeypatch.setattr(scn, "run_replan", spy)
    b, a = _bundle(), _asm(seed=4)
    out = scn.cost_comparison(b, _rows(), a, max_hours=HOURS)
    assert len(calls) == 3
    assert all(c[0] is b and c[1] is a for c in calls)
    assert all(
        set(c[2]) == {"forecast_load", "max_hours", "time_limit_s"} for c in calls
    )
    assert all(c[2]["max_hours"] == HOURS for c in calls)
    assert [c[2]["forecast_load"] for c in calls[1:]] != [
        calls[0][2]["forecast_load"]
    ] * 2
    assert set(out["variants"]) == set(scn.VARIANTS)
    for res in out["variants"].values():
        assert set(scn.COST_FIELDS) <= set(res)
    assert set(out["delta_vs_baseline"]) == {"ratio", "ratio2"}
    for name, d in out["delta_vs_baseline"].items():
        for k in scn.COST_FIELDS:
            assert d[k] == pytest.approx(
                out["variants"][name][k] - out["variants"]["baseline"][k], abs=1e-5
            )
    check_sim_output(out)


def test_ac4_oracle_is_not_worse_than_a_biased_forecast_beyond_tolerance():
    b, a = _bundle(), _asm()
    oracle = [r.actual_load_kwh for r in b.rows]
    biased = [v * 0.5 for v in oracle]
    good = run_replan(b, a, forecast_load=oracle, max_hours=ORACLE_HOURS)["results"]
    bad = run_replan(b, a, forecast_load=biased, max_hours=ORACLE_HOURS)["results"]
    assert good["solve_failures"] == bad["solve_failures"] == 0
    assert (
        good["soc_corrected_net_eur"]
        >= bad["soc_corrected_net_eur"] - ORACLE_TOLERANCE_EUR
    )


def test_ac5_cli_cost_comparison_is_byte_identical(tmp_path):
    def go(name: str) -> Path:
        out = tmp_path / name
        code = run.main(
            [
                "beta113_vs_beta112",
                "--shadow-days",
                str(FIXTURE),
                "--bundle",
                str(BUNDLE),
                "--capacity-kwh",
                "10",
                "--max-hours",
                "4",
                "--seed",
                "7",
                "--out",
                str(out),
            ]
        )
        assert code == 0
        return out

    a, b = go("a"), go("b")
    for name in ("results.json", "assumptions.json"):
        assert (a / name).read_bytes() == (b / name).read_bytes()
    results = json.loads((a / "results.json").read_text())
    cmp_ = results["results"]["cost_comparison"]
    assert cmp_["variants"]["baseline"]["hours_simulated"] == 4
    asm_ = json.loads((a / "assumptions.json").read_text())
    assert asm_["addback_handling"] == "scaled_with_base"
    assert asm_["forecast_sources"]["ratio"] != asm_["forecast_sources"]["baseline"]
    assert asm_["replan"]["seed"] == 7


def test_cost_comparison_needs_capacity_and_bundle_source(tmp_path, capsys):
    argv = [
        "beta113_vs_beta112",
        "--shadow-days",
        str(FIXTURE),
        "--out",
        str(tmp_path / "o"),
    ]
    with pytest.raises(SystemExit):
        run.main([*argv, "--bundle", str(BUNDLE)])
    assert "--capacity-kwh" in capsys.readouterr().err
    code = run.main(
        [
            *argv,
            "--bundle",
            str(BUNDLE),
            "--capacity-kwh",
            "10",
            "--forecast-source",
            "perfect",
        ]
    )
    assert code == 2


def test_ac6_readme_documents_cost_comparison():
    text = README.read_text()
    assert "--bundle" in text and "beta113_vs_beta112" in text
    assert "scaled_with_base" in text
    assert "lp_kwh" in text and "--max-hours" in text
