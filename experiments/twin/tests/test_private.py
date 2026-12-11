"""Private run: loaders, entry point on the SYNTHETIC fixture, privacy guards, causality."""

import json
import re
import shutil
import socket
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
import yaml

from twin import private_data as pdta
from twin import private_run
from twin.forecast import IssuedForecasts

FIX = Path(__file__).parent / "fixtures" / "private_like"
FAST = "no_battery,self_consumption,rbc_price_threshold,mpc_lp,perfect_foresight_lp"


@pytest.fixture(scope="module")
def run_out(tmp_path_factory):
    out = tmp_path_factory.mktemp("private_out")
    assert private_run.main(["--data", str(FIX), "--out", str(out), "--strategies", FAST]) == 0
    return out


@pytest.fixture(scope="module")
def results(run_out):
    return json.loads((run_out / "results.json").read_text())


def test_end_to_end_on_fixture(run_out, results):
    assert (run_out / "results.md").read_text().startswith("# Private run results")
    assert sorted(p.name for p in run_out.iterdir()) == ["results.json", "results.md"]
    assert set(results["variants"]) == {"twin_forecast", "integration_forecast"}
    for var in results["variants"].values():
        assert set(var) == set(FAST.split(","))
        for s in var.values():
            assert {"net_cost_eur", "savings_vs_no_battery_eur", "pf_captured_pct", "cycles", "end_soc_kwh", "soc_adjusted_total_eur"} <= set(s)
        assert var["no_battery"]["savings_vs_no_battery_eur"] == 0
        assert var["perfect_foresight_lp"]["pf_captured_pct"] == 100
    # strategies without a load forecast are identical in both variants (same period, same information)
    a, b = results["variants"]["twin_forecast"], results["variants"]["integration_forecast"]
    assert a["self_consumption"] == b["self_consumption"] and a["perfect_foresight_lp"] == b["perfect_foresight_lp"]
    assert results["meta"]["pv_source"] == "modelled"
    assert results["meta"]["git_commit"]
    assert set(results["meta"]["input_sha256"]) >= {"learning", "forecast_2026-10", "forecast_index", "public:prices_snapshot"}
    assert results["meta"]["input_sha256"]["learning"] == pdta.sha256_file(next(FIX.glob("ha_storage/*.learning")))
    assert results["meta"]["months"] == ["2026-10"]
    assert results["monthly"]["twin_forecast"]["mpc_lp"]["2026-10"]["savings_vs_no_battery_eur"] is not None
    assert set(results["solve_times"]) == {"n", "median_ms", "p95_ms", "max_ms"}
    err = results["forecast_error"]["vs_load_incl_ev"]["2026-10"]
    assert err["daily_mape_pct"] > 0 and "bias_pct" in err


def test_coverage_and_excluded_day(results):
    c = results["coverage"]
    assert (c["days_total"], c["days_included"], c["days_excluded"]) == (12, 11, 1)  # one day has x < 90
    assert c["segments"] == 2 and c["simulated_days"] == 11
    assert 0 < c["missing_quarter_share"] < 0.05 and c["filled_quarter_share"] > 0  # filled quarters are reported
    assert c["learning"]["ev_list_days"] == 1 and c["learning"]["ev_number_days"] == 11


def test_outputs_have_no_series_and_no_sensor_strings(run_out):
    text = "".join(p.read_text() for p in run_out.iterdir())
    assert "sensor." not in text.lower() and "synthetic_placeholder" not in text and '"bd"' not in text
    names = "|".join(re.escape(p.name) for p in (private_run.latest_snapshot("prices"), private_run.latest_snapshot("weather")))
    assert not re.search(r"\d{4}-\d{2}-\d{2}", re.sub(names, "", text)), "per-day dates must not appear"

    def lists(o):
        if isinstance(o, dict):
            for v in o.values():
                yield from lists(v)
        elif isinstance(o, list):
            yield o
            for v in o:
                yield from lists(v)

    assert all(len(x) <= 24 for x in lists(json.loads((run_out / "results.json").read_text())))


def test_runs_with_sockets_disabled(tmp_path, monkeypatch):
    def deny(*a, **k):
        raise AssertionError("network access attempted")

    for name in ("socket", "create_connection", "getaddrinfo", "gethostbyname"):
        monkeypatch.setattr(socket, name, deny)
    assert private_run.main(["--data", str(FIX), "--out", str(tmp_path / "o"), "--strategies", "no_battery,self_consumption"]) == 0
    assert (tmp_path / "o" / "results.json").exists()


