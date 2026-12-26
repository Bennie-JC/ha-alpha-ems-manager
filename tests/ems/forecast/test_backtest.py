"""Causal load-forecast backtest: bias, MAE per 6 h block, scored quarters."""

import json
import math
from datetime import date, timedelta
from types import SimpleNamespace

from custom_components.alpha_ems_manager.ems.forecast import backtest as bt

START = date(2026, 3, 2)  # a Monday


def _profile(scale=1.0):
    return tuple(scale * (0.2 + 0.1 * math.sin(i / 96 * 6.28) + 0.1) for i in range(96))


def _days(n, scale=lambda k: 1.0, temp=None):
    return [
        bt.BacktestDay(
            START + timedelta(days=k), _profile(scale(k)), temp(k) if temp else None
        )
        for k in range(n)
    ]


def test_constant_bias_is_recovered_within_half_a_point():
    days = _days(30)

    def plus10(prior, target):
        return [v * 1.1 for v in prior[-1].base]

    out = bt.run_backtest(days, {"legacy": plus10})
    w = out["sources"]["legacy"]["7d"]
    assert abs(w["bias_pct"] - 10.0) < 0.5
    assert w["status"] == "ok"
    assert w["scored_quarters"] == 7 * 96
    assert len(w["mae_kwh_by_6h_block"]) == 4
    assert all(m > 0 for m in w["mae_kwh_by_6h_block"])


def test_all_sources_and_both_windows_are_reported():
    days = _days(40, temp=lambda k: 5.0 + (k % 9))
    out = bt.run_backtest(days)
    assert set(out["sources"]) == {
        "legacy",
        "learned",
        "weather",
        "champion_as_issued",
        "base_native",
    }
    for src in out["sources"].values():
        assert set(src) == {"7d", "28d"}
    assert out["sources"]["legacy"]["28d"]["scored_quarters"] == 28 * 96
    assert out["sources"]["legacy"]["7d"]["scored_quarters"] == 7 * 96


def test_causal_mutating_day_d_or_later_never_changes_its_forecast():
    days = _days(12, temp=lambda k: float(k))
    d = 8
    for name, build in bt.DEFAULT_BUILDERS.items():
        before = build(days[:d], days[d])
        mutated = list(days)
        for k in range(d, len(days)):
            mutated[k] = bt.BacktestDay(days[k].day, _profile(5.0), days[k].temp_c)
        after = build(mutated[:d], mutated[d])
        assert [round(v, 9) for v in before if math.isfinite(v)] == [
            round(v, 9) for v in after if math.isfinite(v)
        ], name


def test_run_backtest_scores_day_from_prior_days_only():
    seen = []

    def spy(prior, target):
        seen.append((len(prior), target.day, max(p.day for p in prior)))
        return list(prior[-1].base)

    bt.run_backtest(_days(5), {"legacy": spy})
    assert all(last < day for _, day, last in seen)
    assert [n for n, _, _ in seen] == [1, 2, 3, 4]


class _Rec:
    def __init__(self, day, count, v):
        self.day, self.interval_count, self.v = day, count, v


def test_dst_days_are_skipped_without_corrupting_neighbours():
    recs = [
        _Rec(START + timedelta(days=k), 92 if k == 3 else 100 if k == 5 else 96, 1.0)
        for k in range(10)
    ]
    days, skipped = bt.build_days(recs, lambda r, i: r.v)
    assert skipped == 2
    assert len(days) == 8
    out = bt.run_backtest(days)
    w = out["sources"]["legacy"]["28d"]
    assert w["bias_pct"] == 0.0 and w["mae_kwh"] == 0.0


def test_too_few_days_and_missing_temperature_have_a_reason():
    assert bt.run_backtest([])["sources"]["legacy"]["7d"]["status"] == "no_closed_days"
    one = bt.run_backtest(_days(1))
    assert one["sources"]["legacy"]["7d"]["status"] == "no_closed_days"
    out = bt.run_backtest(_days(10))
    assert out["sources"]["weather"]["7d"]["status"] == "no_temperature_history"
    assert out["sources"]["weather"]["7d"]["scored_quarters"] == 0
    gappy = _days(3)
    gappy = [bt.BacktestDay(d.day, d.base[:30] + (math.nan,) * 66) for d in gappy]
    short = bt.run_backtest(gappy)
    assert short["sources"]["legacy"]["7d"]["status"] == "fewer_than_96_scored_quarters"


