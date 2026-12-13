"""CLI around the pure backtest core: old adapter and private-run guards."""

from __future__ import annotations

import importlib.util
import json
import re
import sys
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts/backtest_energy_expectation.py"
_spec = importlib.util.spec_from_file_location("backtest_cli", SCRIPT)
cli = importlib.util.module_from_spec(_spec)
sys.modules["backtest_cli"] = cli
_spec.loader.exec_module(cli)

TZ = ZoneInfo("Europe/Amsterdam")
ENTITY = re.compile(r"[a-z_]+\.[a-z0-9_]+", re.I)
SID = "sensor.secret_house_total"
EVSID = "sensor.secret_ev"
FIRST = date(2026, 3, 1)


def _level(day):
    return 3.0 if day.weekday() >= 5 else 1.0


def _rows(first, days, fn=_level):
    rows = []
    t = datetime(first.year, first.month, first.day, tzinfo=TZ).astimezone(UTC)
    end = datetime(first.year, first.month, first.day, tzinfo=TZ) + timedelta(days=days)
    end = datetime(end.year, end.month, end.day, tzinfo=TZ).astimezone(UTC)
    while t < end:
        rows.append({"start": t.isoformat(), "mean": fn(t.astimezone(TZ).date())})
        t += timedelta(hours=1)
    return rows


def _write(tmp_path, export, mapping, name=""):
    s, m = tmp_path / f"{name}s.json", tmp_path / f"{name}m.json"
    s.write_text(json.dumps(export))
    m.write_text(json.dumps(mapping))
    return ["--stats", str(s), "--mapping", str(m)]


def _run(capsys, argv):
    try:
        code = cli.main(argv)
    except SystemExit as exc:  # argparse exits with status 2
        code = exc.code
    cap = capsys.readouterr()
    return code, cap.out, cap.err


def _long(tmp_path, days=40, mapping=None, fn=_level):
    return _write(tmp_path, {SID: _rows(FIRST, days, fn)}, mapping or {"total": SID})


def test_table_and_json_happy_path(tmp_path, capsys):
    args = _long(tmp_path)
    code, out, err = _run(capsys, args)
    assert code == 0 and not err
    assert "MAE" in out and "MAPE" in out and "wMAPE" in out
    for h in ("today", "tomorrow", "day+2", "day+3"):
        assert h in out
    code, out, _ = _run(capsys, [*args, "--format", "json"])
    data = json.loads(out)
    assert code == 0
    tom = data["horizons"]["tomorrow"]
    assert tom["old"]["n_days"] >= data["min_days"] and "mae_kwh" in tom["old"]
    assert tom["new"]["n_days"] >= data["min_days"]
    for key in ("mape_pct", "wmape_pct"):
        assert key in tom["new"]


def test_old_path_day_plus_2_3_not_applicable(tmp_path, capsys):
    _, out, _ = _run(capsys, [*_long(tmp_path), "--format", "json"])
    h = json.loads(out)["horizons"]
    assert h["day+2"]["old"] == {"applicable": False}
    assert h["day+3"]["old"] == {"applicable": False}
    _, table, _ = _run(capsys, _long(tmp_path))
    line = next(
        ln for ln in table.splitlines() if ln.startswith("day+2") and " old " in ln
    )
    assert line.split()[2:] == ["n/a"] * 4


def _roles(days, garbage_from=None):
    out = {}
    day = FIRST
    for _ in range(days):
        n = cli.expected_quarters_for(day, TZ)
        v = 0.25 if day.weekday() < 5 else 0.75
        if garbage_from is not None and day >= garbage_from:
            v = 999.0 + day.day
        out[day] = [v] * n
        day += timedelta(days=1)
    return {"total": out}


def test_old_adapter_is_causal(monkeypatch):
    decision = FIRST + timedelta(days=20)
    seen = []
    real = cli.build_forecast

    def spy(records, reference, target, tz, inputs=None):
        seen.append((max((r.day for r in records), default=None), reference))
        return real(records, reference, target, tz, inputs)

    monkeypatch.setattr(cli, "build_forecast", spy)
    clean, dirty = _roles(40), _roles(40, garbage_from=decision)
    # the caller passes the whole series as "history": the adapter must cut it
    full = clean["total"]
    res_a, res_b = [], []
    for roles, res in ((clean, res_a), (dirty, res_b)):
        fn = cli.make_old_forecast(roles, TZ)
        for target in (decision, decision + timedelta(days=1)):
            res.append(fn(dict(roles["total"]), decision, target))
    assert res_a == res_b
    assert any(v is not None for v in res_a[0])
    assert seen and all(last < ref and ref == decision for last, ref in seen)
    assert len(full) == 40


