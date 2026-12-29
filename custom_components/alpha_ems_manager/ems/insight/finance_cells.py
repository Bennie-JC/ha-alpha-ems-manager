"""Finance cell source model: one row per scope and figure.

Pure read-only view over the ``six_figures`` output. Each row is a flat dict
``{scope, figure, value, source, kind, reason_code}`` so a dashboard can say
where a number comes from and why a cell is empty, without parsing English
reason strings. Source and kind follow from the scope and the regime, never
from the figure.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

#: scope -> (source, kind) for a realised regime.
SCOPE_SOURCE_KIND: dict[str, tuple[str, str]] = {
    "day": ("day report", "realised"),
    "yesterday": ("day report", "realised"),
    "month": ("stored period", "realised"),
    "year": ("stored period", "realised"),
    "last_month": ("stored period", "realised"),
    "last_year": ("stored period", "realised"),
    "lifetime": ("stored period", "realised"),
    "today": ("sensor", "provisional"),
}
KIND_REALISED = "realised"
KIND_THEORETICAL = "theoretical"
#: Regimes whose figures are not realised money. Empty today: both regimes
#: ``regime_of`` returns (netting_2026, post_netting_2027) are realised.
THEORETICAL_REGIMES: frozenset[str] = frozenset()

REASON_NOT_SEALED_YET = "not_sealed_yet"
REASON_NO_SEALED_DAY = "no_sealed_day"
REASON_NO_VALUE = "no_value"
REASON_UNMAPPED = "unmapped"
FINANCE_CELL_REASON_CODES: frozenset[str] = frozenset(
    {REASON_NOT_SEALED_YET, REASON_NO_SEALED_DAY, REASON_NO_VALUE, REASON_UNMAPPED}
)
#: Parameterised form ``missing_input:<field>``; ``<field>`` is a figure name.
MISSING_INPUT_PREFIX = "missing_input:"

_SOURCE_NO_INPUT = "no_input"
_SOURCE_MISSING_PREFIX = "missing input"
_SOURCE_NO_SEALED_DAY = "no sealed day"


def reason_code(
    reason: Any, figure: str, names: Iterable[str], *, scope_level: bool = False
) -> str:
    """Map a source reason string to a closed reason code (never pass through)."""
    if reason is None or reason == "" or reason == "no value":
        return REASON_NO_VALUE
    if not isinstance(reason, str):
        return REASON_UNMAPPED
    if reason in FINANCE_CELL_REASON_CODES:
        return reason
    if reason.startswith(_SOURCE_NO_SEALED_DAY):
        return REASON_NO_SEALED_DAY
    if reason.startswith(MISSING_INPUT_PREFIX):
        field = reason[len(MISSING_INPUT_PREFIX) :]
        return reason if field in set(names) else REASON_UNMAPPED
    if (
        not scope_level
        and (reason == _SOURCE_NO_INPUT or reason.startswith(_SOURCE_MISSING_PREFIX))
        and figure in set(names)
    ):
        return MISSING_INPUT_PREFIX + figure
    return REASON_UNMAPPED


def source_kind(scope: str, regime: str | None) -> tuple[str, str]:
    """Source and kind of a scope; a theoretical regime is never ``realised``."""
    source, kind = SCOPE_SOURCE_KIND[scope]
    if kind == KIND_REALISED and regime in THEORETICAL_REGIMES:
        kind = KIND_THEORETICAL
    return source, kind


def _row(
    scope: str, figure: str, value: Any, source: str, kind: str, code: str | None
) -> dict[str, Any]:
    return {
        "scope": scope,
        "figure": figure,
        "value": value,
        "source": source,
        "kind": kind,
        "reason_code": code,
    }


def build_cells(
    six: dict[str, Any],
    regime: str | None,
    scopes: Iterable[str],
    names: Iterable[str],
) -> list[dict[str, Any]]:
    """One flat row per scope and figure, plus the running ``today`` rows.

    ``regime`` is the published regime (``six_figures_regime``); a cell without
    a value carries a ``reason_code``, a cell with a value carries ``None``.
    """
    names = tuple(names)
    rows: list[dict[str, Any]] = []
    for scope in scopes:
        source, kind = source_kind(scope, regime)
        scope_block = six.get(scope) or {}
        block = (scope_block.get("by_regime") or {}).get(regime) or {}
        for name in names:
            figure = block.get(name)
            if not isinstance(figure, dict):
                code = reason_code(
                    scope_block.get("reason") or _SOURCE_NO_SEALED_DAY,
                    name,
                    names,
                    scope_level=True,
                )
                rows.append(_row(scope, name, None, source, kind, code))
                continue
            value = figure.get("value")
            code = (
                None
                if value is not None
                else reason_code(figure.get("reason"), name, names)
            )
            rows.append(_row(scope, name, value, source, kind, code))
    source, kind = source_kind("today", regime)
    for name in names:
        rows.append(_row("today", name, None, source, kind, REASON_NOT_SEALED_YET))
    return rows
