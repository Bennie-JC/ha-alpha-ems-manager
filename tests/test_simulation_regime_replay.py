"""Regime replay: synthetic dump built in tmp_path; nothing real is committed."""

from __future__ import annotations

import ast
import json
import math
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

pytest.importorskip("numpy", reason="the harness needs numpy")
pytest.importorskip("highspy", reason="the harness needs highspy")

from tools.simulation.assumptions import Assumptions
from tools.simulation.privacy import check_sim_output
from tools.simulation.scenarios import regime_replay as rr

TZ = ZoneInfo("Europe/Amsterdam")
DAYS = "2026-12-26,2026-12-27"
MODULE = Path(rr.__file__)


def _make_dump(root: Path) -> Path:
    dump = root / "dump"
    (dump / ".storage").mkdir(parents=True)
    days: dict = {}
    actuals = []
    for d in (date(2026, 12, 26), date(2026, 12, 27)):
        quarters = {}
        for q in range(96):
            local = datetime(d.year, d.month, d.day, tzinfo=TZ) + timedelta(
                minutes=15 * q
            )
            stamp = local.astimezone(UTC).isoformat()
            hour = q // 4
            price = 0.30 + 0.12 * math.sin(hour / 24 * 2 * math.pi)
            if hour < 5:
                action, kwh = "charge", 0.5
            elif 17 <= hour < 20:
                action, kwh = "discharge", -0.6
            else:
                action, kwh = "hold", 0.0
            quarters[f"{q // 4:02d}:{q % 4 * 15:02d}"] = {
                "quarter_start": stamp,
                "planned_action": action,
                "planned_battery_kwh": kwh,
                "price": price,
            }
            actuals.append(
                {
                    "quarter_start": stamp,
                    "load_kwh": 0.15 + (0.1 if 17 <= hour < 21 else 0.0),
                    "pv_kwh": 0.1 if 10 <= hour < 14 else 0.0,
                }
            )
        days[d.isoformat()] = {"quarter_history": {"quarters": quarters}}
    (dump / ".storage" / "dom.x.ev.2026-12").write_text(
        json.dumps({"version": 1, "data": {"days": days}})
    )
    (dump / "actuals.json").write_text(json.dumps({"quarters": actuals}))
    return dump


@pytest.fixture(scope="module")
def replay(tmp_path_factory):
    dump = _make_dump(tmp_path_factory.mktemp("rr"))
    a = Assumptions(capacity_kwh=10.0, forecast_source="perfect", horizon_h=24)
    return rr.run_regime_replay(dump, rr.parse_days(DAYS), a), a


def test_cli_writes_outside_git_and_refuses_inside(tmp_path, capsys):
    dump = _make_dump(tmp_path)
    out = tmp_path / "out"
    args = ["--dump", str(dump), "--i-confirm-copy", "--days", DAYS]
    args += ["--capacity-kwh", "10", "--horizon-h", "24"]
    assert rr.main([*args, "--out", str(out)]) == 0
    results = json.loads((out / "results.json").read_text())
    assumptions = json.loads((out / "assumptions.json").read_text())
    check_sim_output(results)
    check_sim_output(assumptions)
    assert len(results["results"]["hourly_rows"]) == 48
    # AC-6: the assumptions name every required field.
    assert assumptions["tariff_regime"] == ["netting_2026", "post_netting_2027"]
    for key in (
        "wear_eur_per_kwh",
        "efficiency_one_way",
        "reserve_rule",
        "horizon_h",
        "forecast_source",
        "period",
        "seed",
        "date_shift_days",
    ):
        assert key in assumptions
    assert not {"flat", "dynamic"} & set(assumptions["tariff_regime"])
    inside = Path(__file__).resolve().parent / "_rr_out_must_not_exist"
    assert rr.main([*args, "--out", str(inside)]) == 2
    assert not inside.exists()
    assert "git tree" in capsys.readouterr().err


def test_regimes_come_from_the_gate_and_the_dates_are_shifted():
    real = [
        datetime(2026, 12, 26, 10, tzinfo=UTC),
        datetime(2026, 12, 27, 10, tzinfo=UTC),
    ]
    shifted = [s + timedelta(days=rr.DATE_SHIFT_DAYS) for s in real]
    rr.assert_regimes(real, shifted)
    assert shifted[0].astimezone(TZ).date() == date(2027, 1, 2)
    assert shifted[0].weekday() == real[0].weekday()
    with pytest.raises(rr.ScenarioError):
        rr.assert_regimes(shifted, real)


def _cli(tmp_path, *extra):
    dump = _make_dump(tmp_path)
    out = tmp_path / "out"
    args = ["--dump", str(dump), "--i-confirm-copy", "--days", DAYS]
    args += ["--capacity-kwh", "10", "--horizon-h", "24", "--out", str(out)]
    assert rr.main([*args, *extra]) == 0
    res = json.loads((out / "results.json").read_text())["results"]
    asm_ = json.loads((out / "assumptions.json").read_text())
    return res, asm_


