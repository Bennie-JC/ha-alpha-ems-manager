"""Room block rules: precedence, expiry and (de)serialisation."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from custom_components.alpha_ems_manager.ems.execution.room_block import (
    RoomBlockState,
    block_reason,
    clear,
    from_payload,
    is_blocked,
    set_auto_included,
    set_central,
    set_override,
    set_permanent_off,
    to_payload,
)

NOW = datetime(2026, 1, 5, 8, 0, tzinfo=UTC)
HOUR = timedelta(hours=1)


def test_unknown_room_is_not_blocked():
    assert not is_blocked(RoomBlockState(), "a", NOW)


def test_precedence_permanent_over_override_over_auto():
    s = set_auto_included(RoomBlockState(), "a", False)
    assert block_reason(s, "a", NOW) == "excluded"
    s = set_override(s, "a", NOW, HOUR)
    assert block_reason(s, "a", NOW) == "override"
    s = set_permanent_off(s, "a")
    assert block_reason(s, "a", NOW) == "permanent_off"
    s = set_central(s, False)
    assert block_reason(s, "a", NOW) == "central_off"


def test_central_off_blocks_all_rooms_and_back_on_frees_them():
    s = set_central(RoomBlockState(), False)
    assert is_blocked(s, "a", NOW) and is_blocked(s, "b", NOW)
    assert not is_blocked(set_central(s, True), "a", NOW)


def test_override_ends_exactly_at_its_end_time():
    s = set_override(RoomBlockState(), "a", NOW, HOUR)
    assert is_blocked(s, "a", NOW + HOUR - timedelta(microseconds=1))
    assert not is_blocked(s, "a", NOW + HOUR)
    assert not is_blocked(s, "b", NOW)


def test_permanent_off_never_expires():
    s = set_permanent_off(RoomBlockState(), "a")
    assert is_blocked(s, "a", NOW + timedelta(days=3650))


def test_clear_lifts_block_and_override_only_for_that_room():
    s = set_permanent_off(set_override(RoomBlockState(), "a", NOW, HOUR), "a")
    s = set_permanent_off(s, "b")
    s = clear(s, "a")
    assert not is_blocked(s, "a", NOW)
    assert is_blocked(s, "b", NOW)
    assert clear(s, "missing") is s


def test_roundtrip_keeps_everything_including_central():
    s = set_override(RoomBlockState(), "a", NOW, HOUR)
    s = set_permanent_off(s, "b")
    s = set_auto_included(s, "c", False)
    s = set_central(s, False)
    assert from_payload(to_payload(s)) == s


def test_garbage_payloads_give_defaults():
    for raw in (None, 5, "x", [], {"rooms": 3}, {"central_on": "no"}):
        assert from_payload(raw) == RoomBlockState()
    got = from_payload(
        {
            "central_on": False,
            "rooms": {
                "a": {"override_until": "nonsense", "permanent_off": "yes"},
                "b": "bad",
                3: {},
                "c": {"override_until": "2026-01-05T09:00:00"},
            },
        }
    )
    assert got.central_on is False
    assert set(got.rooms) == {"a", "c"}
    assert got.rooms["a"].override_until is None
    assert not got.rooms["a"].permanent_off
    assert got.rooms["c"].override_until == NOW + HOUR
