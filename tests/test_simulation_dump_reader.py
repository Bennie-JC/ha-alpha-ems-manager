"""Dump reader: synthetic dump only, built in tmp_path; nothing real is committed."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import pytest

from tools.simulation import dump_reader
from tools.simulation.privacy import PrivacyError, check_sim_output


def _make_dump(root: Path) -> Path:
    dump = root / "dump"
    (dump / ".storage").mkdir(parents=True)

    def q(hhmm: str, day: str, action: str, kwh: float, price: float) -> dict:
        return {
            "quarter_start": f"{day}T{hhmm}:00+00:00",
            "planned_action": action,
            "planned_battery_kwh": kwh,
            "price": price,
        }

    days = {
        "2026-12-26": {
            "quarter_history": {
                "quarters": {
                    "00:00": q("00:00", "2026-12-26", "charge", 1.5, 0.10),
                    "00:15": q("00:15", "2026-12-26", "discharge", -0.5, 0.30),
                }
            }
        },
        "2026-12-27": {
            "quarter_history": {
                "quarters": {"00:00": q("00:00", "2026-12-27", "hold", 0.0, 0.2)}
            }
        },
        "2026-12-28": {
            "quarter_history": {
                "quarters": {"00:00": q("00:00", "2026-12-28", "charge", 9.0, 0.1)}
            }
        },
    }
    (dump / ".storage" / "dom.x.ev.2026-12").write_text(
        json.dumps({"version": 1, "data": {"days": days}})
    )
    (dump / "actuals.json").write_text(
        json.dumps(
            {
                "quarters": [
                    {
                        "quarter_start": "2026-12-26T00:00:00+00:00",
                        "load_kwh": 0.4,
                        "pv_kwh": 0.0,
                    },
                    {
                        "quarter_start": "2026-12-27T12:00:00+00:00",
                        "load_kwh": 0.3,
                        "pv_kwh": 0.2,
                    },
                    {
                        "quarter_start": "2026-12-29T12:00:00+00:00",
                        "load_kwh": 9,
                        "pv_kwh": 9,
                    },
                ]
            }
        )
    )
    return dump


@pytest.fixture
def dump(tmp_path: Path) -> Path:
    return _make_dump(tmp_path)


def test_decision_rows_for_range(dump: Path) -> None:
    rows = dump_reader.read_decision_rows(dump, date(2026, 12, 26), date(2026, 12, 27))
    assert [(r.quarter_start, r.action, r.kwh, r.price) for r in rows] == [
        ("2026-12-26T00:00:00+00:00", "charge", 1.5, 0.10),
        ("2026-12-26T00:15:00+00:00", "discharge", -0.5, 0.30),
        ("2026-12-27T00:00:00+00:00", "hold", 0.0, 0.2),
    ]


def test_actuals_for_range(dump: Path) -> None:
    got = dump_reader.read_actuals(dump, date(2026, 12, 26), date(2026, 12, 27))
    assert [(a.quarter_start, a.load_kwh, a.pv_kwh) for a in got] == [
        ("2026-12-26T00:00:00+00:00", 0.4, 0.0),
        ("2026-12-27T12:00:00+00:00", 0.3, 0.2),
    ]


def test_actuals_absent_is_empty(dump: Path) -> None:
    (dump / "actuals.json").unlink()
    assert dump_reader.read_actuals(dump, date(2026, 12, 26), date(2026, 12, 27)) == []


def test_refuses_without_copy_confirmation(dump: Path, capsys) -> None:
    rc = dump_reader.main(
        ["--dump", str(dump), "--start", "2026-12-26", "--end", "2026-12-27"]
    )
    assert rc == 2
    assert "--i-confirm-copy" in capsys.readouterr().err


def test_refuses_dump_inside_git_tree(tmp_path: Path, capsys, monkeypatch) -> None:
    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)
    inner = _make_dump(repo)
    reads: list[Path] = []
    monkeypatch.setattr(
        dump_reader, "read_decision_rows", lambda *a: reads.append(a[0]) or []
    )
    rc = dump_reader.main(
        [
            "--dump",
            str(inner),
            "--i-confirm-copy",
            "--start",
            "2026-12-26",
            "--end",
            "2026-12-27",
        ]
    )
    assert rc == 2
    assert "git tree" in capsys.readouterr().err
    assert reads == []


def test_cli_output_is_aggregates_only(dump: Path, capsys) -> None:
    rc = dump_reader.main(
        [
            "--dump",
            str(dump),
            "--i-confirm-copy",
            "--start",
            "2026-12-26",
            "--end",
            "2026-12-27",
        ]
    )
    assert rc == 0
    out = json.loads(capsys.readouterr().out)
    assert out == {
        "schema_version": 1,
        "rows": 3,
        "days": 2,
        "scored_quarters": 2,
    }
    check_sim_output(out)
    assert "2026-12-26T" not in json.dumps(out)


def test_per_row_leak_is_rejected(dump: Path) -> None:
    rows = dump_reader.read_decision_rows(dump, date(2026, 12, 26), date(2026, 12, 27))
    leak = {
        "rows": [{"quarter_start": r.quarter_start, "price": r.price} for r in rows]
    }
    with pytest.raises(PrivacyError):
        check_sim_output(leak)


def test_bad_date_is_an_error(dump: Path, capsys) -> None:
    rc = dump_reader.main(
        ["--dump", str(dump), "--i-confirm-copy", "--start", "x", "--end", "y"]
    )
    assert rc == 2
