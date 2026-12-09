"""Forecasts as consumed by ``EmsLP``: causal, error grows with lead, independent per issue,
reproducible; plus the central/pessimistic side-by-side report of ``twin.run``."""

import json

import numpy as np
import pandas as pd
import pytest

from twin import run
from twin.forecast import ISSUE_STEPS, IssuedForecasts
from twin.simulator import Info, _Data
from twin.strategies import EmsLP

SEEDS = range(200)
BUCKETS = ((0, 6), (6, 12), (12, 24), (24, 36))
H = 144  # 36 h


def make_frame(seed=0, load_model=True, pv_model=False, days=3):
    idx = pd.date_range("2025-06-02", periods=96 * days, freq="15min", tz="Europe/Amsterdam")
    hour = idx.hour.to_numpy() + idx.minute.to_numpy() / 60
    pv = np.clip(3.0 * np.sin(np.pi * (hour - 6) / 14), 0, None) * (hour > 6) * (hour < 20)
    rng = np.random.default_rng(1)
    df = pd.DataFrame(
        {"load_kw": 1.0 + 0.1 * rng.random(len(idx)), "pv_kw": pv, "spot_eur_kwh": 0.1 + 0.02 * rng.random(len(idx))},
        index=idx,
    )
    df["load_forecast_kw"] = 1.0
    df["pv_forecast_kw"] = pv
    if load_model:
        df.attrs["load_forecast"] = {"seed": seed, "scale": 1.0}
    if pv_model:
        df.attrs["pv_forecast"] = {"seed": seed, "kwp": 5.0, "bias": 0.0, "scale": 1.0, "shape_mix": 0.7}
        df["pv_p10_kw"] = pv
        df["pv_p90_kw"] = pv
    return df


def arrays_at(frame, tariff, battery, i, h=H):
    d = _Data(frame, tariff)
    return EmsLP(battery, tariff).forecast_arrays(Info(d, i, frame.index[i]), h)


def issue_start(frame, tariff):
    """First step with offset 0 (a new issue) that leaves a full 36 h horizon."""
    lay = _Data(frame, tariff).layout
    return int(next(i for i in range(ISSUE_STEPS, len(frame) - H) if lay.offset[i] == 0))


@pytest.mark.parametrize("pv_model", [False, True])
@pytest.mark.parametrize("offset", [0, 5, 17])
def test_forecast_arrays_ignore_everything_after_t(battery, tariff, pv_model, offset):
    frame = make_frame(pv_model=pv_model)
    i = issue_start(frame, tariff) + offset
    bad = frame.copy()
    c = bad.columns.get_loc
    bad.iloc[i + 1 :, c("load_kw")] = 9.0
    bad.iloc[i + 1 :, c("spot_eur_kwh")] = -0.4
    if not pv_model:  # with the PV model the forecast is a noisy copy of the synthetic PV truth by design
        bad.iloc[i + 1 :, c("pv_kw")] = 4.9
    la, pa = arrays_at(frame, tariff, battery, i)
    lb, pb = arrays_at(bad, tariff, battery, i)
    assert la.tobytes() == lb.tobytes() and pa.tobytes() == pb.tobytes()
    # counterpart: the nowcast of step 0 is the one value the strategy may read live
    live = frame.copy()
    live.iloc[i, live.columns.get_loc("load_kw")] = 7.0
    assert arrays_at(live, tariff, battery, i)[0][0] == 7.0


def test_issued_forecasts_published_after_t_are_invisible(battery, tariff):
    frame = make_frame(load_model=False)
    day = frame.index[0].strftime("%Y-%m-%d")
    i = 40
    t = frame.index[i]
    early = [(frame.index[0], [0.5] * 96)]
    late = early + [(t + pd.Timedelta(minutes=15), [9.0] * 96)]
    got = []
    for issues in (early, late):
        f = frame.copy()
        f.attrs["load_forecast_issues"] = IssuedForecasts({day: issues})
        got.append(arrays_at(f, tariff, battery, i, 8)[0])
    assert got[0].tobytes() == got[1].tobytes()
    assert np.allclose(got[0][1:], 0.5 * 4)  # kWh per quarter -> kW


