"""Single source of truth for the boiler sub-meter (energy + power entity).

``boiler_energy_entity`` / ``boiler_power_entity`` win when set. Otherwise the
pair is derived from the energy page: the entity with role ``boiler`` in
``CONF_DEVICE_ROLES`` and its ``CONF_DEVICE_POWER_ENTITIES`` entry; without a
mapped power entity the energy entity id itself stands in, as the role sources
have always done. Pure functions, no Home Assistant import at module level.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Final

from .const import (
    CONF_BATTERY_POWER_ENTITY,
    CONF_BOILER_ENERGY_ENTITY,
    CONF_BOILER_POWER_ENTITY,
    CONF_DEVICE_POWER_ENTITIES,
    CONF_EV_POWER_ENTITY,
    CONF_GRID_POWER_ALT_ENTITY,
    CONF_GRID_POWER_ENTITY,
    CONF_HOUSE_LOAD_ENTITY,
    CONF_PV_POWER_ALT_ENTITY,
    CONF_PV_POWER_ENTITY,
)
from .ems.forecast.device_roles import resolve_device_roles

BOILER_ROLE: Final = "boiler"

ERR_POWER_EQUALS_ROLE_POWER: Final = "boiler_power_equals_other_role_power"
ERR_POWER_EQUALS_HOUSE_LOAD: Final = "boiler_power_equals_house_load"
ERR_POWER_EQUALS_GRID: Final = "boiler_power_equals_grid"
ERR_POWER_EQUALS_PV: Final = "boiler_power_equals_pv"
ERR_POWER_EQUALS_BATTERY: Final = "boiler_power_equals_battery"
ERR_POWER_EQUALS_EV: Final = "boiler_power_equals_ev"
ERR_ENERGY_OTHER_ROLE: Final = "boiler_energy_has_other_role"
ERR_POWER_NOT_POWER_SENSOR: Final = "boiler_power_not_power_sensor"

_PLANT_POWER_KEYS: Final = (
    (ERR_POWER_EQUALS_HOUSE_LOAD, (CONF_HOUSE_LOAD_ENTITY,)),
    (ERR_POWER_EQUALS_GRID, (CONF_GRID_POWER_ENTITY, CONF_GRID_POWER_ALT_ENTITY)),
    (ERR_POWER_EQUALS_PV, (CONF_PV_POWER_ENTITY, CONF_PV_POWER_ALT_ENTITY)),
    (ERR_POWER_EQUALS_BATTERY, (CONF_BATTERY_POWER_ENTITY,)),
    (ERR_POWER_EQUALS_EV, (CONF_EV_POWER_ENTITY,)),
)


def _text(value: Any) -> str | None:
    return value if isinstance(value, str) and value else None


def _power_map(options: Mapping[str, Any]) -> Mapping[str, Any]:
    mapping = options.get(CONF_DEVICE_POWER_ENTITIES)
    return mapping if isinstance(mapping, Mapping) else {}


def role_boiler_sources(options: Mapping[str, Any]) -> tuple[str | None, str | None]:
    """The (energy, power) pair of the role map alone, ignoring the new keys.

    Only a single boiler-role device gives an unambiguous pair; with none or
    several, nothing is derived (``(None, None)``).
    """
    stats = [s for s, r in resolve_device_roles(options).items() if r == BOILER_ROLE]
    if len(stats) != 1:
        return None, None
    return stats[0], _text(_power_map(options).get(stats[0])) or stats[0]


def mapped_role_boiler_sources(
    options: Mapping[str, Any],
) -> tuple[str | None, str | None]:
    """Like ``role_boiler_sources`` but power is ``None`` when not mapped."""
    energy, _ = role_boiler_sources(options)
    if energy is None:
        return None, None
    return energy, _text(_power_map(options).get(energy))


def boiler_sources(options: Mapping[str, Any]) -> tuple[str | None, str | None]:
    """Return the boiler ``(energy_entity, power_entity)``; each may be ``None``.

    The new option keys win per key; the role map fills what they leave empty.
    """
    energy = _text(options.get(CONF_BOILER_ENERGY_ENTITY))
    power = _text(options.get(CONF_BOILER_POWER_ENTITY))
    if energy is not None and power is not None:
        return energy, power
    role_energy, role_power = role_boiler_sources(options)
    return energy or role_energy, power or role_power


def validate_boiler_sources(
    options: Mapping[str, Any], hass: Any | None = None
) -> list[str]:
    """Return error codes for a boiler pair that would double count.

    With ``hass`` the power entity must also be a readable power sensor.
    """
    energy, power = boiler_sources(options)
    errors: list[str] = []
    roles = resolve_device_roles(options)
    if energy is not None:
        role = roles.get(energy)
        if role is not None and role != BOILER_ROLE:
            errors.append(ERR_ENERGY_OTHER_ROLE)
    if power is None:
        return errors
    mapping = _power_map(options)
    if any(
        role != BOILER_ROLE and _text(mapping.get(stat)) == power
        for stat, role in roles.items()
    ):
        errors.append(ERR_POWER_EQUALS_ROLE_POWER)
    for code, keys in _PLANT_POWER_KEYS:
        if any(_text(options.get(key)) == power for key in keys):
            errors.append(code)
    if not power.startswith("sensor.") or (
        hass is not None and not _is_power_state(hass, power)
    ):
        errors.append(ERR_POWER_NOT_POWER_SENSOR)
    return errors


def _is_power_state(hass: Any, entity_id: str) -> bool:
    """True when the entity has no state yet or a state that reads as power."""
    from .normalization import normalize_power_w

    state = hass.states.get(entity_id)
    if state is None:
        return True
    unit = getattr(state, "attributes", {}).get("unit_of_measurement")
    return normalize_power_w(state.state, unit) is not None
