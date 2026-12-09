"""Persistence of the economic evidence record (moved out of the coordinator).

Pure move: the behaviour and the persisted document are unchanged. This module
must never import ``coordinator``.
"""

from __future__ import annotations

import logging
from datetime import date, datetime, tzinfo
from typing import Any

from .const import BATTERY_MAX_SOC_PERCENT
from .economic import (
    build_economic_snapshot,
    fingerprint_settings,
)
from .reserve import fingerprint_battery_config

_LOGGER = logging.getLogger(__name__)


async def async_record_economic_evidence(
    history: Any,
    config: Any,
    *,
    outcome: Any,
    plan: Any,
    now: datetime,
    today: date,
    tz: tzinfo,
    blocked_reason: str | None,
    economic_value: dict[str, Any] | None,
) -> None:
    """Store the plan, and the settings and capability it was computed under.

    **The settings fingerprint is why this exists.** Prices, load, production
    and the reserve are all persisted already, so the arithmetic is
    reproducible -- but a threshold the user changed, or an opt-in they turned
    on, would otherwise make every earlier plan unverifiable.

    Change-triggered by *input* fingerprint, so ninety-six refreshes against
    unchanged inputs store one document. The plan itself differs every
    quarter-hour, which is exactly why it is not what the digest is over.
    """
    if outcome is None or plan is None:
        return

    try:
        await history.async_ensure_days([today])
    except Exception:
        _LOGGER.debug("economic evidence partitions unavailable", exc_info=True)
        return

    load_snapshots = history.snapshots(today)
    pv_snapshot = history.latest_pv_snapshot(today)
    price_snapshot = history.latest_price_snapshot(today)
    reserve_snapshot = history.latest_reserve_snapshot(today)
    snapshot = build_economic_snapshot(
        outcome,
        issued_at=now,
        target_day=today,
        tz_key=str(tz),
        execution_blocked_reason=blocked_reason,
        config_fingerprint=fingerprint_battery_config(
            capacity_kwh=config.battery_capacity_kwh,
            min_soc_percent=config.battery_min_soc_percent,
            max_charge_kw=config.battery_max_charge_kw,
            max_discharge_kw=config.battery_max_discharge_kw,
            round_trip_efficiency_percent=(
                config.battery_round_trip_efficiency_percent
            ),
            max_soc_percent=BATTERY_MAX_SOC_PERCENT,
        ),
        settings_fingerprint=fingerprint_settings(
            minimum_trade_gain_eur=config.minimum_trade_gain_eur,
            grid_charge_margin_eur_per_kwh=config.grid_charge_margin_eur_per_kwh,
            battery_throughput_cost_eur_per_kwh=(
                config.battery_throughput_cost_eur_per_kwh
            ),
            allow_grid_charging=config.allow_grid_charging,
            allow_battery_export=config.allow_battery_export,
            bucket_kwh=outcome.bucket_kwh,
        ),
        price_fingerprint=(
            None if price_snapshot is None else price_snapshot.fingerprint
        ),
        load_fingerprint=(load_snapshots[-1].fingerprint if load_snapshots else None),
        pv_fingerprint=None if pv_snapshot is None else pv_snapshot.fingerprint,
        reserve_fingerprint=(
            None if reserve_snapshot is None else reserve_snapshot.fingerprint
        ),
        # The same derivation the entity publishes (beta.37): passed in rather
        # than recomputed, so a persisted figure and a dashboard figure
        # describing the same solve cannot differ.
        economic_value=economic_value,
    )
    if history.add_economic_snapshot(snapshot):
        # Debounced, like the four evidence layers beside it.
        history.schedule_save()
