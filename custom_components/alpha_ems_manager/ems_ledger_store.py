"""Separate persistent store for the weekly shadow ledger.

The ledger keeps, per plan source (``dp``, ``lp``, ``baseline``) and ISO week,
the totals of the committed shadow steps (``ems.insight.ledger.WeekTotals``) for
the newest 30 weeks. It has its own ``.storage`` file, key and version, apart
from the EMS learned-state store.

Each source remembers ``last_slot_start``, the newest slot already counted: a
sample at or before it is dropped, so a restart or a repeated sample never
counts a slot twice. A stored payload with an unknown version or a corrupt body
is discarded with a warning and the ledger starts empty.
"""

from __future__ import annotations

import logging
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .const import (
    LEDGER_KEEP_WEEKS,
    LEDGER_STORAGE_KEY,
    LEDGER_STORAGE_VERSION,
    LEDGER_STORE_SAVE_DELAY,
)
from .ems.insight.ledger import (
    LedgerSample,
    WeekKey,
    WeekTotals,
    add_totals,
    aggregate_weeks,
)
from .ems.tariffs.netting_cap import settlement_year_key, split_export
from .ems.tariffs.netting_period import DEFAULT_PERIOD_START, NETTING_END

_LOGGER = logging.getLogger(__name__)

#: The plan sources the ledger knows; anything else in a payload is ignored.
SOURCES = ("dp", "lp", "baseline")
_FIELDS = ("net_eur", "import_kwh", "export_kwh", "charge_kwh", "discharge_kwh")
#: The source whose slots feed the year-to-date counters. Every plan source is a
#: separate hypothetical of the same slot, so counting all of them would triple
#: the volumes; the baseline is the one source present in every slot.
NETTING_COUNTER_SOURCE = "baseline"


@dataclass(frozen=True)
class NettingYtd:
    """Calendar-year import and export volumes behind the net-metering cap.

    ``year`` is the local calendar year the volumes belong to (``None`` before
    the first slot). ``partial_year`` is True while the counters may miss part
    of the year (an older document without counters, or a ledger started
    mid-year): the cap is then optimistic only for the missing months.
    """

    year: int | None = None
    import_kwh: float = 0.0
    export_kwh: float = 0.0
    partial_year: bool = True


