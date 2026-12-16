"""The mode-1 flag reaches the bridge snapshot through the real runner (#2271)."""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest

from custom_components.alpha_ems_manager import ems_runner
from tests.test_ems_shadow_runner import NOW, _coordinator, _view


@pytest.mark.parametrize(
    ("flag", "expected"),
    [(False, False), (True, True), (None, False), ("yes", False)],
)
def test_the_bridge_snapshot_carries_the_runner_mode1_flag(flag, expected) -> None:
    coord = _coordinator()
    coord.ems_shadow.extended_dispatch_open = flag
    snap = ems_runner.snapshot_from_refresh(coord, NOW, _view())
    assert snap.extended_dispatch_open is expected


def test_the_bridge_snapshot_is_closed_by_default() -> None:
    """A fresh runner (no gate evaluated yet) gives a closed flag."""
    snap = ems_runner.snapshot_from_refresh(_coordinator(), NOW, _view())
    assert snap.extended_dispatch_open is False


def test_a_coordinator_without_a_runner_is_closed() -> None:
    coord = _coordinator()
    coord.ems_shadow = MagicMock(spec=[])
    snap = ems_runner.snapshot_from_refresh(coord, NOW, _view())
    assert snap.extended_dispatch_open is False
