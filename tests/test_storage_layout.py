"""Pure converters and deterministic bytes of the learning store layout."""

from __future__ import annotations

import ast
import json
import random
from pathlib import Path

from custom_components.alpha_ems_manager import storage_layout as sl
from tests.fixtures.beta59 import seed

MODULE = Path(sl.__file__)


def _docs() -> tuple[dict, dict]:
    files = seed.build_set("healthy")
    learning = json.loads(files[seed.KEY_LEARNING])["data"]
    ledger = json.loads(files[seed.KEY_LEDGER])["data"]
    return learning, ledger


def _sum(day: dict, key: str) -> float:
    return sum(v for v in day.get(key, []) if v is not None)


def test_storage_layout_imports_no_homeassistant() -> None:
    tree = ast.parse(MODULE.read_text())
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            assert not any(a.name.split(".")[0] == "homeassistant" for a in node.names)
        elif isinstance(node, ast.ImportFrom):
            assert (node.module or "").split(".")[0] != "homeassistant"
            assert all(a.name != "Store" for a in node.names)


def test_day_totals_and_interval_counts_survive() -> None:
    learning, _ = _docs()
    out = sl.convert_learning(learning)
    seen = 0
    for month, part in out["s1"].items():
        for day, rec in part["days"].items():
            assert day.startswith(month)
            old = learning["days"][day]
            assert rec["n"] == old["n"] and rec["n"] in (92, 96, 100)
            tot = out["s2"]["days"][day]["tot"]
            for name, key in sl.S2_TOTAL_SOURCES.items():
                assert abs(_sum(rec, key) - _sum(old, key)) < 1e-4
                assert abs(tot[name] - _sum(old, key)) < 1e-4
            assert rec["m"].count(None) == old["m"].count(None)
            seen += 1
    assert seen == len(learning["days"]) == 400
    counts = {r["n"] for p in out["s1"].values() for r in p["days"].values()}
    assert counts == {92, 96, 100}


def test_bf_and_sealed_identical_no_day_twice() -> None:
    learning, _ = _docs()
    out = sl.convert_learning(learning)
    assert out["s2"]["sealed"] == learning["sealed"]
    old_bf = sum(d["bf"]["v"] for d in learning["days"].values() if "bf" in d)
    new_bf = sum(d["bf"]["v"] for d in out["s2"]["days"].values() if "bf" in d)
    assert abs(old_bf - new_bf) < 1e-4
    s1_days = [d for p in out["s1"].values() for d in p["days"]]
    assert len(s1_days) == len(set(s1_days)) == len(learning["days"])
    assert set(out["s2"]["days"]) == set(learning["days"])


def test_oldest_evicted_bf_day_stays_in_sealed_only() -> None:
    learning, _ = _docs()
    oldest = min(learning["days"])
    assert learning["sealed"]["through"] == oldest
    assert "bf" not in learning["days"][oldest]
    out = sl.convert_learning(learning)
    assert "bf" not in out["s2"]["days"][oldest]
    assert out["s2"]["sealed"] == learning["sealed"]


def test_bytes_identical_across_runs_and_insertion_order() -> None:
    learning, ledger = _docs()
    first = sl.canonical_bytes(sl.convert_learning(learning))
    assert first == sl.canonical_bytes(sl.convert_learning(learning))
    keys = list(learning["days"])
    random.Random(1).shuffle(keys)
    shuffled = dict(learning, days={k: learning["days"][k] for k in keys})
    for k in keys[:20]:
        rec = shuffled["days"][k]
        shuffled["days"][k] = {name: rec[name] for name in reversed(list(rec))}
    assert sl.canonical_bytes(sl.convert_learning(shuffled)) == first
    assert sl.sha256_hex(sl.convert_learning(shuffled)) == sl.sha256_hex(
        sl.convert_learning(learning)
    )
    assert sl.canonical_bytes(sl.convert_ledger(ledger)) == sl.canonical_bytes(
        sl.convert_ledger(ledger)
    )


def test_partition_rewrite_is_byte_identical() -> None:
    learning, _ = _docs()
    month = "2026-06"
    a = sl.canonical_bytes(sl.convert_learning(learning)["s1"][month])
    b = sl.canonical_bytes(sl.convert_learning(learning)["s1"][month])
    assert a == b


def test_none_stays_none_and_float_rounding_fixed() -> None:
    doc = {"days": {"2026-01-01": {"n": 2, "tz": "X", "m": [None, 0.123456]}}}
    rec = sl.convert_learning(doc)["s1"]["2026-01"]["days"]["2026-01-01"]
    assert rec["m"] == [None, 0.1235]
    assert sl.canonical_bytes({"b": 1, "a": 0.5}) == b'{"a":0.5,"b":1}'


def test_ledger_dp_dropped_and_weekly_totals_equal() -> None:
    _, ledger = _docs()
    out = sl.convert_ledger(ledger)
    assert set(out) == {"lp", "baseline"}
    assert "dp" not in sl.canonical_bytes(out).decode()
    for source in sl.LEDGER_SOURCES:
        rows = ledger["weeks"][source]
        assert len(out[source]) == len(rows)
        for position in range(2, 8):
            old = sum(r[position] for r in rows)
            new = sum(v[position - 2] for v in out[source].values())
            assert abs(old - new) < 1e-3


def test_ledger_rows_of_one_week_are_summed() -> None:
    doc = {"weeks": {"lp": [[2026, 5, 1.0, 2.0], [2026, 5, 0.5, 1.0]], "dp": []}}
    assert sl.convert_ledger(doc) == {
        "lp": {"2026-W05": [1.5, 3.0]},
        "baseline": {},
    }


def test_convert_runtime_keeps_cursor_and_sections() -> None:
    from custom_components.alpha_ems_manager.storage_layout import convert_runtime

    learning = {"days": {}, "balance": {"n": 2}, "execution": {"record": {"a": 1}}}
    ledger = {"last_slot_start": {"lp": "2026-01-01T00:00:00+00:00", "x": "bad"}}
    assert convert_runtime(learning, ledger) == {
        "balance": {"n": 2},
        "execution": {"record": {"a": 1}},
        "cursor": {"lp": "2026-01-01T00:00:00+00:00"},
    }


def test_source_tag_round_trips_and_is_kept_in_the_partition() -> None:
    from datetime import date

    from custom_components.alpha_ems_manager.storage import DayRecord

    tag = {"fingerprint": "abc123", "single_device": None}
    record = DayRecord(day=date(2026, 1, 1), tz_key="UTC", source_tag=tag)
    payload = record.to_dict()
    assert payload["st"] == tag
    again = DayRecord.from_dict(date(2026, 1, 1), payload, "UTC")
    assert again is not None and again.source_tag == tag
    assert sl._s1_day(payload)["st"] == tag
    untagged = DayRecord(day=date(2026, 1, 1), tz_key="UTC").to_dict()
    assert "st" not in untagged
