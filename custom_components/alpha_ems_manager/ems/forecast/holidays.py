"""Dutch public holidays for the load forecast (pure, no network, no deps)."""

from __future__ import annotations

from datetime import date, timedelta


def easter_sunday(year: int) -> date:
    """Easter Sunday by the anonymous Gregorian algorithm."""
    a = year % 19
    b, c = divmod(year, 100)
    d, e = divmod(b, 4)
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = divmod(c, 4)
    ell = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * ell) // 451
    month, day_ = divmod(h + ell - 7 * m + 114, 31)
    return date(year, month, day_ + 1)


def holiday_name_of(day: date) -> str | None:
    """Return the Dutch public holiday name of ``day``, or ``None``."""
    year = day.year
    easter = easter_sunday(year)
    kings = date(year, 4, 27)
    if kings.weekday() == 6:
        kings = date(year, 4, 26)
    table = {
        date(year, 1, 1): "New Year's Day",
        easter: "Easter Sunday",
        easter + timedelta(days=1): "Easter Monday",
        kings: "King's Day",
        date(year, 5, 5): "Liberation Day",
        easter + timedelta(days=39): "Ascension Day",
        easter + timedelta(days=49): "Whit Sunday",
        easter + timedelta(days=50): "Whit Monday",
        date(year, 12, 25): "Christmas Day",
        date(year, 12, 26): "Boxing Day",
    }
    return table.get(day)


def is_dutch_public_holiday(day: date) -> bool:
    """Return True when ``day`` is a Dutch public holiday."""
    return holiday_name_of(day) is not None
