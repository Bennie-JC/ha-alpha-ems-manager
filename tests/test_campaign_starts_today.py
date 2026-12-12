"""The campaign starts counter reads the quarter ring only (#780)."""

from __future__ import annotations

from collections import deque
from datetime import datetime, timedelta

from homeassistant.util import dt as dt_util

from custom_components.alpha_ems_manager.coordinator import AlphaEmsCoordinator
from custom_components.alpha_ems_manager.sensor import _campaign_starts_today_value

CHARGE = "grid_charge"


def _coordinator(rows: list[dict]) -> AlphaEmsCoordinator:
    coordinator = object.__new__(AlphaEmsCoordinator)
    coordinator._completed_quarters = deque(rows)
    return coordinator


def _row(start: datetime, intent: str) -> dict:
    return {
        "quarter_start": start.isoformat(),
        "quarter_end": (start + timedelta(minutes=15)).isoformat(),
        "intent": intent,
    }


def _run(start: datetime, intents: list[str]) -> list[dict]:
    return [_row(start + timedelta(minutes=15 * i), v) for i, v in enumerate(intents)]


def _today() -> datetime:
    return dt_util.start_of_local_day() + timedelta(hours=10)


def test_consecutive_charge_quarters_are_one_start() -> None:
    rows = _run(_today(), [CHARGE, CHARGE, CHARGE, "hold", CHARGE, CHARGE])
    assert _coordinator(rows).campaign_starts_today() == 2
    assert _campaign_starts_today_value(_coordinator(rows)) == 2


def test_no_rows_and_no_charge_is_zero() -> None:
    assert _coordinator([]).campaign_starts_today() == 0
    rows = _run(_today(), ["hold", "net_export", "serve_load"])
    assert _coordinator(rows).campaign_starts_today() == 0


def test_a_gap_between_charge_rows_is_a_new_start() -> None:
    start = _today()
    rows = [_row(start, CHARGE), _row(start + timedelta(minutes=45), CHARGE)]
    assert _coordinator(rows).campaign_starts_today() == 2


def test_yesterday_is_not_counted_and_midnight_resets() -> None:
    midnight = dt_util.start_of_local_day()
    rows = _run(midnight - timedelta(hours=2), [CHARGE] * 3)
    rows += _run(midnight - timedelta(days=1), ["hold", CHARGE])
    assert _coordinator(rows).campaign_starts_today() == 0


def test_a_campaign_running_across_midnight_is_not_a_new_start_today() -> None:
    midnight = dt_util.start_of_local_day()
    rows = _run(midnight - timedelta(minutes=30), [CHARGE] * 4)
    assert _coordinator(rows).campaign_starts_today() == 0
    rows += _run(midnight + timedelta(hours=1), ["hold", CHARGE])
    assert _coordinator(rows).campaign_starts_today() == 1
