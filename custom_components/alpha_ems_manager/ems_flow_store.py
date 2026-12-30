"""Separate persistent store for the realized-flow accumulator.

``NetReturnAccumulator`` (``ems_runner.py``) integrates the metered flows behind
the net-return, throughput and cycles sensors. Without this store a restart
empties it and the TOTAL-class sensors restart at zero with an unchanged
``last_reset``. The document has its own ``.storage`` file, key and version.

The document may also carry an optional passive ``daily`` section (the S2 daily
aggregate: per-day rows, week aggregates and a ``sealed`` cursor, never pruned).
Nothing in the integration fills it yet, so the saved document is unchanged
until a later issue wires it in; it adds no save of its own.

The storage key and version live here, not in ``const.py``. A missing, corrupt
or unknown-version document is discarded and the accumulator starts empty.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Mapping
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store

from .storage_layout import _round_floats

_LOGGER = logging.getLogger(__name__)

NET_RETURN_STORAGE_KEY = "alpha_ems_manager.net_return.{entry_id}"
NET_RETURN_STORAGE_VERSION = 1
#: Seconds a save is delayed so one refresh cycle never writes twice.
NET_RETURN_SAVE_DELAY = 60

#: Counters that advance on every refresh even when no flow, price or sealed
#: day changed (the last sample time, the minutes without a price and their
#: per-cause split). They alone never schedule a save; they are written along
#: with the next durable change and on unload.
_VOLATILE = ("last_at", "incomplete_minutes", "incomplete_reasons")
_VOLATILE_LEDGER = ("incomplete_days", "since")


class NetReturnStore:
    """Load, save and remove the accumulator document of one config entry."""

    def __init__(self, hass: HomeAssistant, entry_id: str) -> None:
        self._store: Store[dict[str, Any]] = Store(
            hass,
            NET_RETURN_STORAGE_VERSION,
            NET_RETURN_STORAGE_KEY.format(entry_id=entry_id),
        )
        self._document: dict[str, Any] | None = None
        self._loaded: dict[str, Any] | None = None
        self._daily: dict[str, Any] = {}
        #: JSON of the payload last handed to the storage layer; ``None`` until
        #: the first save is scheduled, so the first document always goes out.
        self._scheduled: str | None = None

    @property
    def loaded(self) -> dict[str, Any] | None:
        """The document read at load time; ``None`` when absent or unusable."""
        return self._loaded

    async def async_load(self) -> None:
        """Read the stored document; absent, corrupt or newer data gives None."""
        self._loaded = None
        try:
            raw = await self._store.async_load()
        except Exception as err:
            _LOGGER.warning(
                "Net-return store could not be read (%s: %s); starting empty",
                type(err).__name__,
                err,
            )
            return
        if raw is None:
            return
        if not isinstance(raw, dict) or raw.get("version") != (
            NET_RETURN_STORAGE_VERSION
        ):
            _LOGGER.warning("Net-return store has an unknown version; starting empty")
            return
        self._loaded = raw
        self._daily = self._read_daily(raw.get("daily"))

    @staticmethod
    def _read_daily(raw: Any) -> dict[str, Any]:
        """Keep the well-formed parts of a stored ``daily`` section."""
        if not isinstance(raw, Mapping):
            return {}
        days = raw.get("days")
        weeks = raw.get("weeks")
        sealed = raw.get("sealed")
        through = sealed.get("through") if isinstance(sealed, Mapping) else None
        bf = sealed.get("bf") if isinstance(sealed, Mapping) else None
        # Keys this version does not know are kept, so a stored version-1
        # document is written back as it was loaded.
        daily: dict[str, Any] = {
            str(k): v for k, v in raw.items() if k not in ("days", "weeks", "sealed")
        }
        if isinstance(days, Mapping):
            daily["days"] = {
                str(k): dict(v) for k, v in days.items() if isinstance(v, Mapping)
            }
        if isinstance(weeks, Mapping):
            daily["weeks"] = dict(weeks)
        if isinstance(through, str) or isinstance(bf, Mapping):
            daily["sealed"] = {
                "through": through if isinstance(through, str) else None,
                "bf": {
                    str(k): dict(v)
                    for k, v in (bf or {}).items()
                    if isinstance(v, Mapping)
                },
            }
        return daily

    @property
    def daily(self) -> dict[str, Any]:
        """A copy of the daily aggregate section (empty when unused)."""
        return json.loads(json.dumps(self._daily))

    @property
    def sealed_through(self) -> str | None:
        """Newest sealed day (ISO); only ever moves forward."""
        return (self._daily.get("sealed") or {}).get("through")

    def seal_daily_day(self, day: str, row: Mapping[str, Any]) -> bool:
        """Store ``row`` for ``day`` and advance the cursor; refuse old days.

        A day at or below ``sealed_through`` is refused (returns ``False``,
        nothing changes). The ``bf`` of the row is also copied under
        ``sealed.bf`` so it survives when the row itself is replaced. Rows are
        never pruned. Memory only: nothing is scheduled for saving.
        """
        through = self.sealed_through
        if through is not None and day <= through:
            return False
        daily = self._daily
        daily.setdefault("days", {})[day] = _round_floats(dict(row))
        sealed = daily.setdefault("sealed", {"through": None, "bf": {}})
        if isinstance(row.get("bf"), Mapping):
            sealed["bf"][day] = _round_floats(dict(row["bf"]))
        sealed["through"] = day
        return True

    def set_weeks(self, weeks: Mapping[str, Any]) -> None:
        """Replace the week aggregates (``convert_ledger`` output)."""
        self._daily["weeks"] = _round_floats(dict(weeks))

    def schedule_save(self, document: dict[str, Any]) -> None:
        """Remember ``document``; schedule a delayed save only when it changed.

        The persisted content (document plus the daily section, without the
        counters in ``_VOLATILE``) is compared with what was last scheduled, so
        a refresh that changed nothing durable never touches storage. The
        newest document is still written in full by ``async_flush`` on unload.
        """
        self._document = document
        payload = self._fingerprint()
        if payload == self._scheduled:
            return
        self._scheduled = payload
        self._store.async_delay_save(self._data_to_save, NET_RETURN_SAVE_DELAY)

    async def async_flush(self) -> None:
        """Write the newest document now (used on unload); skipped when none."""
        if self._document is not None:
            await self._store.async_save(self._data_to_save())

    async def async_remove(self) -> None:
        """Delete the stored file and forget the held document."""
        self._document = None
        self._loaded = None
        self._scheduled = None
        await self._store.async_remove()

    def _fingerprint(self) -> str:
        """JSON of the durable content: the payload without the volatile counters."""
        data = self._data_to_save()
        for key in _VOLATILE:
            data.pop(key, None)
        ledger = data.get("trade_ledger")
        if isinstance(ledger, dict):
            data["trade_ledger"] = {
                k: v for k, v in ledger.items() if k not in _VOLATILE_LEDGER
            }
        return json.dumps(data, sort_keys=True, default=str)

    def _data_to_save(self) -> dict[str, Any]:
        data = dict(self._document or {})
        if self._daily:
            data["daily"] = self._daily
        return data