def test_refuses_output_inside_git_worktree(tmp_path):
    inside = private_run.REPO_ROOT / "experiments" / "twin" / "tmp_private_out_must_not_exist"
    with pytest.raises(SystemExit, match="git work tree"):
        private_run.main(["--data", str(FIX), "--out", str(inside)])
    assert not inside.exists()
    fake = tmp_path / "other_repo"
    (fake / ".git").mkdir(parents=True)
    with pytest.raises(SystemExit, match="git work tree"):  # any enclosing repo counts, not only this one
        private_run.main(["--data", str(FIX), "--out", str(fake / "sub" / "out")])


def test_env_defaults_for_data_and_out(tmp_path, monkeypatch):
    monkeypatch.setenv("TWIN_PRIVATE_DATA", str(FIX))
    monkeypatch.setenv("TWIN_PRIVATE_OUT", str(tmp_path / "envout"))
    assert private_run.main(["--strategies", "no_battery"]) == 0
    assert (tmp_path / "envout" / "results.json").exists()
    monkeypatch.delenv("TWIN_PRIVATE_DATA")
    with pytest.raises(SystemExit, match="--data and --out"):
        private_run.main(["--strategies", "no_battery"])


def test_data_path_may_be_any_readonly_mount(tmp_path):
    root = tmp_path / "inputs" / "x"
    shutil.copytree(FIX / "ha_storage", root)  # files directly under the root, no ha_storage/ level
    assert pdta.load_ha_storage(root).coverage["days_total"] == 12


def test_default_strategies_exclude_milp():
    assert "mpc_milp" not in private_run.DEFAULT_STRATEGIES and "mpc_lp" in private_run.DEFAULT_STRATEGIES


def test_output_guard_rejects_series_and_sensor_strings():
    private_run.check_output({"a": list(range(13)), "b": "ok"})
    with pytest.raises(ValueError, match="list of 14"):
        private_run.check_output({"x": {"y": [0.1] * 14}})
    with pytest.raises(ValueError, match="entity reference"):
        private_run.check_output({"x": ["Sensor.foo"]})


# ---- loaders
def _store(path, data):
    path.write_text(json.dumps({"version": 1, "data": data}))


def test_learning_ev_list_vs_number_missing_and_unknown_keys():
    load, solve, st = pdta.parse_learning(json.loads((next(FIX.glob("ha_storage/*.learning"))).read_text())["data"])
    assert st["days_found"] == 12 and len(solve) == 24
    inc = load.groupby("local_day")["day_included"].first()
    assert inc["2026-10-24"] == False and inc.sum() == 11  # noqa: E712  (x = 76 quarters)
    d2 = load[load["local_day"] == "2026-10-22"]  # list: EV known per quarter
    assert d2["ev_kwh"].sum() == pytest.approx(7.2) and d2["ev_kwh"].max() == pytest.approx(0.9)
    d6 = load[load["local_day"] == "2026-10-26"]  # number: spread over the highest-load quarters, never above the number
    assert 0 < d6["ev_kwh"].sum() <= 6.4 + 1e-9
    assert (d6["load_kwh"] - d6["ev_kwh"]).min() > 0
    assert len(load[load["local_day"] == "2026-10-25"]) == 100  # DST end day has 100 real quarters
    assert load.index.tz is not None and str(load.index.tz) == "UTC"


def test_unmeasured_quarters_are_not_filled_by_the_loader():
    load, _, _ = pdta.parse_learning({"days": {"2026-10-01": {"m": [0.1, None, "x", -1, 0.2] + [0.1] * 91, "e": None}}})
    d = load[load["local_day"] == "2026-10-01"]
    assert d["load_kwh"].isna().sum() == 3 and d["day_included"].all()  # 93 measured >= 90
    load2, _, st = pdta.parse_learning({"days": {"2026-10-02": {"m": [0.1] * 89}}})
    assert not load2["day_included"].any() and st["ev_missing_days"] == 1


