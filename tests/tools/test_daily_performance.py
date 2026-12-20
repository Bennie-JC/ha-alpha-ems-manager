"""daily_performance: planned vs actual net cost per window (synthetic data only)."""

from __future__ import annotations

import json
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest
from daily_performance_lib.window import build_window

from .helpers import (
    IDS,
    REPO,
    TOOL,
    argv,
    cumulative,
    load_tool,
    standard_flows,
    write_case,
)

tool = load_tool()
WIN_2027 = "2027-03-10"
WIN_2026 = "2026-06-10"


def run_tool(paths: dict[str, str], capsys: pytest.CaptureFixture[str], *extra: str):
    code = tool.main(argv(paths, *extra))
    return code, capsys.readouterr().out


def history(paths: dict[str, str]) -> list[dict]:
    lines = Path(paths["history"]).read_text(encoding="utf-8").splitlines()
    return [json.loads(line) for line in lines]


# AC-2: hand-computed values.
# Window of 96 quarters at import 0.30 / export 0.10 EUR/kWh.
# Actual: 48 quarters import 0.3 kWh = 14.4 kWh -> 4.32; 48 quarters export
# 0.05 kWh = 2.4 kWh -> -0.24; no netting: 4.08.
# Baseline: import 0.4*48 = 19.2 kWh -> 5.76; export 0.1*48 = 4.8 kWh -> -0.48: 5.28.
def test_values_match_hand_computation_without_netting(tmp_path, capsys):
    paths = write_case(tmp_path, WIN_2027, flows=standard_flows(), soc=(50.0, 20.0))
    # hand computation of the actual figures, not of the optimum check
    code, _ = run_tool(paths, capsys, "--allow-mismatch")
    assert code == 0
    (rec,) = history(paths)
    assert rec["planned_eur"] == pytest.approx(4.0, abs=1e-6)
    assert rec["actual_eur"] == pytest.approx(4.08, abs=1e-6)
    assert rec["baseline_eur"] == pytest.approx(5.28, abs=1e-6)
    assert rec["actual_minus_planned_eur"] == pytest.approx(0.08, abs=1e-6)
    assert rec["battery_throughput_kwh"] == pytest.approx(4.8 + 2.4, abs=1e-6)
    # losses = charge 2.4 - discharge 4.8 - (stored 2.0 - 5.0 = -3.0) = 0.6
    assert rec["battery_losses_kwh"] == pytest.approx(0.6, abs=1e-6)
    assert rec["optimum_status"] == "ok"
    assert rec["quality"] == [
        "efficiency_unknown",
        "wear_default_zero",
        "inverter_assumed",
        "reserve_unknown",
        "optimum_worse_than_actual",  # the 50 -> 20 % day does not fit the optimum
    ]


# AC-3: 2026 nets the 2.4 kWh export against earlier import (credit 0.2 per kWh);
# the baseline nets 4.8 kWh (credit 0.96). 2027 applies none.
def test_2026_applies_netting_and_2027_does_not(tmp_path, capsys):
    for sub in ("a", "b"):
        (tmp_path / sub).mkdir()
    p26 = write_case(tmp_path / "a", WIN_2026, flows=standard_flows())
    p27 = write_case(tmp_path / "b", WIN_2027, flows=standard_flows())
    assert tool.main(argv(p26)) == 0
    assert tool.main(argv(p27)) == 0
    capsys.readouterr()
    (r26,), (r27,) = history(p26), history(p27)
    assert r26["actual_eur"] == pytest.approx(4.08 - 2.4 * 0.2, abs=1e-6)
    assert r26["baseline_eur"] == pytest.approx(5.28 - 4.8 * 0.2, abs=1e-6)
    assert r27["actual_eur"] == pytest.approx(4.08, abs=1e-6)
    assert r27["baseline_eur"] == pytest.approx(5.28, abs=1e-6)


# AC-2 (planned): only lp_plan_series rows; 2 kW import at 0.30 and 1 kW export
# at 0.10 for one quarter: 2*0.25*0.30 - 1*0.25*0.10 = 0.125; two rows 0.25.
def test_planned_from_plan_series_rows(tmp_path, capsys):
    start = build_window(WIN_2027).quarters
    rows = [
        {
            "start": q.isoformat().replace("+00:00", "Z"),
            "import_kw": 2.0,
            "export_kw": 1.0,
            "import_price": 0.30,
            "export_price": 0.10,
        }
        for q in start[:2]
    ]
    paths = write_case(
        tmp_path, WIN_2027, flows=standard_flows(), plan_cost=None, plan_rows=rows
    )
    assert run_tool(paths, capsys)[0] == 0
    (rec,) = history(paths)
    assert rec["planned_eur"] == pytest.approx(0.25, abs=1e-6)
    assert rec["planned_source"] == "lp_plan_series"


