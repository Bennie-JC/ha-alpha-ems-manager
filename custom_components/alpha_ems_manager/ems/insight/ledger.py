"""Pure weekly ledger: per plan source, ISO weeks, a bounded history.

Aggregates per-step results (``net_eur`` already includes wear, so wear is
never subtracted again) per plan source (``dp``, ``lp``, ``baseline``) into
ISO weeks. Weeks are UTC weeks, independent of the host timezone; they may
differ from the owner's local week.

Samples are NOT de-duplicated here: the caller (P-111) does that.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, fields
from datetime import UTC, datetime

WeekKey = tuple[int, int]

MIN_KEEP_WEEKS = 26


@dataclass(frozen=True)
class LedgerSample:
    """One step result of one plan source.

    The ``measured_*`` fields are optional measured counterparts of the planned
    flows (kWh, ``None`` when unknown). They live on this transient sample only:
    ``WeekTotals`` and the stored row format do not carry them. A measured field
    added to ``WeekTotals`` later needs a ``_decode`` that accepts both widths.
    """

    source: str
    slot_start: datetime
    net_eur: float
    import_kwh: float
    export_kwh: float
    charge_kwh: float
    discharge_kwh: float
    measured_import_kwh: float | None = None
    measured_export_kwh: float | None = None
    measured_charge_kwh: float | None = None
    measured_discharge_kwh: float | None = None
    measured_pv_kwh: float | None = None
    #: Net-metering pricing context, transient like the ``measured_*`` fields.
    #: ``netting`` marks a quarter priced under net metering, where
    #: ``export_price_eur_kwh`` equals the import price; ``feed_in_price_eur_kwh``
    #: is what an export beyond the year's imports earns. The ledger store caps
    #: such a sample (``split_export``) when it finalises the slot.
    netting: bool = False
    export_price_eur_kwh: float | None = None
    feed_in_price_eur_kwh: float | None = None


@dataclass(frozen=True)
class WeekTotals:
    """Sums of the sample fields over one source and week."""

    net_eur: float = 0.0
    import_kwh: float = 0.0
    export_kwh: float = 0.0
    charge_kwh: float = 0.0
    discharge_kwh: float = 0.0
    steps: int = 0


_SUM_FIELDS = tuple(f.name for f in fields(WeekTotals))


def add_totals(a: WeekTotals, b: WeekTotals) -> WeekTotals:
    """Return the field-wise sum of two totals as a new object."""
    return WeekTotals(**{n: getattr(a, n) + getattr(b, n) for n in _SUM_FIELDS})


def week_key(ts: datetime) -> WeekKey:
    """Return (ISO year, ISO week) of the UTC instant of ``ts``."""
    if ts.tzinfo is None or ts.utcoffset() is None:
        raise ValueError("week_key needs a timezone-aware datetime")
    iso = ts.astimezone(UTC).isocalendar()
    return (iso[0], iso[1])


def _order(s: LedgerSample) -> tuple:
    # Never add a ``measured_*`` value here: a None against a float in a sort
    # key raises TypeError.
    return (
        s.slot_start.astimezone(UTC),
        s.source,
        s.net_eur,
        s.import_kwh,
        s.export_kwh,
        s.charge_kwh,
        s.discharge_kwh,
    )


def aggregate_weeks(
    samples: Iterable[LedgerSample], *, keep_weeks: int = 30
) -> dict[str, dict[WeekKey, WeekTotals]]:
    """Sum samples per source and ISO week, keeping the newest ``keep_weeks``."""
    if keep_weeks < MIN_KEEP_WEEKS:
        raise ValueError(f"keep_weeks must be at least {MIN_KEEP_WEEKS}")
    groups: dict[str, dict[WeekKey, list[LedgerSample]]] = defaultdict(
        lambda: defaultdict(list)
    )
    for s in samples:
        groups[s.source][week_key(s.slot_start)].append(s)
    result: dict[str, dict[WeekKey, WeekTotals]] = {}
    for source in sorted(groups):
        weeks = groups[source]
        out: dict[WeekKey, WeekTotals] = {}
        for key in sorted(weeks)[-keep_weeks:]:
            total = WeekTotals()
            for s in sorted(weeks[key], key=_order):
                total = add_totals(
                    total,
                    WeekTotals(
                        s.net_eur,
                        s.import_kwh,
                        s.export_kwh,
                        s.charge_kwh,
                        s.discharge_kwh,
                        1,
                    ),
                )
            out[key] = total
        result[source] = out
    return result