@pytest.mark.parametrize("wrap", [lambda d: d, lambda d: {"2026-10": d}, lambda d: {"x": [{"y": d}]}])
def test_forecast_loader_is_tolerant_about_nesting_and_drops_bd(tmp_path, wrap):
    f = json.loads(next(FIX.glob("ha_storage/*.forecast.2026-10")).read_text())["data"]["days"]
    issues, st = pdta.parse_forecasts(wrap(f))
    assert st["issues"] == 36 and set(issues) == set(f) and st["issues_without_day"] == 0
    assert "bd" not in st["keys_seen"] and "sensor" not in json.dumps({d: [(str(t), p) for t, p in v] for d, v in issues.items()})


def test_forecast_without_a_day_is_counted_not_guessed():
    _, st = pdta.parse_forecasts({"s": [{"iat": "2026-10-01T10:00:00+02:00", "p": [0.1] * 96}]})
    assert st["issues_without_day"] == 1 and st["issues"] == 0


def test_forecast_index_search():
    out = pdta.parse_forecast_index({"days": {"2026-10-01": {"sum": {"ps": 5, "as": 6, "ae": 2, "cf": 60, "md": 9}}, "2026-10-02": {"sum": {"ps": 1}}}})
    assert out == {"2026-10-01": {"ps": 5.0, "as": 6.0, "ae": 2.0, "cf": 60.0}}


def test_issue_pick_is_causal():
    tz = "Europe/Amsterdam"
    t = lambda s: pd.Timestamp(s, tz=tz)  # noqa: E731
    f = IssuedForecasts({"2026-10-02": [(t("2026-10-01 18:00"), [2.0] * 96), (t("2026-10-01 06:00"), [1.0] * 96), (t("2026-10-02 06:00"), [3.0] * 96)]})
    idx = pd.date_range("2026-10-02", periods=96, freq="15min", tz=tz)
    f.bind(idx)
    assert np.isnan(f.values(t("2026-10-01 05:59"), 0, 96)).all()  # nothing issued yet
    assert (f.values(t("2026-10-01 06:00"), 0, 96) == 1.0).all()
    assert (f.values(t("2026-10-01 17:59"), 0, 96) == 1.0).all()
    assert (f.values(t("2026-10-01 18:00"), 0, 4) == 2.0).all()
    assert (f.values(t("2026-10-02 12:00"), 0, 96) == 3.0).all()


def test_simulator_hands_only_issues_at_or_before_now_to_strategies():
    from twin.simulator import Info, _Data
    from twin.tariff import TariffParams

    tz = "Europe/Amsterdam"
    idx = pd.date_range("2026-10-02", periods=96, freq="15min", tz=tz)
    frame = pd.DataFrame({"load_kw": 1.0, "pv_kw": 0.0, "spot_eur_kwh": 0.1, "load_forecast_kw": 9.0}, index=idx)
    t = lambda s: pd.Timestamp(s, tz=tz)  # noqa: E731
    frame.attrs["load_forecast_issues"] = IssuedForecasts({"2026-10-02": [(t("2026-10-01 06:00"), [0.5] * 96), (t("2026-10-02 12:00"), [0.9] * 96)]})
    d = _Data(frame, TariffParams())
    morning = Info(d, 20, idx[20]).forecasts(8)["load_forecast_kw"].to_numpy()
    noon = Info(d, 52, idx[52]).forecasts(8)["load_forecast_kw"].to_numpy()
    assert np.allclose(morning, 0.5 * 4) and np.allclose(noon, 0.9 * 4)  # kWh per quarter -> kW; the 12:00 issue is invisible at 05:00


def test_ev_mode_exclude_lowers_the_load(tmp_path):
    outs = {}
    for mode in ("include", "exclude"):
        out = tmp_path / mode
        private_run.main(["--data", str(FIX), "--out", str(out), "--strategies", "no_battery", "--ev-mode", mode])
        outs[mode] = json.loads((out / "results.json").read_text())["variants"]["twin_forecast"]["no_battery"]["import_kwh"]
    assert outs["exclude"] < outs["include"]


def test_stats_csv_source_with_mapping(tmp_path):
    root = tmp_path / "d"
    shutil.copytree(FIX / "ha_storage", root / "ha_storage")
    (root / "ha_stats").mkdir()
    shutil.copy(Path(__file__).parent / "fixtures" / "ha_statistics.csv", root / "ha_stats" / "a.csv")
    (root / "mapping.json").write_text(json.dumps(yaml.safe_load((Path(__file__).parent / "fixtures" / "ha_statistics_mapping.yaml").read_text())))
    data, extra = private_run.load_sources(root, 90)
    assert {"load_kw", "pv_kw"} <= set(extra["stats"].columns)
    assert {"ha_stats[0]", "mapping_json"} <= set(data.hashes)


