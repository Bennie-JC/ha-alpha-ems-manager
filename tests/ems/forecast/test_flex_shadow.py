"""Pure flex-route shadow factor (no LP wiring)."""

from __future__ import annotations

import ast
import re
from datetime import date, timedelta
from pathlib import Path

import pytest

from custom_components.alpha_ems_manager.ems.forecast import flex_shadow as fs
from custom_components.alpha_ems_manager.ems.forecast.error_trend import (
    BIAS_MAX_DEVIATION,
    BIAS_MAX_STEP,
    BIAS_MIN_EVIDENCE_DAYS,
    BIAS_TTL_DAYS,
)
from custom_components.alpha_ems_manager.ems.forecast.flex_shadow import (
    change_point,
    is_outlier_day,
    outlier_rule_summary,
    shadow_day_row,
)

START = date(2026, 1, 1)
PKG = Path(fs.__file__).resolve().parents[2]


def _rows(n, bias, eligible=True):
    return [
        {
            "day": (START + timedelta(days=i)).isoformat(),
            "eligible": eligible,
            "bias_pct": bias,
        }
        for i in range(n)
    ]


def _today(n):
    return START + timedelta(days=n)


def test_ac1_no_rows_and_below_minimum_and_malformed():
    assert fs.shadow_factor([], _today(1)) == 1.0
    n = BIAS_MIN_EVIDENCE_DAYS - 1
    assert fs.shadow_factor(_rows(n, 20.0), _today(n)) == 1.0
    bad = [
        {"eligible": True, "bias_pct": 20.0},
        {"day": "x", "eligible": True},
        {"day": START.isoformat(), "eligible": "yes", "bias_pct": 20.0},
        5,
    ]
    assert fs.shadow_factor(bad * 10, _today(1)) == 1.0
    assert fs.shadow_factor(_rows(30, 20.0, eligible=False), _today(30)) == 1.0


def test_ac2_positive_bias_steps_down_and_caps():
    n = BIAS_MIN_EVIDENCE_DAYS
    f = fs.shadow_factor(_rows(n, 50.0), _today(n))
    assert f == pytest.approx(1.0 - BIAS_MAX_STEP)
    f2 = fs.shadow_factor(_rows(n + 1, 50.0), _today(n + 1))
    assert f2 == pytest.approx(1.0 - 2 * BIAS_MAX_STEP)
    assert fs.shadow_factor(_rows(30, 50.0), _today(30)) == pytest.approx(
        1.0 - BIAS_MAX_DEVIATION
    )


def test_ac2_negative_bias_steps_up_and_caps():
    n = BIAS_MIN_EVIDENCE_DAYS
    assert fs.shadow_factor(_rows(n, -30.0), _today(n)) == pytest.approx(
        1.0 + BIAS_MAX_STEP
    )
    assert fs.shadow_factor(_rows(30, -30.0), _today(30)) == pytest.approx(
        1.0 + BIAS_MAX_DEVIATION
    )


def test_ac2_row_order_does_not_matter():
    rows = _rows(12, 50.0)
    assert fs.shadow_factor(rows[::-1], _today(12)) == fs.shadow_factor(
        rows, _today(12)
    )


def test_ac3_expires_after_ttl():
    rows = _rows(12, 50.0)
    last = START + timedelta(days=11)
    assert fs.shadow_factor(rows, last + timedelta(days=BIAS_TTL_DAYS)) < 1.0
    assert fs.shadow_factor(rows, last + timedelta(days=BIAS_TTL_DAYS + 1)) == 1.0


def test_ac4_series_scales_base_only_without_mutation():
    base, add = [1.0, 2.0, 3.0], [0.5, 0.0, 1.5]
    b0, a0 = list(base), list(add)
    out = fs.shadow_series(base, add, 0.9)
    assert out == pytest.approx([0.9 * b + a for b, a in zip(base, add, strict=True)])
    assert out is not base and base == b0 and add == a0
    assert fs.shadow_series(base, add, 5.0) == pytest.approx(
        [(1 + BIAS_MAX_DEVIATION) * b + a for b, a in zip(base, add, strict=True)]
    )
    assert fs.shadow_series(base, add, 0.0) == pytest.approx(
        [(1 - BIAS_MAX_DEVIATION) * b + a for b, a in zip(base, add, strict=True)]
    )


def test_ac5_lp_path_does_not_reference_flex_shadow():
    # Allowed importers (later issues): ems_runtime/learned.py and diagnostics.py.
    runner = (PKG / "ems_runner.py").read_text()
    assert "flex_shadow" not in runner
    assert "ratio2_" not in runner
    assert "intraday_replay_factors" not in runner
    tree = ast.parse(runner)
    fn = next(
        n
        for n in ast.walk(tree)
        if isinstance(n, ast.FunctionDef) and n.name == "_bias_scaled"
    )
    assert "flex_shadow" not in ast.get_source_segment(runner, fn)
    allowed = {
        Path("ems_runtime/learned.py"),
        Path("ems_runtime/missed.py"),  # reads flex_shadow_days only
        Path("diagnostics.py"),
        Path("ems/forecast/flex_shadow.py"),
    }
    for path in PKG.rglob("*.py"):
        rel = path.relative_to(PKG)
        text = path.read_text()
        if rel not in allowed and "flex_shadow" in text:
            raise AssertionError(f"{rel} references flex_shadow")


def test_gate_verdict_is_not_read_by_options_or_config():
    for name in ("const.py", "config_flow.py", "coordinator.py", "ems_runner.py"):
        path = PKG / name
        if path.exists():
            text = path.read_text()
            assert "import shadow_gate" not in text
            assert not re.search(
                r"""\[\s*['"]gate['"]\s*\]|get\(\s*['"]gate['"]""", text
            )


