"""Optional spec table for batteries, keyed by (manufacturer, model).

Home Assistant free (stdlib only). The default table is empty: the repository
is public and holds no owner data and no owner hardware. Only generic,
publicly documented example rows may ever be added. A row gives ``certain``
only when it says ``verified=True``.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass


@dataclass(frozen=True)
class ModelSpec:
    """Documented battery figures of one model (net, usable values)."""

    capacity_kwh_net: float | None = None
    max_charge_kw: float | None = None
    max_discharge_kw: float | None = None
    round_trip_efficiency: float | None = None  # fraction, 0..1
    verified: bool = False


SPECS: Mapping[tuple[str, str], ModelSpec] = {}


def _norm(value: str | None) -> str:
    return (value or "").strip().casefold()


def lookup_spec(
    manufacturer: str | None,
    model: str | None,
    specs: Mapping[tuple[str, str], ModelSpec] | None = None,
) -> ModelSpec | None:
    """Return the spec row for (manufacturer, model), case-insensitively."""
    if not _norm(manufacturer) or not _norm(model):
        return None
    table = SPECS if specs is None else specs
    wanted = (_norm(manufacturer), _norm(model))
    for (m, mod), spec in table.items():
        if (_norm(m), _norm(mod)) == wanted:
            return spec
    return None