# ---- privacy hardening and energy signature
@pytest.mark.parametrize("bad", ["number.x", "switch.y", "input_boolean.z", "Sensor.foo", "see switch.y_2 here", "binary_sensor.door"])
def test_output_guard_rejects_entity_id_tokens(bad):
    with pytest.raises(ValueError, match="entity reference"):
        private_run.check_output({"k": bad})
    with pytest.raises(ValueError, match="entity reference"):
        private_run.check_output({bad: 1})
    with pytest.raises(ValueError, match="entity reference"):
        private_run.check_output(f"# text {bad}\n")


def test_output_guard_allows_normal_strings():
    private_run.check_output({"a": "nl_day_ahead_2024-01-01_2026-12-08_fetched-2026-12-08.csv", "b": "mpc_lp", "c": "0.21 EUR", "d": "twin_forecast"})


def test_unknown_forecast_item_keys_are_only_counted():
    item = {"iat": "2026-10-01T10:00:00+02:00", "p": [0.1] * 96, "bd": "x", "secret_name_a": 1, "secret_name_b": 2, "ctx": {}}
    _, st = pdta.parse_forecasts({"2026-10-02": {"s": [item]}})
    assert st["keys_seen"] == ["ctx", "iat", "p"] and st["unknown_keys"] == 3
    assert "secret_name" not in json.dumps(st)


def test_fixture_output_reports_known_keys_and_counts_only(results):
    c = results["coverage"]
    assert c["forecast_item_keys"] == ["ctx", "f", "h", "iat", "n", "p"]
    assert c["forecast_files"]["forecast_2026-10"]["unknown_keys"] == 1  # the bd field, counted not named


def test_monthly_rows_with_few_days_are_hidden_and_counted():
    def daily(dates):
        return pd.DataFrame({"grid_cost_eur": 1.0, "degradation_eur": 0.0}, index=pd.Index(dates, name="date"))

    dates = [f"2026-10-{d:02d}" for d in range(1, 8)] + [f"2026-11-{d:02d}" for d in range(1, 5)]  # 7 days, 4 days
    out, hidden = private_run.monthly({"no_battery": daily(dates), "x": daily(dates)})
    assert list(out["x"]) == ["2026-10"] and hidden == 1


def test_signature_recovers_known_coefficients():
    from twin.signature import fit_signature

    rng = np.random.default_rng(3)
    t = rng.uniform(-2, 30, 300)
    y = 6.0 + 0.9 * np.maximum(0, 15 - t) + 0.4 * np.maximum(0, t - 22) + rng.normal(0, 0.1, 300)
    s = fit_signature(t, y, subset=t > 10)
    assert s["base_kwh_day"] == pytest.approx(6.0, abs=0.2) and s["heating_kwh_per_k_day"] == pytest.approx(0.9, abs=0.03)
    assert s["cooling_kwh_per_k_day"] == pytest.approx(0.4, abs=0.05)
    assert s["tb_heating_c"] == pytest.approx(15, abs=1) and s["tb_cooling_c"] == pytest.approx(22, abs=1)
    assert s["r2"] > 0.99 and s["days"] == 300 and s["resid_mape_pct"] < 3 and s["loo_mape_pct"] < 3
    assert s["shared_days"] == int((t > 10).sum()) and "integration_forecast_mape_pct" not in s
    assert fit_signature([1, 2], [5, 6])["note"]


def test_fixture_run_reports_energy_signature_aggregates(results):
    sig = results["energy_signature"]
    assert sig["days"] == 11 and {"base_kwh_day", "r2", "resid_mape_pct", "loo_mape_pct", "integration_forecast_mape_pct", "shared_days"} <= set(sig)
    assert results["monthly_hidden_months"] == 0