def test_ac6_no_runtime_or_homeassistant_imports():
    tree = ast.parse(Path(fs.__file__).read_text())
    mods = []
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            mods += [a.name for a in n.names]
        elif isinstance(n, ast.ImportFrom):
            mods.append(("." * n.level) + (n.module or ""))
    assert mods
    assert not [m for m in mods if "ems_runtime" in m or "homeassistant" in m]


def _ev(day, bias=10.0, eligible=True):
    return {"day": day, "eligible": eligible, "bias_pct": bias}


def _align(**kw):
    row = {
        "day": "2026-01-20",
        "lp_load_kwh": 20.0,
        "addback_kwh": 4.0,
        "actual_base_kwh": 14.0,
    }
    row.update(kw)
    return row


def _early(n=10):
    return [_ev((START + timedelta(days=i)).isoformat()) for i in range(n)]


def test_shadow_day_row_improvement_with_addback():
    ev = _early()
    row = fs.shadow_day_row(_align(), ev)
    f = fs.shadow_factor(ev, date(2026, 1, 20))
    assert f < 1.0
    # base = 16, shadow = 16 f + 4, target = 18, lp = 20
    assert row["target_kwh"] == 18.0
    assert row["lp_kwh"] == 20.0
    assert row["shadow_kwh"] == pytest.approx(16 * f + 4, abs=1e-4)
    assert row["improvement_kwh"] == pytest.approx(2.0 - abs(16 * f + 4 - 18), abs=1e-3)
    assert row["improvement_kwh"] > 0


def test_shadow_day_row_without_evidence_has_zero_improvement():
    row = fs.shadow_day_row(_align(), [])
    assert row["factor"] == 1.0
    assert row["shadow_kwh"] == 20.0
    assert row["improvement_kwh"] == 0.0


def test_shadow_day_row_ignores_same_day_and_later_evidence():
    ev = _early()
    base = fs.shadow_day_row(_align(), ev)
    extra = [*ev, _ev("2026-01-20", 50.0), _ev("2026-01-21", 50.0)]
    assert fs.shadow_day_row(_align(), extra) == base


@pytest.mark.parametrize("key", ["lp_load_kwh", "addback_kwh", "actual_base_kwh"])
def test_shadow_day_row_missing_input_is_none(key):
    assert fs.shadow_day_row(_align(**{key: None}), []) is None
    assert fs.shadow_day_row({"day": "bad"}, [None, 3]) is None


def _gate_rows(imps, start=date(2026, 2, 1)):
    return [
        {"day": (start + timedelta(days=i)).isoformat(), "improvement_kwh": v}
        for i, v in enumerate(imps)
    ]


def test_gate_passed_after_min_days():
    g = fs.shadow_gate(_gate_rows([0.2] * 7))
    assert g["status"] == "passed"
    assert g["streak_days"] == 7 and g["required_days"] == 7
    assert g["mean_improvement_kwh"] == 0.2 and g["worst_kwh"] == 0.2


def test_gate_collecting_with_fewer_days_and_no_rows():
    assert fs.shadow_gate(_gate_rows([0.2] * 6))["status"] == "collecting"
    g = fs.shadow_gate([])
    assert g["status"] == "collecting" and g["streak_days"] == 0


def test_gate_missing_day_resets_streak():
    rows = _gate_rows([0.2] * 10)
    del rows[5]
    g = fs.shadow_gate(rows)
    assert g["streak_days"] == 4 and g["status"] == "collecting"


@pytest.mark.parametrize("bad", [0.0, None])
def test_gate_zero_or_none_day_resets_streak(bad):
    g = fs.shadow_gate(_gate_rows([0.2] * 5 + [bad] + [0.2] * 3))
    assert g["streak_days"] == 3 and g["status"] == "collecting"


def test_gate_worse_than_bound_blocks():
    g = fs.shadow_gate(_gate_rows([0.2] * 3 + [-0.6] + [0.2] * 2))
    assert g["status"] == "blocked"
    assert g["streak_days"] == 2 and g["worst_kwh"] == -0.6


def test_gate_small_negative_resets_without_block():
    g = fs.shadow_gate(_gate_rows([0.2] * 3 + [-0.4] + [0.2] * 2))
    assert g["status"] == "collecting" and g["worst_kwh"] == 0.2


def test_gate_sorts_rows_and_custom_thresholds():
    rows = list(reversed(_gate_rows([0.3] * 3)))
    assert fs.shadow_gate(rows, min_days=3)["status"] == "passed"


def _prior(day, lp_base, actual):
    return {"day": day, "lp_base_kwh": lp_base, "actual_base_kwh": actual}


def test_ratio_factor_pooled_and_clamped():
    d = date(2026, 1, 20)
    rows = [_prior("2026-01-18", 10.0, 6.0), _prior("2026-01-19", 30.0, 24.0)]
    assert fs.ratio_shadow_factor(rows, d) == pytest.approx(30 / 40)
    assert fs.ratio_shadow_factor([_prior("2026-01-19", 10.0, 1.0)], d) == 0.5
    assert fs.ratio_shadow_factor([_prior("2026-01-19", 10.0, 20.0)], d) == 1.0


def test_ratio_factor_window_and_strictly_earlier():
    d = date(2026, 1, 20)
    rows = [
        _prior("2026-01-12", 10.0, 1.0),  # 8 days back: outside
        _prior("2026-01-13", 10.0, 8.0),  # 7 days back: inside
        _prior("2026-01-20", 10.0, 1.0),  # same day: ignored
        _prior("2026-01-21", 10.0, 1.0),  # later: ignored
    ]
    assert fs.ratio_shadow_factor(rows, d) == pytest.approx(0.8)


