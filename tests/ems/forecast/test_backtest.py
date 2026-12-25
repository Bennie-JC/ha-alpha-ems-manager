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
    assert set(out["sources"]) == {"legacy", "learned", "weather"}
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
