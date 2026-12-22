"""Per-role sub-meter energy per quarter, recorded next to the household load.

The classified sub-meters (roles from ``CONF_DEVICE_ROLES``) are integrated by
one ``QuarterAccumulator`` per role, exactly like PV. Each device is read
through its power entity (``CONF_DEVICE_POWER_ENTITIES``, keyed by the
consumption statistic); without a stored mapping the statistic id itself is
read, which only works when it already is a power entity. A device that cannot
be read gives ``None`` for that sample, so the accumulator's coverage threshold
decides, and an
under-covered quarter is stored as ``None``, never as zero.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from datetime import datetime, tzinfo
from typing import Any

from ..boiler_sources import BOILER_ROLE, boiler_sources
from ..const import CONF_BOILER_POWER_ENTITY, CONF_DEVICE_POWER_ENTITIES
from ..ems.forecast.device_roles import resolve_device_roles
from ..normalization import normalize_power_w
from ..quarter import QuarterAccumulator, QuarterResult, sanitize_load_w
from ..storage import ROLE_KEYS

_LOGGER = logging.getLogger(__name__)


def _unreadable_unmapped(hass: Any, stat_id: str) -> bool:
    """True when the statistic has a state that is not a power (e.g. kWh)."""
    state = hass.states.get(stat_id)
    if state is None:
        return False
    unit = getattr(state, "attributes", {}).get("unit_of_measurement")
    return normalize_power_w(state.state, unit) is None


def _split_role_sources(
    options: Mapping[str, Any], hass: Any | None
) -> tuple[dict[str, tuple[str, ...]], tuple[str, ...]]:
    mapping = options.get(CONF_DEVICE_POWER_ENTITIES)
    if not isinstance(mapping, Mapping):
        mapping = {}
    out: dict[str, list[str]] = {}
    unmapped: list[str] = []
    for stat_id, role in resolve_device_roles(options).items():
        if role not in ROLE_KEYS:
            continue
        power = mapping.get(stat_id)
        if isinstance(power, str) and power:
            out.setdefault(role, []).append(power)
        elif hass is not None and _unreadable_unmapped(hass, stat_id):
            unmapped.append(stat_id)
        else:
            _LOGGER.debug("Role sub-meter %s has no power entity mapped", stat_id)
            out.setdefault(role, []).append(stat_id)
    # The boiler options win: one power entity replaces the role-map entries.
    if isinstance(options.get(CONF_BOILER_POWER_ENTITY), str) and options.get(
        CONF_BOILER_POWER_ENTITY
    ):
        power = boiler_sources(options)[1]
        if power is not None:
            out[BOILER_ROLE] = [power]
            # Only the boiler's own unmapped statistics are replaced; other
            # roles keep theirs.
            roles = resolve_device_roles(options)
            unmapped = [s for s in unmapped if roles.get(s) != BOILER_ROLE]
    return {role: tuple(ids) for role, ids in out.items()}, tuple(unmapped)


def role_entities(
    options: Mapping[str, Any], hass: Any | None = None
) -> dict[str, tuple[str, ...]]:
    """Return ``{role: entity ids}`` for the roles that get a series here.

    With ``hass``, an unmapped statistic whose state exists and is not a power
    (a kWh energy) is skipped; see ``unmapped_role_sources``.
    """
    return _split_role_sources(options, hass)[0]


def unmapped_role_sources(options: Mapping[str, Any], hass: Any) -> tuple[str, ...]:
    """Statistic ids skipped by ``role_entities(options, hass)``."""
    return _split_role_sources(options, hass)[1]


def build_role_accumulators(
    entities: Mapping[str, tuple[str, ...]], tz: tzinfo
) -> dict[str, QuarterAccumulator]:
    """One accumulator per classified role; empty without roles."""
    return {
        role: QuarterAccumulator(tz, sanitizer=sanitize_load_w) for role in entities
    }


def read_role_w(hass: Any, entity_ids: tuple[str, ...]) -> float | None:
    """Sum the power of every sub-meter of a role; ``None`` if any is unreadable."""
    total = 0.0
    for entity_id in entity_ids:
        state = hass.states.get(entity_id)
        if state is None:
            return None
        watts = normalize_power_w(
            state.state, state.attributes.get("unit_of_measurement")
        )
        if watts is None:
            return None
        total += watts
    return total


def sample_roles(
    hass: Any,
    accumulators: Mapping[str, QuarterAccumulator],
    entities: Mapping[str, tuple[str, ...]],
    moment: datetime,
) -> dict[str, list[QuarterResult]]:
    """Feed every role accumulator with its current reading."""
    return {
        role: acc.add_sample(moment, read_role_w(hass, entities.get(role, ())))
        for role, acc in accumulators.items()
    }


def pair_role_quarter(
    role_results: Mapping[str, list[QuarterResult]] | None, start_utc: datetime
) -> dict[str, float | None] | None:
    """Pair the finalised role results with one quarter by ``start_utc``.

    A role whose result for that quarter is missing or not accepted maps to
    ``None``. Without any role accumulator the result is ``None``.
    """
    if not role_results:
        return None
    out: dict[str, float | None] = {}
    for role, results in role_results.items():
        match = next((r for r in results if r.start_utc == start_utc), None)
        out[role] = match.energy_kwh if match is not None and match.accepted else None
    return out
