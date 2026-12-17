"""Synthetic stand-in for the Solcast integration, for the dashboard e2e harness.

Copied into the temporary Home Assistant config by ``scripts.dashboard_e2e.seed``
only; it never ships with the integration. It registers the two read-only
actions Alpha EMS calls (``diagnostic`` and ``query_forecast_data``) and answers
them with invented numbers: two sites and a smooth PV curve. No network, no
account, no real installation data.
"""

from __future__ import annotations

import math
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from homeassistant.core import HomeAssistant, ServiceCall, SupportsResponse

DOMAIN = "solcast_solar"
SITES = ("site_a", "site_b")
#: Invented peak power of the aggregate, kW, and the local hours of the curve.
PEAK_KW = 2.4
SUNRISE_H = 8.5
SUNSET_H = 16.5
STEP = timedelta(minutes=30)
#: Entry data key: hours added to the local hour before the curve is read. The
#: seed sets it so "now" sits at a fixed hour of the curve, like the synthetic
#: prices, and the plan does not depend on the wall-clock hour.
HOUR_SHIFT = "hour_shift"


def synthetic_pv_kw(local_hour: float) -> float:
    """Invented aggregate PV power for a local hour of day (a half sine)."""
    if not SUNRISE_H < local_hour < SUNSET_H:
        return 0.0
    phase = (local_hour - SUNRISE_H) / (SUNSET_H - SUNRISE_H)
    return round(PEAK_KW * math.sin(math.pi * phase), 4)


def forecast_rows(
    start: datetime, end: datetime, tz: ZoneInfo, hour_shift: float = 0.0
) -> list[dict]:
    """Half-hour rows from ``start`` (inclusive) to ``end`` (exclusive).

    ``hour_shift`` moves the curve: a row is read at its local hour plus the
    shift (modulo a day).
    """
    rows = []
    at = start
    while at < end:
        local = at.astimezone(tz)
        hour = (local.hour + local.minute / 60 + 0.25 + hour_shift) % 24
        kw = synthetic_pv_kw(hour)
        rows.append(
            {
                "period_start": at,
                "pv_estimate": kw,
                "pv_estimate10": round(kw * 0.6, 4),
                "pv_estimate90": round(kw * 1.2, 4),
            }
        )
        at += STEP
    return rows


def diagnostic_response() -> dict:
    """The diagnostic payload, nested in ``data`` like the real action."""
    return {
        "data": {
            "version": "e2e-stub",
            "sites": [
                {"resource_id": site, "name": site, "capacity": 3.0} for site in SITES
            ],
            "configuration": {"key_estimate": "pv_estimate", "excluded_sites": []},
            "dampening": {"enabled": False},
        }
    }


async def async_setup_entry(hass: HomeAssistant, entry) -> bool:
    tz = ZoneInfo(hass.config.time_zone)
    hour_shift = float((entry.data or {}).get(HOUR_SHIFT, 0.0))

    async def diagnostic(call: ServiceCall) -> dict:
        return diagnostic_response()

    async def query(call: ServiceCall) -> dict:
        start = datetime.fromisoformat(str(call.data["start_date_time"]))
        end = datetime.fromisoformat(str(call.data["end_date_time"]))
        return {"data": forecast_rows(start, end, tz, hour_shift)}

    hass.services.async_register(
        DOMAIN, "diagnostic", diagnostic, supports_response=SupportsResponse.ONLY
    )
    hass.services.async_register(
        DOMAIN, "query_forecast_data", query, supports_response=SupportsResponse.ONLY
    )
    return True


async def async_unload_entry(hass: HomeAssistant, entry) -> bool:
    for service in ("diagnostic", "query_forecast_data"):
        hass.services.async_remove(DOMAIN, service)
    return True
