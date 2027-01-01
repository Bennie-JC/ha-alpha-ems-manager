"""Finance cell source model: one row per scope and figure.

Pure read-only view over the ``six_figures`` output. Each row is a flat dict
``{scope, figure, value, source, kind, reason_code}`` so a dashboard can say
where a number comes from and why a cell is empty, without parsing English
reason strings. Source and kind follow from the scope and the regime, never
from the figure.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from datetime import UTC, date, tzinfo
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

#: Most incomplete minutes of the running day for which a provisional value is
#: still published (the minutes are published next to it).
PROVISIONAL_MAX_INCOMPLETE_MINUTES = 30
#: Figure -> ``NetReturn`` fields summed with a sign. Figures without an entry
#: have no running-day equivalent and stay empty.
TODAY_FIELD_MAP: dict[str, tuple[tuple[str, float], ...]] = {
    "bill_saving_eur": (("import_saving_eur", 1.0), ("export_gain_eur", 1.0)),
    # ``NetReturn.wear_eur`` is stored negative; the figure is a positive cost.
    "wear_cost_eur": (("wear_eur", -1.0),),
    "net_return_eur": (("realized_eur", 1.0),),
}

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


def provisional_today(
    insight: Any,
    no_soc_source: Any,
    today: date,
    today_regime: str | None,
    local_tz: tzinfo = UTC,
) -> dict[str, Any] | None:
    """Provisional running-day values, or ``None`` when the input is unreliable.

    Reliable means: a ``net_today`` exists, its reset falls on the local
    ``today`` in ``local_tz`` (passed in: insight stays free of Home Assistant),
    there is a SoC source and at most
    ``PROVISIONAL_MAX_INCOMPLETE_MINUTES`` minutes are incomplete. The snapshot
    carries no timestamp, so freshness is the same-local-day rule plus that cap.
    Read-only: nothing is stored or called.
    """
    net = getattr(insight, "net_today", None)
    reset = getattr(insight, "net_today_reset", None)
    if net is None or not hasattr(reset, "tzinfo") or no_soc_source is True:
        return None
    try:
        if reset.astimezone(local_tz).date() != today:
            return None
        minutes = getattr(insight, "incomplete_minutes_today", None)
        if isinstance(minutes, bool) or not isinstance(minutes, (int, float)):
            return None
        if minutes > PROVISIONAL_MAX_INCOMPLETE_MINUTES:
            return None
        values: dict[str, float] = {}
        for name, parts in TODAY_FIELD_MAP.items():
            total = 0.0
            for field, sign in parts:
                total += sign * float(getattr(net, field))
            values[name] = total
    except (TypeError, ValueError, AttributeError):
        return None
    return {"regime": today_regime, "values": values, "incomplete_minutes": minutes}


def usable_today(
    provisional: Mapping[str, Any] | None, regime: str | None = None
) -> Mapping[str, Any] | None:
    """The provisional mapping when it is reliable and knows its own regime.

    The running day is judged by the regime of today itself
    (``provisional["regime"]``), never by the published regime of the sealed
    periods: on 1-1 the sealed yesterday is ``netting_2026`` while today is
    ``post_netting_2027``. Today is never summed into a period. ``regime`` is
    the published regime and is no longer compared (kept for callers).
    """
    if not provisional or provisional.get("regime") is None:
        return None
    return provisional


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
    provisional: Mapping[str, Any] | None = None,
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
    usable = usable_today(provisional, regime)
    source, kind = source_kind(
        "today", usable.get("regime") if usable is not None else regime
    )
    values = (usable or {}).get("values") or {}
    minutes = (usable or {}).get("incomplete_minutes")
    for name in names:
        value = values.get(name)
        code = None if value is not None else REASON_NOT_SEALED_YET
        row = _row("today", name, value, source, kind, code)
        if usable is not None:
            row["incomplete_minutes"] = minutes
        rows.append(row)
    return rows
