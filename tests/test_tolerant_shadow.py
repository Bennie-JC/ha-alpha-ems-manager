"""`tolerant_shadow`: day validity, heating fit and double-count with tolerance."""

from __future__ import annotations

import copy
from dataclasses import asdict
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import patch

import custom_components.alpha_ems_manager.diagnostics as diag
from custom_components.alpha_ems_manager.ems.forecast.state import LearnedState
from custom_components.alpha_ems_manager.ems_runtime.load_models import (
    learned_base_airco_shadow,
    tolerant_shadow,
)
from custom_components.alpha_ems_manager.storage import DayRecord

TODAY = date(2026, 3, 30)
NOW = datetime(2026, 3, 30, 12, tzinfo=UTC)
AIRCO = frozenset({"airco"})


class _Obs:
    """Hourly temperatures, one value per hour, varying per day."""

    def __init__(self, days: int) -> None:
        self._days = days

    def hourly(self):
        start = datetime.combine(
            TODAY - timedelta(days=self._days), datetime.min.time(), UTC
        )
        return [
            (start + timedelta(hours=h), 2.0 + (h // 24) % 10)
            for h in range(self._days * 24)
        ]


def _record(offset: int, gaps: int = 0) -> DayRecord:
    record = DayRecord(
        day=TODAY - timedelta(days=offset),
        tz_key="UTC",
        interval_count=96,
        measured=[0.3 + 0.001 * offset] * 96,
        ev=[None] * 96,
        ev_expected=[False] * 96,
    )
    record.role_kwh = {
        "airco": [None if i < gaps * 10 and i % 10 == 0 else 0.02 for i in range(96)]
    }
    return record


def _run(records, **kw):
    return tolerant_shadow(
        records,
        AIRCO,
        TODAY,
        obs=_Obs(20),
        now=NOW,
        tz=UTC,
        alignment_rows=[],
        rejections=[],
        live_airco_block=learned_base_airco_shadow(records, TODAY),
        **kw,
    )


def _ten_gap(offset: int) -> DayRecord:
    record = _record(offset)
    record.role_kwh["airco"] = [None if i < 10 else 0.02 for i in range(96)]
    return record


def test_two_gap_day_is_extra_valid_and_ten_gap_day_is_in_neither() -> None:
    records = [_record(1), _record(2, gaps=2), _ten_gap(3)]
    live = learned_base_airco_shadow(records, TODAY)
    assert [d["day"] for d in live["per_day"]] == [records[0].day.isoformat()]
    block = _run(records)
    assert block["extra_valid_days"] == [
        {"day": records[1].day.isoformat(), "filled_role_quarters": 2}
    ]
    assert block["learned_base_airco_tolerant"]["days_valid"] == 2
    assert block["learned_base_airco_live_days_valid"] == 1
    assert set(block) >= {
        "extra_valid_days",
        "heating_fit_tolerant",
        "double_count_tolerant",
    }


def test_heating_fit_counts_extra_valid_days() -> None:
    records = [_record(i) for i in range(1, 14)] + [
        _record(i, gaps=2) for i in range(14, 17)
    ]
    block = _run(records)
    assert block["heating_fit_live"]["days"] == 13
    assert block["heating_fit_live"]["status"] == "too_few_days"
    assert block["heating_fit_tolerant"]["days"] == 16
    assert block["heating_fit_tolerant"]["status"] != "too_few_days"
    assert len(block["extra_valid_days"]) == 3


def test_nothing_live_changes() -> None:
    records = [_record(i) for i in range(1, 14)] + [
        _record(i, gaps=2) for i in range(14, 17)
    ]
    state = LearnedState(thermal={"heating": {"status": "too_few_days"}})
    live = learned_base_airco_shadow(records, TODAY)
    before = copy.deepcopy((live, [asdict(r) for r in records], state.to_dict()))
    _run(records)
    assert (live, [asdict(r) for r in records], state.to_dict()) == before
    assert learned_base_airco_shadow(records, TODAY) == before[0]


def _coordinator(flag):
    return SimpleNamespace(config=SimpleNamespace(tolerate_role_gaps=flag))


def test_diagnostics_block_is_none_with_option_off_and_built_with_it_on() -> None:
    records = [_record(1), _record(2, gaps=2)]
    patches = (
        patch.object(diag.storage_reader, "learned_days", lambda *_a, **_k: records),
        patch.object(diag, "entry_options", lambda _c: {}),
        patch.object(diag, "flex_roles", lambda _r: AIRCO),
        patch.object(diag, "resolve_device_roles", lambda _o: None),
        patch.object(diag, "_obs_state", lambda _c: None),
        patch.object(diag.ObsBuffer, "from_state", lambda _s: _Obs(20)),
        patch.object(diag.dt_util, "utcnow", lambda: NOW),
        patch.object(diag.dt_util, "get_default_time_zone", lambda: UTC),
        patch.object(diag, "load_alignment_rejections", lambda _c: []),
    )
    for p in patches:
        p.start()
    try:
        off = diag._tolerant_shadow_block(_coordinator(False), TODAY, [], None)
        absent = diag._tolerant_shadow_block(SimpleNamespace(), TODAY, [], None)
        on = diag._tolerant_shadow_block(_coordinator(True), TODAY, [], None)
    finally:
        for p in patches:
            p.stop()
    assert off is None and absent is None
    assert on is not None and len(on["extra_valid_days"]) == 1


def test_diagnostics_block_error_gives_none() -> None:
    with patch.object(diag.storage_reader, "learned_days", side_effect=RuntimeError):
        assert diag._tolerant_shadow_block(_coordinator(True), TODAY, [], None) is None
