"""Runtime glue for the weather quality block (synthetic data only)."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace

from custom_components.alpha_ems_manager.ems_runtime.quality import (
    store_weather_quality,
    temperature_pairs,
)

NOW = datetime(2030, 1, 10, 12, tzinfo=UTC)


def _issue(issued: datetime, hours: int, temp: float) -> dict:
    return {
        "issued_at": issued.isoformat(),
        "start": issued.isoformat(),
        "step_minutes": 60,
        "t_c": [temp] * hours,
    }


def test_pairs_skip_unobserved_and_future_hours() -> None:
    issued = NOW - timedelta(hours=10)
    obs = {int((issued + timedelta(hours=h)).timestamp()): 5.0 for h in (0, 2)}
    issues = [_issue(issued, 4, 7.0), {"bad": 1}]
    pairs = temperature_pairs(issues, obs, NOW.timestamp())
    assert sorted(pairs) == [(0, 7.0, 5.0), (2, 7.0, 5.0)]


def test_no_pairs_stores_nothing_and_never_raises() -> None:
    coord = SimpleNamespace(
        ems_learned=SimpleNamespace(weather={}), insight_reports={"weather_quality": 1}
    )
    store_weather_quality(coord, NOW, UTC)
    assert "weather_quality" not in coord.insight_reports
    store_weather_quality(SimpleNamespace(), NOW, UTC)  # logs, does not raise


def _quality_coord(marker):
    from custom_components.alpha_ems_manager.ems.forecast.weather_obs import ObsBuffer
    from tests.test_storage_reader import _coord_for, _record

    records = [_record(date(2030, 1, 1) + timedelta(days=n), seed=n) for n in range(8)]
    coord = _coord_for(records, marker)
    buf = ObsBuffer()
    for n in range(10):
        for quarter in range(96):
            ts = datetime(2030, 1, 1, tzinfo=UTC) + timedelta(
                days=n, minutes=15 * quarter
            )
            buf.add(ts, float(3 + n % 5))
    issued = NOW - timedelta(hours=10)
    coord.ems_learned = SimpleNamespace(
        weather={"obs": buf.to_state(), "issues": [_issue(issued, 4, 7.0)]}
    )
    coord.insight_reports = {}
    coord.entry = SimpleNamespace(entry_id="entry-1", data={}, options={})
    return coord


def test_store_weather_quality_same_r2_pair_on_both_paths() -> None:
    from tests.test_storage_reader import VERIFIED

    old, new = _quality_coord(None), _quality_coord(VERIFIED)
    store_weather_quality(old, NOW, UTC)
    store_weather_quality(new, NOW, UTC)
    assert (
        new.insight_reports["weather_quality"] == old.insight_reports["weather_quality"]
    )


def test_store_weather_quality_reads_the_old_store_unless_verified() -> None:
    from unittest.mock import MagicMock

    from tests.test_storage_reader import _marker

    for marker in (None, _marker("s1"), _marker("s1", "verified", state="failed")):
        coord = _quality_coord(marker)
        coord.store = MagicMock()
        coord.store.learned_days.return_value = []
        coord.quarter_store = MagicMock()
        coord.quarter_store.days.side_effect = AssertionError("new store read")
        store_weather_quality(coord, NOW, UTC)
        coord.store.learned_days.assert_called_once()
        coord.quarter_store.days.assert_not_called()