class LedgerStore:
    """Hold, load, save and remove the weekly ledger of one config entry."""

    def __init__(self, hass: HomeAssistant, entry_id: str) -> None:
        self._store: Store[dict[str, Any]] = Store(
            hass, LEDGER_STORAGE_VERSION, LEDGER_STORAGE_KEY.format(entry_id=entry_id)
        )
        self._weeks: dict[str, dict[WeekKey, WeekTotals]] = {}
        self._last_slot: dict[str, datetime] = {}
        self._ytd = NettingYtd()
        #: Settlement period start (month, day); set from the options at setup.
        #: The default 1 January keeps the calendar-year counters.
        self.period_start: tuple[int, int] = DEFAULT_PERIOD_START

    @property
    def weeks(self) -> dict[str, dict[WeekKey, WeekTotals]]:
        """A copy of the totals per source and week (the totals are frozen)."""
        return {source: dict(weeks) for source, weeks in self._weeks.items()}

    @property
    def netting_ytd(self) -> NettingYtd:
        """The year-to-date import/export counters (frozen)."""
        return self._ytd

    def summary(self) -> dict[str, Any]:
        """The ledger summary: the net-metering counters and their flag."""
        ytd = self._ytd
        return {
            "netting_ytd": {
                "year": ytd.year,
                "import_kwh": round(ytd.import_kwh, 4),
                "export_kwh": round(ytd.export_kwh, 4),
                "partial_year": ytd.partial_year,
            }
        }

    @property
    def last_slot_start(self) -> dict[str, datetime]:
        """The newest slot already counted, per source."""
        return dict(self._last_slot)

    async def async_load(self) -> None:
        """Load the stored ledger; absent, corrupt or unknown data gives empty."""
        self._weeks, self._last_slot = {}, {}
        self._ytd = NettingYtd()
        try:
            raw = await self._store.async_load()
            if raw is None:
                return
            self._weeks, self._last_slot = _decode(raw)
            self._ytd = _decode_ytd(raw.get("netting_ytd"))
        except Exception as err:
            self._weeks, self._last_slot = {}, {}
            self._ytd = NettingYtd()
            _LOGGER.warning(
                "Weekly ledger store could not be read (%s: %s); starting empty",
                type(err).__name__,
                err,
            )

    def merge(self, samples: Iterable[LedgerSample]) -> int:
        """Add the samples newer than each source's last slot; return the count.

        New ``WeekTotals`` objects are built through ``add_totals``; totals held
        before the call are never mutated. Weeks beyond the newest 30 per source
        are dropped afterwards.
        """
        fresh = [
            s
            for s in samples
            if s.source not in self._last_slot
            or s.slot_start > self._last_slot[s.source]
        ]
        if not fresh:
            return 0
        fresh, ytd = self._cap_netting(fresh)
        added = aggregate_weeks(fresh, keep_weeks=10_000)
        weeks = {source: dict(known) for source, known in self._weeks.items()}
        last = dict(self._last_slot)
        for source, new_weeks in added.items():
            target = weeks.setdefault(source, {})
            for key, totals in new_weeks.items():
                old = target.get(key)
                target[key] = totals if old is None else add_totals(old, totals)
            newest = max(s.slot_start for s in fresh if s.source == source)
            last[source] = max(newest, last.get(source, newest))
            for key in sorted(target)[:-LEDGER_KEEP_WEEKS]:
                del target[key]
        self._weeks, self._last_slot = weeks, last
        self._ytd = ytd
        return len(fresh)

    def _cap_netting(
        self, fresh: list[LedgerSample]
    ) -> tuple[list[LedgerSample], NettingYtd]:
        """Cap the net-metered exports of the slots and advance the counters.

        Slots run oldest first. A slot on or after local 2027-01-01 is neither
        capped nor counted. A slot of a later settlement year (see
        :func:`settlement_year_key`) first resets the
        counters (and clears ``partial_year``); a slot of an earlier year than
        the counters is left uncapped and uncounted. Within a slot every sample
        is capped against the volumes *before* the slot, then the counter
        source adds its own import and export. A netted sample without a
        feed-in or export price stays as priced.
        """
        ytd = self._ytd
        tz = dt_util.DEFAULT_TIME_ZONE
        by_slot: dict[datetime, list[LedgerSample]] = defaultdict(list)
        for sample in fresh:
            by_slot[sample.slot_start].append(sample)
        out: list[LedgerSample] = []
        for slot in sorted(by_slot):
            if slot.astimezone(tz).date() >= NETTING_END:
                # Netting ends on 2027-01-01: not capped, not counted.
                out.extend(by_slot[slot])
                continue
            year = settlement_year_key(slot, tz, self.period_start)
            if ytd.year is None:
                ytd = replace(ytd, year=year)
            elif year > ytd.year:
                ytd = NettingYtd(year=year, partial_year=False)
            current = year == ytd.year
            for sample in by_slot[slot]:
                if (
                    current
                    and sample.netting
                    and sample.export_kwh > 0
                    and sample.export_price_eur_kwh is not None
                    and sample.feed_in_price_eur_kwh is not None
                ):
                    _, rest = split_export(
                        ytd.import_kwh, ytd.export_kwh, sample.export_kwh
                    )
                    sample = replace(
                        sample,
                        net_eur=sample.net_eur
                        + rest
                        * (sample.feed_in_price_eur_kwh - sample.export_price_eur_kwh),
                    )
                out.append(sample)
            if current:
                counted = [
                    s for s in by_slot[slot] if s.source == NETTING_COUNTER_SOURCE
                ]
                ytd = replace(
                    ytd,
                    import_kwh=ytd.import_kwh + sum(s.import_kwh for s in counted),
                    export_kwh=ytd.export_kwh + sum(s.export_kwh for s in counted),
                )
        return out, ytd

    def schedule_save(self) -> None:
        """Schedule a delayed save of the current ledger."""
        self._store.async_delay_save(self._data_to_save, LEDGER_STORE_SAVE_DELAY)

    async def async_flush(self) -> None:
        """Write the ledger now (used on unload); skipped when it is empty."""
        if self._weeks:
            await self._store.async_save(self._data_to_save())

    async def async_remove(self) -> None:
        """Delete the stored file and forget the held ledger."""
        self._weeks, self._last_slot = {}, {}
        self._ytd = NettingYtd()
        await self._store.async_remove()

    def diagnostics(self) -> dict[str, list[dict[str, Any]]]:
        """The compact diagnostics block: last 30 weeks per source, no ids."""
        return {
            source: [
                {
                    "iso_year": key[0],
                    "iso_week": key[1],
                    "net_eur": round(totals.net_eur, 4),
                    "steps": totals.steps,
                }
                for key, totals in sorted(weeks.items())[-LEDGER_KEEP_WEEKS:]
            ]
            for source, weeks in sorted(self._weeks.items())
        }

    def _data_to_save(self) -> dict[str, Any]:
        return {
            "version": LEDGER_STORAGE_VERSION,
            "last_slot_start": {s: t.isoformat() for s, t in self._last_slot.items()},
            "netting_ytd": {
                "year": self._ytd.year,
                "import_kwh": self._ytd.import_kwh,
                "export_kwh": self._ytd.export_kwh,
                "partial_year": self._ytd.partial_year,
            },
            "weeks": {
                source: [
                    [key[0], key[1], *(getattr(t, f) for f in _FIELDS), t.steps]
                    for key, t in sorted(weeks.items())
                ]
                for source, weeks in self._weeks.items()
            },
        }


