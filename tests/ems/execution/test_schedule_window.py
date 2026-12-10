"""Tests for the pure schedule window helper."""

from __future__ import annotations

import ast
from datetime import datetime, time
from pathlib import Path

import pytest

from custom_components.alpha_ems_manager.ems.execution import schedule_window
from custom_components.alpha_ems_manager.ems.execution.schedule_window import (
    schedule_window_active,
)


def _at(hour: int, minute: int = 0) -> datetime:
    return datetime(2026, 12, 10, hour, minute)


NIGHT = [(time(22, 0), time(6, 0))]
DAY = [(time(10, 0), time(12, 0))]


@pytest.mark.parametrize(
    ("h", "m", "expected"),
    [
        (23, 30, True),
        (5, 59, True),
        (22, 0, True),
        (0, 0, True),
        (6, 0, False),
        (21, 59, False),
    ],
)
def test_window_crossing_midnight(h, m, expected):
    assert schedule_window_active(True, NIGHT, _at(h, m)) is expected


@pytest.mark.parametrize(
    ("h", "m", "expected"),
    [(10, 0, True), (11, 59, True), (12, 0, False), (9, 59, False)],
)
def test_same_day_window(h, m, expected):
    assert schedule_window_active(True, DAY, _at(h, m)) is expected


def test_disabled_is_never_active():
    assert schedule_window_active(False, DAY, _at(11)) is False


def test_start_equals_stop_is_never_active():
    windows = [(time(8, 0), time(8, 0))]
    assert schedule_window_active(True, windows, _at(8)) is False
    assert schedule_window_active(True, windows, _at(20)) is False


def test_no_windows_is_not_active():
    assert schedule_window_active(True, [], _at(11)) is False


def test_two_windows_either_matches():
    windows = DAY + NIGHT
    assert schedule_window_active(True, windows, _at(11)) is True
    assert schedule_window_active(True, windows, _at(23)) is True
    assert schedule_window_active(True, windows, _at(15)) is False


def test_module_imports_nothing_from_homeassistant():
    tree = ast.parse(Path(schedule_window.__file__).read_text())
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names = [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom):
            names = [node.module or ""]
        else:
            continue
        assert not any(n.split(".")[0] == "homeassistant" for n in names)
