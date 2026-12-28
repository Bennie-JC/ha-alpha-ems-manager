"""Tariff regime and data source of a sealed finance day row.

Finance-layer module: it must not import the optimizer, runner, executor or
bridge (see ``tests/test_finance_layer_isolation.py``).
"""

from __future__ import annotations

import logging
from datetime import date
from typing import Any

from ..ems.insight.day_history import DATA_SOURCE_SEALED
from ..ems.tariffs.gate import REGIME_NETTING, REGIME_POST_NETTING
from ..ems.tariffs.rules import DUTCH_RULES, netting_active_at

_LOGGER = logging.getLogger(__name__)


def regime_of(local_date: date) -> str:
    """Tariff regime of a local date (netting before 2027-01-01)."""
    return (
        REGIME_NETTING
        if netting_active_at(local_date, DUTCH_RULES)
        else REGIME_POST_NETTING
    )


def apply_regime(coord: Any, day: date | str) -> bool:
    """Store ``regime`` and ``data_source = sealed`` in the row of ``day``.

    Only an absent value is filled (an existing one is never overwritten); the
    regime comes from the local date alone. Never raises.
    """
    try:
        finance = getattr(coord, "finance_day_store", None)
        if finance is None:
            return False
        local = day if isinstance(day, date) else date.fromisoformat(str(day))
        fields = {"regime": regime_of(local), "data_source": DATA_SOURCE_SEALED}
        return bool(finance.complete_extra_fields(local.isoformat(), fields))
    except Exception:
        _LOGGER.debug("Regime of %s not stored", day, exc_info=True)
        return False
