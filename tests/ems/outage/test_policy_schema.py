"""Tests for the outage policy schema."""

from __future__ import annotations

import pytest

from custom_components.alpha_ems_manager.ems.outage.policy_schema import (
    OutagePolicy,
    PolicyError,
    from_dict,
    to_dict,
    validate_policy,
)


def _t(**kw):
    base = {
        "target_id": "switch.test_device_1",
        "kind": "device",
        "priority": "p2",
        "allowed_actions": ["limit", "pause"],
    }
    base.update(kw)
    return base


def test_valid_policy_and_defaults():
    pol = validate_policy({"targets": [_t()]})
    assert pol.balance_profile == "intelligent"
    assert pol.targets[0].allowed_actions == frozenset({"limit", "pause"})
    assert validate_policy({}) == OutagePolicy()


def test_p0_off_rejected_but_p0_limit_ok():
    with pytest.raises(PolicyError, match="P0"):
        validate_policy({"targets": [_t(priority="p0", allowed_actions=["off"])]})
    validate_policy({"targets": [_t(priority="p0", allowed_actions=["limit"])]})


def test_essential_control_needs_empty_actions():
    for actions in (["limit"], ["pause"], ["off"]):
        with pytest.raises(PolicyError, match="essential"):
            validate_policy(
                {"targets": [_t(essential_control=True, allowed_actions=actions)]}
            )
    pol = validate_policy({"targets": [_t(essential_control=True, allowed_actions=[])]})
    assert pol.targets[0].essential_control


@pytest.mark.parametrize(
    "raw",
    [
        None,
        "x",
        [],
        {"targets": "x"},
        {"targets": [None]},
        {"targets": [_t(target_id="")]},
        {"targets": [_t(target_id=5)]},
        {"targets": [_t(kind="room")]},
        {"targets": [_t(priority="p9")]},
        {"targets": [_t(priority=[])]},
        {"targets": [_t(allowed_actions=["explode"])]},
        {"targets": [_t(allowed_actions="off")]},
        {"targets": [_t(allowed_actions=[[]])]},
        {"targets": [_t(essential_control="yes")]},
        {"targets": [_t(), _t()]},
        {"balance_profile": "bogus"},
        {"balance_profile": []},
    ],
)
def test_invalid_input_gives_policy_error(raw):
    with pytest.raises(PolicyError) as exc:
        validate_policy(raw)
    assert str(exc.value)


def test_round_trip_lossless_and_unknown_keys_ignored():
    raw = {
        "balance_profile": "max_autonomy",
        "extra": 1,
        "targets": [
            _t(),
            _t(
                target_id="area.test_area_1",
                kind="area",
                priority="p0",
                allowed_actions=["limit"],
                essential_control=False,
                junk=True,
            ),
            _t(
                target_id="sensor.test_entity_1",
                kind="entity",
                priority="p1",
                allowed_actions=[],
                essential_control=True,
            ),
        ],
    }
    pol = from_dict(raw)
    data = to_dict(pol)
    assert from_dict(data) == pol
    assert to_dict(from_dict(data)) == data
    assert "extra" not in data
