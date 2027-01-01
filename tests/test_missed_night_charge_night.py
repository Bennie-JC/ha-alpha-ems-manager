"""Night fixture: the ``missed_night_charge`` block is read-only (#5591).

One synthetic night problem is solved; the plan rows, the reserve and the plan
view are captured, the diagnostics block is computed on a coordinator stub, and
everything is compared again. Also covers the block's two ``series_basis`` values.
"""

from __future__ import annotations

import copy
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from homeassistant.util import dt as dt_util

from custom_components.alpha_ems_manager import diagnostics as diag_mod
from custom_components.alpha_ems_manager import sensor as sensor_module
from custom_components.alpha_ems_manager.ems.optimizer import solve_plan
from custom_components.alpha_ems_manager.ems_plan_view import (
    build_plan_view,
    lp_series_rows,
)

from .ems.integration.conftest import requires_solver
from .ems.test_hold_quarter_end_to_end import _problem

pytestmark = requires_solver

NIGHT_START = datetime(2027, 1, 5, 22, 0, tzinfo=UTC)
# 22:00 to 10:00: cheap night quarters, dear morning quarters.
PRICES = [0.10] * 36 + [0.60] * 12
KEYS = ("missed_kwh_ac", "value_eur", "basis", "naive_top_quarter_eur")


@pytest.fixture(autouse=True)
def _utc_zone():
    old = dt_util.DEFAULT_TIME_ZONE
    dt_util.set_default_time_zone(UTC)
    yield
    dt_util.set_default_time_zone(old)


def _coordinator(view, monkeypatch):
    limits = SimpleNamespace(energy_for_soc=lambda pct: 10.0 * pct / 100.0)
    coord = SimpleNamespace(
        display_plan_view=lambda: view,
        config=SimpleNamespace(
            battery_max_charge_kw=5.0, battery_round_trip_efficiency_percent=90.0
        ),
        battery_plan=SimpleNamespace(
            state=SimpleNamespace(limits=limits),
            reserve=SimpleNamespace(write_floor_percent=10.0),
        ),
    )
    monkeypatch.setattr(
        sensor_module,
        "_lp_series",
        lambda c, v=None: [] if view is None else lp_series_rows(view, None, True),
    )
    return coord


def _capture(view, plan):
    rows = lp_series_rows(view, None, True)
    return {
        "rows": [
            (r["start"], r["action"], r["battery_kw"], r["soc_kwh"]) for r in rows
        ],
        "reserve": plan.reserve.write_floor_percent,
    }


def test_no_view_gives_null_block(monkeypatch) -> None:
    block = diag_mod._missed_night_charge_block(_coordinator(None, monkeypatch))
    assert block == {**dict.fromkeys(KEYS), "series_basis": "none"}


def test_error_gives_null_block(monkeypatch) -> None:
    coord = _coordinator(None, monkeypatch)
    monkeypatch.setattr(
        sensor_module, "_lp_series", lambda *a, **k: (_ for _ in ()).throw(ValueError)
    )
    assert diag_mod._missed_night_charge_block(coord)["series_basis"] == "none"


def test_night_block_is_numeric_and_read_only(monkeypatch) -> None:
    problem = _problem(PRICES, soc0=2.0, load=1.0, n=len(PRICES))
    view = build_plan_view(solve_plan(problem), problem, NIGHT_START)
    coord = _coordinator(view, monkeypatch)
    before = _capture(view, coord.battery_plan)
    view_before = copy.deepcopy(view)
    block = diag_mod._missed_night_charge_block(coord)
    assert block["series_basis"] == "lp_plan_series"
    assert isinstance(block["missed_kwh_ac"], float)
    assert isinstance(block["value_eur"], float)
    assert isinstance(block["naive_top_quarter_eur"], float)
    assert block["basis"] in {"matched", "no_later_import", "no_night_rows"}
    assert _capture(view, coord.battery_plan) == before
    assert before["rows"], "the night fixture has plan rows"
    assert view == view_before
