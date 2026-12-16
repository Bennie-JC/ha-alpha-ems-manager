"""Year-to-date import/export counters in the ledger store and the netting cap."""

from __future__ import annotations

import asyncio
import dataclasses
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util

from custom_components.alpha_ems_manager import ems_runner
from custom_components.alpha_ems_manager.ems.insight.ledger import LedgerSample
from custom_components.alpha_ems_manager.ems.planner.committed import (
    CommittedInputs,
    committed_steps,
)
from custom_components.alpha_ems_manager.ems_ledger_store import LedgerStore
from custom_components.alpha_ems_manager.ems_runtime import registry_notice
from custom_components.alpha_ems_manager.ems_runtime.ledger import feed_weekly_ledger

from .test_ems_runner_committed import SLOT
from .test_ems_shadow_comparisons import _lp_solver
from .test_ems_shadow_runner import NOW, _coordinator, _view

AMS = ZoneInfo("Europe/Amsterdam")
KEY = "alpha_ems_manager.entry1.ledger"
IMPORT_PRICE = 0.30
FEED_IN = 0.05
SLOT_2026 = datetime(2026, 6, 1, 10, 0, tzinfo=UTC)


@pytest.fixture(autouse=True)
def _ams_zone() -> Any:
    old = dt_util.DEFAULT_TIME_ZONE
    dt_util.DEFAULT_TIME_ZONE = AMS
    yield
    dt_util.DEFAULT_TIME_ZONE = old


def _sample(
    source: str,
    slot: datetime,
    *,
    imp: float = 0.0,
    exp: float = 0.0,
    netting: bool = True,
    feed_in: float | None = FEED_IN,
) -> LedgerSample:
    # net_eur is the uncapped value: the whole export at the import price.
    return LedgerSample(
        source,
        slot,
        exp * IMPORT_PRICE - imp * IMPORT_PRICE,
        imp,
        exp,
        0.0,
        0.0,
        netting=netting,
        export_price_eur_kwh=IMPORT_PRICE,
        feed_in_price_eur_kwh=feed_in,
    )


def _store(hass: HomeAssistant) -> LedgerStore:
    return LedgerStore(hass, "entry1")


def _net(store: LedgerStore, source: str) -> float:
    return sum(t.net_eur for t in store.weeks[source].values())


async def test_export_within_the_year_imports_is_credited_at_the_import_price(
    hass: HomeAssistant,
) -> None:
    store = _store(hass)
    t0 = SLOT_2026
    store.merge([_sample("baseline", t0, imp=10.0)])
    store.merge([_sample("lp", t0 + timedelta(minutes=15), exp=4.0)])
    assert _net(store, "lp") == pytest.approx(4.0 * IMPORT_PRICE)


async def test_exports_beyond_the_year_imports_are_credited_at_feed_in(
    hass: HomeAssistant,
) -> None:
    store = _store(hass)
    t0 = SLOT_2026
    store.merge([_sample("baseline", t0, imp=3.0)])
    # 3 kWh headroom: 3 at the import price, the other 2 at the feed-in price.
    store.merge([_sample("lp", t0 + timedelta(minutes=15), exp=5.0)])
    assert _net(store, "lp") == pytest.approx(3.0 * IMPORT_PRICE + 2.0 * FEED_IN)


async def test_counter_source_adds_after_the_slot_not_before(
    hass: HomeAssistant,
) -> None:
    store = _store(hass)
    t0 = SLOT_2026
    # Same slot: the baseline import of this slot is not yet headroom.
    store.merge([_sample("baseline", t0, imp=2.0, exp=1.0)])
    assert _net(store, "baseline") == pytest.approx(1.0 * FEED_IN - 2.0 * IMPORT_PRICE)
    ytd = store.netting_ytd
    assert (ytd.year, ytd.import_kwh, ytd.export_kwh) == (2026, 2.0, 1.0)


async def test_only_the_baseline_feeds_the_counters(hass: HomeAssistant) -> None:
    store = _store(hass)
    store.merge(
        [
            _sample("baseline", SLOT_2026, imp=2.0),
            _sample("lp", SLOT_2026, imp=7.0),
            _sample("dp", SLOT_2026, imp=9.0),
        ]
    )
    assert store.netting_ytd.import_kwh == 2.0


