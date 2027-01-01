# ruff: noqa: F811
"""Coordinator feeds the plan publication log once per refresh (#4837).

Mode: shadow. The log is in memory and nothing reads it back; all data is
synthetic.
"""

from __future__ import annotations

import copy
from types import SimpleNamespace

import pytest
from homeassistant.core import HomeAssistant

from custom_components.alpha_ems_manager import coordinator as coordinator_module
from custom_components.alpha_ems_manager.ems.insight.plan_publication_log import (
    WINDOW_PLAN_LIMIT,
    PlanPublicationLog,
)
from tests.tariff_fixtures import confirmed_tariffs  # noqa: F401

from .frank_capture import synthetic_day  # noqa: F401
from .test_beta24_live_charge import (  # noqa: F401
    LiveSurface,
    live_coordinator,
    live_surface,
)
from .test_execution_single_plan_authority import pub, refresh, setup, t

pytestmark = pytest.mark.usefixtures("control_surface", "confirmed_tariffs")

ROWS = [
    {"start": "2026-01-01T10:00:00+00:00", "action": "charge", "battery_kw": 2.0},
    {"start": "2026-01-01T10:15:00+00:00", "action": "hold", "battery_kw": 0.0},
]


_LIMITS = object()


def _fake_plan(c, monkeypatch, rows=ROWS, limits=_LIMITS):
    """Make the refresh see an LP plan view and plan limits (synthetic)."""
    plan = SimpleNamespace(state=SimpleNamespace(limits=limits))
    real = type(c).battery_plan
    record = type(c)._record_plan_publication

    def with_plan(now):
        # Only the recorder sees the synthetic plan; the refresh keeps the real one.
        monkeypatch.setattr(type(c), "battery_plan", property(lambda self: plan))
        c.lp_plan_view = lambda: SimpleNamespace(plan=None)
        try:
            record(c, now)
        finally:
            del c.lp_plan_view
            monkeypatch.setattr(type(c), "battery_plan", real)

    monkeypatch.setattr(c, "_record_plan_publication", with_plan)
    monkeypatch.setattr(coordinator_module, "lp_series_rows", lambda *a, **k: rows)


async def _boot(hass, config_data, frank, surface):
    c, box = await setup(hass, config_data, frank, surface, None)
    box["targets"] = (pub(t(10, 0), t(11, 0), {t(10, 0): 2.0}),)
    return c


async def test_refresh_records_plan_rows_and_one_publication(
    hass: HomeAssistant, config_data, source_entities, frank, live_surface, monkeypatch
):
    """AC-1: plan rows, the campaign id and the quarter rows are logged."""
    c = await _boot(hass, config_data, frank, live_surface)
    _fake_plan(c, monkeypatch)
    await refresh(hass, c, live_surface, t(9, 45, 5))
    data = c.plan_publication_log.as_dict()
    assert [r["action"] for r in data["plan_rows"]] == ["charge", "hold"]
    target = data["publications"][-1]["targets"][0]
    assert target["quarters"]
    assert "campaign_id" in target


async def test_identical_republication_adds_no_entry(
    hass: HomeAssistant, config_data, source_entities, frank, live_surface, monkeypatch
):
    """AC-2."""
    c = await _boot(hass, config_data, frank, live_surface)
    _fake_plan(c, monkeypatch)
    await refresh(hass, c, live_surface, t(9, 45, 5))
    count = len(c.plan_publication_log.as_dict()["publications"])
    await refresh(hass, c, live_surface, t(9, 46, 5))
    assert len(c.plan_publication_log.as_dict()["publications"]) == count


