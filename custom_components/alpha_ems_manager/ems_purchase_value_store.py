"""Persistent battery purchase-value inventory (sunk cost, display only).

One ``.storage`` document per entry holding the average-cost inventory of
``ems/insight/charge_cost_inventory`` plus the last quarter fed and the SoC
(kWh) measured at that moment. It survives HA restarts and integration updates.
Nothing here steers the inverter, the reserve or the plan.

After a restart the restored stock is only trusted when the measured SoC is
within ``PURCHASE_VALUE_SOC_TOLERANCE_FRACTION`` of the capacity of the stored
one; otherwise the inventory becomes unknown with reason ``soc_mismatch``,
never 0.

A document that cannot be read, or that carries a newer major version than this
code knows, loads empty and read-only: nothing is written and the file on disk
stays untouched.
"""

from __future__ import annotations

import logging
import math
from dataclasses import asdict
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store

from .const import (
    PURCHASE_VALUE_SAVE_DELAY,
    PURCHASE_VALUE_SOC_TOLERANCE_FRACTION,
    PURCHASE_VALUE_STORAGE_KEY,
    PURCHASE_VALUE_STORAGE_VERSION,
)
from .ems.insight.battery_inventory_buckets import BucketState
from .ems.insight.charge_cost_inventory import (
    InventoryState,
    apply_quarter,
    average_price_eur_kwh,
    cost_per_available_kwh,
    total_value_eur,
)

_LOGGER = logging.getLogger(__name__)

REASON_SOC_MISMATCH = "soc_mismatch"
REASON_NOT_AVAILABLE = "not_available"
#: Missed export value of a document migrated from the single-bucket version:
#: the history of the PV share is not known.
REASON_MIGRATED = "migrated_single_bucket"


def _migrate_v1(old: dict[str, Any]) -> dict[str, Any]:
    """Single-bucket data (v1) -> grid bucket, empty PV bucket, unknown export."""
    new: dict[str, Any] = {
        "grid": {
            "kwh_dc": old["kwh_dc"],
            "value_eur": old["value_eur"],
            "unknown_reason": old.get("unknown_reason"),
            "shortfall_kwh": old.get("shortfall_kwh", 0.0),
        },
        "pv": {"kwh_dc": 0.0},
        "missed_export_eur": None,
        "missed_export_unknown_reason": REASON_MIGRATED,
    }
    for key in ("last_quarter", "soc_kwh"):
        if key in old:
            new[key] = old[key]
    return new


class _PurchaseValueBackend(Store[dict[str, Any]]):
    """Store whose migration hook keeps older data and refuses a newer version."""

    async def _async_migrate_func(
        self,
        old_major_version: int,
        old_minor_version: int,
        old_data: dict[str, Any],
    ) -> dict[str, Any]:
        if old_major_version > PURCHASE_VALUE_STORAGE_VERSION:
            raise ValueError(
                f"purchase value store version {old_major_version} is newer"
            )
        if old_major_version < 2:
            return _migrate_v1(old_data)
        return old_data


def _num(value: Any) -> float:
    number = float(value)
    if not math.isfinite(number):
        raise ValueError("not finite")
    return number


