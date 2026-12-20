"""daily_performance snapshot mode (synthetic JSON only)."""

from __future__ import annotations

import json
import subprocess
import sys
from datetime import UTC, date, datetime
from pathlib import Path

import pytest
from daily_performance_lib import snapshots
from daily_performance_lib.window import build_window

from .helpers import REPO, load_tool, write_case

tool = load_tool()
PLAN_AT = "2027-03-10T16:20:00+01:00"
SNAP = "2027-03-10T17:30:00+01:00"


def _row(day: str, k: float) -> dict:
    return {
        "date": day,
        "actual_net_cost_eur": 4.0 + k,
        "cost_without_battery_eur": 5.0 + k,
        "plain_self_consumption_cost_eur": 4.5 + k,
        "planned_net_cost_eur": 3.9 + k,
        "missed_eur": 0.1 * k,
        "efficiency_source": "measured",
    }


def make_dir(tmp: Path, generated_at: str | None = PLAN_AT) -> Path:
    d = tmp / "snaps"
    d.mkdir()
    plan = {
        "insight": {"plan_net_cost_eur": 3.9},
        "battery_capacity": {"value_kwh": 10.0},
    }
    if generated_at is not None:
        plan["plan_meta"] = {"generated_at": generated_at}
    (d / "plan_2027-03-10T17-30.json").write_text(json.dumps(plan))
    (d / "plan_2027-03-09T17-30.json").write_text(json.dumps({"old": True}))
    cur = {"finance_days": {"rows": [_row("2027-03-09", 1), _row("2027-03-08", 0)]}}
    (d / "current_2027-03-10T17-30.json").write_text(json.dumps(cur))
    return d


def run(tmp, capsys, *extra, d=None, generated_at=PLAN_AT, snap=SNAP):
    d = d or make_dir(tmp, generated_at)
    argv = [
        "--snapshot-dir", str(d), "--snapshot-time", snap,
        "--report-out", str(tmp / "r.md"), "--chart-out", str(tmp / "c.json"),
        *extra,
    ]  # fmt: skip
    code = tool.main(argv)
    cap = capsys.readouterr()
    return code, cap


def test_snapshot_dir_report_and_chart(tmp_path, capsys):
    code, _ = run(tmp_path, capsys)
    assert code == 0
    report = (tmp_path / "r.md").read_text()
    assert "| 2027-03-09 |" in report and "measured" in report
    assert "optimum_skipped_no_inputs" in report
    assert "Assumptions:" in report
    chart = json.loads((tmp_path / "c.json").read_text())
    assert chart["dates"] == ["2027-03-08", "2027-03-09"]
    assert set(chart["series"]) == {
        "actual", "baseline", "plain", "planned", "optimum", "missed",
    }  # fmt: skip
    assert chart["series"]["actual"] == [4.0, 5.0]
    assert chart["series"]["optimum"] == [None, None]


def test_snapshot_mode_with_statistics_runs_optimum(tmp_path, capsys):
    from .helpers import standard_flows, write_case

    (tmp_path / "in").mkdir()
    paths = write_case(
        tmp_path / "in", "2027-03-10", flows=standard_flows(), soc=(80.0, 56.0)
    )
    code, _ = run(
        tmp_path, capsys,
        "--statistics", paths["statistics"], "--entity-map", paths["entity-map"],
        "--prices", paths["prices"],
    )  # fmt: skip
    assert code == 0
    assert "Optimum status: ok" in (tmp_path / "r.md").read_text()
    chart = json.loads((tmp_path / "c.json").read_text())
    assert chart["quality"]


def test_plan_after_snapshot_rejected(tmp_path, capsys):
    code, cap = run(tmp_path, capsys, generated_at="2027-03-10T17:31:00+01:00")
    assert code == 2
    assert "plan_after_snapshot" in cap.err
    assert not (tmp_path / "r.md").exists()


