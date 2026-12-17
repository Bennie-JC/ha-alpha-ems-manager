"""Per-quarter supplier profile resolution (pure Python, no I/O, no clock).

``ProfileTimeline`` maps each quarter start (UTC) to the profile and the
confirmation state valid on that quarter's local calendar date. Resolution goes
by ``valid_from``/``valid_to``; a date without a profile gives
``Resolution.profile is None``, never a fallback to another year.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, datetime, tzinfo

from .registry import Registry
from .terms import Resolution, UserTerms, resolve

_NO_SUPPLIER = Resolution(None, False, ("no supplier selected",))


@dataclass(frozen=True, slots=True)
class ProfileTimeline:
    """Resolve the supplier profile per quarter in the local time zone."""

    registry: Registry | None
    user_terms: UserTerms
    supplier_id: str
    contract_id: str
    tz: tzinfo

    @classmethod
    def build(
        cls,
        registry: Registry | None,
        user_terms: UserTerms,
        supplier_id: str,
        contract_id: str,
        tz: tzinfo,
    ) -> ProfileTimeline:
        return cls(registry, user_terms, supplier_id, contract_id, tz)

    @classmethod
    def empty(cls, tz: tzinfo) -> ProfileTimeline:
        """A timeline that resolves every quarter to no profile."""
        return cls(None, UserTerms(), "", "", tz)

    def local_date(self, start_utc: datetime) -> date:
        if start_utc.tzinfo is None:
            raise ValueError("quarter start must be timezone-aware")
        return start_utc.astimezone(self.tz).date()

    def _resolve_date(self, local_date: date) -> Resolution:
        if self.registry is None or not self.supplier_id or not self.contract_id:
            return _NO_SUPPLIER
        return resolve(
            self.registry,
            self.user_terms,
            self.supplier_id,
            self.contract_id,
            local_date,
        )

    def at_local_date(self, local_date: date) -> Resolution:
        """Resolve the profile valid on a local calendar date."""
        return self._resolve_date(local_date)

    def at(self, start_utc: datetime) -> Resolution:
        return self._resolve_date(self.local_date(start_utc))

    def resolutions(self, starts: Iterable[datetime]) -> list[Resolution]:
        """One ``Resolution`` per quarter start, resolved once per local date."""
        cache: dict[date, Resolution] = {}
        out: list[Resolution] = []
        for start in starts:
            day = self.local_date(start)
            if day not in cache:
                cache[day] = self._resolve_date(day)
            out.append(cache[day])
        return out
