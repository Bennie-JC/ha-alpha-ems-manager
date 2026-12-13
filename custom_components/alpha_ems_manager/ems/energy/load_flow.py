"""Pure load-flow separation with a sum invariant.

Splits a per-quarter household total into base load, modelled loads (EV,
airco/heat pump, boiler, other flexible loads, any subset) and a residual so
that ``base + sum(components) + residual == total`` for every quarter.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass

from ..forecast.base_load import derive_base_load

DEFAULT_TOLERANCE_KWH = 1e-9


@dataclass(frozen=True)
class LoadFlow:
    """Per-quarter series in kWh; ``None`` marks a gap, never a zero fill.

    ``residual`` is what is left after base and components: 0.0 normally, or the
    small negative meter noise that the base-load clamp to zero absorbed.
    """

    total: tuple[float | None, ...]
    base: tuple[float | None, ...]
    components: Mapping[str, tuple[float | None, ...]]
    residual: tuple[float | None, ...]


def separate(
    total: Sequence[float | None],
    components: Mapping[str, Sequence[float | None]] | None = None,
) -> LoadFlow:
    """Split ``total`` into base, the given ``components`` and a residual.

    Base comes from ``derive_base_load``: ``None`` when the total or any
    component sample is missing, or when the residual is below the negative
    tolerance; a small negative one clamps base to 0. The residual is
    ``total - base - sum(components)`` and is ``None`` where base is ``None``.
    Raises ValueError when the series lengths differ.
    """
    comps = dict(components or {})
    base = derive_base_load(total, comps)
    residual: list[float | None] = []
    for i, b in enumerate(base):
        if b is None:
            residual.append(None)
            continue
        rest = float(total[i]) - b  # type: ignore[arg-type]
        for series in comps.values():
            rest -= series[i]  # type: ignore[operator]
        residual.append(rest)
    return LoadFlow(
        total=tuple(None if v is None else float(v) for v in total),
        base=tuple(base),
        components={k: tuple(v) for k, v in comps.items()},
        residual=tuple(residual),
    )


def assert_sums(flow: LoadFlow, tol: float = DEFAULT_TOLERANCE_KWH) -> float:
    """Return the max ``|base + components + residual - total|`` in kWh.

    Quarters with any gap are skipped. Raises ValueError when it exceeds ``tol``.
    """
    worst = 0.0
    for i, total in enumerate(flow.total):
        base, residual = flow.base[i], flow.residual[i]
        parts = [s[i] for s in flow.components.values()]
        if total is None or base is None or residual is None or None in parts:
            continue
        worst = max(worst, abs(base + sum(parts) + residual - total))  # type: ignore[arg-type]
    if worst > tol:
        raise ValueError(f"load flow deviates from total by {worst} kWh (tol {tol})")
    return worst


def quarter_base_kwh(
    measured_kwh: float | None,
    ev_kwh: float | None,
    ev_expected: bool,
    role_kwh: Mapping[str, float | None] | None,
    subtract_roles: Collection[str],
) -> float | None:
    """Base load of one quarter: household minus EV minus the given roles.

    The single derivation behind ``DayRecord.baseline_at`` and
    ``ems_history.base_quarter_kwh``. ``None`` when the household reading is
    missing, when an expected EV reading is missing, or when a role in
    ``subtract_roles`` has no sample: a gap is never zero-filled. Meter noise
    below zero clamps to 0.0 (legacy baseline behaviour). Without roles this is
    the legacy EV-only baseline.
    """
    if measured_kwh is None or (ev_expected and ev_kwh is None):
        return None
    value = measured_kwh - (ev_kwh or 0.0)
    for role in subtract_roles:
        sample = (role_kwh or {}).get(role)
        if sample is None:
            return None
        value -= sample
    return max(value, 0.0)
