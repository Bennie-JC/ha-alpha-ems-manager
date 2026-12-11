"""The ``weather_degraded`` repair issue: hysteresis and the no-status no-op."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import patch

from custom_components.alpha_ems_manager.ems.forecast.weather_fallback import (
    WeatherStatus,
)
from custom_components.alpha_ems_manager.ems_runtime.weather_notice import (
    WeatherNotice,
    sync_weather_issue,
)

MOD = "custom_components.alpha_ems_manager.ems_runtime.weather_notice.ir"


def _status(step: int) -> WeatherStatus:
    return WeatherStatus(
        step=step, source="stored", age_h=1.0, points=96, partial=False
    )


def _coord(status: WeatherStatus | None) -> SimpleNamespace:
    return SimpleNamespace(
        hass=object(),
        weather=SimpleNamespace(status=status),
        ems_weather_notice=WeatherNotice(),
    )


def test_issue_raised_on_degraded() -> None:
    notice = WeatherNotice()
    assert notice.update(2) == (False, False)
    assert notice.update(3) == (True, False)
    assert notice.update(4) == (False, False)
    assert notice.update(5) == (False, False)


def test_issue_cleared_after_three_good() -> None:
    notice = WeatherNotice()
    notice.update(3)
    assert notice.update(1) == (False, False)
    assert notice.update(2) == (False, False)
    # a bad round resets the counter
    assert notice.update(3) == (False, False)
    assert notice.update(1) == (False, False)
    assert notice.update(1) == (False, False)
    assert notice.update(2) == (False, True)
    assert notice.update(3) == (True, False)


def test_no_status_is_noop() -> None:
    coord = _coord(_status(3))
    with patch(MOD) as ir:
        sync_weather_issue(coord)
        assert ir.async_create_issue.call_count == 1
        # bad, no status: stays raised, counter untouched
        coord.weather.status = None
        sync_weather_issue(coord)
        assert coord.ems_weather_notice.raised
        ir.async_delete_issue.assert_not_called()
        # good, good, no status, good clears
        for status in (_status(1), _status(1), None, _status(1)):
            coord.weather.status = status
            sync_weather_issue(coord)
        ir.async_delete_issue.assert_called_once()
        assert not coord.ems_weather_notice.raised
        assert ir.async_create_issue.call_count == 1


def test_missing_weather_attribute_is_noop() -> None:
    coord = SimpleNamespace(hass=object(), ems_weather_notice=WeatherNotice())
    with patch(MOD) as ir:
        sync_weather_issue(coord)
        coord.weather = None
        sync_weather_issue(coord)
    ir.async_create_issue.assert_not_called()
    assert coord.ems_weather_notice.update(3) == (True, False)