def test_guard_rejects_long_lists_of_any_type_and_digit_prefixed_entities():
    with pytest.raises(ValueError, match="list of 14"):
        private_run.check_output({"days": [f"2026-10-{d:02d}" for d in range(1, 15)]})  # per-day strings
    with pytest.raises(ValueError, match="list of 14"):
        private_run.check_output({"x": [{"a": 1}] * 14})
    private_run.check_output({"days": ["a"] * 13})
    for bad in ("1sensor.x", "9number.y", "ab1switch.z"):
        with pytest.raises(ValueError, match="entity reference"):
            private_run.check_output({"k": bad})


def test_signature_and_forecast_mape_share_one_day_mask():
    from twin.signature import fit_signature

    rng = np.random.default_rng(5)
    t = rng.uniform(0, 25, 40)
    y = 5 + 0.5 * np.maximum(0, 15 - t) + rng.normal(0, 0.05, 40)
    f = y * 1.5
    t[3] = np.nan  # day dropped for a NaN temperature must leave BOTH numbers
    f[3] = y[3] * 100  # would wreck the MAPE if it were still counted
    f[4] = np.nan  # no forecast: not in the shared set
    s = fit_signature(t, y, np.ones(40, bool), f)
    assert s["days"] == 39 and s["shared_days"] == 38
    assert s["integration_forecast_mape_pct"] == pytest.approx(50.0, abs=0.01)


def test_strategy_args_carry_current_integration_defaults():
    from twin.private_run import strategy_args
    from twin.strategies import current_dp as cd

    a = strategy_args(None)
    p = cd.from_args(a).p  # unset flags fall back to the production defaults
    assert p.replan_every >= 1 and p.round_trip_efficiency_percent > 0


# ---- guard hardening (lesson 705447b7): each rule has its own test and never echoes the offending value
def _refused(obj, match):
    with pytest.raises(ValueError, match=match) as ei:
        private_run.check_output(obj)
    return str(ei.value)


def test_guard_rejects_hourly_profile_list():
    _refused({"h": [0.5] * 24}, "list of 24")
    assert private_run.MAX_LIST < 24


def test_guard_rejects_total_leaf_count():
    # every list (<= 12) and every dict (<= 30 keys) is small, only the whole output is too big
    fits = {f"d{j}": {f"g{i}": [1.5] * 12 for i in range(10)} for j in range(10)}  # 1200 leaves
    private_run.check_output(fits)
    big = {f"d{j}": {f"g{i}": [1.5] * 12 for i in range(10)} for j in range(13)}  # 1560 leaves
    assert "values" in _refused(big, "values")


def test_guard_rejects_24_lists_of_24_values():
    _refused({"x": [[0.1] * 24] * 24}, "list of 24")


def test_guard_rejects_dicts_with_many_keys():
    _refused({"x": {f"k{i}_{chr(97 + i % 26)}": 1.5 for i in range(private_run.MAX_DICT_KEYS + 1)}}, "dict of 41 keys at /x")
    private_run.check_output({"x": {f"k{i}_{chr(97 + i % 26)}": 1.5 for i in range(private_run.MAX_DICT_KEYS)}})


def test_guard_rejects_index_like_keys():
    _refused({"x": {str(i): 1.5 for i in range(13)}}, "index-like keys at /x")
    _refused({"x": {f"h{i}": 1.5 for i in range(13)}}, "index-like keys")
    _refused({"x": {f"q{i}": 1.5 for i in range(13)}}, "index-like keys")
    private_run.check_output({"x": {str(i): 1.5 for i in range(12)}, "y": {f"h{i}": 1.5 for i in range(12)}})  # <= 12 is fine


def test_guard_rejects_compact_and_slash_dates():
    for bad in ("20250110", "on 20250110.", "10/01/2025", "1/2/25"):
        msg = _refused({"k": bad}, "date at /k")
        assert bad not in msg
    private_run.check_output({"k": "123456789012", "v": "1/2", "w": "0.21 EUR"})


def test_guard_rejects_epoch_ints_but_not_allow_listed_keys(monkeypatch):
    for bad in (1736467200, 1736467200000):
        msg = _refused({"t": bad}, "epoch timestamp at /t")
        assert str(bad) not in msg
    _refused({"t": [1736467200]}, "epoch timestamp at /t")
    private_run.check_output({"n": 5000, "x": 1.7364672e9, "b": True})
    monkeypatch.setattr(private_run, "EPOCH_OK_KEYS", frozenset({"t"}))
    private_run.check_output({"t": 1736467200})