def test_plan_time_unknown_flagged(tmp_path, capsys):
    code, _ = run(tmp_path, capsys, generated_at=None)
    assert code == 0
    assert "plan_time_unknown" in (tmp_path / "r.md").read_text()
    chart = json.loads((tmp_path / "c.json").read_text())
    assert "plan_time_unknown" in chart["quality"]


@pytest.mark.parametrize(
    ("local", "utc_hour"),
    [
        ("2027-01-15T17:30:00", 16),  # winter
        ("2027-07-15T17:30:00", 15),  # summer
        ("2027-03-28T17:30:00", 15),  # DST start day (already CEST at 17:30)
        ("2027-10-31T17:30:00", 16),  # DST end day (already CET at 17:30)
    ],
)
def test_utc_local_conversion_exact(local, utc_hour):
    dt = snapshots.parse_local(local)
    assert dt.tzinfo is UTC or dt.utcoffset().total_seconds() == 0
    assert (dt.hour, dt.minute) == (utc_hour, 30)
    assert snapshots.parse_local(local + "Z").hour == 17  # explicit UTC kept


def test_dst_change_days_snapshot_times():
    for day, hour in ((date(2027, 3, 28), 14), (date(2027, 10, 31), 15)):
        at = snapshots.local_at(day, snapshots.PLAN_SNAPSHOT_LOCAL)
        assert (at.day, at.hour, at.minute) == (day.day, hour, 30)
        # the window starting the evening before spans the change: 92 or 100 quarters
        prev = snapshots.local_at(
            day.replace(day=day.day - 1), snapshots.WINDOW_START_LOCAL
        )
        assert build_window(prev.isoformat()).n == (92 if day.month == 3 else 100)


def test_plan_snapshot_time_default_is_1630_local(tmp_path):
    flags: list[str] = []
    plan = {"plan_meta": {"generated_at": "2027-03-28T14:00:00+00:00"}}
    t = snapshots.resolve_times(plan, "2027-03-28T18:00:00+02:00", None, None, flags)
    assert t["plan_snapshot_time"] == datetime(2027, 3, 28, 14, 30, tzinfo=UTC)
    assert t["window_start"].startswith("2027-03-28T17:00:00+02:00")


def test_explicit_plan_snapshot_time_overrides_default_and_shows_offset(tmp_path):
    flags: list[str] = []
    plan = {"plan_meta": {"generated_at": "2027-03-28T14:00:00+00:00"}}
    t = snapshots.resolve_times(
        plan, "2027-03-28T18:00:00+02:00", "2027-03-28T16:45:00", None, flags
    )
    assert t["plan_snapshot_time"] == datetime(2027, 3, 28, 14, 45, tzinfo=UTC)
    assert (
        snapshots._offset_line(t) == "Plan snapshot offset from window start: -15 min"
    )


def test_times_state_zone(tmp_path, capsys):
    code, cap = run(tmp_path, capsys, snap="2027-03-10T16:30:00Z")
    assert code == 0
    for text in (cap.out, (tmp_path / "r.md").read_text()):
        assert "Snapshot time: 2027-03-10 17:30 CET (UTC+01:00)" in text
        assert "Plan snapshot time: 2027-03-10 16:30 CET (UTC+01:00)" in text
        assert "Plan snapshot offset from window start: -30 min" in text
        assert "Plan generated at: 2027-03-10 16:20 CET (UTC+01:00)" in text
    summer = snapshots.fmt(datetime(2027, 7, 1, 15, 30, tzinfo=UTC))
    assert summer == "2027-07-01 17:30 CEST (UTC+02:00)"


def test_explicit_plan_and_current_files(tmp_path, capsys):
    d = make_dir(tmp_path)
    code = tool.main(
        [
            "--plan-snapshot", str(d / "plan_2027-03-10T17-30.json"),
            "--current-snapshot", str(d / "current_2027-03-10T17-30.json"),
            "--snapshot-time", SNAP,
            "--report-out", str(tmp_path / "r.md"),
            "--chart-out", str(tmp_path / "c.json"),
        ]
    )  # fmt: skip
    assert code == 0


