"""Tests for the outage hard protected set."""

from __future__ import annotations

import random
import string

import pytest

from custom_components.alpha_ems_manager.ems.outage.protected import (
    CODE_PROTECTED,
    DeviceRef,
    ProtectedCategory,
    is_protected,
    protected_categories,
)


@pytest.mark.parametrize("category", list(ProtectedCategory))
def test_every_category_is_protected_with_default_options(category):
    assert is_protected(DeviceRef(frozenset({category.value})))
    assert is_protected([category.value])
    assert is_protected(category.value)


def test_expected_categories_listed():
    assert {
        "own_entity",
        "ups_outlet",
        "ups_restart",
        "network_plug",
        "gateway_restart",
        "switch_restart",
        "ha_host",
        "inverter_port",
        "uplink",
        "backup_internet",
        "firewall_rule",
        "essential_control",
    } == CODE_PROTECTED


def test_own_entities_always_protected():
    own = DeviceRef(frozenset({ProtectedCategory.OWN_ENTITY.value}))
    assert is_protected(own)
    assert is_protected(own, extra_categories=["something_else"])
    assert is_protected(own, extra_categories=[])


def test_unrelated_device_is_not_protected():
    assert not is_protected(DeviceRef(frozenset({"light"})))
    assert not is_protected(DeviceRef())


def test_options_can_add_a_category():
    ref = DeviceRef(frozenset({"nas"}))
    assert not is_protected(ref)
    assert is_protected(ref, extra_categories=["nas"])


def test_matching_is_by_category_not_name():
    assert not is_protected(DeviceRef(frozenset({"switch.ups_outlet_1"})))


def _random_option_sets(count=200, seed=923):
    """Seeded generated option sets: random strings plus code-set subsets."""
    rng = random.Random(seed)
    known = sorted(CODE_PROTECTED)
    for _ in range(count):
        extra = {
            "".join(rng.choices(string.printable, k=rng.randint(0, 20)))
            for _ in range(rng.randint(0, 8))
        }
        extra |= set(rng.sample(known, rng.randint(0, len(known))))
        yield extra


def test_options_never_remove_a_category():
    option_sets = list(_random_option_sets())
    for extra in option_sets:
        assert protected_categories(extra) >= CODE_PROTECTED
        for category in CODE_PROTECTED:
            assert is_protected([category], extra)