@pytest.mark.parametrize(
    "rows",
    [
        [],
        [None, "x", 3, {"day": "bad", "lp_base_kwh": 1, "actual_base_kwh": 1}],
        [{"day": "2026-01-19"}],
        [_prior("2026-01-19", 0.0, 5.0)],
        [_prior("2026-01-19", float("nan"), 5.0)],
        [_prior("2026-01-19", True, 5.0)],
    ],
)
def test_ratio_factor_unusable_input_is_one(rows):
    assert fs.ratio_shadow_factor(rows, date(2026, 1, 20)) == 1.0
    assert fs.ratio_shadow_factor(None, date(2026, 1, 20)) == 1.0


def test_ratio_factor_gap_in_days_still_pools():
    rows = [_prior("2026-01-14", 10.0, 7.0), _prior("2026-01-19", 10.0, 7.0)]
    assert fs.ratio_shadow_factor(rows, date(2026, 1, 20)) == pytest.approx(0.7)


def test_shadow_day_row_keeps_old_keys_and_adds_ratio_fields():
    old = fs.shadow_day_row(_align(), [])
    row = fs.shadow_day_row(_align(), [], [_prior("2026-01-19", 16.0, 12.0)])
    for k in ("day", "factor", "lp_kwh", "shadow_kwh", "target_kwh"):
        assert row[k] == old[k]
    assert row["improvement_kwh"] == old["improvement_kwh"]
    assert row["addback_kwh"] == 4.0
    assert row["actual_base_kwh"] == 14.0
    assert row["lp_base_kwh"] == 16.0
    assert row["ratio_factor"] == 0.75
    assert row["ratio_shadow_kwh"] == 16.0
    assert old["ratio_factor"] == 1.0


@pytest.mark.parametrize(
    ("day", "kind"),
    [
        ("2026-01-23", "workday"),
        ("2026-01-24", "weekend"),
        ("2026-01-25", "weekend"),
        ("2026-01-26", "workday"),
    ],
)
def test_shadow_day_row_day_type(day, kind):
    assert fs.shadow_day_row(_align(day=day), [])["day_type"] == kind


def test_ratio_shadow_beats_lp_from_second_day_while_factor_stays_one():
    rows: list = []
    for i in range(5):
        day = (date(2026, 1, 10) + timedelta(days=i)).isoformat()
        # LP over-forecasts base by 40 %: lp base 14, actual base 10, addback 2
        r = fs.shadow_day_row(
            {
                "day": day,
                "lp_load_kwh": 16.0,
                "addback_kwh": 2.0,
                "actual_base_kwh": 10.0,
            },
            [],
            rows,
        )
        rows.append(r)
        assert r["factor"] == 1.0
        if i >= 1:
            assert abs(r["ratio_shadow_kwh"] - r["target_kwh"]) < abs(
                r["lp_kwh"] - r["target_kwh"]
            )


def test_quarter_metrics_wape_bias_under():
    pairs = [[12.0, 10.0], [8.0, 10.0]]
    m = fs.quarter_metrics(pairs, 1.0)
    assert m == {"bias_pct": 0.0, "wape_pct": 20.0, "under_pct": 0.0}
    m = fs.quarter_metrics([[14.0, 10.0], [14.0, 10.0]], 1.0)
    assert m["bias_pct"] == 40.0 and m["under_pct"] == -40.0
    assert m["wape_pct"] == 40.0


@pytest.mark.parametrize("pairs", [[], [[1.0, 0.0]], [[1.0, -2.0]], [["x", 1]], None])
def test_quarter_metrics_unusable_input_gives_none(pairs):
    assert fs.quarter_metrics(pairs, 1.0) == {
        "bias_pct": None,
        "wape_pct": None,
        "under_pct": None,
    }


def _metric_row(pairs, prior_ratio_days=2):
    lp = sum(p[0] for p in pairs)
    act = sum(p[1] for p in pairs)
    prior = [
        {
            "day": (date(2026, 1, 10) - timedelta(days=i)).isoformat(),
            "lp_base_kwh": 14.0,
            "actual_base_kwh": 10.0,
        }
        for i in range(1, prior_ratio_days + 1)
    ]
    align = {
        "day": "2026-01-10",
        "lp_load_kwh": lp + 1.0,
        "addback_kwh": 1.0,
        "actual_base_kwh": act,
        "base_quarters": pairs,
    }
    return fs.shadow_day_row(align, [], prior)


def test_shadow_row_metrics_constant_overforecast_corrected():
    row = _metric_row([[1.4, 1.0], [2.8, 2.0], [0.7, 0.5]])
    assert row["ratio_factor"] == round(1 / 1.4, 4)
    assert row["bias_raw_pct"] == 40.0
    assert abs(row["bias_corrected_pct"]) < 0.01
    assert row["wape_corrected_pct"] < row["wape_raw_pct"]
    assert abs(row["under_corrected_pct"]) < 0.01


def test_shadow_row_under_corrected_sign():
    over = _metric_row([[1.4, 1.0]] * 3)
    assert over["under_corrected_pct"] == pytest.approx(0.0, abs=0.01)
    under = _metric_row([[1.0, 1.4]] * 3)  # factor 1/1.4 -> corrected below actual
    assert under["under_corrected_pct"] > 0
    high = _metric_row([[1.4, 0.5]] * 3)  # corrected above actual
    assert high["under_corrected_pct"] < 0


