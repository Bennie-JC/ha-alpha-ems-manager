"""Read-only access to the inverter's own discharge cutoff.

Kept apart from ``alphaess_adapter`` so read-only callers (the EMS runner) never
import the module that can write.
"""

from __future__ import annotations

from homeassistant.core import HomeAssistant, callback

from .alphaess_device import (
    NUMBER_DISCHARGE_CUTOFF_SOC,
    SENSOR_DISCHARGE_CUTOFF_SOC,
)
from .normalization import parse_numeric


def _read_percent(hass: HomeAssistant, entity_id: str) -> float | None:
    """One entity as percent in 0..100, or ``None``. Never raises."""
    try:
        state = hass.states.get(entity_id)
        if state is None:
            return None
        unit = state.attributes.get("unit_of_measurement")
        if unit not in (None, "", "%"):
            return None
        value = parse_numeric(state.state)
    except Exception:
        return None
    if value is None or not 0.0 <= value <= 100.0:
        return None
    return value


@callback
def read_discharge_cutoff_with_class(
    hass: HomeAssistant | None,
) -> tuple[float | None, str | None]:
    """The inverter's cutoff and the entity class it came from. Read only.

    The class is ``number`` or ``sensor`` (never an entity id); the higher of
    the two readings wins, a tie goes to ``number``. ``(None, None)`` when
    neither is readable. Never raises.
    """
    if hass is None:
        return None, None
    best: tuple[float | None, str | None] = (None, None)
    for cls, entity_id in (
        ("number", NUMBER_DISCHARGE_CUTOFF_SOC),
        ("sensor", SENSOR_DISCHARGE_CUTOFF_SOC),
    ):
        value = _read_percent(hass, entity_id)
        if value is not None and (best[0] is None or value > best[0]):
            best = (value, cls)
    return best


@callback
def read_discharge_cutoff_percent(hass: HomeAssistant | None) -> float | None:
    """The inverter's own discharge cutoff in percent, or ``None``. Read only.

    Reads the number entity and the sensor variant. When both are readable the
    higher one wins, so the result is never below a readable inverter reading;
    an invalid entity is ignored. ``None`` when neither is readable (missing,
    unavailable, non-numeric, a unit other than percent, outside 0..100).
    A user ``input_number`` helper is deliberately never read. Never raises.
    """
    return read_discharge_cutoff_with_class(hass)[0]


def discharge_cutoff_entity_pending(hass: HomeAssistant | None) -> bool:
    """Whether a cutoff entity exists but has no reading yet. Read only.

    True when at least one of the two cutoff entities is in the state machine
    with the state ``unavailable`` or ``unknown`` (the restart window). An entity
    that is absent, or present with a wrong unit or an out-of-range value, is
    not pending. Never raises.
    """
    if hass is None:
        return False
    for entity_id in (NUMBER_DISCHARGE_CUTOFF_SOC, SENSOR_DISCHARGE_CUTOFF_SOC):
        try:
            state = hass.states.get(entity_id)
        except Exception:
            continue
        if state is not None and state.state in ("unavailable", "unknown"):
            return True
    return False