def _recorder_raises(c, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("boom")

    monkeypatch.setattr(c._plan_publication_log, "record", boom)
    _fake_plan(c, monkeypatch)


def _recorder_removed(c, monkeypatch):
    monkeypatch.setattr(c, "_record_plan_publication", lambda now: None)


def _recorder_on(c, monkeypatch):
    _fake_plan(c, monkeypatch)


def _observed(c):
    """Targets and control report, minus the logs that grow on every refresh."""
    report = copy.deepcopy(c.control_report)
    report.pop("events", None)
    report["execution"].pop("dispatch_start_probe", None)
    return c.execution_targets, report


@pytest.mark.parametrize("patch", [_recorder_raises, _recorder_on])
async def test_targets_and_control_report_equal_with_and_without_recorder(
    hass: HomeAssistant,
    config_data,
    source_entities,
    frank,
    live_surface,
    monkeypatch,
    patch,
):
    """AC-3 (recorder raises) and AC-4 (recorder on): outputs equal the baseline.

    One coordinator, the same moment refreshed twice: first with the recorder
    removed (the baseline), then with the recorder under test.
    """
    c = await _boot(hass, config_data, frank, live_surface)
    await refresh(hass, c, live_surface, t(9, 45, 5))  # settle first-refresh state
    with monkeypatch.context() as m:
        _recorder_removed(c, m)
        await refresh(hass, c, live_surface, t(9, 45, 5))
        base = _observed(c)
    patch(c, monkeypatch)
    await refresh(hass, c, live_surface, t(9, 45, 5))
    assert _observed(c) == base


async def test_missing_limits_records_targets_only(
    hass: HomeAssistant, config_data, source_entities, frank, live_surface, monkeypatch
):
    """AC-7: limits None means no plan rows and no exception."""
    c = await _boot(hass, config_data, frank, live_surface)
    _fake_plan(c, monkeypatch, limits=None)
    await refresh(hass, c, live_surface, t(9, 45, 5))
    data = c.plan_publication_log.as_dict()
    assert data["plan_rows"] == []
    assert data["publications"][-1]["targets"]
    c._record_plan_publication(t(9, 46))  # direct call does not raise


async def test_helper_swallows_a_failing_row_builder(
    hass: HomeAssistant, config_data, source_entities, frank, live_surface, monkeypatch
):
    c = await _boot(hass, config_data, frank, live_surface)
    _fake_plan(c, monkeypatch)

    def boom(*a, **k):
        raise ValueError("x")

    monkeypatch.setattr(coordinator_module, "lp_series_rows", boom)
    c._record_plan_publication(t(9, 46))


def _rows(kw: float, n: int = 20) -> list[dict]:
    return [{"start": f"s{i}", "action": "charge", "battery_kw": kw} for i in range(n)]


def test_three_replans_in_one_window_keep_the_first() -> None:  # AC-2
    log = PlanPublicationLog()
    for minute, kw in ((5, 1.0), (50, 2.0), (59, 3.0)):
        log.record(f"2026-01-01T08:{minute:02d}:00+00:00", [], _rows(kw))
    plans = log.as_dict()["window_plans"]
    assert len(plans) == 1
    assert plans[0]["window_start"] == "2026-01-01T08:00:00+00:00"
    assert plans[0]["quarters_kwh"] == [0.25] * 16
    assert plans[0]["sum_kwh"] == 4.0
    assert plans[0]["basis"] == "ac"


def test_thirteen_windows_keep_the_newest_twelve() -> None:  # AC-1
    log = PlanPublicationLog()
    for i in range(WINDOW_PLAN_LIMIT + 1):
        day, hour = divmod(i, 6)
        log.record(f"2026-01-{day + 1:02d}T{hour * 4:02d}:01:00+00:00", [], _rows(i))
    plans = log.as_dict()["window_plans"]
    assert len(plans) == WINDOW_PLAN_LIMIT
    assert plans[0]["window_start"] == "2026-01-01T04:00:00+00:00"


def test_window_is_utc_not_local() -> None:
    log = PlanPublicationLog()
    log.record("2026-01-01T09:30:00+02:00", [], _rows(1.0))  # 07:30 UTC
    assert log.as_dict()["window_plans"][0]["window_start"] == (
        "2026-01-01T04:00:00+00:00"
    )


@pytest.mark.parametrize("rows", [None, [], "x"])
def test_no_plan_rows_creates_no_window_entry(rows) -> None:  # AC-6
    log = PlanPublicationLog()
    log.record("2026-01-01T08:05:00+00:00", [], rows)
    assert log.as_dict()["window_plans"] == []


def test_new_log_is_empty_and_not_persisted() -> None:  # AC-5
    log = PlanPublicationLog()
    log.record("2026-01-01T08:05:00+00:00", [], _rows(1.0))
    data = PlanPublicationLog().as_dict()
    assert data["window_plans"] == []
    assert data["persisted"] is False


def _rows_with_evidence(reason, unclamped):
    return [
        {**row, "clamp_reason": reason, "battery_kwh_unclamped": unclamped}
        for row in ROWS
    ]


def test_rows_differing_only_in_clamp_evidence_are_not_a_new_publication():
    """#5536: the evidence keys stay out of the digest."""
    log = PlanPublicationLog()
    assert log.record("t1", [], _rows_with_evidence(None, None))
    first = log.as_dict()["plan_rows_digest"]
    assert not log.record("t2", [], _rows_with_evidence("max_soc", 1.234))
    data = log.as_dict()
    assert data["plan_rows_digest"] == first
    assert len(data["publications"]) == 1
    assert data["plan_rows"][0]["clamp_reason"] is None  # first one is kept
    assert log.record("t3", [], [{**ROWS[0], "battery_kw": 9.0}, ROWS[1]])