def test_shadow_row_without_base_quarters_has_no_metric_fields():
    row = fs.shadow_day_row(
        {
            "day": "2026-01-10",
            "lp_load_kwh": 16.0,
            "addback_kwh": 2.0,
            "actual_base_kwh": 10.0,
        },
        [],
    )
    assert row is not None and "wape_raw_pct" not in row


# --- promotion_status (#4239) -------------------------------------------------


def _prow(i, *, w=10.0, **over):
    day = START + timedelta(days=i)
    row = {
        "day": day.isoformat(),
        "day_type": "weekend" if day.weekday() >= 5 else "workday",
        "actual_base_kwh": w,
        "bias_raw_pct": 40.0,
        "bias_corrected_pct": 2.0,
        "wape_raw_pct": 45.0,
        "wape_corrected_pct": 20.0,
        "under_corrected_pct": 1.0,
    }
    row.update(over)
    return row


def _good(n=7):
    return [_prow(i) for i in range(n)]


def test_promotion_met_on_good_window():
    out = fs.promotion_status(_good())
    assert out["criterion_met"] is True
    assert out["reason"] == "met"
    assert out["days"] == 7
    assert out["window_days"][0] == START.isoformat()
    assert out["workdays"] + out["weekend_days"] == 7
    assert out["thresholds"] == fs.promotion_thresholds()
    assert set(out) >= {
        "bias_raw",
        "bias_corrected",
        "wape_raw",
        "wape_corrected",
        "days_better",
        "worst_under_pct",
    }


@pytest.mark.parametrize("n", [0, 1, 6])
def test_promotion_collecting_days(n):
    out = fs.promotion_status(_good(n))
    assert out["criterion_met"] is False
    assert out["reason"] == "collecting_days"
    assert out["days"] == n


def test_promotion_gap_ends_run():
    rows = [_prow(i) for i in range(9) if i != 3]
    out = fs.promotion_status(rows)
    assert out["reason"] == "collecting_days"
    assert out["days"] == 5


def test_promotion_window_capped_at_min_days():
    out = fs.promotion_status(_good(10))
    assert out["days"] == 10
    assert len(out["window_days"]) == 7
    assert out["window_days"][-1] == (START + timedelta(days=9)).isoformat()


@pytest.mark.parametrize("kind", ["workday", "weekend"])
def test_promotion_missing_day_type(kind):
    rows = [_prow(i, day_type=kind) for i in range(7)]
    assert fs.promotion_status(rows)["reason"] == "missing_day_type"


@pytest.mark.parametrize(
    ("over", "reason"),
    [
        ({"bias_corrected_pct": 10.5}, "bias_too_high"),
        ({"bias_corrected_pct": -10.5}, "bias_too_high"),
        ({"wape_corrected_pct": 42.0}, "wape_gain_too_small"),
        (None, "too_few_days_better"),
        ({"under_corrected_pct": 5.5}, "under_forecast_risk"),
    ],
)
def test_promotion_one_failing_threshold(over, reason):
    rows = _good()
    if over is None:
        # 3 days no better than raw, pooled gain stays above the minimum
        for i in (0, 1, 2):
            rows[i] = _prow(i, wape_corrected_pct=46.0, wape_raw_pct=45.0, w=1.0)
    else:
        rows[3] = _prow(3, **over)
        if "wape_corrected_pct" in over:
            rows = [_prow(i, **over) for i in range(7)]
        if "bias_corrected_pct" in over:
            rows = [_prow(i, **over) for i in range(7)]
    out = fs.promotion_status(rows)
    assert out["criterion_met"] is False
    assert out["reason"] == reason


def test_promotion_single_under_day_blocks_with_fine_pooled_bias():
    rows = _good()
    rows[2] = _prow(2, under_corrected_pct=6.0, bias_corrected_pct=-6.0)
    out = fs.promotion_status(rows)
    assert abs(out["bias_corrected"]) <= fs.PROMOTION_MAX_ABS_BIAS_PCT
    assert out["worst_under_pct"] == 6.0
    assert out["reason"] == "under_forecast_risk"


def test_promotion_pooled_values_weighted_by_actual_base():
    rows = [
        _prow(0, w=10.0, bias_raw_pct=40.0),
        _prow(1, w=30.0, bias_raw_pct=0.0),
    ]
    assert fs.promotion_status(rows)["bias_raw"] == 10.0


def test_promotion_never_raises_on_malformed_rows():
    bad = [
        None,
        "x",
        {},
        {"day": "nope"},
        _prow(0, actual_base_kwh=0),
        _prow(1, actual_base_kwh=None),
        _prow(2, day_type="holiday"),
        _prow(3, bias_raw_pct="a"),
        _prow(4, wape_raw_pct=float("nan")),
        {"day": "2026-01-06", "improvement_kwh": 1.0},
    ]
    out = fs.promotion_status(bad)
    assert out["days"] == 0
    assert out["reason"] == "collecting_days"
    assert fs.promotion_status(None)["criterion_met"] is False


def test_promotion_last_row_per_day_wins():
    rows = [_prow(0, bias_raw_pct=90.0), _prow(0, bias_raw_pct=5.0)]
    assert fs.promotion_status(rows)["bias_raw"] == 5.0


#: #4357 lets the weather load promotion (load_promotion.py) steer the plan
#: source through ems_runner.py; the flex shadow criterion stays report-only.
_CRITERION_READERS = {"flex_shadow.py", "load_promotion.py", "ems_runner.py"}


def test_criterion_met_is_not_read_outside_diagnostics_code():
    for path in PKG.rglob("*.py"):
        text = path.read_text()
        if "criterion_met" in text:
            assert path.name in _CRITERION_READERS, path


