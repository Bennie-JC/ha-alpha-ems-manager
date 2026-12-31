"""Correction overlay: schema, reader and private file loader (synthetic values)."""

from __future__ import annotations

import copy
import json
from pathlib import Path
from types import SimpleNamespace

from custom_components.alpha_ems_manager.coordinator import AlphaEmsCoordinator
from custom_components.alpha_ems_manager.ems.insight import correction_overlay as co

DAY = "2026-01-05"


def _entry(**kw):
    base = {
        "day": DAY,
        "field": "demo_field",
        "corrected": 1.5,
        "original": 4.0,
        "basis": "calculated",
        "reason": "synthetic",
    }
    base.update(kw)
    return base


def _overlay(*entries):
    overlay, skipped = co.parse_entries(entries)
    assert skipped == 0
    return overlay


def test_effective_value_returns_corrected_value():
    res = co.effective_value(DAY, "demo_field", 4.0, _overlay(_entry()))
    assert (res.value, res.basis, res.exact) == (1.5, "calculated", True)


def test_effective_value_without_entry_is_raw():
    res = co.effective_value(DAY, "other", 4.0, _overlay(_entry()))
    assert (res.value, res.basis, res.exact) == (4.0, "raw", True)
    assert co.effective_value(DAY, "other", 4.0, None).value == 4.0


def test_withdrawn_is_none_with_reason():
    ov = _overlay(_entry(basis="withdrawn", corrected=None, reason="double counted"))
    res = co.effective_value(DAY, "demo_field", 4.0, ov)
    assert res.value is None and res.reason == "double counted"
    assert res.basis == "withdrawn" and res.exact is False


def test_upper_bound_is_labelled_and_never_exact():
    ov = _overlay(_entry(basis="upper_bound", corrected=2.0))
    res = co.effective_value(DAY, "demo_field", 4.0, ov)
    assert (res.value, res.basis, res.exact) == (2.0, "upper_bound", False)
    row = co.effective_row(DAY, {"demo_field": 4.0}, ov)
    assert row["overlay_notes"]["demo_field"]["basis"] == "upper_bound"


def test_effective_row_applies_and_never_mutates_input():
    raw = {"demo_field": 4.0, "keep": 7.0}
    snapshot = copy.deepcopy(raw)
    ov = _overlay(_entry(), _entry(day="2026-01-06", corrected=9.0))
    row = co.effective_row(DAY, raw, ov)
    assert row["demo_field"] == 1.5 and row["keep"] == 7.0
    assert raw == snapshot and "overlay_notes" not in raw
    assert "overlay_notes" not in co.effective_row("2026-02-01", raw, ov)


def test_invalid_entries_are_skipped_and_counted():
    bad = [
        _entry(basis="exact"),
        _entry(day="not-a-date"),
        _entry(reason=""),
        _entry(corrected=None),
        _entry(corrected=float("nan")),
        _entry(corrected=True),
        _entry(basis="withdrawn", corrected=1.0),
        "text",
    ]
    overlay, skipped = co.parse_entries([*bad, _entry()])
    assert skipped == len(bad) and len(overlay) == 1


def test_file_loads_entries(tmp_path: Path):
    path = tmp_path / co.OVERLAY_FILE_NAME
    path.write_text(json.dumps({"entries": [_entry()]}))
    overlay, reasons = co.load_overlay_file(path)
    assert reasons == [] and (DAY, "demo_field") in overlay


def test_missing_file_is_empty_with_one_reason(tmp_path: Path):
    assert co.load_overlay_file(tmp_path / "nope.json") == (
        {},
        [co.REASON_FILE_MISSING],
    )


def test_invalid_files_are_empty_with_one_reason(tmp_path: Path):
    for name, body in {
        "garbage": "{not json",
        "list": "[]",
        "noentries": "{}",
        "badentries": json.dumps({"entries": "x"}),
    }.items():
        path = tmp_path / f"{name}.json"
        path.write_text(body)
        assert co.load_overlay_file(path) == ({}, [co.REASON_FILE_INVALID]), name
    assert co.load_overlay_file(tmp_path) == ({}, [co.REASON_FILE_INVALID])


def test_partly_invalid_file_keeps_valid_entries(tmp_path: Path):
    path = tmp_path / "p.json"
    path.write_text(json.dumps({"entries": [_entry(), {"day": 1}]}))
    overlay, reasons = co.load_overlay_file(path)
    assert len(overlay) == 1 and reasons == [co.REASON_ENTRIES_SKIPPED]


async def test_coordinator_loader_reads_config_dir_file(tmp_path: Path):
    (tmp_path / co.OVERLAY_FILE_NAME).write_text(json.dumps({"entries": [_entry()]}))

    async def run(fn, *args):
        return fn(*args)

    coord = SimpleNamespace(
        hass=SimpleNamespace(
            config=SimpleNamespace(path=lambda name: str(tmp_path / name)),
            async_add_executor_job=run,
        )
    )
    await AlphaEmsCoordinator._async_load_correction_overlay(coord)
    assert (DAY, "demo_field") in coord.correction_overlay
    assert coord.correction_overlay_reasons == []


async def test_coordinator_loader_missing_file_never_raises(tmp_path: Path):
    async def run(fn, *args):
        return fn(*args)

    coord = SimpleNamespace(
        hass=SimpleNamespace(
            config=SimpleNamespace(path=lambda name: str(tmp_path / name)),
            async_add_executor_job=run,
        )
    )
    await AlphaEmsCoordinator._async_load_correction_overlay(coord)
    assert coord.correction_overlay == {}
    assert coord.correction_overlay_reasons == [co.REASON_FILE_MISSING]

    broken = SimpleNamespace(hass=None)
    await AlphaEmsCoordinator._async_load_correction_overlay(broken)
    assert broken.correction_overlay_reasons == [co.REASON_FILE_INVALID]