@pytest.mark.parametrize(
    ("choice", "want"),
    [
        ("netting_2026", ["netting_2026"]),
        ("post_netting_2027", ["post_netting_2027"]),
        ("both", ["netting_2026", "post_netting_2027"]),
    ],
)
def test_force_regime_selects_the_replayed_regimes(tmp_path, choice, want):
    res, assumptions = _cli(tmp_path, "--force-regime", choice)
    assert assumptions["tariff_regime"] == want
    assert {e["regime"] for e in res["explanation"]} == set(want)
    for row in res["hourly_rows"]:
        assert [k for k in row if k in rr.REGIMES] == want
        assert "eur_post_netting_2027" in row["recorded"]
    # The regime of the date sets comes from the public gate rule.
    gate = rr._integration("ems.tariffs.gate")
    assert gate.regime_of(date(2026, 12, 26)) == "netting_2026"
    assert gate.regime_of(date(2027, 1, 2)) == "post_netting_2027"


def test_default_force_regime_equals_both(tmp_path):
    default, _ = _cli(tmp_path / "a")
    both, _ = _cli(tmp_path / "b", "--force-regime", "both")
    assert default == both


def test_single_regime_run_still_asserts_both_date_sets(replay, tmp_path, monkeypatch):
    dump = _make_dump(tmp_path)
    a = Assumptions(capacity_kwh=10.0, forecast_source="perfect", horizon_h=24)
    only = ("post_netting_2027",)
    res = rr.run_regime_replay(dump, rr.parse_days(DAYS), a, regimes=only)
    assert {e["regime"] for e in res["explanation"]} == set(only)
    # an invalid shifted set (shift 0) is still refused with one regime
    monkeypatch.setattr(rr, "DATE_SHIFT_DAYS", 0)
    with pytest.raises(rr.ScenarioError):
        rr.run_regime_replay(dump, rr.parse_days(DAYS), a, regimes=only)


def test_regime_prices_differ_and_use_all_in_service(replay):
    rows = replay[0]["hourly_rows"]
    assert {r["netting_2026"]["action"] for r in rows} <= {
        "charge",
        "discharge",
        "hold",
    }
    assert any(r["netting_2026"]["eur"] != r["post_netting_2027"]["eur"] for r in rows)


def test_hour_rows_hold_action_kwh_eur_and_alternative(replay):
    for row in replay[0]["hourly_rows"]:
        for block in ("netting_2026", "post_netting_2027", "recorded"):
            assert {"action", "kwh", "eur", "alt_eur"} <= set(row[block])
    rec = replay[0]["hourly_rows"][2]["recorded"]
    assert rec["action"] == "charge"
    assert rec["kwh"] == pytest.approx(2.0)  # four quarters of 0.5


def test_categories_sum_to_the_daily_difference(replay):
    explanation = replay[0]["explanation"]
    assert {e["regime"] for e in explanation} == set(rr.REGIMES)
    assert {e["day"] for e in explanation} == {"2026-12-26", "2026-12-27"}
    for e in explanation:
        total = sum(c["delta_eur"] for c in e["categories"])
        assert total == pytest.approx(e["total_delta_eur"], abs=1e-6)
        assert abs(e["residual_eur"]) < 1e-6
        assert any(c["category"] == "price_regime" for c in e["categories"])
    # netting_2026 replay vs beta.113 has no price-regime component
    for e in explanation:
        if e["regime"] == rr.REGIME_NETTING:
            pr = next(c for c in e["categories"] if c["category"] == "price_regime")
            assert pr["delta_eur"] == pytest.approx(0.0, abs=1e-9)


def test_export_and_hold_decisions_carry_their_alternative(replay):
    alts = [
        (e["regime"], a) for e in replay[0]["explanation"] for a in e["alternatives"]
    ]
    assert any(a["kind"] == "hold" for _, a in alts)
    for _, a in alts:
        assert {"decision_eur", "alternative_eur", "delta_eur", "hours"} <= set(a)
        assert a["delta_eur"] == pytest.approx(
            a["decision_eur"] - a["alternative_eur"], abs=1e-8
        )


def test_hold_alternative_is_the_better_move():
    a = Assumptions(capacity_kwh=10.0)
    h = rr.Hour(
        start=datetime(2026, 12, 26, 12, tzinfo=UTC),
        day=date(2026, 12, 26),
        hour=13,
        market=(0.0,) * 4,
        load_kwh=1.0,
        pv_kwh=0.0,
        recorded_kwh=0.0,
    )
    # a very high import price: discharging beats holding
    alt = rr.alternative_value(a, h, "hold", 5.0, 1.0, 0.0)
    assert alt > rr.settle(a, h, 0.0, 5.0, 1.0, 0.0)[0]


def test_unknown_day_and_gap_are_errors(tmp_path):
    with pytest.raises(rr.ScenarioError):
        rr.parse_days("2026-12-26,2026-12-28")
    dump = _make_dump(tmp_path)
    a = Assumptions(capacity_kwh=10.0, forecast_source="perfect")
    with pytest.raises(rr.ScenarioError):
        rr.run_regime_replay(dump, rr.parse_days("2026-12-25,2026-12-26"), a)


def test_module_has_no_network_or_home_assistant_import():
    tree = ast.parse(MODULE.read_text())
    names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names |= {n.name.split(".")[0] for n in node.names}
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
            names.add(node.module.split(".")[0])
    banned = {"homeassistant", "requests", "aiohttp", "urllib", "socket", "httpx"}
    assert not names & banned
