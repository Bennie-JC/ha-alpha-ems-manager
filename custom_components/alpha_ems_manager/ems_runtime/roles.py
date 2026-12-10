"""Per-role sub-meter energy per quarter, recorded next to the household load.

The classified sub-meters (roles from ``CONF_DEVICE_ROLES``) are integrated by
one ``QuarterAccumulator`` per role, exactly like PV. A statistic id that is a
power entity is read as a power; a device that cannot be read gives ``None`` for
that sample, so the accumulator's coverage threshold decides, and an
under-covered quarter is stored as ``None``, never as zero.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime, tzinfo
from typing import Any

from ..ems.forecast.device_roles import resolve_device_roles
from ..normalization import normalize_power_w
from ..quarter import QuarterAccumulator, QuarterResult, sanitize_load_w
from ..storage import ROLE_KEYS


def role_entities(options: Mapping[str, Any]) -> dict[str, tuple[str, ...]]:
    """Return ``{role: entity ids}`` for the roles that get a series here."""
    out: dict[str, list[str]] = {}
    for entity_id, role in resolve_device_roles(options).items():
        if role in ROLE_KEYS:
            out.setdefault(role, []).append(entity_id)
    return {role: tuple(ids) for role, ids in out.items()}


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
