"""Diagnostics block ``plan_publications`` (#4838). Mode: shadow, synthetic data."""

from __future__ import annotations

import json
import re
from pathlib import Path
from types import SimpleNamespace

from custom_components.alpha_ems_manager.diagnostics import _plan_publications_block
from custom_components.alpha_ems_manager.ems.insight.plan_publication_log import (
    MAX_SERIALISED_CHARS,
    PLAN_ROWS_LIMIT,
    PUBLICATION_LIMIT,
    WINDOW_PLAN_LIMIT,
    PlanPublicationLog,
)

DOC = Path(__file__).resolve().parent.parent / "docs/ems-ng/PLAN_PUBLICATIONS_FIELDS.md"


def _target(i: int, quarters: int = 96) -> dict:
    return {
        "campaign_id": f"c{i}",
        "intent": "charge",
        "window_start": f"2026-01-01T0{i % 10}:00:00",
        "battery_target_kwh": 1.0 + i,
        "grid_target_kwh": 2.0,
        "quarter_schedule": [
            {
                "start": f"q{i}-{q}",
                "battery_kwh": 0.1 * q,
                "grid_authorised_kwh": 0.2,
                "grid_export_target_kwh": 0.0,
                "executable": True,
                "not_executable": "x" * 200,
            }
            for q in range(quarters)
        ],
    }


def _rows(n: int = 96, salt: int = 0) -> list[dict]:
    return [
        {
            "start": f"s{i}",
            "action": "hold",
            "battery_kw": float(i + salt),
            "import_price": 0.2,
            "export_price": 0.1,
        }
        for i in range(n)
    ]


def _full_log() -> PlanPublicationLog:
    log = PlanPublicationLog()
    for i in range(PUBLICATION_LIMIT + 2):
        assert log.record(
            f"2026-01-01T00:0{i}:00", [_target(i), _target(i + 20)], _rows(salt=i)
        )
    return log


def _coord(log) -> SimpleNamespace:
    return SimpleNamespace(plan_publication_log=log)


def _doc_paths() -> set[str]:
    text = DOC.read_text()
    return {
        m.group(1).replace("[]", "")
        for m in re.finditer(r"^\| `([^`]+)` \|", text, re.M)
    }


def _paths(value, prefix: str) -> set[str]:
    out = {prefix}
    if isinstance(value, dict):
        for k, v in value.items():
            out |= _paths(v, f"{prefix}.{k}")
    elif isinstance(value, list):
        for item in value:
            out |= _paths(item, prefix)
    return out


def test_block_has_documented_top_level_fields() -> None:  # AC-1
    block = _plan_publications_block(_coord(_full_log()))
    assert set(block) == {
        "schema",
        "limit",
        "rows_limit",
        "plan_rows",
        "publications",
        "order",
        "plan_rows_publication_index",
        "plan_rows_digest",
        "totals",
        "window_plans",
        "window_plans_limit",
        "persisted",
    }
    assert len(block["publications"]) == PUBLICATION_LIMIT
    assert len(block["plan_rows"]) == PLAN_ROWS_LIMIT


def _log_with_window_plans() -> PlanPublicationLog:
    log = PlanPublicationLog()
    for i in range(WINDOW_PLAN_LIMIT + 1):
        day, hour = divmod(i, 6)
        now = f"2026-01-{day + 1:02d}T{hour * 4:02d}:05:00+00:00"
        assert log.record(now, [_target(i), _target(i + 20)], _rows(salt=i))
    return log


def test_window_plans_block_shape_and_size() -> None:  # AC-1, AC-3
    block = _plan_publications_block(_coord(_log_with_window_plans()))
    assert len(block["window_plans"]) == WINDOW_PLAN_LIMIT
    assert block["window_plans_limit"] == WINDOW_PLAN_LIMIT
    assert block["persisted"] is False
    for entry in block["window_plans"]:
        assert set(entry) == {
            "window_start",
            "at",
            "digest",
            "basis",
            "quarters_kwh",
            "sum_kwh",
        }
        assert len(entry["quarters_kwh"]) == 16
    assert len(block["publications"]) == PUBLICATION_LIMIT
    assert len(json.dumps(block)) <= MAX_SERIALISED_CHARS


def test_every_output_key_is_documented_and_vice_versa() -> None:  # AC-2
    block = _plan_publications_block(_coord(_full_log()))
    actual = _paths(block, "plan_publications") - {"plan_publications"}
    # ``truncated`` only appears on over-budget logs; it is documented as such.
    actual.add("plan_publications.publications.targets.truncated")
    assert actual == _doc_paths()