def _log_errors(seed, tariff, i):
    frame = make_frame(seed=seed)
    d = _Data(frame, tariff)
    fc = Info(d, i, frame.index[i]).forecasts(H)["load_forecast_kw"].to_numpy()
    return np.log(fc)  # the base forecast column is 1.0, so this is the pure error


def test_error_std_is_non_decreasing_over_lead_buckets(tariff):
    i = issue_start(make_frame(), tariff)
    err = np.array([_log_errors(s, tariff, i) for s in SEEDS])
    lead = np.arange(H) * 0.25
    stds = [err[:, (lead >= a) & (lead < b)].std() for a, b in BUCKETS]
    assert all(x < y for x, y in zip(stds, stds[1:])), stds  # strictly growing in practice


def test_consecutive_issues_have_independent_noise(tariff):
    # One seed gives one realisation of a strongly autocorrelated series, so a single-series
    # correlation says little. Across the 200 seeds each target quarter has 200 independent draws
    # per issue; the correlation of the two issues' errors is taken per target quarter.
    i0 = issue_start(make_frame(), tariff)
    n = H - ISSUE_STEPS  # target quarters covered by both issues
    first = np.array([_log_errors(s, tariff, i0)[ISSUE_STEPS:] for s in SEEDS])
    second = np.array([_log_errors(s, tariff, i0 + ISSUE_STEPS)[:n] for s in SEEDS])
    corr = np.array([np.corrcoef(first[:, k], second[:, k])[0, 1] for k in range(n)])
    assert np.abs(corr).mean() < 0.2 and np.abs(corr).max() < 0.35, (np.abs(corr).mean(), np.abs(corr).max())
    # counterpart: the same issue against itself is of course fully correlated
    assert np.corrcoef(first[:, 0], first[:, 0])[0, 1] > 0.99


def test_same_seed_is_byte_identical_and_other_seed_differs(battery, tariff):
    frame = make_frame(pv_model=True, seed=5)
    i = issue_start(frame, tariff) + 3
    a = arrays_at(frame, tariff, battery, i)
    b = arrays_at(make_frame(pv_model=True, seed=5), tariff, battery, i)
    c = arrays_at(make_frame(pv_model=True, seed=6), tariff, battery, i)
    assert a[0].tobytes() == b[0].tobytes() and a[1].tobytes() == b[1].tobytes()
    assert a[0].tobytes() != c[0].tobytes()


def test_no_new_forecast_function_in_forecast_module():
    import inspect

    from twin import forecast

    names = {n for n, o in inspect.getmembers(forecast, inspect.isfunction) if o.__module__ == forecast.__name__}
    assert not {n for n in names if "issue_forecast" in n and n not in {"pv_issue_forecast", "load_issue_forecast"}}


def test_summary_shows_central_and_pessimistic_side_by_side(tmp_path, monkeypatch, battery):
    frame = make_frame(pv_model=True).iloc[: 96 * 2]
    monkeypatch.setattr(run, "load_data", lambda *a, **k: frame)
    argv = ["--data", "synthetic", "--strategies", "no_battery,ems_lp", "--out", str(tmp_path)]
    assert run.main(argv) == 0
    s = json.loads((tmp_path / "summary.json").read_text())
    st = s["strategies"]
    assert st["ems_lp"]["forecast_label"] == "upper estimate"
    assert st["ems_lp_pessimistic"]["forecast_label"].startswith("pessimistic")
    assert s["forecast"]["pessimistic_scale"] == 1.5
    md = (tmp_path / "summary.md").read_text()
    row = next(x for x in md.splitlines() if x.startswith("| ems_lp |") and "upper estimate" in x)
    assert row
    assert any(x.startswith("| ems_lp_pessimistic |") for x in md.splitlines())
    # the pessimistic run used larger errors, the central frame was not modified
    assert frame.attrs["load_forecast"]["scale"] == 1.0


def test_pessimistic_frame_scales_errors_only(week_fc):
    assert run.pessimistic_frame(week_fc, 1.5) is None  # static columns: nothing to scale
    f = make_frame(pv_model=True)
    g = run.pessimistic_frame(f, 1.5)
    assert g.attrs["pv_forecast"]["scale"] == 1.5 and g.attrs["load_forecast"]["scale"] == 1.5
    assert f.attrs["pv_forecast"]["scale"] == 1.0