async def test_non_netted_or_unpriced_samples_stay_as_priced(
    hass: HomeAssistant,
) -> None:
    store = _store(hass)
    t0 = SLOT_2026
    store.merge([_sample("baseline", t0, imp=0.0)])
    t1 = t0 + timedelta(minutes=15)
    store.merge(
        [
            _sample("lp", t1, exp=5.0, netting=False),
            _sample("dp", t1, exp=5.0, feed_in=None),
        ]
    )
    assert _net(store, "lp") == pytest.approx(5.0 * IMPORT_PRICE)
    assert _net(store, "dp") == pytest.approx(5.0 * IMPORT_PRICE)


async def test_counters_reset_on_the_first_slot_of_a_new_local_year(
    hass: HomeAssistant,
) -> None:
    store = _store(hass)
    # 23:30 UTC on 31 Dec is already 00:30 on 1 Jan in Amsterdam.
    last_utc_year = datetime(2025, 12, 31, 22, 45, tzinfo=UTC)  # 23:45 local
    first_local_year = datetime(2025, 12, 31, 23, 0, tzinfo=UTC)  # 00:00 local 2026
    store.merge([_sample("baseline", last_utc_year, imp=50.0)])
    assert store.netting_ytd.year == 2025
    store.merge([_sample("lp", first_local_year, exp=1.0)])
    # The reset came first, so there is no headroom left from 2026.
    assert _net(store, "lp") == pytest.approx(1.0 * FEED_IN)
    ytd = store.netting_ytd
    assert (ytd.year, ytd.import_kwh, ytd.export_kwh) == (2026, 0.0, 0.0)
    assert ytd.partial_year is False


async def test_a_late_sample_of_an_older_year_is_left_alone(
    hass: HomeAssistant,
) -> None:
    store = _store(hass)
    store.merge([_sample("baseline", datetime(2026, 1, 5, tzinfo=UTC), imp=4.0)])
    store.merge([_sample("lp", datetime(2025, 12, 20, tzinfo=UTC), exp=2.0)])
    assert _net(store, "lp") == pytest.approx(2.0 * IMPORT_PRICE)
    assert (store.netting_ytd.year, store.netting_ytd.import_kwh) == (2026, 4.0)


def _ams(y: int, m: int, d: int) -> datetime:
    return datetime(y, m, d, 12, 0, tzinfo=AMS).astimezone(UTC)


async def test_default_start_resets_on_1_january_not_on_1_july(
    hass: HomeAssistant,
) -> None:
    store = _store(hass)
    assert store.period_start == (1, 1)
    store.merge([_sample("baseline", _ams(2025, 6, 30), imp=10.0)])
    store.merge([_sample("lp", _ams(2025, 7, 1), exp=4.0)])
    assert _net(store, "lp") == pytest.approx(4.0 * IMPORT_PRICE)
    store.merge([_sample("lp2", _ams(2026, 1, 1), exp=1.0)])
    assert _net(store, "lp2") == pytest.approx(1.0 * FEED_IN)
    assert store.netting_ytd.year == 2026


async def test_start_1_july_resets_on_1_july_and_not_on_1_january(
    hass: HomeAssistant,
) -> None:
    store = _store(hass)
    store.period_start = (7, 1)
    store.merge([_sample("baseline", _ams(2025, 6, 30), imp=10.0)])
    assert store.netting_ytd.year == 2024
    # 1 July opens the 2025 settlement year: the headroom is gone.
    store.merge([_sample("lp", _ams(2025, 7, 1), exp=4.0)])
    assert _net(store, "lp") == pytest.approx(4.0 * FEED_IN)
    assert (store.netting_ytd.year, store.netting_ytd.import_kwh) == (2025, 0.0)


async def test_a_billing_year_started_mid_year_keeps_headroom_over_1_january(
    hass: HomeAssistant,
) -> None:
    store = _store(hass)
    store.period_start = (7, 1)
    store.merge([_sample("baseline", _ams(2025, 7, 1), imp=10.0)])
    store.merge([_sample("lp", _ams(2026, 1, 1), exp=4.0)])
    assert _net(store, "lp") == pytest.approx(4.0 * IMPORT_PRICE)
    assert (store.netting_ytd.year, store.netting_ytd.import_kwh) == (2025, 10.0)