def test_criterion_met_only_in_flex_shadow_and_load_promotion_modules():
    hits = {
        path.relative_to(PKG).as_posix()
        for path in PKG.rglob("*.py")
        if "criterion_met" in path.read_text()
    }
    assert hits == {
        "ems/forecast/flex_shadow.py",
        "ems/forecast/load_promotion.py",
        "ems_runner.py",
    }
    # The flex shadow module itself is still never read by the runner.
    assert "flex_shadow" not in (PKG / "ems_runner.py").read_text()


def _prefixed(prefix, i, **over):
    row = _prow(i)
    for k in ("bias", "wape", "under"):
        row[f"{prefix}{k}_corrected_pct"] = row.pop(f"{k}_corrected_pct")
    if prefix:
        # the plain corrected fields must be ignored for a prefixed gate
        row.update(bias_corrected_pct=99.0, wape_corrected_pct=99.0)
        row.update(under_corrected_pct=99.0)
    row.update(over)
    return row


@pytest.mark.parametrize("prefix", ["", "ratio2_", "intraday_"])
def test_promotion_prefix_pass_and_fails(prefix):
    good = [_prefixed(prefix, i) for i in range(7)]
    assert fs.promotion_status(good, prefix=prefix)["criterion_met"] is True
    bias = [
        _prefixed(prefix, i, **{f"{prefix}bias_corrected_pct": 15.0}) for i in range(7)
    ]
    assert fs.promotion_status(bias, prefix=prefix)["reason"] == "bias_too_high"
    under = [_prefixed(prefix, i) for i in range(7)]
    under[3][f"{prefix}under_corrected_pct"] = 6.0
    out = fs.promotion_status(under, prefix=prefix)
    assert out["reason"] == "under_forecast_risk"
    assert out["thresholds"] == fs.promotion_thresholds()


def test_promotion_default_prefix_identical_to_explicit_empty():
    rows = _good()
    assert fs.promotion_status(rows) == fs.promotion_status(rows, prefix="")


@pytest.mark.parametrize("prefix", ["ratio2_", "intraday_"])
def test_promotion_prefixed_fields_missing_collects_days(prefix):
    out = fs.promotion_status(_good(), prefix=prefix)
    assert out["reason"] == "collecting_days"
    assert out["criterion_met"] is False
    assert out["days"] == 0


def _frow(day, flag, fast, slow):
    row = {"day": day, "absence_flag": flag}
    if fast is not None:
        row["ratio2_wape_corrected_pct"] = fast
    if slow is not None:
        row["wape_corrected_pct"] = slow
    return row


def test_flagged_days_counts_only_complete_flagged_rows():
    rows = [
        _frow("2026-02-03", True, 10.0, 20.0),
        _frow("2026-02-01", True, 5.0, 8.0),
        _frow("2026-02-02", True, 5.0, None),
        _frow("2026-02-04", False, 1.0, 9.0),
    ]
    out = fs.flagged_days_summary(rows)
    assert out["count"] == 2 == len(out["days"])
    assert out["fast_better"] == 2
    assert [d["day"] for d in out["days"]] == ["2026-02-01", "2026-02-03"]
    assert out["days"][0] == {
        "day": "2026-02-01",
        "fast_wape_pct": 5.0,
        "slow_wape_pct": 8.0,
    }


def test_flagged_days_empty_form():
    empty = {"count": 0, "fast_better": 0, "days": []}
    assert fs.flagged_days_summary([]) == empty
    assert fs.flagged_days_summary([_frow("2026-02-01", False, 1.0, 2.0)]) == empty


def test_indicative_eur_apportions_by_error_ratio():
    assert fs.indicative_eur(0.40, 10.0, 4.0) == pytest.approx(0.24)


@pytest.mark.parametrize(
    "args",
    [(0.4, 0.0, 1.0), (None, 10.0, 4.0), (0.4, None, 4.0), (0.4, 10.0, None)],
)
def test_indicative_eur_none_for_zero_raw_or_missing(args):
    assert fs.indicative_eur(*args) is None


def test_day_errors_from_shadow_row_fields():
    row = {
        "lp_base_kwh": 20.0,
        "ratio_shadow_kwh": 17.0,
        "addback_kwh": 2.0,
        "actual_base_kwh": 10.0,
    }
    # raw |20 - 10| = 10; corrected |(17 - 2) - 10| = 5
    assert fs.day_errors(row) == (10.0, 5.0)
    assert fs.day_errors({**row, "addback_kwh": None}) is None
    assert fs.day_errors({}) is None


def test_indicative_eur_block_aligned_with_window_and_skips_missing():
    def row(day, shadow):
        return {
            "day": day,
            "lp_base_kwh": 20.0,
            "ratio_shadow_kwh": shadow,
            "addback_kwh": 0.0,
            "actual_base_kwh": 10.0,
        }

    rows = [row("2027-01-01", 14.0), row("2027-01-02", 15.0), row("2027-01-03", 14.0)]
    window = ["2027-01-01", "2027-01-02", "2027-01-03"]
    out = fs.indicative_eur_block(rows, window, {"2027-01-01": 0.4, "2027-01-02": 0.2})
    assert out["label"] == "indicative, apportioned"
    assert [d["day"] for d in out["days"]] == window
    assert out["days"][0]["saving_eur"] == pytest.approx(0.24)
    assert out["days"][1]["saving_eur"] == pytest.approx(0.1)
    assert out["days"][2] == {
        "day": "2027-01-03",
        "forecast_load_eur": None,
        "saving_eur": None,
    }
    assert out["total_saving_eur"] == pytest.approx(0.34)
    none = fs.indicative_eur_block(rows, window, None)
    assert none["total_saving_eur"] is None
    assert all(d["saving_eur"] is None for d in none["days"])
    assert fs.indicative_eur_block(rows, [], {"x": 1.0})["days"] == []


