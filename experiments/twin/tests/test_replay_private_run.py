"""Replay run: refusals before data is opened, allow-list, checks (SYNTHETIC)."""

import json
import re
import shutil
from dataclasses import replace
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from twin import private_run
from twin import replay_private_run as rpr
from twin.tariff import TariffParams

FIX = Path(__file__).parent / "fixtures" / "replay"


@pytest.fixture(scope="module")
def data(tmp_path_factory):
    root = tmp_path_factory.mktemp("data") / "snap"
    root.mkdir()
    shutil.copy(FIX / rpr.SNAPSHOT_NAME, root)
    return root


@pytest.fixture(scope="module")
def out_dir(data, tmp_path_factory):
    out = tmp_path_factory.mktemp("out") / "res"
    assert rpr.main(["--data", str(data), "--out", str(out)]) == 0
    return out


@pytest.fixture
def summary(out_dir):
    return json.loads((out_dir / rpr.OUT_NAME).read_text())


def test_only_the_summary_is_written(out_dir):
    assert [p.name for p in out_dir.iterdir()] == [rpr.OUT_NAME]


def test_all_checks_pass_on_the_fixture(summary):
    assert {k: v["status"] for k, v in summary["checks"].items()} == dict.fromkeys(
        rpr.CHECKS, "pass"
    )
    assert "end_soc_kwh" in summary


def test_output_passes_guards_and_hash(summary):
    private_run.check_output(summary)
    rpr.check_schema(summary)
    assert re.fullmatch(r"[0-9a-f]{64}", summary["input_sha256"]["snapshot"])
    assert summary["input_sha256"]["snapshot"] == rpr.sha256_file(
        FIX / rpr.SNAPSHOT_NAME
    )


def test_no_dates_or_entities_in_output(out_dir):
    text = (out_dir / rpr.OUT_NAME).read_text()
    assert not private_run.ENTITY_TOKEN.search(text)
    assert not re.search(r"\d{4}-\d{2}-\d{2}", text)


def test_volumes_are_consistent(summary):
    q, k = summary["volumes"]["quarters"], summary["volumes"]["kwh"]
    assert all(q[x] > 0 for x in ("charge", "discharge", "buy"))
    assert all(isinstance(v, int) for v in q.values()) and all(
        v >= 0 for v in k.values()
    )


def test_same_input_is_byte_identical(data, out_dir, tmp_path):
    rpr.main(["--data", str(data), "--out", str(tmp_path / "b")])
    assert (tmp_path / "b" / rpr.OUT_NAME).read_bytes() == (
        out_dir / rpr.OUT_NAME
    ).read_bytes()


def test_schema_rejects_extra_keys_and_bad_status(summary):
    extra = json.loads(json.dumps(summary))
    extra["checks"]["net_cost"]["date"] = "x"
    with pytest.raises(ValueError, match="unexpected keys"):
        rpr.check_schema(extra)
    bad = json.loads(json.dumps(summary))
    bad["checks"]["net_cost"]["status"] = "maybe"
    with pytest.raises(ValueError, match="status"):
        rpr.check_schema(bad)


def test_a_broken_wear_rate_is_reported_as_fail(data, tmp_path, monkeypatch):
    real = rpr.simulate

    def skewed(frame, tariff, battery, strat):
        res = real(frame, tariff, battery, strat)
        res.steps["degradation_eur"] *= 2
        return res

    monkeypatch.setattr(rpr, "simulate", skewed)
    res = rpr.build_result(data)
    assert res["checks"]["wear_cost"]["status"] == "fail"
    assert res["checks"]["net_cost"]["status"] == "fail"


