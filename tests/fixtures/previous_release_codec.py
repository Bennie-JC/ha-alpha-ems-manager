"""Frozen copy of the beta.121 learned-data codecs (downgrade round-trip tests).

Source commit: 6efeff87 (beta.121), copied with the bodies verbatim from
``custom_components/alpha_ems_manager/storage.py`` (``DayRecord.to_dict`` and
``DayRecord.from_dict``) and ``ems/insight/hold_gate_comparison.py``
(``new_day``, ``evaluate_flags``, ``encode_day``, ``decode_day``). Only the
names changed (``prev_`` prefix, ``self``/``cls`` turned into plain arguments).
It simulates a downgraded install reading and rewriting what a newer release
wrote. No git access is needed at test time.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from datetime import date
from typing import Any, Final
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from custom_components.alpha_ems_manager.ems.insight.plan_execution import (
    HOLD_LEAK_KWH_THRESHOLD,
)
from custom_components.alpha_ems_manager.storage import (
    ROLE_KEYS,
    SLOTS_PER_DAY,
    DayRecord,
    _boiler_components,
    _final_benefit,
    _non_negative_seconds,
    _numeric_list,
    _opening_valuation,
    _source_tag,
)

SCHEMA_VERSION: Final = 1
WORSE_MARGIN_EUR: Final = 0.10
SOC_PROTECTION_PCT: Final = 10.0
MAX_DECISIONS_PER_DAY: Final = 96


def _num(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return float(value) if math.isfinite(value) else None


def prev_new_day(day: str) -> dict[str, Any]:
    return {
        "schema": SCHEMA_VERSION,
        "day": day,
        "decisions": 0,
        "differing": 0,
        "settled_old_eur": None,
        "settled_new_eur": None,
        "settled_holds": 0,
        "unsettled_holds": 0,
        "discharge_kwh_hold": 0.0,
        "min_soc_pct": None,
        "below_reserve_minutes": 0,
        "last_below_minute": None,
        "last_sample_ts": None,
        "recent": [],
    }


def evaluate_flags(record: Mapping[str, Any]) -> dict[str, bool | None]:
    """The four fallback flags; ``None`` when the needed input is unknown."""
    soc = _num(record.get("min_soc_pct"))
    have_samples = record.get("last_sample_ts") is not None
    old = _num(record.get("settled_old_eur"))
    new = _num(record.get("settled_new_eur"))
    kwh = _num(record.get("discharge_kwh_hold"))
    minutes = record.get("below_reserve_minutes")
    return {
        "below_reserve": (int(minutes) > 0)
        if have_samples and soc is not None
        else None,
        "soc_at_or_below_protection": None
        if soc is None
        else soc <= SOC_PROTECTION_PCT,
        "hold_discharge_above_leak": (
            (kwh > HOLD_LEAK_KWH_THRESHOLD)
            if have_samples and kwh is not None
            else None
        ),
        "new_rule_worse": (
            None
            if old is None or new is None
            else round(old - new, 6) > WORSE_MARGIN_EUR
        ),
    }


def prev_encode_day(record: Mapping[str, Any]) -> dict[str, Any]:
    """The stored form of a day record (flags included for readers)."""
    return {**record, "flags": evaluate_flags(record)}


def prev_decode_day(raw: Any, day: str | None = None) -> dict[str, Any] | None:
    """A day record from stored data; older or partial records get defaults."""
    if not isinstance(raw, Mapping):
        return None
    key = raw.get("day", day)
    if not isinstance(key, str):
        return None
    out = prev_new_day(key)
    for name in out:
        if name in raw and name not in ("schema", "day"):
            out[name] = raw[name]
    out["recent"] = [d for d in out["recent"] if isinstance(d, dict)][
        -MAX_DECISIONS_PER_DAY:
    ]
    for name in (
        "decisions",
        "differing",
        "below_reserve_minutes",
        "settled_holds",
        "unsettled_holds",
    ):
        out[name] = int(_num(out[name]) or 0)
    out["discharge_kwh_hold"] = _num(out["discharge_kwh_hold"]) or 0.0
    for name in ("settled_old_eur", "settled_new_eur"):
        out[name] = _num(out[name])
    return out


def prev_day_to_dict(self: DayRecord) -> dict[str, Any]:
    """Return the compact serialisable form.

    The flexible-load arrays are omitted entirely when no interval expected
    one, which keeps the document small for installations without an EV.
    """
    payload: dict[str, Any] = {
        "tz": self.tz_key,
        "n": self.interval_count,
        "m": self.measured,
    }
    if any(self.ev_expected):
        payload["e"] = self.ev
        payload["x"] = [1 if flag else 0 for flag in self.ev_expected]
    if any(value is not None for value in self.soc):
        # Omitted entirely on an installation that has never produced a
        # usable reading, exactly as the flexible-load arrays are, so the
        # document does not grow for a user this evidence cannot help.
        payload["s"] = self.soc
    if any(value is not None for value in self.pv):
        # Omitted entirely on an installation with no PV, or with no usable
        # reading yet, exactly as the flexible-load and state-of-charge
        # arrays are. The document does not grow for a user this evidence
        # cannot help.
        payload["p"] = self.pv
    if any(value is not None for value in self.grid_import):
        # Omitted entirely until a usable reading exists, exactly as the
        # three arrays above are. A document written before minor 2.4 has
        # neither key, and reads as no samples rather than as zeros.
        payload["gi"] = self.grid_import
    if any(value is not None for value in self.grid_export):
        payload["gx"] = self.grid_export
    for role, key in ROLE_KEYS.items():
        series = self.role_kwh.get(role)
        if series is not None and any(value is not None for value in series):
            # Omitted entirely without a usable reading, like the arrays
            # above: a record without roles serialises as before.
            payload[key] = series
    if any(value is not None for value in self.boiler_temp_c):
        # Omitted while no temperature exists: a record without a boiler
        # temperature sensor serialises byte-identically to before.
        payload["bt"] = self.boiler_temp_c
    if self.boiler_planned_kwh is not None:
        # Omitted while no plan was stored: older documents stay identical.
        payload["bp"] = self.boiler_planned_kwh
        if self.boiler_planned_at is not None:
            payload["bpa"] = self.boiler_planned_at
    if self.boiler_components is not None:
        payload["bc"] = dict(self.boiler_components)
    if self.comfort_covered_s is not None:
        # Omitted while absent: older documents stay identical.
        payload["cc"] = round(self.comfort_covered_s, 1)
        payload["cb"] = round(self.comfort_below_s or 0.0, 1)
    if self.source_tag is not None:
        # Omitted while absent: an untagged record serialises as before.
        payload["st"] = dict(self.source_tag)
    if self.open_value is not None:
        # Omitted while absent, exactly as the five arrays above are, so a
        # document from a day that never had a usable opening reading is
        # byte-identical to a beta.38 one.
        payload["ov"] = dict(self.open_value)
    if self.final_benefit is not None:
        # Omitted while absent, exactly as ``ov`` is. A day that never became
        # finalisable writes the document a beta.41 release would have written.
        payload["bf"] = dict(self.final_benefit)
    return payload


def prev_day_from_dict(
    day: date, raw: dict[str, Any], fallback_tz_key: str
) -> DayRecord | None:
    """Rebuild a record, or return ``None`` when the entry is unusable."""
    measured_raw = raw.get("m")
    if not isinstance(measured_raw, list):
        return None

    # ``n`` is the day's real interval count and must be taken at face value.
    # Falling back to ``len(m)`` on a falsy or missing ``n`` redefined the
    # day's length to whatever survived in the array, so a truncated document
    # came back as a short but *fully covered* day: ``{"m": [0.1], "n": 0}``
    # loaded as a one-interval day at 100 % completeness, counted as learned,
    # and inflated both the learned-day count and the confidence score. A
    # damaged day must be discarded, not silently reinterpreted.
    raw_count = raw.get("n")
    if not isinstance(raw_count, int) or isinstance(raw_count, bool):
        return None
    # Bounded to keep a corrupt or hostile ``n`` from allocating three huge
    # lists. Twice the nominal day length comfortably covers every real
    # value (92, 96 or 100) with room for a future sub-quarter resolution.
    if not 1 <= raw_count <= 2 * SLOTS_PER_DAY:
        return None
    count = raw_count

    # The stored zone must actually resolve. ``DayRecord.tz`` builds a
    # ``ZoneInfo`` from it on every forecast, so an unresolvable key -- a
    # renamed or hand-edited zone -- raised ``ZoneInfoNotFoundError`` out of
    # ``build_forecast``, failed every coordinator refresh and left all four
    # sensors permanently unavailable with no way back.
    tz_key = raw.get("tz")
    if not isinstance(tz_key, str) or not tz_key:
        tz_key = fallback_tz_key
    else:
        try:
            ZoneInfo(tz_key)
        except (ZoneInfoNotFoundError, ValueError):
            tz_key = fallback_tz_key

    record = DayRecord(day=day, tz_key=tz_key, interval_count=count)
    record.measured = _numeric_list(measured_raw, count)
    record.ev = _numeric_list(raw.get("e"), count)
    # Absent on every document written before this field existed, and on any
    # installation with no usable reading. ``_numeric_list`` already refuses
    # a non-finite or non-numeric entry, so a damaged array degrades to
    # missing samples rather than to plausible-looking numbers.
    record.soc = _numeric_list(raw.get("s"), count)
    # Absent on every document written before beta.9, and on any installation
    # without PV. Read as missing samples rather than as zeros, which is the
    # difference between "the panels produced nothing" and "nobody looked".
    record.pv = _numeric_list(raw.get("p"), count)
    # Absent on every document written before beta.14. Missing samples, never
    # zeros: "the house exported nothing" and "nobody measured" are different
    # facts, and the second must not be able to look like the first in a
    # dataset a later phase will price.
    record.grid_import = _numeric_list(raw.get("gi"), count)
    record.grid_export = _numeric_list(raw.get("gx"), count)
    record.source_tag = _source_tag(raw.get("st"))
    # Absent before the boiler temperature series existed; missing, never 0.
    record.boiler_temp_c = _numeric_list(raw.get("bt"), count)
    # Absent before the planned boiler series existed; the field stays None.
    if isinstance(raw.get("bp"), list):
        record.boiler_planned_kwh = _numeric_list(raw.get("bp"), count)
        planned_at = raw.get("bpa")
        record.boiler_planned_at = planned_at if isinstance(planned_at, str) else None
    record.boiler_components = _boiler_components(raw.get("bc")) or None
    # Absent before the comfort counters existed; None, never 0.
    covered = _non_negative_seconds(raw.get("cc"))
    if covered is not None:
        record.comfort_covered_s = covered
        below = _non_negative_seconds(raw.get("cb")) or 0.0
        record.comfort_below_s = min(below, covered)
    # Absent on every document written before the per-role series existed.
    for role, key in ROLE_KEYS.items():
        if key in raw:
            record.role_kwh[role] = _numeric_list(raw.get(key), count)
    # Absent on every document written before beta.39. **Validated rather than
    # trusted**: it is read back as a divisor and a subtrahend inside a
    # published accounting identity, so a partial or non-numeric entry has to
    # degrade to "no opening valuation" -- which is a defined state with its
    # own published reason -- rather than to a plausible-looking zero.
    record.open_value = _opening_valuation(raw.get("ov"))
    # Absent on every document written before beta.42. **Validated rather than
    # trusted, for the same reason ``ov`` is and one more**: this value is
    # summed into a lifetime total, so a non-numeric entry that degraded to a
    # plausible zero would not merely be wrong, it would be invisible -- a day
    # that reads as sealed-at-nothing is indistinguishable from a day the
    # battery genuinely saved nothing. A malformed entry reads as *unsealed*,
    # which is a defined state that says so.
    record.final_benefit = _final_benefit(raw.get("bf"))
    flags_raw = raw.get("x")
    if isinstance(flags_raw, list):
        record.ev_expected = [bool(flag) for flag in flags_raw[:count]] + [False] * max(
            0, count - len(flags_raw)
        )
    else:
        record.ev_expected = [False] * count
    return record