def test_planned_current_sums_newest_plan_per_quarter(tmp_path, capsys):
    qs = build_window(WIN_2027).quarters

    def row(q, imp):
        return {
            "start": q.isoformat().replace("+00:00", "Z"),
            "import_kw": imp,
            "export_kw": 0.0,
            "import_price": 0.4,
            "export_price": 0.1,
        }

    paths = write_case(
        tmp_path,
        WIN_2027,
        flows=standard_flows(),
        plan_cost=None,
        plan_rows=[row(qs[0], 4.0), row(qs[1], 4.0)],
    )
    later = tmp_path / "later.json"
    later.write_text(json.dumps({"lp_plan_series": [row(qs[1], 8.0)]}))
    assert run_tool(paths, capsys, "--later-diagnostics", str(later))[0] == 0
    (rec,) = history(paths)
    # q0 from the start plan (0.4), q1 from the later plan (8*0.25*0.4 = 0.8)
    assert rec["planned_current_eur"] == pytest.approx(1.2, abs=1e-6)


# AC-4
@pytest.mark.parametrize(
    ("day", "quarters"), [(WIN_2027, 96), ("2027-03-27", 92), ("2026-10-24", 100)]
)
def test_window_quarter_count_and_grid(day, quarters):
    window = build_window(day)
    assert window.n == quarters
    assert len(set(window.quarters)) == quarters
    steps = {b - a for a, b in zip(window.quarters, window.quarters[1:], strict=False)}
    assert len(steps) == 1
    assert window.quarters[-1] + next(iter(steps)) == window.end
    assert window.start.hour in (15, 16)  # 17:00 local in UTC


@pytest.mark.parametrize(("day", "quarters"), [("2027-03-27", 92), ("2026-10-24", 100)])
def test_dst_window_counts_every_quarter_once(tmp_path, capsys, day, quarters):
    flows = {"grid_import": lambda i: 0.5, "grid_export": lambda i: 0.0}
    paths = write_case(tmp_path, day, flows=flows)
    assert run_tool(paths, capsys)[0] == 0
    (rec,) = history(paths)
    assert rec["quarters"] == quarters
    assert f"dst_window:{quarters}" in rec["quality"]
    assert rec["actual_eur"] == pytest.approx(quarters * 0.5 * 0.30, abs=1e-6)


# AC-5
def test_history_is_appended_and_created(tmp_path, capsys):
    paths = write_case(tmp_path, WIN_2027, flows=standard_flows())
    hist = Path(paths["history"])
    assert not hist.exists()
    run_tool(paths, capsys)
    first = hist.read_bytes()
    run_tool(paths, capsys)
    second = hist.read_bytes()
    assert second.startswith(first)
    assert len(second.splitlines()) == 2
    for rec in history(paths):
        assert rec["schema"] == 1
        assert rec["window_start"].endswith("Z")


def test_history_keeps_existing_bytes_without_trailing_newline(tmp_path, capsys):
    paths = write_case(tmp_path, WIN_2027, flows=standard_flows())
    existing = b'{"schema":0,"old":true}'
    Path(paths["history"]).write_bytes(existing)
    run_tool(paths, capsys)
    data = Path(paths["history"]).read_bytes()
    assert data.startswith(existing)
    assert len(history(paths)) == 2


# AC-6
def test_markdown_table_rows_and_na_optimum(tmp_path, capsys):
    paths = write_case(tmp_path, WIN_2027, flows=standard_flows())
    _, out = run_tool(paths, capsys)
    for label in (
        "Planned",
        "Actual (EUR)",
        "No-battery baseline",
        "Actual minus planned",
        "Battery DC throughput",
        "Battery losses",
    ):
        assert label in out
    assert "| Optimum (EUR) | n/a |" in out
    assert "no wear" in out


