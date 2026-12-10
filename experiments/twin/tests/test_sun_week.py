"""Synthetic sun week: seeded, shaped, causal, noisy as designed, aggregates only."""

import json
import re
from pathlib import Path

import numpy as np
import pytest
from twin import sun_week
from twin.forecast import (
    PV_S_FAR,
    PV_S_NEAR,
    STREAM_PV,
    IssueLayout,
    error_sigma,
    issue_z,
)
from twin.frame import validate_frame
from twin.run import bound_label, pessimistic_frame
from twin.simulator import Info, _Data
from twin.strategies import EmsLP
from twin.synthetic import generate_sun_week

DOC = Path(__file__).resolve().parents[1] / "PRICE_SCENARIOS.md"
ENTITY = re.compile(r"^[a-z_]+\.[a-z0-9_]+$")


@pytest.fixture(scope="module")
def week_summary(tmp_path_factory):
    out = tmp_path_factory.mktemp("sun_week")
    sun_week.run_week(42, out)
    return json.loads((out / "summary.json").read_text()), (
        out / "summary.json"
    ).read_bytes()


def test_same_seed_is_identical_and_other_seed_differs(week_summary):
    a, b = generate_sun_week(7), generate_sun_week(7)
    assert a.to_csv() == b.to_csv() and a.attrs == b.attrs
    assert a.to_csv() != generate_sun_week(8).to_csv()
    # a full second run gives a byte-identical summary.json
    assert week_summary[1] == _rerun_bytes()


def _rerun_bytes():
    import tempfile

    with tempfile.TemporaryDirectory() as d:
        sun_week.run_week(42, d)
        return (Path(d) / "summary.json").read_bytes()


def test_shape_of_the_week():
    f = generate_sun_week(42)
    assert len(f) == 672 and f.index.tz is not None
    validate_frame(f)
    hour = f.index.hour + f.index.minute / 60
    weekend = f.index.day_of_week >= 5
    midday = (hour >= 11) & (hour < 16)
    assert ((f["spot_eur_kwh"] < 0) == (weekend & midday)).all()
    assert (f.loc[~weekend & midday, "spot_eur_kwh"] > 0).all()
    daily = f["pv_kw"].groupby(f.index.date).sum()
    assert daily.iloc[-1] <= 0.1 * daily.iloc[3:6].min()
    assert f.index[0].day_of_week == 4  # starts on a Friday


def test_forecasts_ignore_everything_after_t(battery, tariff):
    # the PV forecast is by design a noisy copy of the PV truth (as in the real-data
    # model), so the realised load and spot are what gets perturbed here
    frame = generate_sun_week(42)
    lay = _Data(frame, tariff).layout
    i = int(next(k for k in range(96, 400) if lay.offset[k] == 0)) + 5
    bad = frame.copy()
    bad.iloc[i + 1 :, bad.columns.get_loc("load_kw")] = 9.0
    bad.iloc[i + 1 :, bad.columns.get_loc("spot_eur_kwh")] = 5.0

    def arrays(fr):
        return EmsLP(battery, tariff).forecast_arrays(
            Info(_Data(fr, tariff), i, fr.index[i]), 96
        )

    la, pa = arrays(frame)
    lb, pb = arrays(bad)
    assert la.tobytes() == lb.tobytes() and pa.tobytes() == pb.tobytes()


def test_noise_is_independent_and_grows_with_lead():
    assert error_sigma(0.0) == PV_S_NEAR and error_sigma(24.0) == PV_S_FAR
    frame = generate_sun_week(42)
    lay = IssueLayout(frame.index)
    i = int(next(k for k in range(96, 400) if lay.offset[k] == 0))
    n = 96
    k = np.arange(n)
    day_rel = lay.day[i : i + n] - lay.issue_day[i]

    def z(seed, block):
        return issue_z(seed, STREAM_PV, block, 0, k, day_rel)

    b0 = int(lay.block[i])
    first = np.array([z(s, b0) for s in range(1000)])
    second = np.array([z(s, b0 + 1) for s in range(1000)])
    corr = [np.corrcoef(first[:, j], second[:, j])[0, 1] for j in range(n)]
    # the day-level component is shared by many targets, so judge the worst correlation
    assert np.max(np.abs(corr)) < 0.2, max(np.abs(corr))
    lead = k * 0.25
    err = error_sigma(lead) * first
    stds = [
        err[:, (lead >= a) & (lead < b)].std() for a, b in ((0, 6), (6, 12), (12, 24))
    ]
    assert stds[0] <= stds[1] <= stds[2], stds


def test_pessimistic_run_is_present(week_summary):
    assert "ems_lp_pessimistic" in week_summary[0]["strategies"]
    frame = generate_sun_week(42)
    pess = pessimistic_frame(frame, sun_week.PESSIMISTIC_SCALE)
    for key in ("pv_forecast", "load_forecast"):
        assert pess.attrs[key]["scale"] == pytest.approx(
            1.5 * frame.attrs[key]["scale"]
        )
    assert sun_week.PESSIMISTIC_SCALE == 1.5


def test_sun_week_raises_without_issue_model(monkeypatch):
    def no_model(seed):
        f = generate_sun_week(seed)
        f.attrs.pop("pv_forecast"), f.attrs.pop("load_forecast")
        return f

    monkeypatch.setattr(sun_week, "generate_sun_week", no_model)
    with pytest.raises(ValueError, match="pessimistic"):
        sun_week.run_week(42)


def test_summary_keys_and_no_private_strings(week_summary):
    strategies = week_summary[0]["strategies"]
    assert set(strategies) == {*sun_week.STRATEGIES, sun_week.PESSIMISTIC}
    for name, e in strategies.items():
        expected = set(sun_week.KEYS) | (
            {"bound_label"} if name == "perfect_foresight_lp" else set()
        )
        assert set(e) == expected
        assert e["end_soc_kwh"] is not None and e["soc_adjusted_total_eur"] is not None
        assert e["calibration"] == "none"
        assert (e["lp_objective_eur"] is not None) == (
            name in ("ems_lp", "ems_lp_pessimistic", "perfect_foresight_lp")
        )
        assert not any(isinstance(v, str) and ENTITY.match(v) for v in e.values())


def test_bound_wording(week_summary):
    ok = {
        "scenario": "2027",
        "lp_window_days": 0,
        "statuses": {"Optimal"},
        "mip_rel_gap": None,
        "same_physics": True,
        "bands_vs_top_ok": True,
        "tiebreak_ok": True,
    }
    assert bound_label(**ok)[0] == "upper-bound"
    assert sun_week.pf_label({"Optimal"}, True, True, True) == "upper-bound"
    assert sun_week.pf_label({"Optimal"}) == "near-upper-bound"
    assert sun_week.pf_label({"Optimal"}, True, True, False) == "near-upper-bound"
    for name, e in week_summary[0]["strategies"].items():
        assert ("bound_label" in e) == (name == "perfect_foresight_lp")
        for key, v in e.items():
            if isinstance(v, str) and key != "bound_label":
                assert "bound" not in v
    assert week_summary[0]["strategies"]["perfect_foresight_lp"]["bound_label"] in (
        "upper-bound",
        "near-upper-bound",
    )
    text = DOC.read_text()
    section = text[text.index("## Synthetic sun week") :]
    rest = section.replace("near-upper-bound", "").replace("upper-bound", "")
    assert "bound" not in rest.lower()