@pytest.mark.parametrize(
    ("mutate", "match"),
    [
        (lambda d: d.update(version=2), "version"),
        (lambda d: d.update(load_kwh=d["load_kwh"][:50]), "equal-length"),
        (lambda d: d.update(battery={"nope": 1}), "battery"),
        (lambda d: d["pv_kwh"].__setitem__(0, -1.0), "non-negative"),
    ],
)
def test_bad_snapshot_is_refused_without_echoing_values(data, tmp_path, mutate, match):
    doc = json.loads((FIX / rpr.SNAPSHOT_NAME).read_text())
    mutate(doc)
    bad = tmp_path / "bad"
    bad.mkdir()
    (bad / rpr.SNAPSHOT_NAME).write_text(json.dumps(doc))
    with pytest.raises(SystemExit, match=match):
        rpr.build_result(bad)


# --- refusals happen before --data is opened and create nothing
def run_refused(out, data):
    with pytest.raises(SystemExit) as e:
        rpr.main(["--data", str(data), "--out", str(out)])
    assert e.value.code not in (0, None)
    return str(e.value.code)


def test_out_inside_repo_refused(tmp_path):
    out = private_run.REPO_ROOT / "replay_out_must_not_exist"
    assert "git work tree" in run_refused(out, tmp_path / "missing")
    assert not out.exists()


def test_out_inside_git_dir_refused(tmp_path):
    (tmp_path / "repo" / ".git").mkdir(parents=True)
    out = tmp_path / "repo" / "sub" / "out"
    assert "git work tree" in run_refused(out, tmp_path / "missing")
    assert not out.exists() and not (tmp_path / "repo" / "sub").exists()


def test_out_symlink_into_repo_refused(tmp_path):
    link = tmp_path / "link"
    link.symlink_to(private_run.REPO_ROOT)
    out = link / "replay_out_must_not_exist"
    assert "git work tree" in run_refused(out, tmp_path / "missing")
    assert not (private_run.REPO_ROOT / "replay_out_must_not_exist").exists()


def test_out_inside_or_equal_to_data_refused(data):
    for out in (data / "res", data):
        assert "data directory" in run_refused(out, data)
    assert not (data / "res").exists()


def test_out_symlink_into_data_refused(data, tmp_path):
    link = tmp_path / "dlink"
    link.symlink_to(data)
    assert "data directory" in run_refused(link / "res", data)
    assert not (data / "res").exists()


def test_missing_data_is_refused(tmp_path, monkeypatch):
    monkeypatch.delenv("TWIN_PRIVATE_DATA", raising=False)
    with pytest.raises(SystemExit, match="--data is required"):
        rpr.main(["--out", str(tmp_path / "o")])
    assert not (tmp_path / "o").exists()


def test_objective_window_is_the_plans_own_length(data, monkeypatch):
    seen = {}
    real = rpr.EmsLP

    class Spy(real):
        def decide(self, state, info):
            out = super().decide(state, info)
            seen["steps"] = self.diagnostics.get("objective_steps")
            return out

    monkeypatch.setattr(rpr, "EmsLP", Spy)
    rpr.build_result(data)
    # prices known to the end of the day, not the 192 cap
    assert 0 < seen["steps"] < 192


def test_a_perturbed_objective_is_reported_as_fail(data, monkeypatch):
    real = rpr.EmsLP

    class Skewed(real):
        def decide(self, state, info):
            out = super().decide(state, info)
            # far beyond floor + fraction of gross
            self.diagnostics["objective_eur"] += 0.5
            return out

    monkeypatch.setattr(rpr, "EmsLP", Skewed)
    assert rpr.build_result(data)["checks"]["lp_objective"]["status"] == "fail"


def test_a_wrong_window_length_is_reported_as_fail(data, monkeypatch):
    real = rpr.EmsLP

    class Longer(real):
        def decide(self, state, info):
            out = super().decide(state, info)
            self.diagnostics["objective_steps"] = 192
            return out

    monkeypatch.setattr(rpr, "EmsLP", Longer)
    assert rpr.build_result(data)["checks"]["lp_objective"]["status"] == "fail"


# ---------------------------------------------------------------- scenario
def _frame(start, periods):
    idx = pd.date_range(
        pd.Timestamp(start).tz_localize("Europe/Amsterdam"),
        periods=periods,
        freq="15min",
    )
    return pd.DataFrame({"spot_eur_kwh": 0.10}, index=idx)