def test_window_boundary_counts_exact_days():
    out = bt.run_backtest(_days(10), {"legacy": bt.legacy_forecast}, windows=(3,))
    assert out["sources"]["legacy"]["3d"]["days_scored"] == 3


def test_weather_source_tracks_temperature():
    days = _days(20, scale=lambda k: 1.0 + 0.1 * (k % 5), temp=lambda k: float(k % 5))
    out = bt.run_backtest(days)
    w = out["sources"]["weather"]["7d"]
    assert abs(w["bias_pct"]) < 1.0
    assert abs(out["sources"]["legacy"]["7d"]["bias_pct"]) >= 0.0


def test_report_is_serialisable_and_holds_no_ids_or_series():
    text = json.dumps(bt.run_backtest(_days(12, temp=lambda k: float(k))))
    assert "sensor." not in text and "20" + "26-" not in text


def test_diagnostics_block_and_reason_enum():
    from custom_components.alpha_ems_manager import diagnostics, sensor_provider

    coord = SimpleNamespace(
        forecast_error_trend=SimpleNamespace(summary=lambda now: {"quantities": {}})
    )
    samples, reason = sensor_provider.too_few_samples_reason(coord)
    assert (samples, reason) == (0, "no_issued_value_stored")
    coord._ems_issued_challenger = {"x": 1}
    assert (
        sensor_provider.too_few_samples_reason(coord)[1]
        == "fewer_than_96_scored_quarters"
    )
    assert hasattr(diagnostics, "_load_backtest_report")


def test_diagnostics_report_runs_on_stored_days_caches_and_is_private(monkeypatch):
    import datetime as dtm

    from custom_components.alpha_ems_manager import diagnostics

    fixed = dtm.datetime(2026, 4, 20, 12, 0, tzinfo=dtm.UTC)
    monkeypatch.setattr(diagnostics.dt_util, "now", lambda: fixed)
    monkeypatch.setattr(diagnostics, "entry_options", lambda c: {})
    calls = []

    def fake_days(coord, before=None):
        calls.append(before)
        return [
            SimpleNamespace(
                day=START + timedelta(days=k),
                interval_count=96,
                measured=[0.25] * 96,
                ev=[None] * 96,
                ev_expected=[False] * 96,
                role_kwh={},
            )
            for k in range(10)
        ]

    monkeypatch.setattr(diagnostics.storage_reader, "learned_days", fake_days)
    coord = SimpleNamespace(
        forecast_error_trend=SimpleNamespace(summary=lambda now: {"quantities": {}})
    )
    report = diagnostics._load_backtest_report(coord)
    w = report["sources"]["legacy"]["7d"]
    assert w["status"] == "ok" and w["bias_pct"] == 0.0
    assert report["scope"] == "stored_days"
    assert report["too_few_samples_reason"] == "no_issued_value_stored"
    assert report["live_scored_quarters"] == 0
    assert report["sources"]["weather"]["7d"]["status"] == "no_temperature_history"
    json.dumps(report)
    # Second call hits the cache: the report object is reused.
    again = diagnostics._load_backtest_report(coord)
    assert again["sources"] is report["sources"]


def test_weather_zero_reason_names_the_first_missing_condition():
    none = bt.run_backtest(_days(12))["sources"]["weather"]["28d"]
    assert none["status"] == "no_temperature_history"
    assert none["zero_reason"] == "no_day_temperatures"
    few = _days(5, temp=lambda k: float(k))
    few = bt.run_backtest(few)["sources"]["weather"]["28d"]
    assert few["zero_reason"] == "fewer_than_7_prior_days_with_temperature"
    flat = bt.run_backtest(_days(14, temp=lambda k: 5.0))
    assert flat["sources"]["weather"]["28d"]["zero_reason"] == (
        "no_usable_temperature_fit"
    )
    assert flat["days_with_temperature"] == 14
    ok = bt.run_backtest(_days(14, scale=lambda k: 1.0 + k / 20, temp=float))
    assert ok["sources"]["weather"]["28d"]["status"] == "ok"
    assert "zero_reason" not in ok["sources"]["weather"]["28d"]