def test_history_file_overrides_finance_days(tmp_path, capsys):
    hist = tmp_path / "h.jsonl"
    hist.write_text(json.dumps(_row("2027-02-01", 2)) + "\n")
    code, _ = run(tmp_path, capsys, "--history", str(hist))
    assert code == 0
    chart = json.loads((tmp_path / "c.json").read_text())
    assert chart["dates"] == ["2027-02-01"]


BAD = [
    ["--start-diagnostics", "a.json", "--snapshot-dir", "d"],
    ["--start-diagnostics", "a.json", "--snapshot-time", SNAP],
    ["--snapshot-dir", "d", "--plan-snapshot", "p", "--snapshot-time", SNAP],
    ["--plan-snapshot", "p", "--snapshot-time", SNAP],
    ["--current-snapshot", "c", "--snapshot-time", SNAP],
    ["--snapshot-dir", "d"],
    ["--snapshot-dir", "d", "--snapshot-time", SNAP, "--report-out", "r"],
    ["--snapshot-dir", "d", "--snapshot-time", "garbage",
     "--report-out", "r", "--chart-out", "c"],
    ["--snapshot-dir", "d", "--snapshot-time", SNAP, "--report-out", "r",
     "--chart-out", "c", "--statistics", "s"],
    ["--snapshot-dir", "d", "--snapshot-time", SNAP, "--report-out", "r",
     "--chart-out", "c", "--statistics", "s", "--prices", "p"],
    ["--start-diagnostics", "a.json"],
    [],
]  # fmt: skip


@pytest.mark.parametrize("argv", BAD)
def test_argument_combinations_validated(argv, capsys):
    with pytest.raises(SystemExit) as exc:
        tool.main(argv)
    assert exc.value.code == 2
    assert "daily_performance:" in capsys.readouterr().err


def test_help_documents_new_arguments(capsys):
    with pytest.raises(SystemExit) as exc:
        tool.main(["--help"])
    assert exc.value.code == 0
    out = capsys.readouterr().out
    for name in (
        "--snapshot-dir", "--plan-snapshot", "--current-snapshot",
        "--snapshot-time", "--plan-snapshot-time", "--report-out", "--chart-out",
        "plan_after_snapshot", "plan_time_unknown",
    ):  # fmt: skip
        assert name in out


def test_offline_without_homeassistant(tmp_path):
    d = make_dir(tmp_path)
    code = (
        "import sys; sys.modules['homeassistant'] = None; "
        f"sys.argv = ['x', '--snapshot-dir', {str(d)!r}, '--snapshot-time', {SNAP!r}, "
        f"'--report-out', {str(tmp_path / 'r.md')!r}, "
        f"'--chart-out', {str(tmp_path / 'c.json')!r}]; "
        "import runpy; "
        "runpy.run_path('tools/daily_performance.py', run_name='__main__')"
    )
    done = subprocess.run(
        [sys.executable, "-c", code], cwd=REPO, capture_output=True, text=True
    )
    assert done.returncode == 0, done.stderr


def _empty_dir(tmp: Path, block: dict | None) -> Path:
    d = make_dir(tmp)
    cur = {} if block is None else {"finance_days": block}
    (d / "current_2027-03-10T17-30.json").write_text(json.dumps(cur))
    return d


def test_unsealed_reasons_price_hole_with_count(tmp_path, capsys):
    block = {
        "rows": [],
        "unsealed_by_reason": {"price_hole": 3},
        "unsealed_days": [{"day": "2027-03-08", "reason": "price_hole"}],
    }
    code, _ = run(tmp_path, capsys, d=_empty_dir(tmp_path, block))
    assert code == 0
    report = (tmp_path / "r.md").read_text()
    assert "Why no sealed days:" in report
    assert "3 days not sealed: the day has a gap in its prices." in report
    assert "2027-03-08: the day has a gap in its prices" in report
    assert "no_sealed_days" in report.split("Quality:")[1]
    chart = json.loads((tmp_path / "c.json").read_text())
    assert "no_sealed_days" in chart["quality"]


