"""The per-charge minimum net benefit reaches the coordinator config and snapshots.

A non-default value is used throughout: the ``0.02`` fallbacks in the bridge
and the runner would otherwise hide a dropped wiring.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager import ems_bridge, ems_runner
from custom_components.alpha_ems_manager.const import (
    CONF_MIN_CHARGE_NET_BENEFIT_EUR,
    DEFAULT_MIN_CHARGE_NET_BENEFIT_EUR,
    DOMAIN,
    MAX_MIN_CHARGE_NET_BENEFIT_EUR,
    MIN_MIN_CHARGE_NET_BENEFIT_EUR,
)
from custom_components.alpha_ems_manager.coordinator import SourceConfig
from tests.test_ems_shadow_runner import NOW, _coordinator, _view

CUSTOM = 0.07


def _entry(**options: Any) -> MockConfigEntry:
    return MockConfigEntry(domain=DOMAIN, data={}, options=options)


def test_constants() -> None:
    assert CONF_MIN_CHARGE_NET_BENEFIT_EUR == "min_charge_net_benefit_eur"
    assert DEFAULT_MIN_CHARGE_NET_BENEFIT_EUR == 0.02
    assert MIN_MIN_CHARGE_NET_BENEFIT_EUR == 0.0
    assert MAX_MIN_CHARGE_NET_BENEFIT_EUR == 5.0


def test_source_config_reads_the_option_and_defaults() -> None:
    config = SourceConfig.from_entry(_entry(min_charge_net_benefit_eur=CUSTOM))
    assert config.min_charge_net_benefit_eur == CUSTOM
    assert SourceConfig.from_entry(_entry()).min_charge_net_benefit_eur == 0.02
    assert (
        SourceConfig.from_entry(
            _entry(min_charge_net_benefit_eur=0.0)
        ).min_charge_net_benefit_eur
        == 0.0
    )
    assert (
        SourceConfig.from_entry(
            _entry(min_charge_net_benefit_eur=None)
        ).min_charge_net_benefit_eur
        == 0.02
    )


def test_bridge_snapshot_carries_the_option() -> None:
    config = SourceConfig.from_entry(_entry(min_charge_net_benefit_eur=CUSTOM))
    snap = ems_bridge.snapshot_from_coordinator(SimpleNamespace(config=config), NOW)
    assert snap.min_charge_net_benefit_eur == CUSTOM
    default = SourceConfig.from_entry(_entry())
    snap = ems_bridge.snapshot_from_coordinator(SimpleNamespace(config=default), NOW)
    assert snap.min_charge_net_benefit_eur == 0.02


def test_runner_snapshot_carries_the_option() -> None:
    coord = _coordinator()
    coord.config = SourceConfig.from_entry(_entry(min_charge_net_benefit_eur=CUSTOM))
    snap = ems_runner.snapshot_from_refresh(coord, NOW, _view())
    assert snap.min_charge_net_benefit_eur == CUSTOM
    coord.config = SourceConfig.from_entry(_entry())
    snap = ems_runner.snapshot_from_refresh(coord, NOW, _view())
    assert snap.min_charge_net_benefit_eur == 0.02
