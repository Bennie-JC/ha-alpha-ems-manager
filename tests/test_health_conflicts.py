"""Writer conflicts are fed from the finished control report."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager.ems.health import run_checks
from custom_components.alpha_ems_manager.ems.health.checks_system import CONFLICTS_KEY
from custom_components.alpha_ems_manager.ems_runtime.health_collect import (
    build_registry,
    collect_inputs,
)


def _fake(report):
    return SimpleNamespace(control_report=report, entry=None, config=None)


def _conflict_results(coordinator):
    return [
        r
        for r in run_checks(collect_inputs(coordinator), build_registry())
        if r.check_id == "writer_conflicts"
    ]


def test_a_conflicting_entity_gives_a_problem() -> None:
    results = _conflict_results(_fake({"device": {"conflicting_active": ["x"]}}))
    assert [(r.severity, r.fix_key, r.params) for r in results] == [
        ("problem", "health.writer_conflict", {"entity": "x"})
    ]


def test_an_empty_list_gives_ok() -> None:
    results = _conflict_results(_fake({"device": {"conflicting_active": []}}))
    assert [(r.severity, r.fix_key) for r in results] == [("ok", "health.writers_ok")]


@pytest.mark.parametrize(
    "report",
    [
        None,
        {},
        "odd",
        {"device": None},
        {"device": {}},
        {"device": {"conflicting_active": None}},
        {"device": {"conflicting_active": "x"}},
        {"device": {"conflicting_active": 5}},
    ],
)
def test_missing_or_odd_report_gives_no_result(report) -> None:
    coordinator = _fake(report)
    assert CONFLICTS_KEY not in collect_inputs(coordinator).values
    assert _conflict_results(coordinator) == []


def test_a_failing_read_does_not_break_other_inputs() -> None:
    class Boom(SimpleNamespace):
        @property
        def control_report(self):
            raise RuntimeError("boom")

    inputs = collect_inputs(Boom(entry=None, config=None))
    assert CONFLICTS_KEY not in inputs.values
    assert "safety" in inputs.values


async def test_hass_level_report_feeds_the_check(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    coordinator = setup_integration.runtime_data
    data = dict(coordinator.data or {})
    data["control"] = {"device": {"conflicting_active": ["number.foreign"]}}
    coordinator.data = data
    assert collect_inputs(coordinator).values[CONFLICTS_KEY] == ("number.foreign",)
