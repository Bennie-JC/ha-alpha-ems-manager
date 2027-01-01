"""The shadow runner's LP PV series: learned correction with a legacy fallback."""

from __future__ import annotations

import copy
import dataclasses
import logging
import math
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager import ems_history, ems_runner
from custom_components.alpha_ems_manager.ems.forecast.pv import (
    FACTOR_MAX,
    ArrayCorrection,
)
from custom_components.alpha_ems_manager.ems.forecast.state import LearnedState
from custom_components.alpha_ems_manager.pv_forecast import PvForecast
from custom_components.alpha_ems_manager.quarter import QuarterResult
from tests.tariff_fixtures import confirmed_tariffs  # noqa: F401
from tests.test_ems_shadow_runner import (
    NOW,
    TODAY,
    TOMORROW,
    TZ,
    _coordinator,
    _view,
    no_registry_cache,  # noqa: F401
)

COUNT = 96
SUN = range(32, 64)  # 08:00 up to 16:00 local


def _pv(day, p10=None, p90=None) -> PvForecast:
    mid = tuple(0.3 if i in SUN else 0.0 for i in range(COUNT))
    low = tuple(0.2 if i in SUN else 0.0 for i in range(COUNT)) if p10 is None else p10
    high = tuple(0.4 if i in SUN else 0.0 for i in range(COUNT)) if p90 is None else p90
    return PvForecast(
        target_day=day,
        tz_key="Europe/Amsterdam",
        interval_count=COUNT,
        intervals=mid,
        p10=low,
        p90=high,
    )


def _banded_view(**kwargs):
    view = _view()
    return dataclasses.replace(
        view, pv_forecasts={TODAY: _pv(TODAY, **kwargs), TOMORROW: _pv(TOMORROW)}
    )


def _state(midday: float = 1.2) -> dict:
    corr = ArrayCorrection()
    corr._factors = {"total": {"midday": midday}}
    return corr.to_dict()


def _coord(pv: dict | None):
    coord = _coordinator()
    coord.ems_learned = LearnedState(pv=pv or {})
    return coord


def _snapshot(coord, view, sources=None):
    return ems_runner.snapshot_from_refresh(coord, NOW, view, sources)


