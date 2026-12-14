"""Single own-entity exclusion layer for discovery and EV detection.

Pure and stdlib only. One function, :func:`is_own_entity`, decides whether an
entity or state belongs to this integration, so that neither the registry
reader nor the legacy EV matcher can ever offer an own entity as a candidate.

Rules (any one is enough):

1. registry platform equals the integration domain;
2. registry config entry id is one of this integration's entry ids;
3. registry unique id starts with ``f"{entry_id}_"`` (how the entities are
   built, see ``sensor.py``);
4. the entity id, or its object id, starts with a legacy own prefix, or the
   friendly name slugifies to a legacy object-id prefix. This covers states
   without a registry entry.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from ...const import DOMAIN

#: Default entity-id prefixes of this integration (``DEFAULT_INSTANCE_NAME`` is
#: "Alpha EMS", so the device slug is ``alpha_ems``), plus the object-id prefix
#: derived from the domain.
LEGACY_OWN_PREFIXES: tuple[str, ...] = (
    "sensor.alpha_ems_",
    "binary_sensor.alpha_ems_",
    "switch.alpha_ems_",
    "number.alpha_ems_",
    "select.alpha_ems_",
    f"{DOMAIN}_",
)


@dataclass(frozen=True)
class OwnContext:
    """What identifies this integration's own entities."""

    domain: str
    config_entry_ids: frozenset[str]
    unique_id_prefix: str
    legacy_prefixes: tuple[str, ...] = LEGACY_OWN_PREFIXES


def build_own_context(entry_ids: Iterable[str]) -> OwnContext:
    """Build the context from the entry ids of this integration."""
    ids = frozenset(str(e) for e in entry_ids)
    prefixes = tuple(sorted(f"{e}_" for e in ids))
    return OwnContext(
        domain=DOMAIN,
        config_entry_ids=ids,
        # A single prefix per entry; the tuple form is checked in is_own_entity.
        unique_id_prefix=prefixes[0] if len(prefixes) == 1 else "",
        legacy_prefixes=LEGACY_OWN_PREFIXES,
    )


def _slug(name: str) -> str:
    return "_".join(name.lower().split())


def is_own_entity(entity: Any, own_context: OwnContext | None) -> bool:
    """Return True when ``entity`` belongs to this integration.

    ``entity`` is any object with some of ``entity_id``, ``platform``,
    ``config_entry_id``, ``unique_id``, ``name`` or ``attributes`` (registry
    entries, snapshots or HA states); missing values are ignored.
    """
    if own_context is None:
        return False
    platform = getattr(entity, "platform", None)
    if platform and str(platform) == own_context.domain:
        return True
    entry_id = getattr(entity, "config_entry_id", None)
    if entry_id and str(entry_id) in own_context.config_entry_ids:
        return True
    unique_id = getattr(entity, "unique_id", None)
    if unique_id:
        uid = str(unique_id)
        if own_context.unique_id_prefix and uid.startswith(
            own_context.unique_id_prefix
        ):
            return True
        if any(uid.startswith(f"{e}_") for e in own_context.config_entry_ids):
            return True
    entity_id = str(getattr(entity, "entity_id", "") or "").lower()
    if entity_id and any(entity_id.startswith(p) for p in own_context.legacy_prefixes):
        return True
    object_id = entity_id.split(".", 1)[-1] if entity_id else ""
    attrs = getattr(entity, "attributes", None)
    friendly = (
        attrs.get("friendly_name") if hasattr(attrs, "get") else None
    ) or getattr(entity, "name", None)
    candidates = [object_id, _slug(str(friendly)) if friendly else ""]
    object_prefixes = [p.split(".", 1)[-1] for p in own_context.legacy_prefixes]
    return any(c and c.startswith(p) for c in candidates for p in object_prefixes)
