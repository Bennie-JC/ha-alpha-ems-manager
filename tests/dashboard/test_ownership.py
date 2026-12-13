"""The pure ownership decision of the managed dashboard."""

from __future__ import annotations

import pytest

from custom_components.alpha_ems_manager.dashboard import (
    DashboardAction,
    decide_dashboard_action,
)


def decide(stored_hash, stored_version, live_hash, current_version):
    return decide_dashboard_action(
        stored_hash=stored_hash,
        stored_version=stored_version,
        live_hash=live_hash,
        current_version=current_version,
    )


@pytest.mark.parametrize(
    ("stored_hash", "stored_version", "live_hash", "current", "expected"),
    [
        (None, None, None, "1.0", DashboardAction.INSTALL),
        ("h", "0.9", None, "1.0", DashboardAction.INSTALL),
        ("h", "0.9", "h", "1.0", DashboardAction.UPDATE),
        ("h", "1.0", "h", "1.0", DashboardAction.UNCHANGED),
        ("h", "0.9", "edited", "1.0", DashboardAction.OWNER_MODIFIED),
        ("h", "1.0", "edited", "1.0", DashboardAction.OWNER_MODIFIED),
        (None, None, "something", "1.0", DashboardAction.OWNER_MODIFIED),
    ],
)
def test_decision_table(stored_hash, stored_version, live_hash, current, expected):
    assert decide(stored_hash, stored_version, live_hash, current) is expected
