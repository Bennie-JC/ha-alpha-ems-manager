"""Deviation entries for the learning journal (record only, shadow).

Pure, no HA imports. Each detected deviation of a sealed day becomes one entry
``{"key", "kind", "class", "cause", "eur_effect", "correction_ref"}``. Nothing
in the control path reads the entries; the learning journal store keeps them
and diagnostics show them.

Kinds: ``missed_export``, ``early_stop``, ``power_above_band``,
``replan_double_count``, ``savings_mismatch`` and ``fault_cause`` (a stored
fault cause of the finance day that no other kind already covers).

``class`` comes from ``CAUSE_CLASS``: ``external_installation`` is
``external``, ``not_commanded`` / ``not_executed`` / ``hold_leak`` are
``execution_error``, plan-side causes are ``planning_error``.

``eur_effect`` is ``None`` when it cannot be computed or is not above zero,
never 0. ``correction_ref`` is ``{"issue", "version"}`` of the newest fix
register entry (``recurring_faults.FIX_REGISTER``) for the cause that started
on or before the day, else ``None``.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping
from typing import Any, Final

from .day_history import EXTERNAL_INSTALLATION, FinanceDay
from .recurring_faults import FIX_REGISTER

PLANNING_ERROR: Final = "planning_error"
EXECUTION_ERROR: Final = "execution_error"
EXTERNAL: Final = "external"

CAUSE_CLASS: Final[dict[str, str]] = {
    EXTERNAL_INSTALLATION: EXTERNAL,
    "not_commanded": EXECUTION_ERROR,
    "not_executed": EXECUTION_ERROR,
    "hold_leak": EXECUTION_ERROR,
    "discharged_instead": PLANNING_ERROR,
    "power_above_achievable": PLANNING_ERROR,
    "replan_double_count": PLANNING_ERROR,
    "savings_mismatch": PLANNING_ERROR,
}
#: Gap kind (decision row ``gap_counts``) -> (entry kind, cause).
GAP_KINDS: Final[dict[str, tuple[str, str]]] = {
    "export_not_armed": ("missed_export", "not_commanded"),
    "early_stop": ("early_stop", "not_executed"),
}
#: Journal line category and the item prefix used for idempotence.
JOURNAL_CATEGORY: Final = "deviation"


def _eur(value: Any) -> float | None:
    """A finite amount above zero, else None (never 0)."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    v = float(value)
    return v if math.isfinite(v) and v > 0 else None


def correction_ref(
    cause: str, day: str, register: Iterable[Mapping[str, Any]] | None = None
) -> dict[str, str] | None:
    """The newest fix register entry for ``cause`` started on or before ``day``."""
    best: Mapping[str, Any] | None = None
    for entry in FIX_REGISTER if register is None else register:
        if entry.get("cause") != cause or str(entry.get("start_day", "")) > day:
            continue
        if best is None or str(entry.get("start_day")) >= str(best.get("start_day")):
            best = entry
    if best is None:
        return None
    return {"issue": str(best.get("fix_id")), "version": str(best.get("version"))}


def _entry(
    day: str,
    kind: str,
    cause: str,
    eur: Any,
    register: Iterable[Mapping[str, Any]] | None,
) -> dict[str, Any]:
    return {
        "key": f"{day}:{kind}:{cause}",
        "kind": kind,
        "class": CAUSE_CLASS.get(cause, PLANNING_ERROR),
        "cause": cause,
        "eur_effect": _eur(eur),
        "correction_ref": correction_ref(cause, day, register),
    }


def deviation_entries(
    day: FinanceDay,
    *,
    gap_counts: Mapping[str, Any] | None = None,
    power_above_band: bool = False,
    power_above_band_eur: float | None = None,
    replan_double_count: bool = False,
    replan_double_count_eur: float | None = None,
    register: Iterable[Mapping[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """One entry per deviation of the day, in a fixed order, keys unique."""
    iso = day.date
    causes = day.fault_causes or {}
    out: list[dict[str, Any]] = []
    seen_causes: set[str] = set()
    for gap, (kind, cause) in GAP_KINDS.items():
        count = (gap_counts or {}).get(gap)
        valid = isinstance(count, (int, float)) and not isinstance(count, bool)
        if valid and count > 0 and not any(e["kind"] == kind for e in out):
            out.append(_entry(iso, kind, cause, causes.get(cause), register))
            seen_causes.add(cause)
    if power_above_band:
        out.append(
            _entry(
                iso,
                "power_above_band",
                "power_above_achievable",
                power_above_band_eur,
                register,
            )
        )
    if replan_double_count:
        out.append(
            _entry(
                iso,
                "replan_double_count",
                "replan_double_count",
                replan_double_count_eur,
                register,
            )
        )
    if day.sum_check == "failed":
        out.append(
            _entry(
                iso,
                "savings_mismatch",
                "savings_mismatch",
                abs(day.sum_check_diff_eur)
                if isinstance(day.sum_check_diff_eur, (int, float))
                else None,
                register,
            )
        )
    for cause, value in causes.items():
        if cause in seen_causes or _eur(value) is None:
            continue
        out.append(_entry(iso, "fault_cause", cause, value, register))
    return out


def record_entries(store: Any, entries: Iterable[Mapping[str, Any]]) -> int:
    """Append entries not yet in the journal (idempotent by key); return count."""
    if store is None:
        return 0
    known = {
        str(line.get("item"))
        for line in store.lines()
        if line.get("category") == JOURNAL_CATEGORY
    }
    added = 0
    for entry in entries:
        key = str(entry["key"])
        if key in known:
            continue
        if store.append_line(
            JOURNAL_CATEGORY,
            key,
            new_value={
                "class": entry["class"],
                "cause": entry["cause"],
                "kind": entry["kind"],
                "correction_ref": entry["correction_ref"],
            },
            eur_effect=entry["eur_effect"],
            status="shadow",
        ):
            known.add(key)
            added += 1
    return added
