"""Own-entity exclusion: one function, every rule, plus the mutation check."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import patch

from custom_components.alpha_ems_manager.const import DOMAIN
from custom_components.alpha_ems_manager.ems.discovery import own
from custom_components.alpha_ems_manager.ems.discovery.own import (
    LEGACY_OWN_PREFIXES,
    OwnContext,
    build_own_context,
    is_own_entity,
)
from custom_components.alpha_ems_manager.ems.ev.detect import suggest_ev_entities

CTX = build_own_context(["abc123"])


def ent(entity_id="sensor.foo", **kw):
    return SimpleNamespace(entity_id=entity_id, **kw)


def test_context_fields():
    assert CTX.domain == DOMAIN
    assert CTX.config_entry_ids == frozenset({"abc123"})
    assert CTX.unique_id_prefix == "abc123_"
    assert CTX.legacy_prefixes == LEGACY_OWN_PREFIXES
    assert OwnContext.__dataclass_params__.frozen


def test_legacy_prefixes_are_pinned():
    assert LEGACY_OWN_PREFIXES == (
        "sensor.alpha_ems_",
        "binary_sensor.alpha_ems_",
        "switch.alpha_ems_",
        "number.alpha_ems_",
        "select.alpha_ems_",
        "alpha_ems_manager_",
    )
    assert DOMAIN == "alpha_ems_manager"


def test_each_rule_matches():
    assert is_own_entity(ent(platform=DOMAIN), CTX)
    assert is_own_entity(ent(config_entry_id="abc123"), CTX)
    assert is_own_entity(ent(unique_id="abc123_soc"), CTX)
    assert is_own_entity(ent("sensor.alpha_ems_system_status"), CTX)
    assert is_own_entity(ent("sensor.alpha_ems_manager_x"), CTX)
    assert is_own_entity(ent("sensor.alpha_ems_manager_x"), CTX)
    assert is_own_entity(
        ent("sensor.renamed", attributes={"friendly_name": "Alpha EMS Status"}), CTX
    )


def test_foreign_entities_are_kept():
    assert not is_own_entity(
        ent(
            "sensor.acme_soc",
            platform="acme",
            config_entry_id="zzz",
            unique_id="zzz_soc",
        ),
        CTX,
    )
    assert not is_own_entity(ent("sensor.alphabet_ems"), CTX)
    assert not is_own_entity(ent(unique_id="abc1234_x"), CTX)
    assert not is_own_entity(ent(), None)


def test_mutation_always_false_breaks_exclusion():
    states = [
        SimpleNamespace(
            entity_id="sensor.alpha_ems_home_battery_soc",
            attributes={"device_class": "battery", "unit_of_measurement": "%"},
        ),
        SimpleNamespace(
            entity_id="sensor.car_battery",
            attributes={"device_class": "battery", "unit_of_measurement": "%"},
        ),
    ]
    assert suggest_ev_entities(states, own=CTX) == {
        "ev_soc_entity": "sensor.car_battery"
    }
    states[1], states[0] = states[0], states[1]
    only_own = [states[1]]
    only_own[0].entity_id = "sensor.alpha_ems_ev_charger_battery"
    assert suggest_ev_entities(only_own, own=CTX) == {}
    with patch.object(own, "is_own_entity", return_value=False):
        assert suggest_ev_entities(only_own, own=CTX) != {}
