"""Real call sites of the correction overlay (#5244): sensor, diagnostics, pins."""

from __future__ import annotations

import ast
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager.diagnostics import (
    _finance_days_block,
    async_get_config_entry_diagnostics,
)
from custom_components.alpha_ems_manager.ems.insight import correction_overlay as co
from custom_components.alpha_ems_manager.sensor_provider import six_figures_attributes
from tests.test_diagnostics import _FINANCE_ROWS, _FakeFinanceStore

ROOT = Path(__file__).resolve().parents[1] / "custom_components/alpha_ems_manager"
DAY = "2027-01-05"


@pytest.fixture(autouse=True)
def _fixed_local_date(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        dt_util, "now", lambda tzinfo=None: datetime(2027, 1, 5, 12, 0, tzinfo=tzinfo)
    )


def _overlay(*, withdrawn: bool = False):
    entries = []
    for field, value in (
        ("actual_net_cost_eur", 9.0),
        ("cost_without_battery_eur", 12.0),
        ("plain_self_consumption_cost_eur", 15.0),
    ):
        entries.append(
            {
                "day": DAY,
                "field": field,
                "corrected": None if withdrawn else value,
                "original": 1.0,
                "basis": "withdrawn" if withdrawn else "calculated",
                "reason": "synthetic",
            }
        )
    overlay, skipped = co.parse_entries(entries)
    assert skipped == 0
    return overlay


def _coord(overlay=None):
    coord = SimpleNamespace(finance_day_store=_FakeFinanceStore(_FINANCE_ROWS))
    if overlay is not None:
        coord.correction_overlay = overlay
        coord.correction_overlay_reasons = []
    return coord


# --- sensor call site (sensor_provider.six_figures_attributes) -----------------
def test_sensor_six_figures_follow_the_overlay() -> None:
    raw = six_figures_attributes(_coord())
    corrected = six_figures_attributes(_coord(_overlay()))
    withdrawn = six_figures_attributes(_coord(_overlay(withdrawn=True)))
    assert corrected != raw
    assert withdrawn != raw
    assert withdrawn != corrected
    # the raw rows of the store are untouched
    assert six_figures_attributes(_coord()) == raw


# --- diagnostics call sites (_finance_days_block) -------------------------------
def test_finance_days_block_reads_overlay_in_levels_and_figures() -> None:
    raw = _finance_days_block(_coord())
    block = _finance_days_block(_coord(_overlay()))
    assert block["six_figures"] != raw["six_figures"]
    assert block["return_levels"] != raw["return_levels"]
    assert block["correction_overlay"]["overlaid_days"] == [DAY]
    assert block["correction_overlay"]["entries"] == 3
    assert raw["correction_overlay"]["overlaid_days"] == []
    assert block["rows"] == raw["rows"]  # raw rows listed unchanged


async def test_diagnostics_payload_lists_overlaid_days(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    coordinator = setup_integration.runtime_data
    coordinator.finance_day_store = _FakeFinanceStore(_FINANCE_ROWS)
    coordinator.correction_overlay = _overlay()
    coordinator.learner_overlay_trace = {DAY: ["planned_over_feasible"]}
    payload = await async_get_config_entry_diagnostics(hass, setup_integration)
    block = payload["finance_days"]["correction_overlay"]
    assert block["overlaid_days"] == [DAY]
    assert block["learner_trace"] == {DAY: ["planned_over_feasible"]}


# --- sites that read no day rows: pinned with the reason -----------------------
def _names(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    out: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Name):
            out.add(node.id)
        elif isinstance(node, ast.Attribute):
            out.add(node.attr)
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            out.update(a.name for a in node.names)
    return out


@pytest.mark.parametrize(
    "relative",
    ["ems/insight/returns.py", "dashboard/generator.py"],
)
def test_sites_without_day_rows_stay_free_of_finance_day_reads(relative: str) -> None:
    """returns.py gets NetReturn values and generator.py only builds card YAML.

    Neither reads a finance day row, so there is nothing to read through the
    overlay there; the dashboard figures are covered by the six_figures and sensor
    tests above. If one of them starts reading day rows, this test fails and the
    read must go through ``overlay_finance_day``.
    """
    names = _names(ROOT / relative)
    assert not names & {
        "FinanceDay",
        "decode_row",
        "decode_finance_row",
        "finance_day_store",
        "net_result_eur",
        "actual_net_cost_eur",
    }
