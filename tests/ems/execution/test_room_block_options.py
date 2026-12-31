"""apply_climate_options: overlay of the climate options on the block state."""

from __future__ import annotations

from datetime import UTC, datetime

from custom_components.alpha_ems_manager.ems.execution.room_block import (
    RoomBlock,
    RoomBlockState,
    apply_climate_options,
)

OVERRIDE = datetime(2026, 1, 1, tzinfo=UTC)


def _state() -> RoomBlockState:
    return RoomBlockState(
        central_on=True,
        rooms={
            "a": RoomBlock(auto_included=False, permanent_off=True),
            "b": RoomBlock(override_until=OVERRIDE),
            "other": RoomBlock(auto_included=False),
        },
    )


def test_absent_keys_leave_the_state():
    assert apply_climate_options(_state(), {}, ["a", "b"]) == _state()


def test_central_and_excluded_are_applied_and_manual_blocks_kept():
    out = apply_climate_options(
        _state(),
        {"climate_central_on": False, "climate_excluded_rooms": ["b", "zz"]},
        ["a", "b", "c"],
    )
    assert out.central_on is False
    assert out.rooms["a"].auto_included is True
    assert out.rooms["a"].permanent_off is True
    assert out.rooms["b"].auto_included is False
    assert out.rooms["b"].override_until == OVERRIDE
    assert out.rooms["c"].auto_included is True
    assert out.rooms["other"].auto_included is False
    assert "zz" not in out.rooms


def test_only_central_key_leaves_rooms():
    out = apply_climate_options(_state(), {"climate_central_on": False}, ["a"])
    assert out.rooms == _state().rooms
