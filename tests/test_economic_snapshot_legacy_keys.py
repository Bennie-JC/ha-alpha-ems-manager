"""A stored EconomicSnapshot that still carries the removed ``sb`` key loads."""

from __future__ import annotations

from datetime import date

from custom_components.alpha_ems_manager.economic_snapshot import EconomicSnapshot

DAY = date(2027, 1, 5)
RAW = {
    "at": "2027-01-05T10:00:00+01:00",
    "tz": "Europe/Amsterdam",
    "a": True,
}


def test_a_stored_snapshot_with_the_old_sb_key_loads_and_ignores_it() -> None:
    """``sb`` was the safety_buy field of the removed DP optimiser."""
    with_key = EconomicSnapshot.from_dict(DAY, {**RAW, "sb": {"kwh": 1.0}})
    plain = EconomicSnapshot.from_dict(DAY, RAW)
    assert with_key is not None
    assert plain is not None
    assert with_key == plain
    assert not hasattr(with_key, "sb")
    assert "sb" not in with_key.to_dict()