def test_entity_ids_never_in_any_output(tmp_path, capsys):
    export = {SID: _rows(FIRST, 40), EVSID: _rows(FIRST, 40, lambda d: 0.1)}
    base = _write(tmp_path, export, {"total": SID, "ev": EVSID})
    outfile = tmp_path / "res.json"
    runs = [
        base,
        [*base, "--format", "json", "--out", str(outfile)],
        [*base, "--format", "bogus"],  # argparse error
        ["--stats", str(tmp_path / "s.json"), "--mapping", str(tmp_path / "s.json")],
        _write(tmp_path, {SID: []}, {"total": SID}, "a"),  # no rows for the role
        _write(tmp_path, {SID: []}, {"total": SID, "bogus": EVSID}, "b"),
        _write(tmp_path, {SID: []}, {"nothing": SID}, "c"),
    ]
    texts = []
    for argv in runs:
        _, out, err = _run(capsys, argv)
        texts += [out, err]
    texts.append(outfile.read_text())
    bad = tmp_path / "bad.json"
    bad.write_text("{" + SID)
    _, out, err = _run(capsys, ["--stats", str(bad), "--mapping", str(bad)])
    texts += [out, err]
    for text in texts:
        assert not ENTITY.search(text), text
        assert "secret" not in text and str(tmp_path) not in text


def test_guard_rejects_entity_and_long_list():
    with pytest.raises(cli.CliError):
        cli.check_output({"a": ["sensor.x"]})
    with pytest.raises(cli.CliError):
        cli.check_output({"sensor.x": 1})
    with pytest.raises(cli.CliError):
        cli.check_output({"a": list(range(14))})
    cli.check_output({"a": list(range(13)), "n": 1.5, "h": "day+2"})


def test_short_export_is_hidden_without_figures(tmp_path, capsys):
    args = _long(tmp_path, days=11)
    _, out, _ = _run(capsys, [*args, "--format", "json"])
    data = json.loads(out)
    for entry in data["horizons"].values():
        for path in ("old", "new"):
            res = entry[path]
            if res.get("hidden"):
                assert set(res) == {"hidden", "n_days"}
                assert res["n_days"] < data["min_days"]
            elif res.get("applicable") is not False:
                assert res["n_days"] >= data["min_days"]
    assert any(
        e[p].get("hidden") for e in data["horizons"].values() for p in ("old", "new")
    )
    _, table, _ = _run(capsys, args)
    assert "hidden" in table


def test_no_dates_or_long_lists_in_output(tmp_path, capsys):
    _, out, _ = _run(capsys, [*_long(tmp_path), "--format", "json"])
    assert not re.search(r"\d{4}-\d{2}-\d{2}", out)

    def walk(x):
        if isinstance(x, dict):
            for v in x.values():
                walk(v)
        elif isinstance(x, list):
            assert len(x) <= 13
            for v in x:
                walk(v)

    walk(json.loads(out))


def test_out_inside_git_worktree_refused_and_outside_works(tmp_path, capsys):
    args = _long(tmp_path)
    inside = Path(cli.REPO_ROOT) / "tests" / "_backtest_cli_should_not_exist.json"
    code, out, err = _run(capsys, [*args, "--out", str(inside)])
    assert code != 0 and not out and not inside.exists()
    assert not ENTITY.search(err)
    nested = tmp_path / "repo"
    (nested / ".git").mkdir(parents=True)
    target = nested / "x.json"
    code, _, _ = _run(capsys, [*args, "--out", str(target)])
    assert code != 0 and not target.exists()
    ok = tmp_path / "ok.json"
    code, out, _ = _run(capsys, [*args, "--format", "json", "--out", str(ok)])
    assert code == 0 and json.loads(ok.read_text()) == json.loads(out)


def test_output_records_input_sha256(tmp_path, capsys):
    import hashlib

    args = _long(tmp_path)
    _, out, _ = _run(capsys, [*args, "--format", "json"])
    data = json.loads(out)["inputs"]
    assert (
        data["stats_sha256"]
        == hashlib.sha256((tmp_path / "s.json").read_bytes()).hexdigest()
    )
    assert (
        data["mapping_sha256"]
        == hashlib.sha256((tmp_path / "m.json").read_bytes()).hexdigest()
    )
    _, table, _ = _run(capsys, args)
    assert data["stats_sha256"] in table


@pytest.mark.parametrize(
    "case", ["missing_total", "empty", "bad_json", "unreadable", "bad_tz", "no_rows"]
)
def test_error_paths_fixed_message(tmp_path, capsys, case):
    if case == "missing_total":
        argv = _write(tmp_path, {SID: _rows(FIRST, 10)}, {"ev": SID})
    elif case == "empty":
        argv = _write(tmp_path, {}, {"total": SID})
    elif case == "bad_json":
        (tmp_path / "b.json").write_text("not json " + SID)
        argv = [
            "--stats",
            str(tmp_path / "b.json"),
            "--mapping",
            str(tmp_path / "b.json"),
        ]
    elif case == "unreadable":
        argv = [
            "--stats",
            str(tmp_path / "nope.json"),
            "--mapping",
            str(tmp_path / "nope.json"),
        ]
    elif case == "bad_tz":
        argv = [*_long(tmp_path, 10), "--tz", "Mars/Base"]
    else:
        argv = _write(tmp_path, {SID: _rows(FIRST, 10)}, {"total": "sensor.other"})
    code, out, err = _run(capsys, argv)
    assert code != 0 and not out
    assert err.startswith("error: ") and err.count("\n") == 1
    assert SID not in err and "other" not in err and "Mars" not in err
    assert str(tmp_path) not in err and not ENTITY.search(err)
