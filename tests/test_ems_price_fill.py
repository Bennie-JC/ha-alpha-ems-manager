"""LP price series extended with the local price forecast after supplier prices."""

from __future__ import annotations

import dataclasses
import logging
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from custom_components.alpha_ems_manager import ems_runner
from custom_components.alpha_ems_manager.ems.forecast.price import PriceForecaster
from custom_components.alpha_ems_manager.ems.forecast.state import LearnedState
from custom_components.alpha_ems_manager.ems.tariffs.from_options import (
    options_from_mapping,
    prices_for_quarters,
)
from custom_components.alpha_ems_manager.ems_bridge import (
    MAX_STEPS,
    NO_PRICES,
    OK,
    build_problem_inputs,
)

from .test_ems_shadow_runner import (
    CONFIG_FIELDS,
    NOW,
    TODAY,
    TZ,
    _view,
    no_registry_cache,  # noqa: F401
)

STEP = timedelta(minutes=15)
TARIFF = {
    "tariff_rules_from": "2027-01-01",
    "energy_tax_eur_kwh": 0.1,
    "export_tax_refund_eur_kwh": 0.02,
}
FIRST = datetime(2027, 1, 5, 9, 0, tzinfo=UTC)  # 10:00 local, the quarter of NOW


def _market(ts: datetime) -> float:
    return 0.1 + 0.02 * ((ts.hour + ts.minute // 15) % 6)


def _history(days: int = 8) -> dict[datetime, float]:
    start = FIRST - timedelta(days=days)
    return {start + STEP * i: _market(start + STEP * i) for i in range(days * 96)}


def _view_with_supplier(k: int, history=None, hole_at: int | None = None):
    """A view whose supplier prices cover ``k`` quarters from the current one."""
    view = _view()
    kept = {}
    for day, forecast in view.price_forecasts.items():
        ivs = []
        for iv in forecast.intervals:
            n = (iv.start_utc - FIRST) // STEP
            if not 0 <= n < k:
                continue
            if hole_at is not None and n == hole_at:
                continue
            ivs.append(iv)
        kept[day] = dataclasses.replace(forecast, intervals=tuple(ivs))
    known = history if history is not None else _history()
    return dataclasses.replace(view, price_forecasts=kept, price_history=known)


def _snap(view, **opts):
    cfg = SimpleNamespace(**{**CONFIG_FIELDS, **TARIFF, **opts})
    return ems_runner.snapshot_from_refresh(SimpleNamespace(config=cfg), NOW, view)


def test_full_supplier_coverage_is_untouched_and_flags_are_false():
    view = _view()
    # A third supplier day so the supplier series covers all 192 quarters.
    day3 = TODAY + timedelta(days=2)
    tomorrow = view.price_forecasts[TODAY + timedelta(days=1)]
    shifted = tuple(
        dataclasses.replace(
            iv,
            start_utc=iv.start_utc + timedelta(days=1),
            end_utc=iv.end_utc + timedelta(days=1),
            source_day=day3,
        )
        for iv in tomorrow.intervals
    )
    forecasts = {
        **view.price_forecasts,
        day3: dataclasses.replace(tomorrow, intervals=shifted, target_day=day3),
    }
    view = dataclasses.replace(view, price_forecasts=forecasts)
    base = _snap(view)
    full = _snap(dataclasses.replace(view, price_history=_history()))
    assert len(base.import_prices) >= MAX_STEPS
    assert full.import_prices == base.import_prices
    assert full.export_prices == base.export_prices
    assert not any(full.price_low_confidence)
    assert len(full.price_low_confidence) == len(full.import_prices)


def test_extension_adds_the_mapped_p50_and_flags_exactly_the_added_quarters():
    k = 20
    view = _view_with_supplier(k)
    legacy = _snap(dataclasses.replace(view, price_history={}))
    snap = _snap(view)
    assert len(snap.import_prices) == MAX_STEPS == len(snap.export_prices)
    assert snap.import_prices[:k] == legacy.import_prices[:k]
    assert snap.export_prices[:k] == legacy.export_prices[:k]
    assert snap.price_low_confidence == (False,) * k + (True,) * (MAX_STEPS - k)
    series = (
        PriceForecaster()
        .extend(view.price_history, FIRST + STEP * MAX_STEPS, NOW, TZ)
        .series
    )
    # NOW (10:07) floors to FIRST.
    starts = [FIRST + STEP * i for i in range(k, MAX_STEPS)]
    imp, exp = prices_for_quarters(
        list(series.p50[k:MAX_STEPS]), starts, options_from_mapping(TARIFF), TZ
    )
    assert list(snap.import_prices[k:]) == imp
    assert list(snap.export_prices[k:]) == exp


def test_interior_hole_still_truncates_and_nothing_after_it_is_filled():
    view = _view_with_supplier(40, hole_at=10)
    snap = _snap(view)
    assert len(snap.import_prices) == 10
    assert not any(snap.price_low_confidence)


@pytest.mark.parametrize("case", ["no_history", "no_supplier"])
def test_no_fill_cases_behave_as_today(case):
    view = _view_with_supplier(20)
    opts = {}
    if case == "no_history":
        view = dataclasses.replace(view, price_history={})
    elif case == "no_supplier":
        view = _view_with_supplier(0)
    snap = _snap(view, **opts)
    assert len(snap.import_prices) == (0 if case == "no_supplier" else 20)
    assert not any(snap.price_low_confidence)


def test_empty_rules_date_fills_with_automatic_rules():
    snap = _snap(_view_with_supplier(20), tariff_rules_from="")
    assert len(snap.import_prices) == MAX_STEPS
    assert snap.import_prices != snap.export_prices


def test_a_raising_extend_keeps_the_supplier_series_and_warns(monkeypatch, caplog):
    def boom(self, **kwargs):
        raise ValueError("nope")

    monkeypatch.setattr(PriceForecaster, "extend", boom)
    with caplog.at_level(logging.WARNING):
        snap = _snap(_view_with_supplier(20))
    assert len(snap.import_prices) == 20
    assert not any(snap.price_low_confidence)
    assert "price extension failed" in caplog.text


def test_short_supplier_series_now_yields_a_plan_instead_of_no_prices():
    view = _view_with_supplier(30)
    without = dataclasses.replace(view, price_history={})
    # 30 quarters is above the floor: a short plan, no extension needed.
    assert build_problem_inputs(_snap(without)).reason == OK
    below = dataclasses.replace(_view_with_supplier(7), price_history={})
    assert build_problem_inputs(_snap(below)).reason == NO_PRICES
    # The load and PV forecasts of the test view end with tomorrow (152 quarters).
    assert build_problem_inputs(_snap(view)).reason == OK


@pytest.mark.usefixtures("no_registry_cache")
def test_runner_reports_price_fill_counts_and_enum(monkeypatch):
    import asyncio

    from .test_ems_shadow_runner import _coordinator

    coord = _coordinator()
    coord.entry = SimpleNamespace(entry_id="test-entry", data={}, options={})
    coord.config = SimpleNamespace(**{**CONFIG_FIELDS, **TARIFF})
    # Production always sets the learned state (the coordinator __init__ default).
    coord.ems_learned = LearnedState()
    # The fake hass has no event loop; a retry timer is irrelevant to this test.
    monkeypatch.setattr(ems_runner, "async_call_later", lambda *a, **k: lambda: None)
    runner = coord.ems_shadow
    asyncio.run(runner.async_run(coord, NOW, _view_with_supplier(20)))
    fill = runner.price_fill
    assert fill["filled_quarters"] == MAX_STEPS - 20
    assert fill["total_quarters"] == MAX_STEPS
    assert fill["source"] == "local_forecast"
    assert fill["source"] != "none"
    assert fill["prices_estimated"] is True
    assert fill["first_estimated_start"] == (FIRST + STEP * 20).isoformat()
    assert fill["forecast_first_start"] == (FIRST + STEP * 20).isoformat()
    assert fill["forecast_last_start"] == (FIRST + STEP * (MAX_STEPS - 1)).isoformat()
    assert fill["supplier_series_end"] == (FIRST + STEP * 20).isoformat()
    assert fill["filled_with_published_market"] == 0
    assert fill["supplier_today_state"] in {"available", "unavailable"}
    asyncio.run(runner.async_run(coord, NOW, _view_with_supplier(20, history={})))
    assert {k: runner.price_fill[k] for k in ("filled_quarters", "total_quarters")} == {
        "filled_quarters": 0,
        "total_quarters": 20,
    }
    assert runner.price_fill["source"] == "supplier"
    assert runner.price_fill["source"] != "none"
    assert runner.price_fill["prices_estimated"] is False
    assert runner.price_fill["first_estimated_start"] is None
    assert runner.price_fill["forecast_first_start"] is None
    assert runner.price_fill["forecast_last_start"] is None
    assert runner.price_fill["filled_with_published_market"] == 0
    assert runner.price_fill["supplier_series_end"] == (FIRST + STEP * 20).isoformat()


def test_extend_prices_respects_the_horizon():
    k = 20
    view = _view_with_supplier(k)
    cfg = SimpleNamespace(**{**CONFIG_FIELDS, **TARIFF})
    by_start = {
        iv.start_utc: iv for f in view.price_forecasts.values() for iv in f.intervals
    }
    imports = [0.3] * k
    exports = [0.1] * k
    default = ems_runner._extend_prices(
        cfg, view, NOW, FIRST, by_start, imports, exports
    )
    explicit = ems_runner._extend_prices(
        cfg, view, NOW, FIRST, by_start, imports, exports, MAX_STEPS
    )
    assert default == explicit
    assert len(default[0]) == MAX_STEPS - k
    longer = ems_runner._extend_prices(
        cfg, view, NOW, FIRST, by_start, imports, exports, 384
    )
    assert len(longer[0]) == len(longer[1]) == 384 - k
    assert longer[0][: MAX_STEPS - k] == default[0]
    covered = ems_runner._extend_prices(
        cfg, view, NOW, FIRST, by_start, [0.3] * 192, [0.1] * 192, 192
    )
    assert covered == ([], [])


def test_only_the_remaining_supplier_day_gives_95_prices_and_a_plan():
    # 00:15 equivalent: 95 supplier quarters, no price history, no extension.
    view = _view_with_supplier(95, history={})
    snap = _snap(view)
    assert len(snap.import_prices) == 95
    assert not any(snap.price_low_confidence)
    result = build_problem_inputs(snap)
    assert result.reason == OK and result.inputs is not None
    assert result.inputs.problem.steps == 95


def test_snapshot_blocks_trading_for_a_supplier_without_a_profile():
    view = _view()
    code = "unconfirmed_supplier_profile"
    base = _snap(view)
    assert code not in base.tariff_reasons
    unresolved = _snap(view, supplier_id="no_such_supplier", contract_id="no_contract")
    assert unresolved.tariffs_confirmed is False
    assert unresolved.tariff_global_block is True
    assert code in unresolved.tariff_reasons
    # a supplier without a contract is not "configured": assessment unchanged
    half = _snap(view, supplier_id="no_such_supplier")
    assert half.tariff_reasons == base.tariff_reasons
    assert half.tariffs_confirmed == base.tariffs_confirmed


def _equal_prices(monkeypatch):
    """Make the runner's tariff pricing return equal import and export series."""
    monkeypatch.setattr(
        ems_runner,
        "_tariff_prices",
        lambda cfg, view, first, by_start, imports, exports: (imports, imports),
    )


def _shifted(view, days: int):
    """The same view ``days`` later (negative: earlier), keyed by the new dates."""
    delta = timedelta(days=days)
    forecasts = {}
    for day, forecast in view.price_forecasts.items():
        ivs = tuple(
            dataclasses.replace(
                iv,
                start_utc=iv.start_utc + delta,
                end_utc=iv.end_utc + delta,
                source_day=iv.source_day + delta,
            )
            for iv in forecast.intervals
        )
        forecasts[day + delta] = dataclasses.replace(forecast, intervals=ivs)
    return dataclasses.replace(
        view, today=view.today + delta, price_forecasts=forecasts
    )


def test_snapshot_flags_equal_prices_after_netting(monkeypatch):
    _equal_prices(monkeypatch)
    snap = _snap(_view_with_supplier(8, history={}))
    assert "import_equals_export" in snap.tariff_reasons
    assert snap.tariffs_confirmed is False


def test_snapshot_accepts_equal_prices_during_netting(monkeypatch):
    _equal_prices(monkeypatch)
    view = _shifted(_view_with_supplier(8, history={}), -10)
    cfg = SimpleNamespace(**{**CONFIG_FIELDS, **TARIFF})
    snap = ems_runner.snapshot_from_refresh(
        SimpleNamespace(config=cfg), NOW - timedelta(days=10), view
    )
    assert len(snap.import_prices) >= 8
    assert "import_equals_export" not in snap.tariff_reasons


def test_snapshot_flags_equal_prices_once_the_window_crosses_netting_end(
    monkeypatch,
):
    # Starts 2026-12-31 10:07 local; the window runs past midnight into 2027.
    _equal_prices(monkeypatch)
    view = _shifted(_view_with_supplier(96, history={}), -5)
    cfg = SimpleNamespace(**{**CONFIG_FIELDS, **TARIFF})
    snap = ems_runner.snapshot_from_refresh(
        SimpleNamespace(config=cfg), NOW - timedelta(days=5), view
    )
    assert len(snap.import_prices) == 96
    assert "import_equals_export" in snap.tariff_reasons


CONFIRMED = {"confirmations": [{"version": 1, "valid_from": "2026-01-01"}]}


def _edge_registry(monkeypatch, valid_to: str):
    """A synthetic registry with one profile valid until ``valid_to`` (exclusive)."""
    from custom_components.alpha_ems_manager.ems.tariffs.registry import (
        load_registry,
    )
    from custom_components.alpha_ems_manager.ems_runtime import registry_notice

    profile = {
        "supplier_id": "s",
        "contract_id": "c",
        "valid_from": "2026-01-01",
        "valid_to": valid_to,
        "version": 1,
        "source": {
            "url": "https://example.invalid/t",
            "retrieved_at": "2026-11-30",
            "doc_date": None,
        },
        "resolution": "quarter",
        "battery_double_tax": "unknown",
        "components": [
            {
                "kind": "purchase_markup",
                "value": 0.01,
                "unit": "eur_per_kwh",
                "incl_vat": True,
                "condition": None,
                "confirmed": True,
                "source_url": "https://example.invalid/proof",
                "source_date": "2026-11-01",
                "note": None,
            }
        ],
    }
    registry = load_registry(
        {
            "schema_version": 1,
            "data_version": 1,
            "generated_at": "2026-12-01T08:00:00+00:00",
            "profiles": [profile],
        }
    )
    monkeypatch.setattr(registry_notice, "_BUNDLED", registry)


def test_snapshot_blocks_only_the_quarters_after_the_profile_ends(monkeypatch):
    _edge_registry(monkeypatch, valid_to="2027-01-06")
    snap = _snap(_view(), supplier_id="s", contract_id="c", user_terms=CONFIRMED)
    n = len(snap.import_prices)
    assert len(snap.tariff_blocked_steps) == n
    local = [(FIRST + STEP * i).astimezone(TZ).date() for i in range(n)]
    assert snap.tariff_blocked_steps == tuple(d > TODAY for d in local)
    assert any(snap.tariff_blocked_steps) and not all(snap.tariff_blocked_steps)
    assert "no_profile_for_date" in snap.tariff_reasons
    assert snap.tariffs_confirmed is False
    # only the quarters are blocked, no reason that covers the whole window
    assert snap.tariff_global_block is False


def test_snapshot_mask_is_all_clear_when_the_profile_covers_the_window(monkeypatch):
    _edge_registry(monkeypatch, valid_to="2027-12-31")
    snap = _snap(_view(), supplier_id="s", contract_id="c", user_terms=CONFIRMED)
    assert snap.tariff_blocked_steps == (False,) * len(snap.import_prices)
    assert "no_profile_for_date" not in snap.tariff_reasons


def test_snapshot_blocks_quarters_of_an_incomplete_profile_per_step(monkeypatch):
    # The profile covers every date (the timeline resolves it) but lacks a
    # mandatory component: its dates are unresolved, so every quarter blocks at
    # step level, with no window-wide reason.
    from custom_components.alpha_ems_manager.ems_runtime import registry_notice

    _edge_registry(monkeypatch, valid_to="2027-12-31")
    real = registry_notice.profile_terms_excl_vat
    monkeypatch.setattr(
        registry_notice,
        "profile_terms_excl_vat",
        lambda profile: dataclasses.replace(
            real(profile), missing=("purchase_markup",)
        ),
    )
    snap = _snap(_view(), supplier_id="s", contract_id="c", user_terms=CONFIRMED)
    assert snap.tariff_blocked_steps == (True,) * len(snap.import_prices)
    assert "no_profile_for_quarter" in snap.tariff_reasons
    assert snap.tariffs_confirmed is False
    assert snap.tariff_global_block is False


def test_padded_from_index_marks_the_first_padded_quarter():
    k = 20  # tomorrow partly published: only the later quarters are padded
    snap = _snap(_view_with_supplier(k))
    assert snap.padded_from_index == k
    assert snap.price_low_confidence[k - 1] is False
    assert snap.price_low_confidence[k] is True


def test_padded_from_index_is_none_without_padding():
    snap = _snap(_view_with_supplier(20, history={}))
    assert snap.padded_from_index is None


def _with_market(view, n_from: int, count: int):
    quarters = tuple((FIRST + STEP * i, 0.12) for i in range(n_from, n_from + count))
    return dataclasses.replace(view, market_quarters=quarters)


def test_filled_with_published_market_counts_non_contiguous_stored_quarters():
    # A stored quarter after a gap in the store is still forecast-filled.
    n = 20
    view = _view_with_supplier(n)
    quarters = tuple((FIRST + STEP * i, 0.12) for i in (n + 3, n + 4))
    snap = _snap(dataclasses.replace(view, market_quarters=quarters))
    assert snap.filled_with_published_market == 2
    assert snap.supplier_series_end == FIRST + STEP * n


def test_published_quarters_are_priced_not_filled():
    n, k = 20, 9
    snap = _snap(_with_market(_view_with_supplier(n), n, k))
    assert snap.supplier_series_end == FIRST + STEP * (n + k)
    assert snap.filled_with_published_market == 0
    assert snap.padded_from_index == n + k
    assert snap.price_low_confidence == (False,) * (n + k) + (True,) * (
        MAX_STEPS - n - k
    )


def test_published_quarters_are_bounded_by_the_horizon():
    n = 20
    snap = _snap(_with_market(_view_with_supplier(n), n, 500))
    assert len(snap.import_prices) == MAX_STEPS
    assert not any(snap.price_low_confidence)
    assert snap.padded_from_index is None


def test_market_quarters_before_the_series_end_are_not_counted():
    n = 20
    snap = _snap(_with_market(_view_with_supplier(n), 0, n))
    assert snap.filled_with_published_market == 0
    assert snap.padded_from_index == n


def test_empty_market_quarters_give_zero():
    snap = _snap(_view_with_supplier(20))
    assert snap.filled_with_published_market == 0


def test_forecast_first_and_last_start_are_the_filled_range():
    n = 20
    snap = _snap(_view_with_supplier(n))
    assert snap.forecast_first_start == FIRST + STEP * n
    assert snap.forecast_last_start == FIRST + STEP * (MAX_STEPS - 1)


def test_no_fill_has_no_forecast_starts():
    snap = _snap(dataclasses.replace(_view_with_supplier(20), price_history={}))
    assert snap.forecast_first_start is None
    assert snap.forecast_last_start is None


def test_supplier_tomorrow_state_follows_the_supplier_flag():
    view = _view_with_supplier(20)
    today = view.price_forecasts[TODAY]
    down = dataclasses.replace(today, today_available=True, tomorrow_available=False)
    up = dataclasses.replace(today, today_available=True, tomorrow_available=True)
    snap = _snap(
        dataclasses.replace(view, price_forecasts={**view.price_forecasts, TODAY: down})
    )
    assert snap.supplier_tomorrow_state == "unavailable"
    assert snap.supplier_today_state == "available"
    snap = _snap(
        dataclasses.replace(view, price_forecasts={**view.price_forecasts, TODAY: up})
    )
    assert snap.supplier_tomorrow_state == "available"


@pytest.mark.parametrize("confirmed", [True, False])
def test_published_day_replaces_the_forecast_when_the_supplier_ends(confirmed):
    n, k = 20, 96
    opts = {} if confirmed else {"supplier_id": "s", "contract_id": "c"}
    view = _with_market(_view_with_supplier(n), n, k)
    snap = _snap(view, **opts)
    forecast_only = _snap(_view_with_supplier(n), **opts)
    starts = [FIRST + STEP * i for i in range(n, n + k)]
    imp, exp = prices_for_quarters([0.12] * k, starts, options_from_mapping(TARIFF), TZ)
    assert not any(snap.price_low_confidence[: n + k])
    assert all(snap.price_low_confidence[n + k :])
    assert snap.filled_with_published_market == 0
    if confirmed:
        assert list(snap.import_prices[n : n + k]) == imp
        assert list(snap.export_prices[n : n + k]) == exp
    # The supplier run itself is untouched.
    assert snap.import_prices[:n] == forecast_only.import_prices[:n]


def test_published_price_equals_the_supplier_path_for_the_same_market_price():
    k = 12
    full = _view_with_supplier(k)
    market = {
        iv.start_utc: iv.market_price_eur_kwh
        for f in full.price_forecasts.values()
        for iv in f.intervals
    }
    quarters = tuple((FIRST + STEP * i, market[FIRST + STEP * i]) for i in range(1, k))
    stored = _snap(
        dataclasses.replace(_view_with_supplier(1), market_quarters=quarters)
    )
    supplier = _snap(full)
    assert stored.import_prices[:k] == pytest.approx(supplier.import_prices[:k])
    assert stored.export_prices[:k] == pytest.approx(supplier.export_prices[:k])


def test_supplier_prices_win_over_store_prices():
    n = 20
    plain = _snap(_view_with_supplier(n))
    stored = _snap(
        dataclasses.replace(
            _view_with_supplier(n),
            market_quarters=tuple((FIRST + STEP * i, 9.0) for i in range(0, n)),
        )
    )
    assert stored.import_prices[:n] == plain.import_prices[:n]


def test_interior_hole_adds_no_published_quarters():
    view = _with_market(_view_with_supplier(40, hole_at=10), 10, 30)
    snap = _snap(view)
    assert len(snap.import_prices) == 10
    assert not any(snap.price_low_confidence)


def test_empty_market_quarters_leave_the_series_unchanged():
    n = 20
    view = _view_with_supplier(n)
    assert _snap(dataclasses.replace(view, market_quarters=())) == _snap(view)


def _local_days(history) -> int:
    """Distinct local calendar days the history touches (what the model counts)."""
    return len({ts.astimezone(TZ).date() for ts in history})


def _fill_args(view, k):
    cfg = SimpleNamespace(**{**CONFIG_FIELDS, **TARIFF})
    by_start = {
        iv.start_utc: iv for f in view.price_forecasts.values() for iv in f.intervals
    }
    return cfg, view, NOW, FIRST, by_start, [0.3] * k, [0.1] * k


@pytest.mark.parametrize(
    ("days", "mode", "quality"), [(3, "flat", "low"), (8, "profile", "ok")]
)
def test_info_reports_flat_or_profile_and_the_history_days(days, mode, quality):
    view = _view_with_supplier(20, history=_history(days))
    days = _local_days(view.price_history)
    info: dict = {}
    result = ems_runner._extend_prices(*_fill_args(view, 20), MAX_STEPS, info)
    assert len(result) == 2 and len(result[0]) == MAX_STEPS - 20
    assert info == {
        "forecast_mode": mode,
        "forecast_history_days": days,
        "forecast_quality": quality,
    }
    record = ems_runner._fill_record(_snap(view))
    assert record["forecast_mode"] == mode
    assert record["forecast_history_days"] == days
    assert record["forecast_quality"] == quality


def test_price_forecast_days_defaults_to_zero():
    from custom_components.alpha_ems_manager.ems.forecast.price import PriceForecast

    result = PriceForecaster().extend(_history(8), FIRST + STEP * 40, NOW, TZ)
    assert result.days == _local_days(_history(8)) > 0
    assert PriceForecast(result.series, "ok", result.last_published).days == 0


@pytest.mark.parametrize(
    "case",
    [
        "no_history",
        "horizon_covered",
        "no_imports",
        "interior_hole",
        "no_tariff",
        "raises",
    ],
)
def test_info_is_none_when_no_extension_happens(case, monkeypatch):
    view = _view_with_supplier(20)
    k = 20
    if case == "no_history":
        view = dataclasses.replace(view, price_history={})
    elif case == "horizon_covered":
        k = MAX_STEPS
    elif case == "no_imports":
        k = 0
    elif case == "interior_hole":
        view, k = _view_with_supplier(40, hole_at=10), 10
    elif case == "no_tariff":
        monkeypatch.setattr(ems_runner, "_tariff_options", lambda *a, **kw: None)
    elif case == "raises":

        def boom(self, **kwargs):
            raise ValueError("nope")

        monkeypatch.setattr(PriceForecaster, "extend", boom)
    info = {"forecast_mode": "stale"}
    ems_runner._extend_prices(*_fill_args(view, k), MAX_STEPS, info)
    assert info == {
        "forecast_mode": "none",
        "forecast_history_days": None,
        "forecast_quality": None,
    }


@pytest.mark.usefixtures("no_registry_cache")
def test_runner_price_fill_reports_the_forecast_mode(monkeypatch):
    import asyncio

    from .test_ems_shadow_runner import _coordinator

    coord = _coordinator()
    coord.entry = SimpleNamespace(entry_id="test-entry", data={}, options={})
    coord.config = SimpleNamespace(**{**CONFIG_FIELDS, **TARIFF})
    coord.ems_learned = LearnedState()
    monkeypatch.setattr(ems_runner, "async_call_later", lambda *a, **k: lambda: None)
    runner = coord.ems_shadow
    asyncio.run(runner.async_run(coord, NOW, _view_with_supplier(20, _history(3))))
    assert runner.price_fill["forecast_mode"] == "flat"
    assert runner.price_fill["forecast_quality"] == "low"
    assert runner.price_fill["forecast_history_days"] == _local_days(_history(3))
    asyncio.run(runner.async_run(coord, NOW, _view_with_supplier(20, _history(8))))
    assert runner.price_fill["forecast_mode"] == "profile"
    assert runner.price_fill["forecast_history_days"] == _local_days(_history(8))
    asyncio.run(runner.async_run(coord, NOW, _view_with_supplier(20, history={})))
    assert runner.price_fill["forecast_mode"] == "none"
    assert runner.price_fill["forecast_history_days"] is None
    assert runner.price_fill["forecast_quality"] is None


def _shadow_series(published: float, estimated: float, n_pub=96, n_est=96):
    return [published] * n_pub + [estimated] * n_est


def test_shadow_figures_for_96_published_and_96_estimated():
    from custom_components.alpha_ems_manager.ems.forecast.estimated_cap import (
        estimated_cap_shadow,
    )

    shadow = estimated_cap_shadow(_shadow_series(0.2732, 0.3285), 96)
    assert shadow == {
        "estimated_quarters": 96,
        "estimated_mean_eur_kwh": 0.3285,
        "capped_mean_eur_kwh": 0.2732,
        "reference_mean_eur_kwh": 0.2732,
        "quarters_lowered": 96,
    }


def test_shadow_is_none_without_estimated_quarters_and_scalar_only():
    import json

    from custom_components.alpha_ems_manager.ems.forecast.estimated_cap import (
        estimated_cap_shadow,
    )

    assert estimated_cap_shadow([0.2] * 96, 96) is None
    assert estimated_cap_shadow([], 0) is None
    # No published reference one day earlier: nothing lowered, no reference mean.
    short = estimated_cap_shadow([0.2] * 20 + [0.4] * 10, 20)
    assert short["reference_mean_eur_kwh"] is None
    assert short["quarters_lowered"] == 0
    assert short["capped_mean_eur_kwh"] == short["estimated_mean_eur_kwh"] == 0.4
    assert all(not isinstance(v, (list, dict)) for v in short.values())
    json.dumps(short)


@pytest.mark.usefixtures("no_registry_cache")
@pytest.mark.parametrize("cap", [False, True])
def test_runner_reports_the_same_shadow_with_the_option_on_and_off(monkeypatch, cap):
    import asyncio

    from .test_ems_shadow_runner import _coordinator

    coord = _coordinator()
    coord.entry = SimpleNamespace(entry_id="test-entry", data={}, options={})
    coord.config = SimpleNamespace(
        **{**CONFIG_FIELDS, **TARIFF, "estimated_price_cap": cap}
    )
    coord.ems_learned = LearnedState()
    monkeypatch.setattr(ems_runner, "async_call_later", lambda *a, **k: lambda: None)
    runner = coord.ems_shadow
    asyncio.run(runner.async_run(coord, NOW, _view_with_supplier(150)))
    shadow = runner.price_fill["estimated_cap_shadow"]
    assert shadow["estimated_quarters"] == runner.price_fill["filled_quarters"]
    assert shadow["estimated_quarters"] == MAX_STEPS - 150
    assert shadow["quarters_lowered"] >= 0
    assert shadow["capped_mean_eur_kwh"] <= shadow["estimated_mean_eur_kwh"]
    # Option on or off, the same figures: keep them for the comparison below.
    _SHADOWS[cap] = shadow
    if len(_SHADOWS) == 2:
        assert _SHADOWS[True] == _SHADOWS[False]


_SHADOWS: dict = {}