def _snapshot(tmp_path, start):
    doc = json.loads((FIX / rpr.SNAPSHOT_NAME).read_text())
    doc["start"] = start
    root = tmp_path / "snap"
    root.mkdir()
    (root / rpr.SNAPSHOT_NAME).write_text(json.dumps(doc))
    return root


def test_scenario_flag_refuses_unknown_values(data, tmp_path):
    with pytest.raises(SystemExit):
        rpr.main(
            ["--data", str(data), "--out", str(tmp_path / "o"), "--scenario", "2028"]
        )
    assert not (tmp_path / "o").exists()
    with pytest.raises(ValueError, match="unknown scenario"):
        rpr.scenario_tariff(_frame("2026-12-31", 4), "2028")


def test_auto_switches_at_local_midnight_not_utc():
    # 2026-12-31 23:45 local is 22:45Z, 2027-01-01 00:00 local is 23:00Z
    frame = _frame("2026-12-31 23:30", 4)
    t = rpr.scenario_tariff(frame, "auto")
    imp = t.import_price(frame["spot_eur_kwh"].to_numpy())
    old = TariffParams.scenario("2026").import_price(0.10)
    new = TariffParams.scenario("2027").import_price(0.10)
    assert old != new
    np.testing.assert_allclose(imp, [old, old, new, new])
    assert list(t.early_mask) == [True, True, False, False]


def test_auto_summer_time_boundary_in_other_year_is_unaffected():
    frame = _frame("2026-10-24 22:00", 16 * 24)  # spans the end of DST: still all early
    assert rpr.scenario_tariff(frame, "auto").early_mask.all()


def test_explicit_scenarios_are_plain_tariffs():
    frame = _frame("2026-12-31", 8)
    assert rpr.scenario_tariff(frame, "2026") == TariffParams.scenario("2026")
    assert rpr.scenario_tariff(frame, "2027") == TariffParams.scenario("2027")


def test_netting_applies_before_the_switch_only():
    frame = _frame("2026-12-31 23:15", 4)  # 3 early quarters, 1 late
    t = rpr.scenario_tariff(frame, "auto")
    p_imp = t.import_price(frame["spot_eur_kwh"].to_numpy())
    p_exp = t.export_price(frame["spot_eur_kwh"].to_numpy())
    years = [2026, 2026, 2026, 2027]
    # imports of 1 kWh in quarter 1, exports of 1 kWh in quarters 2 and 4
    imp, exp = [4, 0, 0, 0], [0, 4, 0, 4]
    credit = t.net_metering_credit(years, imp, exp, p_imp, p_exp)
    assert credit == pytest.approx(1.0 * (p_imp[1] - p_exp[1]))  # q4 export: no credit


def test_december_netting_is_capped_at_the_years_imports():
    frame = _frame("2026-12-31 22:30", 10)  # 6 early quarters, 4 late
    t = rpr.scenario_tariff(frame, "auto")
    spot = frame["spot_eur_kwh"].to_numpy()
    p_imp, p_exp = t.import_price(spot), t.export_price(spot)
    years = [2026] * 6 + [2027] * 4
    # 2026: 1 kWh imported, 3 kWh exported -> 1 kWh netted, 2 kWh at the feed-in fee
    imp = [4, 0, 0, 0, 0, 0, 4, 4, 4, 4]
    exp = [0, 4, 4, 4, 0, 0, 4, 4, 4, 4]
    credit = t.net_metering_credit(years, imp, exp, p_imp, p_exp)
    gain = p_imp[1] - p_exp[1]
    assert credit == pytest.approx(1.0 * gain)  # not 3 kWh, and nothing for 2027


def test_the_summary_labels_the_scenario_without_dates(data, tmp_path):
    out = tmp_path / "res"
    assert rpr.main(["--data", str(data), "--out", str(out), "--scenario", "2026"]) == 0
    text = (out / rpr.OUT_NAME).read_text()
    assert json.loads(text)["scenario"] == "2026"
    assert not re.search(r"\d{4}-\d{2}-\d{2}", text)


