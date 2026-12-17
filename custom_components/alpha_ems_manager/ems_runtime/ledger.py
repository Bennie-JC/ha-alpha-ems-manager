"""Feed the weekly shadow ledger from the runner's committed samples."""

from __future__ import annotations

import logging
from typing import Any

_LOGGER = logging.getLogger(__name__)


def feed_weekly_ledger(coord: Any, quarters: tuple[tuple[str, int], ...]) -> None:
    """Merge the samples of finalised quarters into the ledger; never raises.

    A slot is final once its quarter is finalised, so only samples with
    ``slot_start <= coord.last_finalized_quarter`` are taken (several quarters
    closing together after a restart are handled in one call). Registered as a
    finalised-quarter listener, so it runs at most once per ingest batch and
    asks for one delayed save.
    """
    try:
        ledger = getattr(coord, "ledger", None)
        final = getattr(coord, "last_finalized_quarter", None)
        if ledger is None or final is None:
            return
        flagged = getattr(coord, "is_outage_quarter", None)
        samples = [
            item.sample
            for item in coord.ems_shadow.committed_samples
            if item.sample.slot_start <= final
            and not (callable(flagged) and flagged(item.sample.slot_start) is True)
        ]
        if ledger.merge(samples):
            ledger.schedule_save()
    except Exception as err:
        _LOGGER.warning("Weekly ledger update failed (%s: %s)", type(err).__name__, err)
