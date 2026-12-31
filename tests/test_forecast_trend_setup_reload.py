"""The stored forecast error trend is visible right after setup (#2146)."""

from __future__ import annotations

import asyncio
import inspect
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from homeassistant.util import dt as dt_util

from custom_components.alpha_ems_manager import coordinator as coordinator_module
from custom_components.alpha_ems_manager import sensor as sensor_module
from custom_components.alpha_ems_manager.coordinator import AlphaEmsCoordinator
from custom_components.alpha_ems_manager.diagnostics import (
    forecast_error_trend_diagnostics,
)
from custom_components.alpha_ems_manager.ems.forecast.error_trend import ErrorTrend
from custom_components.alpha_ems_manager.ems.forecast.score import ForecastScore


async def _no_ev_sessions():
    """The EV session store of a fresh install (#3572): no sessions, no snapshot."""
    return [], None


async def _no_plan_snapshots():
    """The plan snapshots of a fresh install (#3829): none stored."""
    return {}


async def _no_registered_kwh(*_args):
    """The registered kWh of a fresh install (#4212): nothing stored."""
    return {}


async def _no_open_run(*_args):
    """The open session build-up of a fresh install: nothing stored."""
    return [], [], None


class _Async:
    async def async_load(self, *args):
        return None


class _RuntimeStore(_Async):
    def __init__(self, doc):
        self.doc = doc

    def get(self, key):
        return self.doc.get(key)


def _stored(n: int) -> dict:
    trend = ErrorTrend()
    trend.set_active("load", "load_champion")
    trend.record(
        "load",
        "load_champion",
        dt_util.now().date(),
        ForecastScore(0.2, 5.0, 0.0, 0.0, 0.0, 1.0, n),
    )
    return trend.to_dict()


async def _no_overlay() -> None:
    return None


def _close_background_task(hass, coro, name):
    coro.close()


class _FakePriceStore(_Async):
    def __init__(self, *args, **kwargs):
        pass

    async def async_run(self):
        return None


def _setup(doc: dict):
    coord = SimpleNamespace(
        store=SimpleNamespace(async_load=_Async().async_load, execution_revisions={}),
        history=_Async(),
        runtime_store=_RuntimeStore(doc),
        evidence_store=_Async(),
        # The overlay file is loaded through the hass background task (setup).
        hass=SimpleNamespace(
            async_create_background_task=lambda coro, name: coro.close()
        ),
        entry=SimpleNamespace(
            entry_id="e", async_create_background_task=_close_background_task
        ),
        _async_load_correction_overlay=_no_overlay,
        _async_role_backfill_overlay=_no_overlay,
        _backfill_entity_id=None,
        _backfill_blocked_reason=None,
        _seed_own_prices=lambda: None,
        _restore_pv_off_claim=lambda: None,
        forecast_error_trend=ErrorTrend(),  # what __init__ creates
        config=SimpleNamespace(
            own_price_source_order=(),
            entsoe_token="",
            has_pv=True,
            price_retention_days=1,
        ),
        _restore_floor_hold=lambda now: None,
        _restore_diagnostics_counters=lambda: None,
        _start_register_probe=lambda: None,
        _ev_session_store=SimpleNamespace(
            async_load_state=_no_ev_sessions,
            async_load_plan_snapshots=_no_plan_snapshots,
            async_load_registered_kwh=_no_registered_kwh,
            async_load_open_run=_no_open_run,
        ),
        _ev_payload_key=lambda: (),
    )
    with (
        patch.object(coordinator_module, "PriceStore", _FakePriceStore),
        patch.object(coordinator_module, "PriceBackfill", _FakePriceStore),
        # The own price service is always built; this fake has no hass for it.
        patch.object(coordinator_module, "async_get_clientsession", MagicMock()),
        patch.object(coordinator_module, "PriceHttpClient", MagicMock()),
        patch.object(coordinator_module, "PriceService", MagicMock()),
    ):
        asyncio.run(AlphaEmsCoordinator.async_prepare(coord))
    return coord


def _reliability(coord):
    desc = next(
        d
        for d in sensor_module._expectation_descriptions({}, coord)
        if d.key == "forecast_reliability"
    )
    return desc.value_fn(coord), desc.attributes_fn(coord)


def test_stored_trend_is_visible_to_sensor_and_diagnostics_after_setup():
    coord = _setup({"forecast_error_trend": _stored(96)})
    value, attrs = _reliability(coord)
    assert value == 95.0
    assert attrs["unavailable_reason"] is None
    diag = forecast_error_trend_diagnostics(coord)
    assert diag["active"] == {"load": "load_champion"}
    assert "load_champion" in diag["quantities"]["load"]


def test_empty_store_names_the_missing_challenger_forecast():
    coord = _setup({})
    value, attrs = _reliability(coord)
    assert value is None
    assert attrs["unavailable_reason"] == "no_challenger_forecast"
    diag = forecast_error_trend_diagnostics(coord)
    assert diag["active"] == {} and diag["quantities"] == {}
    assert "base load" in diag["basis"]


def test_stored_trend_below_the_threshold_reports_too_few_samples():
    coord = _setup({"forecast_error_trend": _stored(95)})
    value, attrs = _reliability(coord)
    assert value is None
    assert attrs["unavailable_reason"] == "too_few_samples"


def test_coordinator_owns_a_runtime_store_that_is_flushed_on_shutdown():
    assert "self.runtime_store = EmsRuntimeStore(" in inspect.getsource(
        AlphaEmsCoordinator.__init__
    )
    assert "runtime_store.async_flush()" in inspect.getsource(
        AlphaEmsCoordinator.async_shutdown_store
    )


def test_split_trend_day_with_nan_survives_persist_restore_and_reload():
    import json
    import math

    from custom_components.alpha_ems_manager.ems.forecast.state import LearnedState
    from custom_components.alpha_ems_manager.ems_runtime.learned import (
        TREND_DAY_KEY,
    )
    from custom_components.alpha_ems_manager.ems_runtime.load_challenge import (
        LoadScoreDay,
    )

    day = dt_util.now().date()
    acc = LoadScoreDay(day, split=True)
    for q in range(40):
        acc.add(1.0, 1.5, math.nan if q < 10 else 0.5)
    state = LearnedState(extra={TREND_DAY_KEY: acc.to_dict()})
    restored = LearnedState.from_dict(json.loads(json.dumps(state.to_dict())))
    back = LoadScoreDay.from_dict(restored.extra[TREND_DAY_KEY])
    assert back.split is True and math.isnan(back.challenger[0])
    s_champ, s_chall = back.scores_split()
    assert (s_champ.n, s_chall.n) == (40, 30)
