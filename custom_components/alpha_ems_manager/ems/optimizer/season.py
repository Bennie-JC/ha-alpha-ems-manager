"""Season resolver: ``winter`` or ``summer`` by date and the PV outlook.

Pure: no Home Assistant imports and no owner data. The reference for the PV
outlook is the runtime forecast itself (the best daily total held), so no
installation size or seasonal table is stored here.
"""

from __future__ import annotations

from datetime import date

WINTER = "winter"
SUMMER = "summer"

#: Months in which the PV outlook may turn a summer-half day into winter.
SHOULDER_MONTHS = frozenset({3, 4, 9, 10})
#: Winter by date: 1 October to 31 March.
WINTER_MONTHS = frozenset({10, 11, 12, 1, 2, 3})
#: Next-day PV total below this share of the best daily total counts as winter.
PV_SHARE_THRESHOLD = 0.4


def resolve_season(local_date: date, pv_share: float | None) -> str:
    """Return ``winter`` or ``summer`` for a local date.

    ``pv_share`` is the next-day PV total divided by the best daily total of the
    forecast days held; ``None`` (forecast unavailable) uses the date rule only.
    """
    by_date = WINTER if local_date.month in WINTER_MONTHS else SUMMER
    if (
        pv_share is not None
        and local_date.month in SHOULDER_MONTHS
        and pv_share < PV_SHARE_THRESHOLD
    ):
        return WINTER
    return by_date
