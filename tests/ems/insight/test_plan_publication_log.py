"""Tests for the bounded plan-publication log (pure, record-only)."""

from __future__ import annotations

import json
from datetime import UTC, datetime

from custom_components.alpha_ems_manager.ems.insight.plan_publication_log import (
    MAX_SERIALISED_CHARS,
    PLAN_ROWS_LIMIT,
    PUBLICATION_LIMIT,
    PlanPublicationLog,
)

NOW = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)

TARGET_KEYS = {
    "campaign_id",
    "intent",
    "window_start",
    "battery_target_kwh",
    "grid_target_kwh",
    "quarters",
}
QUARTER_KEYS = {
    "start",
    "battery_kwh",
    "grid_authorised_kwh",
    "grid_export_target_kwh",
    "executable",
    "not_executable",
}
PLAN_ROW_KEYS = {"start", "action", "battery_kw", "import_price", "export_price"}
PLAN_ROW_EVIDENCE_KEYS = {"clamp_reason", "battery_kwh_unclamped"}  # #5536


def _quarters(n, tag="x", reason=None):
    return [
        {
            "start": f"2026-01-01T{i // 4:02d}:{(i % 4) * 15:02d}:00+00:00",
            "end": "ignored",
            "battery_kwh": 1.23456 + i,
            "grid_authorised_kwh": 0.5,
            "grid_export_target_kwh": 0.0,
            "desired_grid_kw": 9.0,
            "executable": reason is None,
            "not_executable": reason,
            "extra": tag,
        }
        for i in range(n)
    ]


def _targets(n=4, tag="x", reason=None):
    return [
        {
            "campaign_id": f"c-{tag}",
            "intent": "grid_charge",
            "window_start": "2026-01-01T00:00:00+00:00",
            "battery_target_kwh": 2.0,
            "grid_target_kwh": 2.5,
            "secret": "drop me",
            "quarter_schedule": _quarters(n, tag, reason),
        }
    ]


def _rows(n=4):
    return [
        {
            "start": f"s{i}",
            "action": "charge",
            "battery_kw": 1.23456,
            "import_price": 0.123456,
            "export_price": 0.05,
            "soc_kwh": 3,
            "pv_kw": 1,
        }
        for i in range(n)
    ]


def test_ac1_keeps_newest_limit_in_order():
    log = PlanPublicationLog()
    for i in range(PUBLICATION_LIMIT + 3):
        log.record(NOW, _targets(2, tag=str(i)), _rows(2))
    ids = [p["targets"][0]["campaign_id"] for p in log.as_dict()["publications"]]
    assert ids == [f"c-{i}" for i in range(3, PUBLICATION_LIMIT + 3)]


def test_plan_rows_publication_marker_after_overflow():
    log = PlanPublicationLog()
    for i in range(PUBLICATION_LIMIT + 1):
        log.record(NOW, _targets(2, tag=str(i)), _rows(2 + i % 2))
    data = log.as_dict()
    assert data["order"] == "oldest_first"
    assert data["plan_rows_publication_index"] == len(data["publications"]) - 1
    assert data["plan_rows_digest"] == data["publications"][-1]["digest"]
    assert list(data)[:5] == [
        "schema",
        "limit",
        "rows_limit",
        "plan_rows",
        "publications",
    ]


def test_plan_rows_publication_marker_empty_and_duplicate():
    log = PlanPublicationLog()
    data = log.as_dict()
    assert data["plan_rows_publication_index"] is None
    assert data["plan_rows_digest"] is None
    assert data["plan_rows"] == []
    log.record(NOW, _targets(), _rows())
    log.record(NOW, _targets(), _rows())
    data = log.as_dict()
    assert data["plan_rows_publication_index"] == 0
    assert data["plan_rows_digest"] == data["publications"][0]["digest"]


def test_plan_rows_publication_marker_survives_trimming():
    log = PlanPublicationLog()
    long = "r" * 500
    for i in range(PUBLICATION_LIMIT):
        log.record(
            NOW,
            _targets(PLAN_ROWS_LIMIT, tag=str(i) + "z" * 200, reason=long),
            _rows(PLAN_ROWS_LIMIT),
        )
    data = log.as_dict()
    assert data["publications"][0]["targets"][0].get("truncated") is True
    assert data["plan_rows_publication_index"] == PUBLICATION_LIMIT - 1
    assert data["plan_rows_digest"] == data["publications"][-1]["digest"]
    assert data["order"] == "oldest_first"
    assert len(json.dumps(data)) <= MAX_SERIALISED_CHARS


def test_ac2_identical_content_records_once():
    log = PlanPublicationLog()
    assert log.record(NOW, _targets(), _rows()) is True
    assert log.record(NOW, _targets(), _rows()) is False
    assert len(log.as_dict()["publications"]) == 1


def test_ac3_rows_capped_and_exact_keys():
    log = PlanPublicationLog()
    log.record(NOW, _targets(PLAN_ROWS_LIMIT + 20), _rows(PLAN_ROWS_LIMIT + 20))
    data = log.as_dict()
    assert len(data["plan_rows"]) == PLAN_ROWS_LIMIT
    assert all(
        PLAN_ROW_KEYS <= set(r) <= PLAN_ROW_KEYS | PLAN_ROW_EVIDENCE_KEYS
        for r in data["plan_rows"]
    )
    target = data["publications"][0]["targets"][0]
    assert set(target) == TARGET_KEYS
    assert len(target["quarters"]) == PLAN_ROWS_LIMIT
    assert all(set(q) == QUARTER_KEYS for q in target["quarters"])
    assert target["quarters"][0]["battery_kwh"] == 1.235
    assert data["plan_rows"][0]["import_price"] == 0.123
    assert {"schema", "limit", "rows_limit"} <= set(data)


def test_ac4_full_size_is_serialisable_and_bounded():
    log = PlanPublicationLog()
    long = "r" * 500
    for i in range(PUBLICATION_LIMIT):
        log.record(
            NOW,
            _targets(PLAN_ROWS_LIMIT, tag=str(i) + "z" * 200, reason=long),
            _rows(PLAN_ROWS_LIMIT),
        )
    data = log.as_dict()
    assert len(json.dumps(data)) <= MAX_SERIALISED_CHARS
    assert len(data["publications"]) == PUBLICATION_LIMIT
    assert len(data["publications"][0]["targets"][0]["campaign_id"]) == 64


def test_ac5_not_executable_and_flags_preserved():
    log = PlanPublicationLog()
    targets = _targets(3)
    targets[0]["quarter_schedule"][1]["executable"] = False
    targets[0]["quarter_schedule"][1]["not_executable"] = "below_resolution"
    log.record(NOW, targets, [])
    quarters = log.as_dict()["publications"][0]["targets"][0]["quarters"]
    assert [q["executable"] for q in quarters] == [True, False, True]
    assert [q["not_executable"] for q in quarters] == [None, "below_resolution", None]


def test_ac6_malformed_input_never_raises():
    log = PlanPublicationLog()
    for bad in (
        None,
        5,
        "x",
        [None],
        [{}],
        [{"quarter_schedule": None}],
        [{"quarter_schedule": [None, 3, {}]}],
    ):
        log.record(None, bad, None)
        log.record(NOW, bad, [None, 1, {}])
    data = log.as_dict()
    json.dumps(data)
    assert len(data["publications"]) >= 1
    empty = PlanPublicationLog().as_dict()
    assert empty["publications"] == [] and empty["plan_rows"] == []