def test_a_snapshot_spanning_the_year_end_runs(tmp_path):
    root = _snapshot(tmp_path, "2026-12-30T00:00:00")  # 3 days: 2 before, 1 after
    auto = rpr.build_result(root)
    assert auto["scenario"] == "auto"
    assert {c["status"] for c in auto["checks"].values()} <= {"pass", "not_checked"}


def test_a_2027_only_snapshot_equals_the_plain_2027_result(tmp_path):
    root = _snapshot(tmp_path, "2027-02-10T00:00:00")
    auto = rpr.build_result(root, "auto")
    plain = rpr.build_result(root, "2027")
    auto.pop("scenario"), plain.pop("scenario")
    assert auto == plain


def test_a_2026_only_snapshot_equals_the_plain_2026_result(tmp_path):
    root = _snapshot(tmp_path, "2026-02-10T00:00:00")
    auto = rpr.build_result(root, "auto")
    plain = rpr.build_result(root, "2026")
    auto.pop("scenario"), plain.pop("scenario")
    assert auto == plain


def _with_fixed_costs(monkeypatch, eur_day=0.5, tax_reduction=0.1):
    real = rpr.scenario_tariff

    def tariff(frame, scenario):
        t = real(frame, scenario)
        return replace(
            t,
            fixed_cost_eur_day=eur_day,
            tax_reduction_eur_day=tax_reduction,
            early=t.early and replace(t.early, fixed_cost_eur_day=eur_day),
        )

    monkeypatch.setattr(rpr, "scenario_tariff", tariff)


def _skew_summary(monkeypatch, key, factor=0.0):
    """Make the simulator summary drop (or scale) one of its cost terms."""
    real = rpr.simulate

    def skewed(frame, tariff, battery, strat):
        res = real(frame, tariff, battery, strat)
        res.summary["total_cost_eur"] -= (
            (1 - factor) * res.summary[key] * (1 if key == "fixed_costs_eur" else -1)
        )
        return res

    monkeypatch.setattr(rpr, "simulate", skewed)


def test_net_cost_passes_with_netting_and_fixed_costs(tmp_path, monkeypatch):
    _with_fixed_costs(monkeypatch)
    root = _surplus_snapshot(tmp_path, "2026-12-30T00:00:00")
    res = rpr.build_result(root, "2026")
    net = res["checks"]["net_cost"]
    assert net["status"] == "pass"
    real = rpr.simulate(*_sim_args(root, monkeypatch))
    assert real.summary["fixed_costs_eur"] > 0
    assert real.summary["netting_credit_eur"] > 0


def _surplus_snapshot(tmp_path, start, pv_factor=4.0):
    """Early imports, then a large PV surplus: netting credit > 0.

    The year-to-date netting only credits exports that follow imports, so the
    first quarters carry a load spike that the battery cannot cover.
    """
    root = _snapshot(tmp_path, start)
    path = root / rpr.SNAPSHOT_NAME
    doc = json.loads(path.read_text())
    doc["pv_kwh"] = [v * pv_factor for v in doc["pv_kwh"]]
    doc["load_kwh"][:8] = [10.0] * 8
    path.write_text(json.dumps(doc))
    return root


def _sim_args(root, monkeypatch):
    frame, battery, _ = rpr.load_snapshot(root)
    tariff = rpr.scenario_tariff(frame, "2026")
    return frame, tariff, battery, rpr.EmsLP(battery, tariff)


@pytest.mark.parametrize("key", ["netting_credit_eur", "fixed_costs_eur"])
def test_a_dropped_term_in_the_summary_fails_net_cost(tmp_path, monkeypatch, key):
    _with_fixed_costs(monkeypatch)
    root = _surplus_snapshot(tmp_path, "2026-12-30T00:00:00")
    _skew_summary(monkeypatch, key)
    res = rpr.build_result(root, "2026")
    assert res["checks"]["net_cost"]["status"] == "fail"
