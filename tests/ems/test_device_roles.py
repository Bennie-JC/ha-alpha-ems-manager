"""Device role resolver: pure, and unchanged defaults."""

from __future__ import annotations

import ast
from pathlib import Path

from custom_components.alpha_ems_manager.const import (
    CONF_DEVICE_ROLES,
    DEVICE_ROLES,
)
from custom_components.alpha_ems_manager.ems.forecast import device_roles
from custom_components.alpha_ems_manager.ems.forecast.device_roles import (
    resolve_device_roles,
)

#: Same shape as ``LEGACY_DATA`` in tests/test_legacy_config.py (v1 keys only).
LEGACY_DATA = {
    "cumulative_house_load_sensor": "sensor.alphaess_today_s_house_load",
    "pv_actual_today_sensor": "sensor.alphaess_today_s_energy_from_pv",
    "battery_soc_sensor": "sensor.alphaess_soc_battery",
    "ev_charger_power_sensor": "sensor.epp82dew_vermogen",
}


def test_roles_tuple_is_exact() -> None:
    assert DEVICE_ROLES == ("base", "airco", "boiler", "ev", "deferrable", "ignore")
    assert CONF_DEVICE_ROLES == "device_roles"


def test_absent_key_resolves_empty() -> None:
    assert resolve_device_roles({}) == {}


def test_legacy_options_resolve_empty() -> None:
    assert resolve_device_roles(dict(LEGACY_DATA)) == {}


def test_invalid_entries_dropped_valid_kept() -> None:
    raw = {
        "sensor.a": "airco",
        "sensor.b": "nonsense",
        "sensor.c": 3,
        4: "ev",
        "sensor.d": "ignore",
    }
    assert resolve_device_roles({CONF_DEVICE_ROLES: raw}) == {
        "sensor.a": "airco",
        "sensor.d": "ignore",
    }


def test_non_dict_values_dropped() -> None:
    for bad in (None, "base", ["base"], 5, [("sensor.a", "base")]):
        assert resolve_device_roles({CONF_DEVICE_ROLES: bad}) == {}


def test_module_imports_nothing_from_homeassistant() -> None:
    tree = ast.parse(Path(device_roles.__file__).read_text())
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names = [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom):
            names = [node.module or ""]
        else:
            continue
        assert not any(n.split(".")[0] == "homeassistant" for n in names)


def test_ev_role_is_kept_by_the_resolver_but_is_not_flexible() -> None:
    from custom_components.alpha_ems_manager.ems_history import flex_roles

    roles = resolve_device_roles({CONF_DEVICE_ROLES: {"stat_a": "ev"}})
    assert roles == {"stat_a": "ev"}
    assert flex_roles(roles) == frozenset()
