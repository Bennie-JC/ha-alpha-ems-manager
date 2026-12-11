"""Raw weather issue ring buffer (pure)."""

from datetime import UTC, datetime, timedelta

from custom_components.alpha_ems_manager.ems.forecast.weather_errors import (
    push_issue,
    to_series,
)

T0 = datetime(2026, 1, 5, 6, 0, tzinfo=UTC)


def make_issue(hours: int, temps=(1.0, 2.0), start=None):
    return {
        "issued_at": (T0 + timedelta(hours=hours)).isoformat(),
        "start": (start or T0 + timedelta(hours=hours)).isoformat(),
        "step_minutes": 15,
        "t_c": list(temps),
    }


def _issued(section):
    return [i["issued_at"] for i in section["issues"]]


def test_ring_capped_at_48():
    section: dict = {}
    order = list(range(49))
    order[0], order[10] = order[10], order[0]  # out of order arrival
    for hour in order:
        section = push_issue(section, make_issue(hour))
    assert len(section["issues"]) == 48
    assert _issued(section) == sorted(_issued(section))
    assert make_issue(0)["issued_at"] not in _issued(section)
    assert make_issue(48)["issued_at"] in _issued(section)


def test_same_issue_replaced():
    section = push_issue({}, make_issue(1, (1.0,)))
    section = push_issue(section, make_issue(0))
    section = push_issue(section, make_issue(1, (9.0,)))
    assert len(section["issues"]) == 2
    assert _issued(section) == sorted(_issued(section))
    assert section["issues"][1]["t_c"] == [9.0]


def test_issue_capped_at_400_points():
    section = push_issue({}, make_issue(0, [float(i) for i in range(500)]))
    stored = section["issues"][0]["t_c"]
    assert stored == [float(i) for i in range(400)]


def test_to_series_degenerate_bands():
    issue = push_issue({}, make_issue(0, (3.5, 4.5)))["issues"][0]
    series = to_series(issue)
    assert series.p10 == series.p50 == series.p90 == (3.5, 4.5)
    assert series.issued_at == T0 and series.step_minutes == 15


def test_non_finite_dropped():
    nan, inf = float("nan"), float("inf")
    section = push_issue({}, make_issue(0, (1.0, nan, inf, -inf, None, 2.0)))
    assert section["issues"][0]["t_c"] == [1.0, 2.0]


def test_raw_forecast_stored_uncorrected():
    temps = (-3.25, 0.0, 17.125)
    section = push_issue({}, make_issue(0, temps))
    assert section["issues"][0]["t_c"] == list(temps)


def test_push_never_mutates_input():
    first = push_issue({"obs": {"a": 1}}, make_issue(0))
    snapshot = {"obs": {"a": 1}, "issues": [dict(first["issues"][0])]}
    second = push_issue(first, make_issue(1))
    assert first == snapshot or first["issues"] == snapshot["issues"]
    assert len(first["issues"]) == 1 and len(second["issues"]) == 2
    assert second["obs"] == {"a": 1}