def _decode(
    raw: Any,
) -> tuple[dict[str, dict[WeekKey, WeekTotals]], dict[str, datetime]]:
    if not isinstance(raw, dict) or raw.get("version") != LEDGER_STORAGE_VERSION:
        raise ValueError(f"unknown ledger payload version {_version(raw)!r}")
    weeks: dict[str, dict[WeekKey, WeekTotals]] = {}
    for source, rows in raw["weeks"].items():
        if source not in SOURCES:
            continue
        decoded: dict[WeekKey, WeekTotals] = {}
        for year, week, *values, steps in rows:
            if len(values) != len(_FIELDS):
                raise ValueError("ledger row has the wrong width")
            decoded[(int(year), int(week))] = WeekTotals(
                *(float(v) for v in values), steps=int(steps)
            )
        weeks[source] = decoded
    last: dict[str, datetime] = {}
    for source, text in raw["last_slot_start"].items():
        if source in SOURCES:
            stamp = datetime.fromisoformat(text)
            if stamp.tzinfo is None:
                raise ValueError("ledger slot has no timezone")
            last[source] = stamp
    return weeks, last


def _decode_ytd(raw: Any) -> NettingYtd:
    """Decode the counters; a missing or unusable block is a partial year."""
    if not isinstance(raw, dict):
        return NettingYtd()
    try:
        year = raw.get("year")
        return NettingYtd(
            year=None if year is None else int(year),
            import_kwh=max(0.0, float(raw["import_kwh"])),
            export_kwh=max(0.0, float(raw["export_kwh"])),
            partial_year=bool(raw.get("partial_year", True)),
        )
    except (KeyError, TypeError, ValueError):
        return NettingYtd()


def _version(raw: Any) -> Any:
    return raw.get("version") if isinstance(raw, dict) else None