# AC-7
def test_hourly_input_is_flagged_and_spread_over_quarters(tmp_path, capsys):
    paths = write_case(
        tmp_path,
        WIN_2027,
        flows={"grid_import": lambda i: 0.0, "grid_export": lambda i: 0.0},
    )
    window = build_window(WIN_2027)
    hours = [q for q in window.quarters if q.minute == 0]
    rows = [
        {"start": (hours[0].replace(hour=hours[0].hour - 1)).isoformat(), "sum": 0.0}
    ]
    total = 0.0
    for h in hours:
        total += 2.0
        rows.append({"start": h.isoformat(), "sum": total})
    stats = {IDS["grid_import"]: rows}
    Path(paths["statistics"]).write_text(json.dumps(stats))
    code, _ = run_tool(paths, capsys)
    assert code == 0
    (rec,) = history(paths)
    assert "resolution_hourly:grid_import" in rec["quality"]
    assert rec["actual_eur"] == pytest.approx(24 * 2.0 * 0.30, abs=1e-6)


def test_gaps_are_flagged_not_filled(tmp_path, capsys):
    paths = write_case(tmp_path, WIN_2027, flows=standard_flows())
    stats = json.loads(Path(paths["statistics"]).read_text())
    stats[IDS["grid_import"]] = [r for r in stats[IDS["grid_import"]] if r is not None][
        :10
    ]
    Path(paths["statistics"]).write_text(json.dumps(stats))
    code, _ = run_tool(paths, capsys)
    assert code == 0
    (rec,) = history(paths)
    assert any(f.startswith("statistics_gap:grid_import:") for f in rec["quality"])


def test_missing_optional_entities_are_flagged(tmp_path, capsys):
    paths = write_case(
        tmp_path,
        WIN_2027,
        flows={"grid_import": lambda i: 0.5, "grid_export": lambda i: 0},
    )
    assert run_tool(paths, capsys)[0] == 0
    (rec,) = history(paths)
    assert "missing_entity:load" in rec["quality"]
    assert "baseline_from_balance" in rec["quality"]
    assert rec["battery_throughput_kwh"] is None


@pytest.mark.parametrize("content", [{}, {"sensor.other": []}])
def test_unusable_statistics_exit_non_zero(tmp_path, capsys, content):
    paths = write_case(tmp_path, WIN_2027, flows=standard_flows())
    Path(paths["statistics"]).write_text(json.dumps(content))
    code, out = run_tool(paths, capsys)
    assert code != 0
    assert out == ""
    assert not Path(paths["history"]).exists()


def test_missing_statistics_file_exits_non_zero(tmp_path, capsys):
    paths = write_case(tmp_path, WIN_2027, flows=standard_flows())
    paths["statistics"] = str(tmp_path / "nope.json")
    assert run_tool(paths, capsys)[0] != 0


# AC-1: HA blocked, network blocked, still produces output.
def test_cli_runs_without_homeassistant_and_network(tmp_path):
    paths = write_case(tmp_path, WIN_2027, flows=standard_flows())
    code = textwrap.dedent(
        f"""
        import runpy, socket, sys
        sys.modules["homeassistant"] = None
        def _no_net(*a, **k):
            raise AssertionError("network access")
        socket.socket = _no_net
        socket.create_connection = _no_net
        sys.argv = [{str(TOOL)!r}, *{argv(paths)!r}]
        runpy.run_path({str(TOOL)!r}, run_name="__main__")
        """
    )
    res = subprocess.run(
        [sys.executable, "-I", "-c", code], capture_output=True, text=True, cwd=REPO
    )
    assert res.returncode == 0, res.stderr
    assert "| Actual (EUR) | 4.0800 |" in res.stdout
    assert history(paths)[0]["actual_eur"] == pytest.approx(4.08)


# AC-8: documentation and fixtures name only synthetic entity ids.
def test_docs_and_fixtures_use_synthetic_entity_ids():
    doc = (REPO / "docs" / "DAILY_PERFORMANCE.md").read_text(encoding="utf-8")
    import re

    for text in (doc, (REPO / "tests/tools/helpers.py").read_text(encoding="utf-8")):
        for ident in re.findall(r"\b(?:sensor|number|switch)\.[a-z0-9_]+", text):
            assert ident.startswith(("sensor.syn_", "number.syn_", "switch.syn_")), (
                ident
            )


def test_cumulative_helper_has_one_leading_row():
    window = build_window(WIN_2027)
    rows = cumulative(window, lambda i: 1.0)
    assert len(rows) == window.n + 1