def _diag_coord(obs_days):
    from datetime import UTC, datetime

    from custom_components.alpha_ems_manager.ems.forecast.weather_obs import ObsBuffer

    buf = ObsBuffer()
    for k in range(obs_days):
        for h in range(24):
            for q in range(2):
                moment = datetime(2026, 3, 1, h, q * 15, tzinfo=UTC) + timedelta(days=k)
                buf.add(moment, 5.0 + k)
    buf.add(datetime(2026, 3, 1, tzinfo=UTC) + timedelta(days=obs_days), None)
    return SimpleNamespace(
        forecast_error_trend=SimpleNamespace(summary=lambda now: {"quantities": {}}),
        ems_learned=SimpleNamespace(
            weather={"obs": buf.to_state()}, thermal={"heating": {"status": "ok"}}
        ),
        hass=SimpleNamespace(
            states=SimpleNamespace(get=lambda e: SimpleNamespace(state="7.5"))
        ),
    )


def _patch_diag(monkeypatch, days=14):
    import datetime as dtm

    from custom_components.alpha_ems_manager import diagnostics

    fixed = dtm.datetime(2026, 3, 18, 12, 0, tzinfo=dtm.UTC)
    monkeypatch.setattr(diagnostics.dt_util, "now", lambda: fixed)
    monkeypatch.setattr(diagnostics.dt_util, "utcnow", lambda: fixed)
    monkeypatch.setattr(
        diagnostics, "entry_options", lambda c: {"weather_entity": "sensor.t"}
    )
    monkeypatch.setattr(
        diagnostics.storage_reader,
        "learned_days",
        lambda coord, before=None: [
            SimpleNamespace(
                day=START + timedelta(days=k),
                interval_count=96,
                measured=[0.25 * (1 + k / 20)] * 96,
                ev=[None] * 96,
                ev_expected=[False] * 96,
                role_kwh={},
            )
            for k in range(days)
        ],
    )
    return diagnostics


def test_diagnostics_weather_backtest_uses_recorded_outdoor_temperature(monkeypatch):
    diagnostics = _patch_diag(monkeypatch)
    report = diagnostics._load_backtest_report(_diag_coord(17))
    w = report["sources"]["weather"]["28d"]
    assert w["status"] != "no_temperature_history"
    assert w["scored_quarters"] > 0
    diag = report["weather_diagnosis"]
    assert diag["obs_hours_closed"] == 17 * 24
    assert diag["obs_hours_with_value"] == 17 * 24
    # Newest value: the 23:15 quarter of 03-17 (the hour closes at 23:45);
    # now is 03-18 12:00 UTC.
    assert diag["obs_last_sample_age_min"] == 12 * 60 + 15
    assert diag["outdoor_entity_readable"] is True
    assert diag["heating_status"] == "ok"
    assert diag["backtest_scored_quarters"] == w["scored_quarters"]
    assert diag["backtest_rows"] == 14
    json.dumps(report)


def test_diagnostics_weather_diagnosis_without_history(monkeypatch):
    diagnostics = _patch_diag(monkeypatch)
    coord = _diag_coord(0)
    coord.ems_learned.weather = {}
    coord.hass.states.get = lambda e: None
    report = diagnostics._load_backtest_report(coord)
    diag = report["weather_diagnosis"]
    assert diag["obs_hours_closed"] == 0
    assert diag["obs_last_sample_age_min"] is None
    assert diag["outdoor_entity_readable"] is False
    assert diag["backtest_zero_reason"] == "no_day_temperatures"
    assert set(diag) >= {
        "obs_hours_closed",
        "obs_last_sample_age_min",
        "outdoor_entity_readable",
        "heating_status",
        "backtest_rows",
        "backtest_scored_quarters",
    }


# --- champion_as_issued vs base_native ---------------------------------------

import random  # noqa: E402

BOILER = 0.15  # constant kWh per quarter in the legacy total, not in the base


def _champ_days(n, boiler=BOILER, ratio=None, seed=7, noise=0.01):
    rng = random.Random(seed)
    out = []
    for k in range(n):
        base = tuple(max(0.05, v + rng.uniform(-noise, noise)) for v in _profile())
        if ratio is None:
            legacy = tuple(v + boiler for v in base)
        else:
            legacy = tuple(v * ratio for v in base)
        out.append(bt.BacktestDay(START + timedelta(days=k), base, None, legacy))
    return out


def test_new_sources_report_28d_fields_with_four_blocks():
    out = bt.run_backtest(_champ_days(30))["sources"]
    for name in ("champion_as_issued", "base_native"):
        w = out[name]["28d"]
        assert w["bias_pct"] is not None and w["mae_kwh"] is not None
        assert len(w["mae_kwh_by_6h_block"]) == 4
        assert len(w["bias_pct_by_6h_block"]) == 4
    for name in ("legacy", "learned", "weather"):
        assert len(out[name]["7d"]["bias_pct_by_6h_block"]) == 4