@pytest.mark.parametrize("start", [(1, 1), (7, 1)])
async def test_nothing_is_netted_or_counted_from_local_2027(
    hass: HomeAssistant, start: tuple[int, int]
) -> None:
    store = _store(hass)
    store.period_start = start
    store.merge([_sample("baseline", _ams(2026, 12, 31), imp=10.0)])
    before = store.netting_ytd
    # 23:00 UTC on 31 Dec is 00:00 local 2027-01-01.
    first_2027 = datetime(2026, 12, 31, 23, 0, tzinfo=UTC)
    store.merge(
        [
            _sample("baseline", first_2027, imp=5.0),
            _sample("lp", first_2027, exp=4.0),
        ]
    )
    assert _net(store, "lp") == pytest.approx(4.0 * IMPORT_PRICE)  # uncapped
    assert store.netting_ytd == before
    # The last local slot of 2026 is still netted (23:45 local = 22:45 UTC).
    store.merge([_sample("dp", datetime(2026, 12, 31, 22, 45, tzinfo=UTC), exp=20.0)])
    assert _net(store, "dp") == pytest.approx(10.0 * IMPORT_PRICE + 10.0 * FEED_IN)


async def test_old_document_loads_with_partial_year_and_no_error(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    hass_storage[KEY] = {
        "version": 1,
        "data": {
            "version": 1,
            "last_slot_start": {"lp": "2026-06-01T10:00:00+00:00"},
            "weeks": {"lp": [[2026, 23, 1.0, 2.0, 0.5, 0.25, 0.125, 1]]},
        },
    }
    store = _store(hass)
    await store.async_load()
    assert store.weeks["lp"]
    ytd = store.netting_ytd
    assert (ytd.year, ytd.import_kwh, ytd.export_kwh) == (None, 0.0, 0.0)
    assert ytd.partial_year is True
    assert store.summary()["netting_ytd"]["partial_year"] is True


async def test_counters_survive_save_and_reload_and_flag_is_kept(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    store = _store(hass)
    store.merge([_sample("baseline", datetime(2025, 12, 31, 22, 0, tzinfo=UTC), imp=1)])
    store.merge([_sample("baseline", datetime(2026, 1, 1, 0, 0, tzinfo=UTC), imp=2.5)])
    await store.async_flush()
    saved = hass_storage[KEY]["data"]["netting_ytd"]
    assert saved == {
        "year": 2026,
        "import_kwh": 2.5,
        "export_kwh": 0.0,
        "partial_year": False,
    }
    again = _store(hass)
    await again.async_load()
    assert again.netting_ytd == store.netting_ytd


@pytest.mark.parametrize(
    "block",
    [
        "garbage",
        {"year": "x", "import_kwh": 1, "export_kwh": 1},
        {"year": 2026},
        {"year": 2026, "import_kwh": 3.0, "export_kwh": 1.0, "extra": [1]},
    ],
)
async def test_unusable_counter_block_never_breaks_the_load(
    hass: HomeAssistant, hass_storage: dict[str, Any], block: Any
) -> None:
    hass_storage[KEY] = {
        "version": 1,
        "data": {
            "version": 1,
            "last_slot_start": {},
            "weeks": {},
            "netting_ytd": block,
        },
    }
    store = _store(hass)
    await store.async_load()
    ytd = store.netting_ytd
    if isinstance(block, dict) and "extra" in block:
        assert (ytd.import_kwh, ytd.export_kwh) == (3.0, 1.0)
    else:
        assert ytd.partial_year is True and ytd.import_kwh == 0.0


async def test_removed_store_forgets_the_counters(hass: HomeAssistant) -> None:
    store = _store(hass)
    store.merge([_sample("baseline", SLOT_2026, imp=2.0)])
    await store.async_remove()
    assert store.netting_ytd.year is None


async def test_feed_through_the_runtime_hook_applies_the_cap(
    hass: HomeAssistant,
) -> None:
    store = _store(hass)
    slot = SLOT_2026
    coord = SimpleNamespace(
        ledger=store,
        last_finalized_quarter=slot + timedelta(minutes=15),
        ems_shadow=SimpleNamespace(
            committed_samples=[
                SimpleNamespace(sample=_sample("baseline", slot, imp=1.0)),
                SimpleNamespace(
                    sample=_sample("lp", slot + timedelta(minutes=15), exp=2.0)
                ),
            ]
        ),
    )
    feed_weekly_ledger(coord, ())
    # The lp slot is later than the baseline slot: 1 kWh headroom, 1 kWh beyond.
    assert _net(store, "lp") == pytest.approx(1.0 * IMPORT_PRICE + 1.0 * FEED_IN)


# --- the runner call sites ---------------------------------------------------


def _inputs(**kw: Any) -> CommittedInputs:
    base: dict[str, Any] = {
        "slot_start": SLOT_2026,
        "dt_h": 0.25,
        "load_kwh": 0.0,
        "pv_kwh": 1.0,
        "import_price_eur_kwh": IMPORT_PRICE,
        "export_price_eur_kwh": IMPORT_PRICE,
        "wear_eur_per_dc_kwh": 0.0,
        "capacity_kwh": 0.0,
        "soc_min_kwh": 0.0,
        "soc_max_kwh": 0.0,
        "max_charge_kw": 0.0,
        "max_discharge_kw": 0.0,
        "eta_charge": 1.0,
        "eta_discharge": 1.0,
        "soc_start_kwh": 0.0,
        "soc_value_eur_per_kwh": 0.0,
    }
    return CommittedInputs(**{**base, **kw})


def test_committed_sample_carries_the_netting_context() -> None:
    plain = committed_steps(_inputs(), dp=None, lp=None, sequence=1)[0].sample
    assert (plain.netting, plain.feed_in_price_eur_kwh) == (False, None)
    netted = committed_steps(
        _inputs(netting=True, feed_in_price_eur_kwh=FEED_IN),
        dp=None,
        lp=None,
        sequence=1,
    )[0].sample
    assert netted.netting is True
    assert netted.feed_in_price_eur_kwh == FEED_IN
    assert netted.export_price_eur_kwh == IMPORT_PRICE


def _run_with_netting(**snapshot_fields: Any) -> Any:
    real = ems_runner.snapshot_from_refresh

    def wrapped(*a: Any, **k: Any) -> Any:
        return dataclasses.replace(real(*a, **k), **snapshot_fields)

    async def no_prime(*a: Any, **k: Any) -> None:
        # The stub hass has no ``data``; the registry cache is not under test.
        return None

    coord = _coordinator(_lp_solver)
    original = ems_runner.snapshot_from_refresh
    original_prime = registry_notice.async_prime_registry
    ems_runner.snapshot_from_refresh = wrapped
    registry_notice.async_prime_registry = no_prime
    try:
        asyncio.run(coord.ems_shadow.async_run(coord, NOW, _view()))
    finally:
        ems_runner.snapshot_from_refresh = original
        registry_notice.async_prime_registry = original_prime
    return {s.sample.source: s.sample for s in coord.ems_shadow.committed_samples}


def test_runner_passes_the_snapshot_netting_context_to_the_samples() -> None:
    snap = ems_runner.snapshot_from_refresh(_coordinator(_lp_solver), NOW, _view())
    index = round((SLOT - snap.prices_start) / timedelta(minutes=15))
    flags = tuple(i == index for i in range(index + 2))
    prices = tuple(0.07 if i == index else None for i in range(index + 2))
    got = _run_with_netting(netting_quarters=flags, feed_in_prices=prices)
    assert got["lp"].netting is True and got["baseline"].netting is True
    assert got["lp"].feed_in_price_eur_kwh == 0.07


def test_runner_leaves_other_quarters_uncapped() -> None:
    got = _run_with_netting(netting_quarters=(), feed_in_prices=())
    assert got["lp"].netting is False
    assert got["lp"].feed_in_price_eur_kwh is None


def test_slot_netting_reads_the_aligned_index() -> None:
    start = datetime(2026, 6, 1, 0, 0, tzinfo=UTC)
    snap = SimpleNamespace(
        prices_start=start,
        netting_quarters=(False, True, True),
        feed_in_prices=(None, 0.04, None),
    )
    q = timedelta(minutes=15)
    assert ems_runner._slot_netting(snap, start) == (False, None)
    assert ems_runner._slot_netting(snap, start + q) == (True, 0.04)
    assert ems_runner._slot_netting(snap, start + 2 * q) == (True, None)
    assert ems_runner._slot_netting(snap, start + 3 * q) == (False, None)
    assert ems_runner._slot_netting(None, start) == (False, None)


# --- the snapshot builder -----------------------------------------------------


def _cfg(**opts: Any) -> Any:
    base = {"tariff_rules_from": "2027-01-01", "energy_tax_eur_kwh": 0.1}
    return SimpleNamespace(**{**base, **opts})


def _by_start(first: datetime, count: int, market: float | None) -> dict:
    q = timedelta(minutes=15)
    return {
        first + q * i: SimpleNamespace(market_price_eur_kwh=market)
        for i in range(count)
    }


def _view_tz() -> Any:
    return SimpleNamespace(tz=AMS)


def test_netting_context_flags_quarters_before_the_switch_with_feed_in() -> None:
    first = datetime(2026, 12, 31, 22, 0, tzinfo=UTC)  # 23:00 local, before 2027
    flags, feed_in = ems_runner._netting_context(
        _cfg(export_tax_refund_eur_kwh=0.02),
        _view_tz(),
        first,
        _by_start(first, 8, 0.1),
        8,
    )
    # Quarters up to 00:00 local on 1 Jan are netted (4); the rest are not.
    assert flags == (True,) * 4 + (False,) * 4
    assert all(p is not None and p > 0 for p in feed_in[:4])
    assert feed_in[4:] == (None,) * 4
    # Outside netting the export is market + adjustment + refund: no import tax.
    assert feed_in[0] == pytest.approx(0.1 + 0.02, abs=0.2)


def test_netting_context_is_empty_when_nothing_is_netted() -> None:
    first = datetime(2027, 3, 1, 0, 0, tzinfo=UTC)
    assert ems_runner._netting_context(
        _cfg(), _view_tz(), first, _by_start(first, 4, 0.1), 4
    ) == ((), ())


def test_netting_context_without_market_price_gives_no_feed_in() -> None:
    first = datetime(2026, 6, 1, 0, 0, tzinfo=UTC)
    flags, feed_in = ems_runner._netting_context(
        _cfg(), _view_tz(), first, _by_start(first, 2, None), 2
    )
    assert flags == (True, True)
    assert feed_in == (None, None)


def test_snapshot_builder_carries_the_netting_context(monkeypatch) -> None:
    seen = {}

    def fake(cfg, view, first, by_start, steps):
        seen["steps"] = steps
        return (True,) * steps, (0.04,) * steps

    monkeypatch.setattr(ems_runner, "_netting_context", fake)
    snap = ems_runner.snapshot_from_refresh(_coordinator(_lp_solver), NOW, _view())
    assert seen["steps"] > 0
    assert snap.netting_quarters == (True,) * seen["steps"]
    assert snap.feed_in_prices == (0.04,) * seen["steps"]


# --- exact UTC quarters around the 2027 switch and the 2026 DST changes ------


def _ctx(first: datetime, count: int) -> tuple:
    return ems_runner._netting_context(
        _cfg(), _view_tz(), first, _by_start(first, count, 0.1), count
    )


def test_netting_context_switch_two_quarters_before_local_midnight() -> None:
    first = datetime(2026, 12, 31, 22, 30, tzinfo=UTC)
    flags, feed_in = _ctx(first, 6)
    assert flags == (True, True, False, False, False, False)
    assert all(p is not None for p in feed_in[:2])
    assert feed_in[2:] == (None,) * 4


def test_netting_context_switch_last_netted_quarter_is_2245z() -> None:
    first = datetime(2026, 12, 31, 22, 45, tzinfo=UTC)
    flags, feed_in = _ctx(first, 2)
    assert flags == (True, False)
    assert feed_in[0] is not None
    assert feed_in[1] is None


def test_netting_context_starting_at_local_midnight_is_empty() -> None:
    first = datetime(2026, 12, 31, 23, 0, tzinfo=UTC)
    assert _ctx(first, 4) == ((), ())


def test_netting_context_across_dst_start_keeps_every_quarter() -> None:
    first = datetime(2026, 3, 29, 0, 30, tzinfo=UTC)  # 01:30 local, jump at 01:00Z
    flags, feed_in = _ctx(first, 8)
    assert flags == (True,) * 8
    assert len(feed_in) == 8
    assert all(p is not None for p in feed_in)


def test_netting_context_across_dst_end_keeps_every_quarter() -> None:
    first = datetime(2026, 10, 25, 0, 30, tzinfo=UTC)  # 02:30 CEST, repeat at 01:00Z
    flags, feed_in = _ctx(first, 8)
    assert flags == (True,) * 8
    assert len(feed_in) == 8
    assert all(p is not None for p in feed_in)
