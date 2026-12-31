"""Correction overlay: recalculated day values kept next to the raw records.

Record and diagnostics only. Nothing here steers the planner, the executed plan
or a register write. The raw finance rows are never modified: a correction is a
separate entry per ``(day, field)`` that a reader applies on top of the raw
value.

Entry schema (``OverlayEntry``)
    ``day``        local date, ``YYYY-MM-DD``
    ``field``      name of the corrected row field, e.g. ``planned_net_cost_eur``
    ``corrected``  the recalculated number, or ``None`` when withdrawn
    ``original``   the raw value that was replaced (``None`` when unknown)
    ``basis``      ``calculated`` (exact recalculation), ``upper_bound`` (a
                   ceiling only, never an exact value) or ``withdrawn`` (the
                   value must never count again)
    ``reason``     short free-text reason

Reader API (stable, used by follow-up work)
    ``effective_value(day, field, raw, overlay) -> EffectiveValue``
        ``value``: the corrected value; ``raw`` when no entry exists; ``None``
        for a withdrawn entry, with ``reason`` set. ``basis`` is ``raw`` when
        untouched, else the entry basis. ``exact`` is False for ``upper_bound``
        and ``withdrawn`` so callers never present a ceiling as exact.
    ``effective_row(day, row, overlay) -> dict``
        A copy of the raw row with the corrected fields applied and an extra key
        ``overlay_notes`` ``{field: {"basis", "reason"}}``. The input is
        never mutated.

Private input
    The numbers come at runtime from a JSON file in the Home Assistant config
    directory (``OVERLAY_FILE_NAME``) that the owner supplies and that is never
    committed: ``{"entries": [entry, ...]}``. ``load_overlay_file`` never
    raises: a missing or invalid file gives an empty overlay and one reason
    code (``REASON_FILE_MISSING`` or ``REASON_FILE_INVALID``). An invalid single
    entry is skipped and counted under ``REASON_ENTRIES_SKIPPED``.
"""

from __future__ import annotations

import dataclasses
import json
import math
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any, NamedTuple

BASIS_CALCULATED = "calculated"
BASIS_UPPER_BOUND = "upper_bound"
BASIS_WITHDRAWN = "withdrawn"
BASIS_RAW = "raw"
BASES = (BASIS_CALCULATED, BASIS_UPPER_BOUND, BASIS_WITHDRAWN)

OVERLAY_FILE_NAME = "alpha_ems_correction_overlay.json"

REASON_FILE_MISSING = "overlay_file_missing"
REASON_FILE_INVALID = "overlay_file_invalid"
REASON_ENTRIES_SKIPPED = "overlay_entries_skipped"
REASON_WITHDRAWN = "withdrawn"

#: Overlay in memory: ``{(day, field): OverlayEntry}``.
Overlay = dict[tuple[str, str], "OverlayEntry"]


@dataclass(frozen=True)
class OverlayEntry:
    """One corrected field of one day."""

    day: str
    field: str
    corrected: float | None
    original: float | None
    basis: str
    reason: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "day": self.day,
            "field": self.field,
            "corrected": self.corrected,
            "original": self.original,
            "basis": self.basis,
            "reason": self.reason,
        }


class EffectiveValue(NamedTuple):
    """Result of ``effective_value``."""

    value: float | None
    basis: str
    reason: str | None
    exact: bool


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError("not a number")
    number = float(value)
    if not math.isfinite(number):
        raise ValueError("not finite")
    return number


def parse_entry(raw: Any) -> OverlayEntry:
    """Validate one entry mapping; raise ``ValueError`` when unusable."""
    if not isinstance(raw, Mapping):
        raise ValueError("entry is not a mapping")
    day = raw.get("day")
    field = raw.get("field")
    basis = raw.get("basis")
    reason = raw.get("reason")
    if not isinstance(day, str):
        raise ValueError("day")
    date.fromisoformat(day)
    if not isinstance(field, str) or not field:
        raise ValueError("field")
    if basis not in BASES:
        raise ValueError("basis")
    if not isinstance(reason, str) or not reason.strip():
        raise ValueError("reason")
    original = None if raw.get("original") is None else _number(raw["original"])
    if basis == BASIS_WITHDRAWN:
        if raw.get("corrected") is not None:
            raise ValueError("withdrawn entry carries a corrected value")
        corrected = None
    else:
        if raw.get("corrected") is None:
            raise ValueError("corrected")
        corrected = _number(raw["corrected"])
    return OverlayEntry(day, field, corrected, original, basis, reason.strip())


