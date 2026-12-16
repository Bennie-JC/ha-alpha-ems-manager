"""Start of the net-metering settlement period (pure, no Home Assistant).

Netting is settled over the supplier's billing year, which starts on 1 January
unless the owner says otherwise. Netting ends for flows on or after local
2027-01-01, whatever the start date.
"""

from __future__ import annotations

from datetime import date

DEFAULT_PERIOD_START: tuple[int, int] = (1, 1)
SOURCE_DEFAULT = "default_calendar_year"
SOURCE_OPTION = "option"
#: First local day on which flows are no longer netted.
NETTING_END: date = date(2027, 1, 1)
#: A non-leap year validates the date, so 29 February is refused.
_VALIDATION_YEAR = 2027


def _whole(raw: object) -> int | None:
    """Return a stored month or day as an int, or ``None`` when unusable."""
    if raw is None or isinstance(raw, bool):
        return None
    if isinstance(raw, float):
        return int(raw) if raw.is_integer() else None
    return raw if isinstance(raw, int) else None


def is_valid_period_start(month: object, day: object) -> bool:
    """Return True when month and day form a real date in a non-leap year."""
    m, d = _whole(month), _whole(day)
    if m is None or d is None:
        return False
    try:
        date(_VALIDATION_YEAR, m, d)
    except ValueError:
        return False
    return True


def resolve_period_start(month: object, day: object) -> tuple[int, int, str]:
    """Return ``(month, day, source)`` of the settlement period start.

    Unset, a partially filled pair or an invalid (stale) pair gives
    1 January with source ``default_calendar_year``.
    """
    if is_valid_period_start(month, day):
        return int(month), int(day), SOURCE_OPTION  # type: ignore[call-overload]
    return (*DEFAULT_PERIOD_START, SOURCE_DEFAULT)