def _factor(index: int) -> float:
    hour = (index // 4) % 24  # the series spans today and tomorrow
    return 1.2 if 11 <= hour < 15 else 1.0


def test_corrected_series_scales_p50_and_keeps_the_bands():
    view = _banded_view()
    sources: dict[str, str] = {}
    snap = _snapshot(_coord(_state()), view, sources)
    legacy = _snapshot(_coord(None), view)
    assert sources["pv"] == "corrected"
    pv, base = snap.pv_forecast, legacy.pv_forecast
    assert len(pv.p50) == len(base.p50)
    for i, (lo, mid, hi) in enumerate(zip(pv.p10, pv.p50, pv.p90, strict=True)):
        assert mid == pytest.approx(base.p50[i] * _factor(i))
        assert lo <= mid <= hi
        assert lo >= 0.0
    rows = list(zip(pv.p10, pv.p50, pv.p90, strict=True))
    assert any(lo < mid < hi for lo, mid, hi in rows)
    # Solcast bands scaled by the same factor (single array: rho is irrelevant).
    midday = 12 * 4
    assert pv.p10[midday] == pytest.approx(0.2 * 1.2)
    assert pv.p90[midday] == pytest.approx(0.4 * 1.2)


def test_night_quarters_stay_zero():
    pv = _snapshot(_coord(_state()), _banded_view()).pv_forecast
    for i in (0, 10, 20, 70, 90):
        assert pv.p10[i] == pv.p50[i] == pv.p90[i] == 0.0
    assert min(pv.p10 + pv.p50 + pv.p90) >= 0.0


def test_empty_state_equals_legacy_exactly():
    view = _banded_view()
    sources: dict[str, str] = {}
    snap = _snapshot(_coord(None), view, sources)
    plain = _snapshot(SimpleNamespace(config=_coordinator().config), view)
    assert snap.pv_forecast == plain.pv_forecast
    assert snap.pv_forecast.p10 == snap.pv_forecast.p50 == snap.pv_forecast.p90
    assert sources["pv"] == "legacy"


def test_state_without_factors_stays_legacy():
    sources: dict[str, str] = {}
    pending_only = ArrayCorrection().to_dict()
    _snapshot(_coord(pending_only), _banded_view(), sources)
    assert sources["pv"] == "legacy"


def test_missing_band_value_collapses_to_p50_without_raising():
    low = tuple(None if i == 40 else (0.2 if i in SUN else 0.0) for i in range(COUNT))
    high = tuple(None if i == 41 else (0.4 if i in SUN else 0.0) for i in range(COUNT))
    sources: dict[str, str] = {}
    pv = _snapshot(_coord(_state()), _banded_view(p10=low, p90=high), sources)
    pv = pv.pv_forecast
    assert sources["pv"] == "corrected"
    assert pv.p10[40] == pv.p50[40]  # P10 missing
    assert pv.p90[41] == pv.p50[41]  # P90 missing
    assert pv.p90[40] > pv.p50[40]  # the other band of that quarter stays


def test_band_length_mismatch_collapses_to_p50():
    pv = _snapshot(_coord(_state()), _banded_view(p10=(0.1,) * 5)).pv_forecast
    assert pv.p10[48] == pv.p50[48]
    assert pv.p90[48] > pv.p50[48]


def test_bands_on_the_wrong_side_of_p50_are_clamped():
    low = (0.5,) * COUNT  # above the P50 everywhere
    high = (0.0,) * COUNT  # below the P50 everywhere
    pv = _snapshot(_coord(_state()), _banded_view(p10=low, p90=high)).pv_forecast
    assert all(a <= b <= c for a, b, c in zip(pv.p10, pv.p50, pv.p90, strict=True))


def test_raising_correction_gives_legacy_and_warns(monkeypatch, caplog):
    class Bad:
        @staticmethod
        def combine(*args, **kwargs):
            raise RuntimeError("boom")

    monkeypatch.setattr(ems_history, "PvForecaster", Bad)
    view = _banded_view()
    sources: dict[str, str] = {}
    with caplog.at_level(logging.WARNING):
        snap = _snapshot(_coord(_state()), view, sources)
    assert sources["pv"] == "legacy"
    assert snap.pv_forecast == _snapshot(_coord(None), view).pv_forecast
    assert "corrected PV forecast failed" in caplog.text


def test_corrupt_state_gives_legacy():
    sources: dict[str, str] = {}
    _snapshot(_coord({"factors": {"total": {"midday": 1.2}}}), _banded_view(), sources)
    assert sources["pv"] == "legacy"


@pytest.mark.usefixtures("no_registry_cache")
def test_runner_exposes_pv_source():
    import asyncio

    for pv, expected in ((_state(), "corrected"), (None, "legacy")):
        coord = _coord(pv)
        asyncio.run(coord.ems_shadow.async_run(coord, NOW, _banded_view()))
        assert coord.ems_shadow.pv_source == expected


def test_issued_pv_by_quarter_holds_the_legacy_p50():
    issued = ems_history.issued_pv_by_quarter(_banded_view(), TZ)
    assert len(issued) == 2 * COUNT
    start = datetime(2027, 1, 5, 12, 0, tzinfo=TZ).astimezone(UTC)
    assert issued[start] == pytest.approx(0.3)


def test_teach_pv_quarter_closes_the_earlier_day_and_clamps():
    day1 = datetime(2026, 6, 1, 12, 0, tzinfo=TZ)
    state = ems_history.teach_pv_quarter({}, day1, 0.6, 0.5)
    state = ems_history.teach_pv_quarter(state, day1 + timedelta(minutes=15), 0.6, 0.5)
    assert not state["factors"]  # the day is still open
    day2 = day1 + timedelta(days=1)
    state = ems_history.teach_pv_quarter(state, day2, 0.1, 0.1)
    assert state["factors"]["total"]["midday"] == pytest.approx(0.7 + 0.3 * 1.2)
    # A huge ratio is clamped to the upper bound.
    day3 = day2 + timedelta(days=1)
    state = ems_history.teach_pv_quarter(state, day2, 100.0, 1.0)
    state = ems_history.teach_pv_quarter(state, day3, 0.0, 0.0)
    for _ in range(10):
        state = ems_history.teach_pv_quarter(state, day3, 50.0, 1.0)
        day3 += timedelta(days=1)
        state = ems_history.teach_pv_quarter(state, day3, 0.0, 0.0)
    assert state["factors"]["total"]["midday"] == pytest.approx(FACTOR_MAX)
    assert all(math.isfinite(v) for v in state["factors"]["total"].values())


def test_teach_pv_quarter_closed_returns_the_closed_day_and_stays_pure():
    day1 = datetime(2026, 6, 1, 9, 0, tzinfo=TZ)
    state, closed = ems_history.teach_pv_quarter_closed({}, day1, 0.5, 1.0)
    assert closed == []
    state, closed = ems_history.teach_pv_quarter_closed(
        state, day1 + timedelta(hours=4), 2.0, 1.0
    )
    assert closed == []
    before = copy.deepcopy(state)
    day2 = day1 + timedelta(days=1)
    new, closed = ems_history.teach_pv_quarter_closed(state, day2, 0.1, 0.1)
    assert state == before  # the input state is not mutated
    assert closed == [(day1.date(), [0.5, 2.0], [1.0, 1.0])]  # morning, afternoon
    assert new == ems_history.teach_pv_quarter(state, day2, 0.1, 0.1)
    # The same quarter again closes nothing (the day is already gone).
    _, again = ems_history.teach_pv_quarter_closed(new, day2, 0.1, 0.1)
    assert again == []


async def test_ingest_feeds_the_pv_correction(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    await hass.config.async_set_time_zone("Europe/Amsterdam")
    coordinator = setup_integration.runtime_data
    coordinator.ems_learned = LearnedState()
    starts = [
        datetime(2026, 6, 1, 10, 0, tzinfo=UTC),
        datetime(2026, 6, 1, 10, 15, tzinfo=UTC),
        datetime(2026, 6, 2, 10, 0, tzinfo=UTC),
    ]
    coordinator._ems_issued_pv = dict.fromkeys(starts, 0.5)

    def quarter(start: datetime, kwh: float) -> QuarterResult:
        return QuarterResult(
            start_utc=start,
            day=start.astimezone(TZ).date(),
            slot=0,
            energy_kwh=kwh,
            coverage=1.0,
        )

    for start in starts[:2]:
        coordinator._ingest([quarter(start, 0.2)], [], [quarter(start, 0.6)])
    assert not coordinator.ems_learned.pv["factors"]
    coordinator._ingest([quarter(starts[2], 0.2)], [], [quarter(starts[2], 0.5)])
    factor = coordinator.ems_learned.pv["factors"]["total"]["midday"]
    assert factor == pytest.approx(0.7 * 1.0 + 0.3 * (1.2 / 1.0))
    assert FACTOR_MAX >= factor >= 0.5


async def test_ingest_without_issued_value_teaches_nothing(
    hass: HomeAssistant, setup_integration: MockConfigEntry
) -> None:
    await hass.config.async_set_time_zone("Europe/Amsterdam")
    coordinator = setup_integration.runtime_data
    coordinator.ems_learned = LearnedState()
    coordinator._ems_issued_pv = {}
    start = datetime(2026, 6, 1, 10, 0, tzinfo=UTC)
    q = QuarterResult(
        start_utc=start, day=start.date(), slot=0, energy_kwh=0.2, coverage=1.0
    )
    coordinator._ingest([q], [], [q])
    assert coordinator.ems_learned.pv == {}


# --- later outlook (#628) -------------------------------------------------

DAY2 = TODAY + timedelta(days=2)


def _day2(level: float | None = 0.5, **kw) -> PvForecast:
    values = (level,) * COUNT if level is not None else (None,) * COUNT
    return PvForecast(
        target_day=DAY2,
        tz_key="Europe/Amsterdam",
        interval_count=COUNT,
        intervals=values,
        **kw,
    )


def _outlook_snapshot(day2=None, extended=False, view=None):
    view = view or _view()
    if day2 is not None:
        view = dataclasses.replace(view, pv_forecasts={**view.pv_forecasts, DAY2: day2})
    coord = _coordinator()
    coord.config = SimpleNamespace(**ems_runner_config())
    coord.entry = SimpleNamespace(
        data={}, options={"horizon_extended_enabled": extended}
    )
    return ems_runner.snapshot_from_refresh(coord, NOW, view)


def ems_runner_config() -> dict:
    from tests.test_ems_shadow_runner import CONFIG_FIELDS

    return CONFIG_FIELDS


def _first_slope(snap) -> float:
    from custom_components.alpha_ems_manager import ems_bridge

    result = ems_bridge.build_problem_inputs(snap)
    assert result.inputs is not None
    terminal = result.inputs.problem.terminal
    assert terminal is not None
    return terminal.slopes_eur_kwh[0]


def test_outlook_surplus_is_day2_pv_minus_load_floored_at_zero():
    outlook = _outlook_snapshot(_day2(0.5)).later_outlook
    assert outlook is not None
    # Load repeats the last 96 quarters: 96 * 0.2; day +2 PV: 96 * 0.5.
    assert outlook.expected_load_kwh == pytest.approx(19.2)
    assert outlook.expected_surplus_kwh == pytest.approx(48.0 - 19.2)
    assert len(outlook.import_prices) == len(outlook.export_prices) == 96


def test_outlook_surplus_floors_at_zero_for_low_pv():
    outlook = _outlook_snapshot(_day2(0.1)).later_outlook
    assert outlook is not None
    assert outlook.expected_surplus_kwh == 0.0


def test_outlook_uses_trailing_prices_of_the_horizon():
    snap = _outlook_snapshot(_day2())
    assert snap.later_outlook.import_prices == snap.import_prices[-96:]
    assert snap.later_outlook.export_prices == snap.export_prices[-96:]


@pytest.mark.usefixtures("confirmed_tariffs")
def test_low_pv_day2_gives_first_slope_at_least_that_of_high_pv():
    low = _first_slope(_outlook_snapshot(_day2(0.1)))
    high = _first_slope(_outlook_snapshot(_day2(0.5)))
    assert low >= high


def test_missing_day2_pv_gives_no_outlook_and_unchanged_snapshot():
    snap = _outlook_snapshot()
    assert snap.later_outlook is None
    # ``wear_options`` carries the entry options verbatim, and the helper above
    # sets the extended-horizon switch (off), so the plain snapshot must too.
    plain = _coordinator()
    plain.entry = SimpleNamespace(data={}, options={"horizon_extended_enabled": False})
    assert snap == _snapshot(plain, _view())


def test_day2_pv_with_none_value_gives_no_outlook():
    values = (0.5,) * (COUNT - 1) + (None,)
    day2 = dataclasses.replace(_day2(), intervals=values)
    assert _outlook_snapshot(day2).later_outlook is None


def test_unavailable_day2_pv_gives_no_outlook():
    assert _outlook_snapshot(_day2(available=False)).later_outlook is None


def test_extended_horizon_gives_no_outlook():
    assert _outlook_snapshot(_day2(), extended=True).later_outlook is None


def test_fewer_than_96_price_quarters_give_no_outlook():
    view = _view()
    load = ems_runner._make(NOW, NOW, [0.2] * 192)
    view = dataclasses.replace(view, pv_forecasts={DAY2: _day2()})
    assert ems_runner._later_outlook(view, load, [0.3] * 95, [0.1] * 96, False) is None
    assert ems_runner._later_outlook(view, load, [0.3] * 96, [0.1] * 95, False) is None
    assert ems_runner._later_outlook(view, load, [0.3] * 96, [0.1] * 96, False)


def test_short_load_gives_no_outlook():
    view = dataclasses.replace(_view(), pv_forecasts={DAY2: _day2()})
    load = ems_runner._make(NOW, NOW, [0.2] * 95)
    assert ems_runner._later_outlook(view, load, [0.3] * 96, [0.1] * 96, False) is None
    assert ems_runner._later_outlook(view, None, [0.3] * 96, [0.1] * 96, False) is None


def test_coordinator_without_learned_store_gives_copy_fallback(caplog):
    view = _view()
    coord = SimpleNamespace()
    with caplog.at_level(logging.WARNING):
        history = ems_runner._base_history(coord, view, frozenset())
    assert history == {}
    assert "learned days unavailable" in caplog.text
    load = ems_runner._make(NOW, NOW, [0.2] * COUNT)
    extended, how = ems_runner._extended_load(load, COUNT, NOW, view, history)
    assert how == ems_runner.LOAD_EXTENSION_COPY
    assert len(extended.p50) == COUNT + 192


# --- day +2 from the provider (#3130) ---------------------------------------


def test_a_three_day_series_leaves_history_updated_at_and_keys_unchanged():
    from datetime import UTC, datetime

    def stamped(day, when):
        base = _pv(day)
        prov = dataclasses.replace(base.provenance, source_updated_at=when)
        return dataclasses.replace(base, provenance=prov)

    new = datetime(2026, 6, 1, 6, 0, tzinfo=UTC)
    old = datetime(2026, 5, 20, 6, 0, tzinfo=UTC)
    two = {TODAY: stamped(TODAY, new), TOMORROW: stamped(TOMORROW, new)}
    day2 = dataclasses.replace(
        stamped(DAY2, old), intervals=(0.9,) * COUNT, available=False
    )
    three = {**two, DAY2: day2}
    view2 = dataclasses.replace(_view(), pv_forecasts=two)
    view3 = dataclasses.replace(_view(), pv_forecasts=three)

    assert ems_history.issued_pv_by_quarter(
        view3, TZ
    ) == ems_history.issued_pv_by_quarter(view2, TZ)
    assert ems_runner._pv_share(view3) == ems_runner._pv_share(view2)
    snap2 = _snapshot_for(view2)
    snap3 = _snapshot_for(view3)
    assert snap3.pv_updated_at == snap2.pv_updated_at == new
    # An unavailable day+2 adds no outlook, so the whole snapshot is identical.
    assert snap3 == snap2


def _snapshot_for(view):
    coord = _coordinator()
    coord.config = SimpleNamespace(**ems_runner_config())
    coord.entry = SimpleNamespace(data={}, options={"horizon_extended_enabled": False})
    return ems_runner.snapshot_from_refresh(coord, NOW, view)


def test_available_day2_gives_an_outlook_when_not_extended():
    assert _outlook_snapshot(_day2(0.5)).later_outlook is not None


def test_available_day2_is_appended_to_the_extended_pv_series():
    view = dataclasses.replace(
        _view(),
        pv_forecasts={TODAY: _pv(TODAY), TOMORROW: _pv(TOMORROW), DAY2: _day2(0.5)},
    )
    midnight = datetime(TODAY.year, TODAY.month, TODAY.day, tzinfo=TZ)
    base = ems_runner._make(midnight, NOW, [0.3] * 192)
    extended = ems_runner._extended_pv(base, view, NOW)
    assert extended is not None
    assert len(extended.p50) > len(base.p50)


def test_day2_pv_used_flag_follows_outlook_and_extended_append():
    assert _outlook_snapshot().day2_pv_used is False
    # Not extended: an available day+2 gives an outlook, which counts as used.
    assert _outlook_snapshot(_day2(0.5)).day2_pv_used is True
    # Extended: day+2 appended to the PV series counts as used.
    assert _outlook_snapshot(_day2(0.5), extended=True).day2_pv_used is True
    # Extended without a usable day+2 total: not used.
    assert _outlook_snapshot(_day2(None), extended=True).day2_pv_used is False


def test_extended_pv_flagged_reports_the_append():
    view = dataclasses.replace(
        _view(),
        pv_forecasts={TODAY: _pv(TODAY), TOMORROW: _pv(TOMORROW), DAY2: _day2(0.5)},
    )
    midnight = datetime(TODAY.year, TODAY.month, TODAY.day, tzinfo=TZ)
    base = ems_runner._make(midnight, NOW, [0.3] * 192)
    assert ems_runner._extended_pv_flagged(base, view, NOW)[1] is True
    assert ems_runner._extended_pv_flagged(base, _view(), NOW) == (base, False)
    assert ems_runner._extended_pv_flagged(None, view, NOW) == (None, False)


def _outlook_load_kwh(net_load) -> float:
    view = dataclasses.replace(
        _view(), pv_forecasts={**_view().pv_forecasts, DAY2: _day2()}
    )
    coord = _coordinator()
    cfg = dict(ems_runner_config())
    if net_load is not None:
        cfg["terminal_outlook_net_load"] = net_load
    coord.config = SimpleNamespace(**cfg)
    coord.entry = SimpleNamespace(data={}, options={"horizon_extended_enabled": False})
    snap = ems_runner.snapshot_from_refresh(coord, NOW, view)
    return snap.later_outlook.expected_load_kwh


def test_net_load_option_reaches_the_outlook_through_the_snapshot():
    total = _outlook_load_kwh(None)
    assert _outlook_load_kwh(False) == total
    net = _outlook_load_kwh(True)
    assert net < total