def test_forecasts_ignore_the_target_day_and_later_days():
    days = _champ_days(20)
    for fn in (bt.champion_as_issued_forecast, bt.base_native_forecast):
        ref = fn(days[:15], days[15])
        for k in (15, 16, 19):
            d = days[k]
            days2 = list(days)
            days2[k] = bt.BacktestDay(
                d.day,
                tuple(v * 3 for v in d.base),
                None,
                tuple(v * 3 for v in d.legacy_total),
            )
            assert fn(days2[:15], days2[15]) == ref
    # run_backtest hands each builder only the days before the target
    seen = []

    def spy(prior, target):
        seen.append((len(prior), target.day))
        return [0.0] * 96

    bt.run_backtest(days, {"champion_as_issued": spy})
    assert all(n == (d - START).days for n, d in seen)


def test_champion_correction_converges_to_inverse_ratio_within_clamp():
    days = _champ_days(70, ratio=1.5, noise=0.0)
    target = days[-1]
    fc = bt.champion_as_issued_forecast(days[:-1], target)
    leg = bt._mean_profile(days[:-1], "legacy_total")
    corr = [f / g for f, g in zip(fc, leg, strict=True)]
    for c in corr:
        assert 0.5 <= c <= 2.0
        assert abs(c - 1 / 1.5) < 0.01


def test_champion_correction_stays_within_clamp_for_extreme_ratio():
    days = _champ_days(40, ratio=10.0, noise=0.0)
    fc = bt.champion_as_issued_forecast(days[:-1], days[-1])
    legacy = bt._mean_profile(days[:-1], "legacy_total")
    assert all(abs(f / g - 0.5) < 1e-9 for f, g in zip(fc, legacy, strict=True))


def test_base_native_beats_champion_with_embedded_boiler_load():
    out = bt.run_backtest(_champ_days(29, seed=3, noise=0.01))
    c = out["sources"]["champion_as_issued"]["28d"]
    n = out["sources"]["base_native"]["28d"]
    assert n["mae_kwh"] < c["mae_kwh"]
    assert abs(n["bias_pct"]) < abs(c["bias_pct"])
    assert out["comparison"]["winner"] == "base_native"
    assert out["comparison"]["margin_mae_kwh"] > 0


def test_comparison_tie_within_two_percent():
    days = _champ_days(29, boiler=0.0005, noise=0.01, seed=3)
    out = bt.run_backtest(days)
    comp = out["comparison"]
    assert abs(comp["margin_pct"]) < 2.0
    assert comp["winner"] is None
    assert comp["reason"] == "tie_within_2_percent"


def test_comparison_needs_fourteen_scored_days_per_source():
    out = bt.run_backtest(_champ_days(14))  # 13 scored days
    comp = out["comparison"]
    assert comp["winner"] is None
    assert comp["reason"] == "fewer_than_14_scored_days"
    # a champion without legacy totals scores nothing: no fake winner
    plain = bt.run_backtest(_days(30))
    assert plain["sources"]["champion_as_issued"]["28d"]["days_scored"] == 0
    assert plain["comparison"]["winner"] is None
    assert plain["comparison"]["reason"] == "fewer_than_14_scored_days"


def test_comparison_winner_can_be_the_champion():
    days = _champ_days(29, boiler=0.0, noise=0.0)
    # candidate base shifts level each day, the legacy total tracks it
    days = [bt.BacktestDay(d.day, d.base, None, d.legacy_total) for d in days]
    sources = {
        "champion_as_issued": lambda p, t: list(t.base),
        "base_native": bt.base_native_forecast,
    }
    shifted = [
        bt.BacktestDay(d.day, tuple(v * (1 + 0.3 * (k % 2)) for v in d.base))
        for k, d in enumerate(days)
    ]
    comp = bt.run_backtest(shifted, sources)["comparison"]
    assert comp["winner"] == "champion_as_issued"
    assert comp["margin_mae_kwh"] < 0


def test_build_days_without_legacy_of_leaves_legacy_total_none():
    recs = [
        SimpleNamespace(day=START + timedelta(days=k), interval_count=96, v=1.0)
        for k in range(3)
    ]
    days, _ = bt.build_days(recs, lambda r, i: r.v)
    assert all(d.legacy_total is None for d in days)
    assert bt.base_error_spread(days) is None
    days, _ = bt.build_days(
        recs, lambda r, i: r.v, None, lambda r, i: None if i == 0 else 2.0
    )
    assert math.isnan(days[0].legacy_total[0]) and days[0].legacy_total[1] == 2.0
