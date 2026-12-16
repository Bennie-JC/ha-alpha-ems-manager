"""The retired next-change sensor no longer has an unavailable-reason mapping."""

from __future__ import annotations

from custom_components.alpha_ems_manager.sensor_provider import unavailable_reason


def test_retired_next_change_key_has_no_unavailable_reason() -> None:
    assert unavailable_reason(None, "emergency_next_change") is None
