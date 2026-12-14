"""The one price-options function of a pricing window.

``resolve_price_options(cfg, starts, tz)`` turns the config and the UTC quarter
starts of a window into :class:`TariffOptions`: the plain options of the config
(VAT, energy tax, compensation, costs, bonuses) and, with a ``supplier_id``,
the per-quarter supplier profile terms. The optimizer wrapper
``ems_runner._tariff_options`` delegates here; other consumers call this
function directly so every path prices a window the same way.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import replace
from datetime import date, datetime, tzinfo
from typing import Any

from homeassistant.util import dt as dt_util

from ..ems.tariffs.from_options import TariffOptions, options_from_config


def resolve_price_options(
    cfg: Any,
    starts: Iterable[datetime] | None = None,
    tz: tzinfo | None = None,
) -> TariffOptions | None:
    """The tariff options of the config (automatic rules when no date is set).

    With no ``supplier_id`` this is the plain option path. With a supplier the
    profile is resolved per quarter of the window (``starts``, UTC quarter
    starts; ``tz`` the local zone): ``profile_terms`` holds one row per distinct
    resolved profile (its margin, feed-in compensation and fees replace the
    default terms for the quarters it covers) and ``unresolved_profile_dates``
    lists the local dates with no profile or with a profile that lacks a
    mandatory component (``missing_component:<kind>``). Those dates are priced
    on the plain
    path, never with another period's profile. Without ``starts`` the window is
    the current instant. The energy tax stays the user's own option and is
    applied once by the shared price builder.
    """
    base = options_from_config(cfg)
    if base is None or not getattr(cfg, "supplier_id", ""):
        return base
    from .registry_notice import profile_terms_excl_vat, resolve_timeline

    if tz is None:
        tz = dt_util.DEFAULT_TIME_ZONE
    window = list(starts) if starts is not None else []
    if not window:
        now = dt_util.now()
        window = [now if now.tzinfo is not None else now.replace(tzinfo=tz)]
    timeline = resolve_timeline(cfg, tz)
    rows: dict[date, tuple[date, float, float, float, float, float]] = {}
    incomplete: set[date] = set()
    unresolved: set[date] = set()
    for start, resolution in zip(window, timeline.resolutions(window), strict=True):
        profile = resolution.profile
        if profile is None or profile.valid_from in incomplete:
            unresolved.add(timeline.local_date(start))
        elif profile.valid_from not in rows:
            terms = profile_terms_excl_vat(profile)
            if (
                terms.missing
                or terms.purchase_margin is None
                or terms.feed_in_compensation is None
            ):
                # A mandatory component is missing: no terms for these
                # quarters (never margin 0), and the date blocks trading.
                incomplete.add(profile.valid_from)
                unresolved.add(timeline.local_date(start))
                continue
            rows[profile.valid_from] = (
                profile.valid_from,
                terms.purchase_margin,
                terms.feed_in_compensation,
                terms.feed_in_fee_per_kwh,
                terms.feed_in_fee_fixed_month_eur,
                terms.feed_in_floor_fraction,
            )
    return replace(
        base,
        profile_terms=tuple(rows[k] for k in sorted(rows)),
        unresolved_profile_dates=tuple(sorted(unresolved)),
    )