def test_ratio2_window_clamp_and_empty():
    d = date(2026, 1, 20)
    rows = [
        _prior("2026-01-17", 10.0, 1.0),  # 3 days back: outside
        _prior("2026-01-18", 10.0, 6.0),  # 2 days back: inside
        _prior("2026-01-19", 10.0, 8.0),
        _prior("2026-01-20", 10.0, 1.0),  # same day: ignored
    ]
    fast = fs.ratio_shadow_factor(rows, d, window_days=fs.SHADOW_FAST_WINDOW_DAYS)
    assert fast == pytest.approx(0.7)
    assert fs.ratio_shadow_factor(rows, d) == pytest.approx(
        fs.ratio_shadow_factor(rows, d, window_days=fs.SHADOW_RATIO_WINDOW_DAYS)
    )
    above = [_prior("2026-01-19", 10.0, 20.0)]
    assert fs.ratio_shadow_factor(above, d, window_days=2) == 1.0
    low = [_prior("2026-01-19", 10.0, 1.0)]
    assert fs.ratio_shadow_factor(low, d, window_days=2) == 0.5
    assert fs.ratio_shadow_factor([], d, window_days=2) == 1.0
    assert fs.ratio_shadow_factor(None, d, window_days=2) == 1.0


def test_ratio2_reacts_faster_than_ratio_after_load_drop():
    rows = [_prior(f"2026-01-{13 + i}", 10.0, 10.0) for i in range(5)]
    rows += [_prior("2026-01-18", 10.0, 6.0), _prior("2026-01-19", 10.0, 6.0)]
    row = fs.shadow_day_row(_align(), [], rows)
    assert row["ratio2_factor"] == 0.6
    assert row["ratio2_factor"] < row["ratio_factor"]
    assert row["ratio2_shadow_kwh"] == round(0.6 * row["lp_base_kwh"] + 4.0, 4)


def test_ratio2_row_without_prior_and_without_quarters():
    row = fs.shadow_day_row(_align(), [])
    assert row["ratio2_factor"] == 1.0
    assert row["ratio2_shadow_kwh"] == row["lp_kwh"]
    assert not any(k.startswith("ratio2_") and "raw" in k for k in row)
    assert "ratio2_bias_corrected_pct" not in row


def test_ratio2_quarter_metrics_present_with_base_quarters():
    align = {**_align(), "base_quarters": [[10.0, 8.0], [6.0, 4.0]]}
    row = fs.shadow_day_row(align, [], [_prior("2026-01-19", 10.0, 5.0)])
    assert row["ratio2_factor"] == 0.5
    expect = fs.quarter_metrics(align["base_quarters"], 0.5)
    assert row["ratio2_bias_corrected_pct"] == expect["bias_pct"]
    assert row["ratio2_wape_corrected_pct"] == expect["wape_pct"]
    assert row["ratio2_under_corrected_pct"] == expect["under_pct"]
    assert not any(k.startswith("ratio2_") and "raw" in k for k in row)


ABS_DAY = date(2026, 3, 1)


def _abs_rows(history, recent, flags=None):
    """7 days of ``history`` ratios then ``recent`` (oldest first) ending day-1."""
    ratios = list(history) + list(recent)
    rows = []
    for i, ratio in enumerate(ratios):
        offset = len(ratios) - i
        rows.append(
            {
                "day": (ABS_DAY - timedelta(days=offset)).isoformat(),
                "lp_base_kwh": 10.0,
                "actual_base_kwh": 10.0 * ratio,
            }
        )
    for offset, value in (flags or {}).items():
        rows[len(rows) - offset]["absence_flag"] = value
    return rows


_HIST = [0.83] * 7


@pytest.mark.parametrize(
    ("recent", "flag", "days"),
    [
        ([0.83] * 5 + [0.60, 0.62], True, 2),
        ([0.83] * 6 + [0.60], False, 0),
        ([0.83] * 4 + [0.60, 0.60, 0.60], True, 3),
        ([0.83] * 7, False, 0),
        ([0.78, 0.88, 0.80, 0.86, 0.79, 0.88, 0.78], False, 0),
        ([0.83] * 5 + [0.60, 0.84], False, 0),
    ],
)
def test_absence_flag_table(recent, flag, days) -> None:
    got = fs.absence_flag(_abs_rows(_HIST, recent), ABS_DAY)
    assert got[0] is flag
    assert got[1] == days


def test_absence_ratio_is_relative_latest() -> None:
    _, _, ratio = fs.absence_flag(_abs_rows(_HIST, [0.83] * 5 + [0.60, 0.62]), ABS_DAY)
    assert ratio == pytest.approx(0.62 / 0.83, abs=1e-3)


def test_absence_hysteresis_release_and_keep() -> None:
    base = [0.83] * 5
    rows = _abs_rows(_HIST, [*base, 0.60, 0.80], {1: True})
    assert fs.absence_flag(rows, ABS_DAY)[0] is False
    rows = _abs_rows(_HIST, [*base, 0.60, 0.70], {1: True})
    assert fs.absence_flag(rows, ABS_DAY)[0] is True
    # Dead band (0.85-0.93 relative) keeps a held flag.
    rows = _abs_rows(_HIST, [*base, 0.60, 0.73], {1: True})
    assert fs.absence_flag(rows, ABS_DAY)[0] is True