def test_full_log_is_json_and_within_budget() -> None:  # AC-3
    block = _plan_publications_block(_coord(_full_log()))
    assert len(json.dumps(block)) <= MAX_SERIALISED_CHARS


def test_truncated_key_is_documented() -> None:
    assert "plan_publications.publications[].targets[].truncated" in {
        m.group(1) for m in re.finditer(r"^\| `([^`]+)` \|", DOC.read_text(), re.M)
    }


def test_absent_or_failing_log_is_unavailable() -> None:  # AC-4
    absent = _plan_publications_block(SimpleNamespace())
    assert absent == {"available": False, "reason": "no_plan_publication_log"}

    class Boom:
        def as_dict(self):
            raise RuntimeError("x")

    failing = _plan_publications_block(_coord(Boom()))
    assert failing["available"] is False and failing["reason"]


def test_failing_log_property_does_not_raise() -> None:  # AC-4
    class Coord:
        @property
        def plan_publication_log(self):
            raise RuntimeError("x")

    assert _plan_publications_block(Coord())["available"] is False


def test_replay_consumer_from_block_alone() -> None:  # AC-5
    log = PlanPublicationLog()
    log.record("t1", [_target(1, 4)], _rows(4))
    log.record("t2", [_target(2, 4)], _rows(4, salt=5))
    payload = json.loads(json.dumps(_plan_publications_block(_coord(log))))

    def replay(block: dict) -> list[tuple[str, str, int]]:
        return [
            (p["at"], t["campaign_id"], len(t["quarters"]))
            for p in block["publications"]
            for t in p["targets"]
        ]

    assert replay(payload) == [("t1", "c1", 4), ("t2", "c2", 4)]
    assert [r["battery_kw"] for r in payload["plan_rows"]] == [5.0, 6.0, 7.0, 8.0]


def test_totals_report_charge_and_discharge_per_source_and_difference() -> None:
    log = PlanPublicationLog()
    target = {
        "campaign_id": "c",
        "quarter_schedule": [
            {"start": "a", "battery_kwh": 2.375},
            {"start": "b", "battery_kwh": 4.75},
            {"start": "c", "battery_kwh": -1.0},
        ],
    }
    rows = [
        {"start": "a", "action": "charge", "battery_kw": 5.797},
        {"start": "b", "action": "charge", "battery_kw": 19.0},
        {"start": "c", "action": "export", "battery_kw": -2.0},
    ]
    assert log.record("now", [target], rows)
    block = _plan_publications_block(_coord(log))
    assert block["totals"] == {
        "targets": {"charge_kwh": 7.125, "discharge_kwh": 1.0},
        "plan_rows": {"charge_kwh": 6.199, "discharge_kwh": 0.5},
        "difference_kwh": {"charge": 0.926, "discharge": 0.5},
    }
    assert block["publications"][0]["totals"] == {
        "charge_kwh": 7.125,
        "discharge_kwh": 1.0,
    }
    assert _plan_publications_block(_coord(PlanPublicationLog()))["totals"] is None


def test_full_96_quarter_plan_with_evidence_stays_within_budget() -> None:
    log = _full_log()
    rows = [
        {**r, "clamp_reason": "max_soc", "battery_kwh_unclamped": 1.234}
        for r in _rows(salt=99)
    ]
    assert log.record("2026-01-02T00:00:00", [_target(1), _target(30)], rows)
    block = _plan_publications_block(_coord(log))
    assert len(json.dumps(block)) <= MAX_SERIALISED_CHARS
    assert block["totals"] is not None


def test_real_lp_series_rows_feed_the_log_and_the_block() -> None:
    from dataclasses import replace

    from custom_components.alpha_ems_manager.ems_plan_view import lp_series_rows

    from .test_lp_plan_series import _Limits, _plan_view

    view = replace(
        _plan_view([(1, 0, 0), (0, 1, 1), (1, 0, 0), (0, 1, 1)]), soc0_kwh=3.0
    )
    series = lp_series_rows(view, _Limits())
    log = PlanPublicationLog()
    assert log.record("now", [], series)
    block = _plan_publications_block(_coord(log))
    assert [r["clamp_reason"] for r in block["plan_rows"]] == [
        None,
        "dwell_shift",
        "dwell_shift",
        None,
    ]
    assert block["plan_rows"][1]["battery_kwh_unclamped"] == -1.0
    assert block["totals"]["plan_rows"] == {"charge_kwh": 1.0, "discharge_kwh": 1.0}
