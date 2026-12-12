"""Endpoints of the opt-in own price source (default off).

Kept under ``ems/prices`` so the top-level no-external-polling guard stays
strict for every integration module.
"""

from __future__ import annotations

NORDPOOL_URL = "https://dataportal-api.nordpoolgroup.com/api/DayAheadPrices"
ENERGYCHARTS_URL = "https://api.energy-charts.info/price"
ENTSOE_URL = "https://web-api.tp.entsoe.eu/api"