def test_absence_flagged_rows_excluded_from_baseline() -> None:
    # Long flagged run at 0.60 must not pull the baseline down.
    recent = [0.83] * 2 + [0.60] * 12
    flags = dict.fromkeys(range(1, 13), True)
    rows = _abs_rows([0.83] * 7, recent, flags)
    flag, _days, ratio = fs.absence_flag(rows, ABS_DAY)
    assert flag is True
    assert ratio == pytest.approx(0.60 / 0.83, abs=1e-3)


@pytest.mark.parametrize("bad", ["x", None, float("nan"), True, -1.0, 0.0])
def test_absence_flag_bad_inputs_never_raise(bad) -> None:
    rows = _abs_rows(_HIST, [0.83] * 5 + [0.60, 0.62])
    for row in rows:
        row["lp_base_kwh"] = bad
    assert fs.absence_flag(rows, ABS_DAY) == (False, 0, None)
    assert fs.absence_flag([None, "x", {"day": 5}], ABS_DAY) == (False, 0, None)
    assert fs.absence_flag([], ABS_DAY) == (False, 0, None)


def test_absence_needs_five_baseline_rows_and_both_days() -> None:
    few = _abs_rows([0.83] * 2, [0.83, 0.83, 0.60, 0.62])
    assert fs.absence_flag(few, ABS_DAY)[0] is False
    rows = _abs_rows(_HIST, [0.83] * 5 + [0.60, 0.62])
    gap = [r for r in rows if r["day"] != "2026-02-27"]
    assert fs.absence_flag(gap, ABS_DAY)[0] is False


def test_shadow_day_row_carries_absence_fields_and_keeps_ratios() -> None:
    align = {
        "day": ABS_DAY.isoformat(),
        "lp_load_kwh": 12.0,
        "addback_kwh": 2.0,
        "actual_base_kwh": 8.0,
    }
    prior = _abs_rows(_HIST, [0.83] * 5 + [0.60, 0.62])
    row = fs.shadow_day_row(align, [], prior)
    assert row["absence_flag"] is True
    assert row["absence_days"] == 2
    assert row["absence_ratio"] == pytest.approx(0.62 / 0.83, abs=1e-3)
    plain = fs.shadow_day_row(align, [], [])
    assert plain["absence_flag"] is False
    assert plain["absence_days"] == 0
    assert plain["absence_ratio"] is None
    for key in ("factor", "ratio_factor", "ratio2_factor"):
        assert key in row


def _day(ratio, n=96, base=1.0):
    return [[base, base * ratio] for _ in range(n)]


def test_intraday_no_lookahead():
    pairs = _day(1.0)
    ref = fs.intraday_replay_factors(pairs)
    k = 40
    changed = [list(p) for p in pairs]
    changed[k] = [1.0, 50.0]
    got = fs.intraday_replay_factors(changed)
    assert got[: k + 1] == ref[: k + 1]
    assert got[k + 1] != ref[k + 1]


def test_intraday_first_eight_quarters_are_one():
    assert fs.intraday_replay_factors(_day(0.5))[:8] == [1.0] * 8


@pytest.mark.parametrize("i", [8, 48])
def test_intraday_formula_and_clamp(i):
    got = fs.intraday_replay_factors(_day(1.2))
    assert got[i] == pytest.approx(1 + i / (i + 16) * 0.2)
    low = fs.intraday_replay_factors(_day(0.6))
    for q in range(8, 96):
        expected = max(0.5, 1 + q / (q + 16) * (0.6 - 1))
        assert low[q] == pytest.approx(expected)
        assert low[q] > 0.5  # the formula never reaches the bound at 0.6
    extreme = fs.intraday_replay_factors(_day(0.1))
    assert extreme[8] == pytest.approx(0.7) and extreme[95] == 0.5
    assert fs.intraday_replay_factors(_day(3.0))[95] == 1.5


def test_intraday_skips_invalid_pairs():
    pairs = _day(1.2)
    pairs[0] = [None, 1.0]
    pairs[1] = [0.0, 1.0]
    got = fs.intraday_replay_factors(pairs)
    assert got[9] == 1.0  # only 7 valid pairs seen
    assert got[10] == pytest.approx(1 + 8 / 24 * 0.2)


def _row(pairs):
    return fs.shadow_day_row(
        {
            "day": "2026-03-02",
            "lp_load_kwh": 96.0,
            "addback_kwh": 0.0,
            "actual_base_kwh": 96.0,
            "base_quarters": pairs,
        },
        [],
    )


def test_intraday_row_fields_and_skip():
    keys = (
        "intraday_bias_corrected_pct",
        "intraday_wape_corrected_pct",
        "intraday_under_corrected_pct",
    )
    row = _row(_day(1.0))
    assert all(k in row for k in keys)
    for bad in (_day(1.0, 80), None, [*_day(1.0)[:-1], [1.0, None]]):
        assert not any(k in _row(bad) for k in keys)
    for n in (92, 100):
        assert keys[0] in _row(_day(1.0, n))


def test_intraday_wape_improves_on_high_start_and_equal_on_correct_day():
    # 25 % too high: forecast 1.25 vs actual 1.0
    high = _row([[1.25, 1.0] for _ in range(96)])
    assert high["intraday_wape_corrected_pct"] < high["wape_raw_pct"]
    ok = _row(_day(1.0))
    assert ok["intraday_wape_corrected_pct"] == pytest.approx(
        ok["wape_raw_pct"], abs=0.01
    )


