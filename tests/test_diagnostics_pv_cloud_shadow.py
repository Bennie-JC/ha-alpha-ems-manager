"""The pv_cloud_shadow diagnostics block: shape, failure handling, no plan effect."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import numpy as np

from custom_components.alpha_ems_manager import diagnostics as diag
from custom_components.alpha_ems_manager.ems.optimizer import build_and_solve
from tests.test_investment_plan_unchanged import _night_problem

TODAY = date(2026, 6, 10)
DAYLIGHT = tuple(24 <= i < 72 for i in range(96))
PRED = tuple(1.0 if d else 0.0 for d in DAYLIGHT)


class _History:
    def __init__(self, n_days: int, factor: float = 1.2) -> None:
        self.days = {TODAY - timedelta(days=i): None for i in range(1, n_days + 1)}
        self.factor = factor

    def latest_pv_snapshot(self, day):
        return SimpleNamespace(predicted=PRED, daylight=DAYLIGHT, available=True)

    def pv_outcome(self, day):
        return SimpleNamespace(
            actual=tuple(p * self.factor for p in PRED), status=("valid",) * 96
        )


def test_block_shape_and_ratio() -> None:
    block = diag._pv_cloud_shadow(_History(8), TODAY)
    assert block["status"] == "ok"
    assert block["target_day"] == "2026-06-09"
    assert block["classes"]["clear"]["midday"]["status"] == "ok"
    part = block["yesterday"]["day_parts"]["midday"]
    assert abs(part["would_be_error_kwh"]) < abs(part["live_error_kwh"])


def test_few_days_report_insufficient_days() -> None:
    block = diag._pv_cloud_shadow(_History(3), TODAY)
    assert block["classes"]["clear"]["midday"]["status"] == "insufficient_days"
    assert "ratio" not in block["classes"]["clear"]["midday"]


def test_older_last_day_gives_no_yesterday() -> None:
    history = _History(0)
    history.days = {TODAY - timedelta(days=4): None}
    assert diag._pv_cloud_shadow(history, TODAY)["yesterday"] is None


def test_failure_is_unavailable() -> None:
    block = diag._pv_cloud_shadow(object(), TODAY)
    assert block["status"] == "unavailable"


def test_night_plan_equal_with_pv_cloud_shadow() -> None:
    before = build_and_solve(_night_problem(0.05))
    diag._pv_cloud_shadow(_History(8), TODAY)
    after = build_and_solve(_night_problem(0.05))
    assert float(before.charge_ac_kwh.sum()) > 0.0
    assert np.array_equal(before.charge_ac_kwh, after.charge_ac_kwh)
    assert np.array_equal(before.discharge_ac_kwh, after.discharge_ac_kwh)
    assert np.array_equal(before.soc_kwh, after.soc_kwh)
    assert before.emergency_floor_kwh == after.emergency_floor_kwh
    assert before.physical_floor_kwh == after.physical_floor_kwh


async def test_block_reaches_export_and_leaves_live_state_alone(
    hass, setup_integration, monkeypatch
) -> None:
    from custom_components.alpha_ems_manager import ems_runner
    from custom_components.alpha_ems_manager.ems.forecast.types import ForecastSeries

    tz = ZoneInfo("Europe/Amsterdam")
    coordinator = setup_integration.runtime_data
    legacy = ForecastSeries(
        datetime(2026, 6, 1, tzinfo=tz),
        datetime(2026, 6, 1, tzinfo=tz),
        15,
        (1.0, 2.0),
        (1.0, 2.0),
        (1.0, 2.0),
    )
    view = SimpleNamespace(today=date(2026, 6, 1), tz=tz)
    now = datetime(2026, 6, 1, 12, tzinfo=tz)
    learned_before = repr(getattr(coordinator, "ems_learned", None))
    series_before = ems_runner._pv_series_unscaled(coordinator, now, view, legacy)

    async def _unused(*a, **k):  # pragma: no cover - keeps read_forecast offline
        raise RuntimeError("offline")

    def off(*args, **kwargs):
        return {"status": "off"}

    monkeypatch.setattr(diag, "_pv_cloud_shadow", off)
    without = await diag.async_get_config_entry_diagnostics(hass, setup_integration)
    series_without = ems_runner._pv_series_unscaled(coordinator, now, view, legacy)
    monkeypatch.undo()

    payload = await diag.async_get_config_entry_diagnostics(hass, setup_integration)
    block = payload["pv"]["pv_cloud_shadow"]
    assert block["status"] == "ok"
    assert set(block["classes"]) == {"clear", "cloudy"}
    assert (
        ems_runner._pv_series_unscaled(coordinator, now, view, legacy)
        == series_before
        == series_without
    )
    assert repr(getattr(coordinator, "ems_learned", None)) == learned_before
    other = {k: v for k, v in payload["pv"].items() if k != "pv_cloud_shadow"}
    other_without = {k: v for k, v in without["pv"].items() if k != "pv_cloud_shadow"}
    assert set(other) == set(other_without)
