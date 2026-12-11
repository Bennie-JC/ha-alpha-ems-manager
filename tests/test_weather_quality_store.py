"""Runtime glue for the weather quality block (synthetic data only)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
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