_PRICE_ROW = {
    "lp_base_kwh": 20.0,
    "ratio_shadow_kwh": 17.0,
    "addback_kwh": 2.0,
    "actual_base_kwh": 10.0,
}


def test_indicative_eur_price_based_is_error_gain_times_price():
    # raw 10 kWh, corrected 5 kWh -> 5 kWh * 0.30 EUR/kWh
    assert fs.indicative_eur_price_based(_PRICE_ROW, 0.30) == pytest.approx(1.5)


@pytest.mark.parametrize(
    "key", ["lp_base_kwh", "ratio_shadow_kwh", "addback_kwh", "actual_base_kwh"]
)
def test_indicative_eur_price_based_none_when_a_field_is_missing(key):
    assert fs.indicative_eur_price_based({**_PRICE_ROW, key: None}, 0.30) is None


@pytest.mark.parametrize("price", [None, "x", float("nan")])
def test_indicative_eur_price_based_none_without_price(price):
    assert fs.indicative_eur_price_based(_PRICE_ROW, price) is None


def test_indicative_eur_block_price_based_keeps_existing_keys_and_values():
    def row(day):
        return {**_PRICE_ROW, "day": day}

    window = ["2027-01-01", "2027-01-02", "2027-01-03"]
    rows = [row(d) for d in window[:2]]
    eur = {"2027-01-01": 0.4}
    plain = fs.indicative_eur_block(rows, window, eur)
    assert "total_saving_eur_price_based" not in plain
    assert all("saving_eur_price_based" not in d for d in plain["days"])
    out = fs.indicative_eur_block(rows, window, eur, {"2027-01-02": 0.30})
    for old, new in zip(plain["days"], out["days"], strict=True):
        assert {k: new[k] for k in old} == old
    assert out["total_saving_eur"] == plain["total_saving_eur"]
    assert out["label"] == plain["label"]
    # Day 1: regret split but no price; day 2: price but no regret split.
    assert out["days"][0]["saving_eur_price_based"] is None
    assert out["days"][1]["saving_eur"] is None
    assert out["days"][1]["mean_price_eur_per_kwh"] == 0.30
    assert out["days"][1]["saving_eur_price_based"] == pytest.approx(1.5)
    assert out["days"][2]["saving_eur_price_based"] is None
    assert out["price_based_label"] == "indicative, price-weighted"
    assert out["total_saving_eur_price_based"] == pytest.approx(1.5)


# --- outlier rule and change point (#5128, shadow only) ---


_D0 = date(2027, 1, 1)


def _hist(ratios):
    return [(_D0 + timedelta(days=i), r) for i, r in enumerate(ratios)]


def _series(actuals):
    """Run shadow_day_row over consecutive days, lp_base 10 kWh, feeding rows back."""
    rows = []
    for i, actual in enumerate(actuals):
        day = (_D0 + timedelta(days=i)).isoformat()
        row = shadow_day_row(
            {
                "day": day,
                "lp_load_kwh": 10.0,
                "addback_kwh": 0.0,
                "actual_base_kwh": actual,
            },
            [],
            rows,
        )
        rows.append(row)
    return rows


def test_single_empty_day_is_outlier_and_not_adopted():
    rows = _series([9.0] * 8 + [0.5])
    last = rows[-1]
    assert last["outlier"] is True
    assert last["would_adopt"] is False
    assert last["change_point"] is False
    assert all(r["outlier"] is False for r in rows[:-1])
    # the rule keeps the empty day out of the next day's factor
    nxt = _series([9.0] * 8 + [0.5, 9.0])[-1]
    assert nxt["err_7d_with_rule_kwh"] < nxt["err_7d_without_rule_kwh"]
    assert nxt["err_24h_with_rule_kwh"] < nxt["err_24h_without_rule_kwh"]


def test_three_consecutive_deviating_days_are_a_change_adopted_sooner():
    rows = _series([9.0] * 8 + [4.0, 4.0, 4.0, 4.0])
    assert rows[-4]["outlier"] is True  # first deviating day looks like an outlier
    assert rows[-2]["change_point"] is True  # third deviating day
    assert rows[-2]["outlier"] is False
    assert rows[-2]["would_adopt"] is True
    last = rows[-1]
    assert last["change_point"] is True
    assert last["err_7d_with_rule_kwh"] < last["err_7d_without_rule_kwh"]


def test_pure_rules_edge_cases():
    base = [0.9] * 5
    day = _D0 + timedelta(days=5)
    assert is_outlier_day(0.05, _hist(base), day) is True
    assert is_outlier_day(0.85, _hist(base), day) is False
    assert is_outlier_day(None, _hist(base), day) is False
    assert is_outlier_day(0.05, _hist([0.9, 0.9]), day) is False  # too little data
    assert change_point(_hist([*base, 0.5, 0.5, 0.5])) is True
    assert change_point(_hist([*base, 0.5, 0.5])) is False
    assert change_point(_hist([*base, 0.5, 0.9, 0.5])) is False
    assert change_point(_hist([*base, 0.5, 1.3, 0.5])) is False  # mixed direction
    gap = _hist([*base, 0.5, 0.5, 0.5])
    gap[-1] = (gap[-1][0] + timedelta(days=1), 0.5)
    assert change_point(gap) is False  # not consecutive days


def test_summary_excludes_outlier_days_from_means():
    summary = outlier_rule_summary(_series([9.0] * 8 + [0.5]))
    assert summary["outlier_days"] == 1
    assert summary["evaluated_days"] == 8
    assert summary["days"][-1]["outlier"] is True
    assert summary["mean_err_7d_with_rule_kwh"] is not None
    assert outlier_rule_summary([])["mean_err_24h_with_rule_kwh"] is None