class PurchaseValueStore:
    """The battery purchase-value inventory of one config entry."""

    def __init__(self, hass: HomeAssistant, entry_id: str) -> None:
        self._store = _PurchaseValueBackend(
            hass,
            PURCHASE_VALUE_STORAGE_VERSION,
            PURCHASE_VALUE_STORAGE_KEY.format(entry_id=entry_id),
            atomic_writes=True,
        )
        self._state = InventoryState()
        self._pv_kwh_dc = 0.0
        self._missed_export_eur: float | None = 0.0
        self._missed_reason: str | None = None
        self._last_quarter: str | None = None
        self._soc_kwh: float | None = None
        self._restored = False
        self._verified = True
        self._dirty = False
        self._read_only = False

    @property
    def state(self) -> InventoryState:
        """The grid bucket (the cost inventory the display figures use)."""
        return self._state

    @property
    def buckets(self) -> BucketState:
        """Grid bucket, PV bucket and missed export value as one state."""
        return BucketState(
            grid=self._state,
            pv_kwh_dc=self._pv_kwh_dc,
            missed_export_eur=self._missed_export_eur or 0.0,
            missed_export_unknown_reason=self._missed_reason,
            unknown_reason=self._state.unknown_reason,
            shortfall_kwh=self._state.shortfall_kwh,
        )

    @property
    def last_quarter(self) -> str | None:
        """ISO start of the newest quarter fed, or None."""
        return self._last_quarter

    @property
    def read_only(self) -> bool:
        """Whether the stored document could not be read and is protected."""
        return self._read_only

    @property
    def verified(self) -> bool:
        """False while a restored stock still awaits the SoC comparison."""
        return self._verified

    async def async_load(self) -> None:
        """Load the document; an unreadable or newer one leaves the store read-only."""
        self._state = InventoryState()
        self._pv_kwh_dc = 0.0
        self._missed_export_eur = 0.0
        self._missed_reason = None
        self._last_quarter = None
        self._soc_kwh = None
        self._restored = False
        self._verified = True
        self._dirty = False
        self._read_only = False
        try:
            raw = await self._store.async_load()
            if raw is None:
                return
            grid = raw["grid"]
            reason = grid.get("unknown_reason")
            if reason is not None and not isinstance(reason, str):
                raise ValueError("malformed reason")
            last = raw.get("last_quarter")
            if last is not None and not isinstance(last, str):
                raise ValueError("malformed quarter")
            soc = raw.get("soc_kwh")
            state = InventoryState(
                kwh_dc=_num(grid["kwh_dc"]),
                value_eur=_num(grid["value_eur"]),
                unknown_reason=reason,
                shortfall_kwh=_num(grid.get("shortfall_kwh", 0.0)),
            )
            pv_kwh = _num(raw["pv"]["kwh_dc"])
            if pv_kwh < 0:
                raise ValueError("negative pv kwh")
            missed_reason = raw.get("missed_export_unknown_reason")
            if missed_reason is not None and not isinstance(missed_reason, str):
                raise ValueError("malformed missed export reason")
            missed_raw = raw.get("missed_export_eur")
            if missed_raw is None:
                if missed_reason is None:
                    raise ValueError("missed export value without a reason")
                missed = None
            else:
                missed = _num(missed_raw)
            soc_kwh = None if soc is None else _num(soc)
        except Exception as err:
            self._read_only = True
            _LOGGER.warning(
                "Purchase value store could not be read (%s: %s); starting empty "
                "and leaving the stored file untouched",
                type(err).__name__,
                err,
            )
            return
        self._state = state
        self._pv_kwh_dc = pv_kwh
        self._missed_export_eur = missed
        self._missed_reason = missed_reason
        self._last_quarter = last
        self._soc_kwh = soc_kwh
        self._restored = True
        # Without a stored SoC there is nothing to compare; trust the stock.
        self._verified = soc_kwh is None or state.is_unknown

    def verify_soc(
        self, measured_kwh: float | None, capacity_kwh: float | None
    ) -> bool:
        """Compare the restored SoC with the measured one (once after a restart).

        Returns True when verification is settled. With no measurement yet it
        stays pending and returns False.
        """
        if self._verified:
            return True
        try:
            measured = _num(measured_kwh)
            capacity = _num(capacity_kwh)
        except (TypeError, ValueError):
            return False
        if capacity <= 0:
            return False
        stored = self._soc_kwh if self._soc_kwh is not None else measured
        if abs(stored - measured) > PURCHASE_VALUE_SOC_TOLERANCE_FRACTION * capacity:
            self._state = InventoryState(
                kwh_dc=self._state.kwh_dc,
                value_eur=self._state.value_eur,
                unknown_reason=REASON_SOC_MISMATCH,
                shortfall_kwh=self._state.shortfall_kwh,
            )
            self._mark_dirty()
        self._verified = True
        return True

    def feed_quarter(
        self,
        quarter_start: str,
        charge_dc_kwh: float | None,
        discharge_dc_kwh: float | None,
        import_price: float | None,
        export_price: float | None,
        grid_share: float | None,
        soc_kwh: float | None,
    ) -> bool:
        """Book one closed quarter once; a quarter already fed is ignored."""
        if self._last_quarter is not None and quarter_start <= self._last_quarter:
            return False
        self._state = apply_quarter(
            self._state,
            charge_dc_kwh,
            discharge_dc_kwh,
            import_price,
            export_price,
            grid_share,
        )
        self._last_quarter = quarter_start
        if soc_kwh is not None:
            self._soc_kwh = soc_kwh
        self._mark_dirty()
        return True

    def mark_unknown(self, quarter_start: str, reason: str) -> None:
        """Make the stock unknown (a quarter that cannot be booked)."""
        if self._state.unknown_reason is None:
            self._state = InventoryState(
                kwh_dc=self._state.kwh_dc,
                value_eur=self._state.value_eur,
                unknown_reason=reason,
                shortfall_kwh=self._state.shortfall_kwh,
            )
        self._last_quarter = quarter_start
        self._mark_dirty()

    def view(
        self,
        round_trip_efficiency_percent: float | None,
        wear_eur_per_dc_kwh: float | None,
    ) -> dict[str, Any]:
        """Display figures; a figure that is unknown is None with a reason."""
        state = self._state
        average = average_price_eur_kwh(state)
        cost = cost_per_available_kwh(
            state, round_trip_efficiency_percent, wear_eur_per_dc_kwh
        )
        reason = state.unknown_reason or average.reason or cost.reason
        return {
            "average_price_eur_kwh": average.value,
            "total_value_eur": total_value_eur(state),
            "cost_per_available_kwh_eur": cost.value,
            "kwh": None if state.is_unknown else state.kwh_dc,
            "reason": reason,
        }

    def _mark_dirty(self) -> None:
        self._dirty = True
        self.schedule_save()

    def schedule_save(self) -> None:
        """Schedule a delayed save when something changed."""
        if self._dirty and not self._read_only:
            self._store.async_delay_save(self._data, PURCHASE_VALUE_SAVE_DELAY)

    def _data(self) -> dict[str, Any]:
        return {
            "grid": asdict(self._state),
            "pv": {"kwh_dc": self._pv_kwh_dc},
            "missed_export_eur": self._missed_export_eur,
            "missed_export_unknown_reason": self._missed_reason,
            "last_quarter": self._last_quarter,
            "soc_kwh": self._soc_kwh,
        }

    async def async_flush(self) -> None:
        """Write the pending inventory immediately (stop and unload)."""
        if self._dirty and not self._read_only:
            await self._store.async_save(self._data())
            self._dirty = False

    async def async_remove(self) -> None:
        """Delete the stored document of this entry."""
        self._state = InventoryState()
        self._pv_kwh_dc = 0.0
        self._missed_export_eur = 0.0
        self._missed_reason = None
        self._last_quarter = None
        self._soc_kwh = None
        self._dirty = False
        await self._store.async_remove()


def purchase_value_view(coordinator: Any) -> dict[str, Any]:
    """The display view of the coordinator's inventory; never raises.

    ``kwh`` and the figures are None with a ``reason`` whenever unknown.
    """
    empty: dict[str, Any] = {
        "average_price_eur_kwh": None,
        "total_value_eur": None,
        "cost_per_available_kwh_eur": None,
        "kwh": None,
        "reason": REASON_NOT_AVAILABLE,
    }
    store = getattr(coordinator, "purchase_value_store", None)
    if store is None:
        return empty
    try:
        from .ems_bridge import (
            WEAR_APPLY_RAISE,
            resolve_coordinator_efficiency,
            resolved_wear_dc,
        )

        efficiency = resolve_coordinator_efficiency(coordinator).value_pct
        wear = resolved_wear_dc(
            coordinator, apply_raise=WEAR_APPLY_RAISE
        ).eur_per_dc_kwh
        return store.view(efficiency, wear)
    except Exception:
        _LOGGER.debug("Purchase value view failed", exc_info=True)
        return empty