def test_unsealed_no_battery_plan_sentence(tmp_path, capsys):
    block = {"rows": [], "seal_pass_blocked_reason": "no_battery_plan"}
    run(tmp_path, capsys, d=_empty_dir(tmp_path, block))
    assert "no battery plan is available" in (tmp_path / "r.md").read_text()


def test_unsealed_unknown_code_verbatim(tmp_path, capsys):
    block = {
        "rows": [],
        "unsealed_by_reason": {"weird_new_code": 1},
        "seal_pass_blocked_reason": "other_code",
    }
    code, _ = run(tmp_path, capsys, d=_empty_dir(tmp_path, block))
    assert code == 0
    report = (tmp_path / "r.md").read_text()
    assert "1 day not sealed: weird_new_code." in report
    assert "blocked: other_code." in report


def test_unsealed_fields_missing_or_malformed(tmp_path, capsys):
    # Sealed rows and no fields: unchanged, no reasons block.
    code, _ = run(tmp_path, capsys)
    report = (tmp_path / "r.md").read_text()
    assert code == 0 and "Why no sealed days" not in report
    assert "no_sealed_days" not in report
    # Wrong types never raise.
    assert snapshots.finance_reasons(
        {"finance_days": {"unsealed_by_reason": [1], "unsealed_days": "x",
                          "seal_pass_blocked_reason": 5}}
    ) == {"by_reason": {}, "days": [], "blocked": None}  # fmt: skip
    assert snapshots.finance_reasons({"finance_days": 7})["by_reason"] == {}
    # Empty rows without fields: block says nothing was published.
    (tmp_path / "o").mkdir()
    run(tmp_path / "o", capsys, d=_empty_dir(tmp_path / "o", {"rows": []}))
    assert "published no reason" in (tmp_path / "o" / "r.md").read_text()


def _stats_run(tmp_path, capsys, window_start, flows, offset):
    (tmp_path / "in").mkdir()
    paths = write_case(tmp_path / "in", window_start, flows=flows)
    code, cap = run(
        tmp_path, capsys,
        "--statistics", paths["statistics"], "--entity-map", paths["entity-map"],
        "--prices", paths["prices"],
        generated_at=f"{window_start}T16:20:00{offset}",
        snap=f"{window_start}T17:30:00{offset}",
    )  # fmt: skip
    assert code == 0, cap.err
    return code, json.loads((tmp_path / "c.json").read_text())


def test_window_row_in_summary_without_sealed_days(tmp_path, capsys):
    from .helpers import standard_flows

    d = make_dir(tmp_path)
    (d / "current_2027-03-10T17-30.json").write_text(
        json.dumps({"finance_days": {"rows": []}})
    )
    (tmp_path / "in").mkdir()

    paths = write_case(tmp_path / "in", "2027-03-09", flows=standard_flows())
    code, _ = run(
        tmp_path, capsys,
        "--statistics", paths["statistics"], "--entity-map", paths["entity-map"],
        "--prices", paths["prices"], d=d,
    )  # fmt: skip
    assert code == 0
    text = (tmp_path / "r.md").read_text()
    row = next(x for x in text.splitlines() if x.startswith("| window "))
    assert "statistics" in row
    assert row.split("|")[2].strip() != "n/a"
    assert "no_sealed_days" in text  # the window row is not a sealed day
    chart = json.loads((tmp_path / "c.json").read_text())
    assert chart["dates"] == []
    assert chart["window"]["source"] == "statistics"
    assert isinstance(chart["window"]["actual"], float)


