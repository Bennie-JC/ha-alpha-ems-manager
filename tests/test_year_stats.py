"""The recorder statistics helper for the year totals (synthetic meters)."""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock, patch

from custom_components.alpha_ems_manager import year_stats

IMP = "sensor.test_import_total"
EXP = "sensor.test_export_total"
START = datetime(2027, 1, 1, tzinfo=UTC)
END = datetime(2027, 3, 1, tzinfo=UTC)
MANIFEST = Path(year_stats.__file__).parent / "manifest.json"


def _hass(components: set[str]) -> Any:
    return SimpleNamespace(config=SimpleNamespace(components=components))


def _read(hass: Any, imp: str | None = IMP, exp: str | None = EXP) -> Any:
    return asyncio.run(year_stats.async_read_year_points(hass, imp, exp, START, END))


def test_without_recorder_nothing_is_imported_or_called() -> None:
    with patch.dict("sys.modules", {"homeassistant.components.recorder": None}):
        # A real import would raise ImportError; the guard must return first.
        assert _read(_hass(set())) == ([], [])


def test_missing_meter_returns_empty_lists() -> None:
    assert _read(_hass({"recorder"}), imp=None) == ([], [])
    assert _read(_hass({"recorder"}), exp="") == ([], [])


def test_rows_become_plain_tuples() -> None:
    rows = {
        IMP: [
            {"start": START.timestamp(), "sum": 10.0},
            {"start": START + timedelta(hours=1), "sum": 12.5},
            {"start": START + timedelta(hours=2), "sum": None},
        ],
        EXP: [{"start": START.timestamp(), "sum": 1.0}],
    }
    instance = MagicMock()

    async def run_job(fn: Any, *args: Any) -> Any:
        assert args[1] == {IMP, EXP}
        return rows

    instance.async_add_executor_job = run_job
    with patch("homeassistant.components.recorder.get_instance", return_value=instance):
        imp, exp = _read(_hass({"recorder"}))
    assert imp == [(START, 10.0), (START + timedelta(hours=1), 12.5)]
    assert exp == [(START, 1.0)]


def test_a_failing_query_returns_empty_lists() -> None:
    instance = MagicMock()

    async def run_job(fn: Any, *args: Any) -> Any:
        raise RuntimeError("recorder down")

    instance.async_add_executor_job = run_job
    with patch("homeassistant.components.recorder.get_instance", return_value=instance):
        assert _read(_hass({"recorder"})) == ([], [])


def test_manifest_after_dependencies_are_pinned() -> None:
    manifest = json.loads(MANIFEST.read_text())
    assert manifest["after_dependencies"] == ["energy", "lovelace", "recorder"]