def parse_entries(items: Iterable[Any]) -> tuple[Overlay, int]:
    """Build an overlay from entry mappings; returns ``(overlay, skipped)``.

    A later entry for the same ``(day, field)`` replaces an earlier one.
    """
    overlay: Overlay = {}
    skipped = 0
    for item in items:
        try:
            entry = parse_entry(item)
        except (ValueError, TypeError):
            skipped += 1
            continue
        overlay[(entry.day, entry.field)] = entry
    return overlay, skipped


def overlay_to_list(overlay: Mapping[tuple[str, str], OverlayEntry]) -> list[dict]:
    """Serialisable, sorted form of an overlay (the store representation)."""
    return [overlay[k].to_dict() for k in sorted(overlay)]


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def load_overlay_file(path: str | Path) -> tuple[Overlay, list[str]]:
    """Read the private overlay file; never raises.

    Returns ``(overlay, reasons)``. A missing or invalid file gives an empty
    overlay and exactly one reason; skipped entries add
    ``REASON_ENTRIES_SKIPPED`` only next to a usable file.
    """
    target = Path(path)
    try:
        text = _read(target)
    except FileNotFoundError:
        return {}, [REASON_FILE_MISSING]
    except Exception:  # unreadable: permissions, encoding, a directory
        return {}, [REASON_FILE_INVALID]
    try:
        doc = json.loads(text)
        items = doc["entries"]
        if not isinstance(items, list):
            raise ValueError("entries")
    except Exception:
        return {}, [REASON_FILE_INVALID]
    overlay, skipped = parse_entries(items)
    return overlay, ([REASON_ENTRIES_SKIPPED] if skipped else [])


def effective_value(
    day: str,
    field: str,
    raw: float | None,
    overlay: Mapping[tuple[str, str], OverlayEntry] | None,
) -> EffectiveValue:
    """The value a reader should use for ``field`` of ``day``."""
    entry = overlay.get((day, field)) if overlay else None
    if entry is None:
        return EffectiveValue(raw, BASIS_RAW, None, True)
    if entry.basis == BASIS_WITHDRAWN:
        return EffectiveValue(
            None, BASIS_WITHDRAWN, entry.reason or REASON_WITHDRAWN, False
        )
    return EffectiveValue(
        entry.corrected, entry.basis, entry.reason, entry.basis == BASIS_CALCULATED
    )


def effective_row(
    day: str,
    row: Mapping[str, Any],
    overlay: Mapping[tuple[str, str], OverlayEntry] | None,
) -> dict[str, Any]:
    """Copy of ``row`` with the day's corrections applied; ``row`` is untouched."""
    out = dict(row)
    notes: dict[str, dict[str, str]] = {}
    for (entry_day, field), entry in (overlay or {}).items():
        if entry_day != day:
            continue
        result = effective_value(day, field, row.get(field), overlay)
        out[field] = result.value
        notes[field] = {"basis": result.basis, "reason": entry.reason}
    if notes:
        out["overlay_notes"] = notes
    return out


def overlay_finance_day(day: Any, overlay: Mapping[tuple[str, str], Any] | None) -> Any:
    """A ``FinanceDay`` with the day's corrections applied (via ``effective_row``).

    Returns ``day`` itself when the overlay holds nothing for it, so the raw
    record is never mutated. A withdrawn field becomes ``None`` (unavailable),
    which every window total already excludes. Fields the row does not have
    are ignored.
    """
    if not overlay or not any(k[0] == getattr(day, "date", None) for k in overlay):
        return day
    names = {f.name for f in dataclasses.fields(day)}
    row = effective_row(day.date, {n: getattr(day, n) for n in names}, overlay)
    changes = {k: v for k, v in row.items() if k in names and v != getattr(day, k)}
    return dataclasses.replace(day, **changes) if changes else day


def overlaid_days(overlay: Mapping[tuple[str, str], Any] | None) -> list[str]:
    """Sorted ISO days that carry at least one correction."""
    return sorted({k[0] for k in overlay or ()})