def test_missing_inputs_name_arguments_and_exit_zero(tmp_path, capsys):
    code, _ = run(tmp_path, capsys)
    assert code == 0
    text = (tmp_path / "r.md").read_text()
    assert (
        "window_actual_unavailable:missing --statistics, --entity-map, --prices" in text
    )
    assert "| window " not in text
    chart = json.loads((tmp_path / "c.json").read_text())
    assert chart["window"] is None
    assert chart["dates"] == ["2027-03-08", "2027-03-09"]  # sealed keys unchanged


@pytest.mark.parametrize(
    ("window_start", "offset", "quarters"),
    [("2027-03-27", "+01:00", 92), ("2027-10-30", "+02:00", 100)],
)
def test_dst_windows_give_correct_actual(
    tmp_path, capsys, window_start, offset, quarters
):
    flows = {
        "load": lambda i: 0.4,
        "grid_import": lambda i: 0.4,
        "grid_export": lambda i: 0.0,
        "pv": lambda i: 0.0,
        "battery_discharge": lambda i: 0.0,
        "battery_charge": lambda i: 0.0,
    }
    code, chart = _stats_run(tmp_path, capsys, window_start, flows, offset)
    assert code == 0
    assert chart["window"]["quarters"] == quarters
    # 0.4 kWh imported per quarter at 0.30 EUR/kWh
    assert chart["window"]["actual"] == pytest.approx(0.4 * 0.30 * quarters)


def _snapshot_stats_args(tmp_path):
    from .helpers import standard_flows

    (tmp_path / "in").mkdir()
    paths = write_case(
        tmp_path / "in", "2027-03-10", flows=standard_flows(), soc=(80.0, 56.0)
    )
    return [
        "--statistics", paths["statistics"], "--entity-map", paths["entity-map"],
        "--prices", paths["prices"],
    ]  # fmt: skip


def _worsen(monkeypatch):
    real = tool._add_basis

    def fake(rec, *a, **kw):
        real(rec, *a, **kw)
        rec["optimum_basis_eur"] += 5.0

    monkeypatch.setattr(tool, "_add_basis", fake)


def test_snapshot_worse_optimum_exits_2_after_writing_output(
    tmp_path, capsys, monkeypatch
):
    _worsen(monkeypatch)
    code, cap = run(tmp_path, capsys, *_snapshot_stats_args(tmp_path))
    assert code == 2
    assert "optimum_worse_than_actual" in cap.err
    assert "Optimum status: ok" in cap.out
    assert "Optimum status: ok" in (tmp_path / "r.md").read_text()
    chart = json.loads((tmp_path / "c.json").read_text())
    assert "optimum_worse_than_actual" in chart["quality"]
    assert "_check_error" not in json.dumps(chart)
    assert "_check_error" not in (tmp_path / "r.md").read_text()


def test_snapshot_worse_optimum_allow_mismatch_exits_0(tmp_path, capsys, monkeypatch):
    _worsen(monkeypatch)
    code, cap = run(
        tmp_path, capsys, *_snapshot_stats_args(tmp_path), "--allow-mismatch"
    )
    assert code == 0
    assert cap.err == ""
    chart = json.loads((tmp_path / "c.json").read_text())
    assert "optimum_worse_than_actual" in chart["quality"]
    assert "_check_error" not in json.dumps(chart)
    assert "_check_error" not in (tmp_path / "r.md").read_text()


def test_snapshot_without_statistics_runs_no_optimum_check(
    tmp_path, capsys, monkeypatch
):
    def boom(*a, **kw):
        raise AssertionError("the optimum check must not run without --statistics")

    monkeypatch.setattr(tool, "_check_optimum_not_worse", boom)
    monkeypatch.setattr()
    code, cap = run(tmp_path, capsys)
    assert code == 0
    assert cap.err == ""
    chart = json.loads((tmp_path / "c.json").read_text())
    assert "optimum_worse_than_actual" not in chart["quality"]
    assert "_check_error" not in json.dumps(chart)
