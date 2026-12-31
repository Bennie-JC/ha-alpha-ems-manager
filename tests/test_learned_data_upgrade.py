"""Learned stores survive migration, setup and a restart of a beta.63/64 install.

The seeds come from ``tests/fixtures/learned_seed.py``. After the config entry is
migrated to 2.9, set up with every cleanup active and reloaded, each seeded key
path must still be present with an equal value. Whole documents are NOT
compared: setup may legitimately add fields (``LearnedState.to_dict`` adds a
``version``, a store may add bookkeeping), and that must not fail the test. What
must never happen is that a seeded key disappears or changes.
"""

from __future__ import annotations

import copy
import logging
import re
from collections.abc import Awaitable, Callable
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest
from homeassistant.core import HomeAssistant

from custom_components.alpha_ems_manager import (
    _RETIRED_OPTION_KEYS_2_9,
    async_migrate_entry,
)
from custom_components.alpha_ems_manager import ems_bridge as b
from custom_components.alpha_ems_manager.const import (
    CONF_EMERGENCY_RESERVE_ENABLED,
    CONF_EMERGENCY_RESERVE_OVERRIDE_PERCENT,
    CONFIG_ENTRY_MINOR_VERSION,
    DOMAIN,
)
from custom_components.alpha_ems_manager.ems.emergency_reserve import runtime as rt
from custom_components.alpha_ems_manager.ems.emergency_reserve.types import (
    Interruption,
    SourceReport,
    SourceStatus,
)
from custom_components.alpha_ems_manager.ems.forecast.types import ForecastSeries
from custom_components.alpha_ems_manager.ems.outage.store import OutageConfigStore
from custom_components.alpha_ems_manager.ems.reserve_model import rounded_cutoff_percent
from custom_components.alpha_ems_manager.ems.tariffs.model import TariffRules
from custom_components.alpha_ems_manager.ems_decision_day_store import DecisionDayStore
from custom_components.alpha_ems_manager.ems_flow_store import NetReturnStore
from custom_components.alpha_ems_manager.ems_ledger_store import LedgerStore
from custom_components.alpha_ems_manager.ems_price_store import PriceStore
from custom_components.alpha_ems_manager.ems_quarter_store import EmsQuarterStore
from custom_components.alpha_ems_manager.ems_runtime_store import EmsRuntimeStore
from custom_components.alpha_ems_manager.ems_store import EmsLearnedStore
from custom_components.alpha_ems_manager.history_store import ForecastHistoryStore
from custom_components.alpha_ems_manager.storage import LearningStore

from . import upgrade_fixtures as uf
from .fixtures import downgrade_seed, learned_seed
from .fixtures import previous_release_codec as prev

#: The three emergency-reserve states (lesson 7f243f0f): off; on with a floor
#: below the manual minimum (not raised); on with a high floor (raised).
RESERVE_STATES = {
    "off": {CONF_EMERGENCY_RESERVE_ENABLED: False},
    "on_not_raised": {
        CONF_EMERGENCY_RESERVE_ENABLED: True,
        CONF_EMERGENCY_RESERVE_OVERRIDE_PERCENT: 1,
    },
    "on_raised": {
        CONF_EMERGENCY_RESERVE_ENABLED: True,
        CONF_EMERGENCY_RESERVE_OVERRIDE_PERCENT: 90,
    },
}


@pytest.fixture(autouse=True)
def _inside_seeded_month(freezer) -> None:
    freezer.move_to("2026-08-19 07:00:00+00:00")


def missing_or_changed(seed: Any, actual: Any, path: str = "") -> list[str]:
    """List every seeded key path that is absent or differs in ``actual``."""
    if isinstance(seed, dict):
        if not isinstance(actual, dict):
            return [f"{path or '.'}: expected a mapping, got {actual!r}"]
        out: list[str] = []
        for key, value in seed.items():
            if key not in actual:
                out.append(f"{path}/{key}: missing")
            else:
                out += missing_or_changed(value, actual[key], f"{path}/{key}")
        return out
    return [] if seed == actual else [f"{path}: {seed!r} != {actual!r}"]


def test_comparison_detects_loss_and_change() -> None:
    seed = {"a": {"b": 1, "c": [1, 2]}}
    assert missing_or_changed(seed, {"a": {"b": 1, "c": [1, 2]}, "new": 1}) == []
    assert missing_or_changed(seed, {"a": {"c": [1, 2]}})
    assert missing_or_changed(seed, {"a": {"b": 2, "c": [1, 2]}})
    assert missing_or_changed(seed, {"a": {"b": 1, "c": [1]}})
    assert missing_or_changed(seed, {})


async def test_section_stored_before_window_keys_is_replaced_without_error() -> None:
    from unittest.mock import patch

    from custom_components.alpha_ems_manager.ems.forecast.state import LearnedState
    from custom_components.alpha_ems_manager.ems_runtime import learned as learned_mod
    from tests.test_coordinator_battery_learn import FakeStore, _make, _weekly_samples

    old = {"standby_w": 30.0, "round_trip": 0.88, "capacity_kwh": 9.0}
    state = LearnedState(battery=dict(old))
    store = FakeStore(state)
    c = _make(store, state=state)
    learned_mod.restore_learned_battery(c)
    assert c.learned_battery.windows_valid is None
    with (
        patch.object(learned_mod, "all_days", return_value=[]),
        patch.object(
            learned_mod, "samples_from_records", return_value=_weekly_samples([0.9] * 6)
        ),
    ):
        await learned_mod.learn_battery(c)
    assert c.learned_battery.windows_valid == 6
    assert store.saved[-1].battery["windows_valid"] == 6


def test_stored_battery_section_without_loss_accounting_fields_restores() -> None:
    from custom_components.alpha_ems_manager.ems.forecast.state import LearnedState
    from custom_components.alpha_ems_manager.ems_runtime import (
        restore_learned_battery,
    )

    old = {
        "standby_w": 30.0,
        "round_trip": 0.88,
        "capacity_kwh": 9.0,
        "charge_eff": 0.94,
        "discharge_eff": 0.93,
        "confidence": {"round_trip": 0.7, "standby_w": 0.8},
        "round_trip_raw": 0.88,
    }
    coord = SimpleNamespace(
        ems_learned=LearnedState(battery=dict(old)), learned_battery=None
    )
    restore_learned_battery(coord)
    est = coord.learned_battery
    assert est.round_trip_visible is None and est.inverter_efficiency is None
    for key, value in old.items():
        assert getattr(est, key) == value
    # A restart keeps stored values of the new fields.
    coord = SimpleNamespace(
        ems_learned=LearnedState(
            battery={**old, "round_trip_visible": 0.9, "inverter_efficiency": 0.97}
        ),
        learned_battery=None,
    )
    restore_learned_battery(coord)
    assert coord.learned_battery.round_trip_visible == 0.9
    assert coord.learned_battery.inverter_efficiency == 0.97
    assert coord.learned_battery.round_trip == 0.88


def test_stored_battery_section_without_last_trusted_loads_as_before() -> None:
    """AC-4: an old section has no ``last_trusted``; the planner keeps the default."""
    from custom_components.alpha_ems_manager import ems_bridge
    from custom_components.alpha_ems_manager.ems.forecast.state import LearnedState
    from custom_components.alpha_ems_manager.ems_runtime import (
        restore_learned_battery,
    )

    old = {
        "standby_w": 30.0,
        "round_trip": 0.88,
        "capacity_kwh": 9.0,
        "confidence": {"round_trip": 0.3},
    }
    coord = SimpleNamespace(
        ems_learned=LearnedState(battery=dict(old)),
        learned_battery=None,
        config=SimpleNamespace(battery_round_trip_efficiency_percent=90.0),
    )
    restore_learned_battery(coord)
    assert coord.learned_battery.last_trusted is None
    res = ems_bridge.resolve_coordinator_efficiency(coord)
    assert (res.source, res.value_pct, res.age_days) == ("default", 90.0, None)


def test_seed_covers_every_learned_store() -> None:
    keys = set(learned_seed.learned_documents("E"))
    for suffix in (
        ".learning",
        ".ems",
        ".outage",
        ".ledger",
        ".prices",
        ".runtime",
        ".forecast_index",
        f".forecast.{learned_seed.MONTH}",
        f".q.{learned_seed.MONTH}",
        f".learning.{learned_seed.MONTH}",
        ".learned",
        ".decision_days",
    ):
        assert f"{DOMAIN}.E{suffix}" in keys, suffix
    # The journal store is new: a previous release has no document for it.
    assert f"{DOMAIN}.E.learning_journal" not in keys
    assert (
        "component_bias"
        in learned_seed.learned_documents("E")[f"{DOMAIN}.E.ems"]["data"]
    )
    assert "alpha_ems_manager.net_return.E" in keys


async def _resave_ems(hass: HomeAssistant, entry_id: str) -> None:
    # The pair ``__init__`` and ``persist_learned`` use: load, then save.
    store = EmsLearnedStore(hass, entry_id)
    state = await store.async_load()
    store.async_save(state)
    await store.async_flush()


async def _resave_learning(hass: HomeAssistant, entry_id: str) -> None:
    store = LearningStore(hass, entry_id)
    await store.async_load("Europe/Amsterdam")
    await store.async_save_now()


async def _resave_outage(hass: HomeAssistant, entry_id: str) -> None:
    store = OutageConfigStore(hass, entry_id)
    await store.async_save(await store.async_load())


async def _resave_ledger(hass: HomeAssistant, entry_id: str) -> None:
    store = LedgerStore(hass, entry_id)
    await store.async_load()
    await store.async_flush()


async def _resave_prices(hass: HomeAssistant, entry_id: str) -> None:
    store = PriceStore(hass, entry_id)
    await store.async_load()
    await store.async_flush()


async def _resave_runtime(hass: HomeAssistant, entry_id: str) -> None:
    store = EmsRuntimeStore(hass, entry_id)
    await store.async_load()
    assert store.load_converted(store.document())  # marks the document dirty
    await store.async_flush()


async def _resave_forecast(hass: HomeAssistant, entry_id: str) -> None:
    store = ForecastHistoryStore(hass, entry_id)
    await store.async_load()
    await store.async_partition(learned_seed.MONTH)
    await store.async_save_now()


async def _resave_quarters(hass: HomeAssistant, entry_id: str) -> None:
    store = EmsQuarterStore(hass, entry_id)
    await store.async_load()
    for day in store.days():
        record = store.get_day(day)
        assert record is not None
        # put_day only marks a month dirty on a change: touch, then restore.
        assert store.put_day(day, {**copy.deepcopy(record), "touched": True})
        assert store.put_day(day, copy.deepcopy(record))
    await store.async_flush()


async def _resave_net_return(hass: HomeAssistant, entry_id: str) -> None:
    store = NetReturnStore(hass, entry_id)
    await store.async_load()
    assert store.loaded is not None
    store.schedule_save(store.loaded)
    await store.async_flush()


async def _resave_decision_days(hass: HomeAssistant, entry_id: str) -> None:
    store = DecisionDayStore(hass, entry_id)
    await store.async_load()
    # Touch the seeded row (adds a field), so the real saver rewrites it.
    assert store.add_minutes_below_reserve(learned_seed.DAY, 0.0)
    await store.async_flush()


#: Seeded store key suffix -> the real production load-and-save pair.
RESAVE: dict[str, Callable[[HomeAssistant, str], Awaitable[None]]] = {
    ".ems": _resave_ems,
    ".learning": _resave_learning,
    ".outage": _resave_outage,
    ".ledger": _resave_ledger,
    ".prices": _resave_prices,
    ".runtime": _resave_runtime,
    ".forecast_index": _resave_forecast,
    f".forecast.{learned_seed.MONTH}": _resave_forecast,
    f".q.{learned_seed.MONTH}": _resave_quarters,
    ".decision_days": _resave_decision_days,
}
NET_RETURN_SUFFIX = f"{DOMAIN}.net_return."

#: Seeded stores with no save path a test can trigger, and why.
COMPARE_ONLY = {
    f".learning.{learned_seed.MONTH}": "written by the storage migration only; "
    "no runtime loader or saver reads this partition",
    ".learned": "written by the storage migration only; "
    "no runtime loader or saver reads the carry document",
}


def _resave_key(entry_id: str, suffix: str) -> str:
    return f"{DOMAIN}.{entry_id}{suffix}"


def test_resave_and_compare_only_cover_every_seeded_store() -> None:
    keys = set(learned_seed.learned_documents("E"))
    covered = {_resave_key("E", s) for s in (*RESAVE, *COMPARE_ONLY)}
    covered.add(f"{NET_RETURN_SUFFIX}E")
    assert covered == keys
    assert all(COMPARE_ONLY.values())


async def _flush(hass: HomeAssistant, entry) -> None:
    """Write every pending delayed save, as Home Assistant does at shutdown."""
    await hass.async_block_till_done()
    await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()


@pytest.mark.parametrize("reserve", list(RESERVE_STATES))
@pytest.mark.parametrize("builder", [uf.beta63_entry, uf.beta64_entry])
async def test_seeded_learned_data_survives_upgrade_and_restart(
    hass: HomeAssistant,
    hass_storage,
    builder,
    reserve: str,
    config_data,
    source_entities,
    caplog,
    monkeypatch,
) -> None:
    await hass.config.async_set_time_zone("Europe/Amsterdam")
    entry = builder(hass, {**config_data})
    hass.config_entries.async_update_entry(
        entry, options={**entry.options, **RESERVE_STATES[reserve]}
    )
    caplog.set_level(logging.WARNING)
    seeds = learned_seed.seed_learned(hass_storage, entry.entry_id)
    options_before = dict(entry.options)

    assert await async_migrate_entry(hass, entry) is True
    assert entry.minor_version == CONFIG_ENTRY_MINOR_VERSION

    assert await hass.config_entries.async_setup(entry.entry_id)
    await _flush(hass, entry)
    assert await hass.config_entries.async_setup(entry.entry_id)  # the restart
    await _flush(hass, entry)

    # A seed a loader rejects would be left untouched and pass for the wrong
    # reason, so no store may report an unreadable document.
    unreadable = [
        r.getMessage()
        for r in caplog.records
        if r.levelno >= logging.WARNING
        and re.search(r"could not be read|invalid|unreadable", r.getMessage())
    ]
    assert not unreadable, unreadable

    # Force every store through its real loader and saver, so a cleanup step or a
    # lossy serialiser that deletes or rewrites a seeded key shows in the compare.
    resaved = []
    for resave in (*RESAVE.values(), _resave_net_return):
        if resave not in resaved:
            resaved.append(resave)
            await resave(hass, entry.entry_id)
    await hass.async_block_till_done()

    problems = {
        key: missing_or_changed(envelope["data"], hass_storage[key]["data"])
        if key in hass_storage
        else ["store removed"]
        for key, envelope in seeds.items()
    }
    problems = {key: found for key, found in problems.items() if found}
    assert not problems, problems

    # Options outside the retired set are untouched by migration and setup.
    for key, value in options_before.items():
        if key in _RETIRED_OPTION_KEYS_2_9:
            assert key not in entry.options, key
            continue
        assert dict(entry.options).get(key) == value, key

    await _assert_reserve_decision(reserve, dict(entry.options), monkeypatch)


async def test_decision_row_bias_and_journal_survive_upgrade(
    hass: HomeAssistant, hass_storage, config_data, source_entities
) -> None:
    """Schema-4 row, component bias and the new journal store after a restart."""
    from custom_components.alpha_ems_manager.const import (
        LEARNING_JOURNAL_STORAGE_KEY,
    )
    from custom_components.alpha_ems_manager.ems.insight.decision_row import (
        decode_row,
    )
    from custom_components.alpha_ems_manager.ems_runtime.learned import (
        persist_learned,
    )

    await hass.config.async_set_time_zone("Europe/Amsterdam")
    entry = uf.beta64_entry(hass, {**config_data})
    seeds = learned_seed.seed_learned(hass_storage, entry.entry_id)
    before = {k: copy.deepcopy(v["data"]) for k, v in seeds.items()}
    journal_key = LEARNING_JOURNAL_STORAGE_KEY.format(entry_id=entry.entry_id)
    assert journal_key not in hass_storage

    assert await async_migrate_entry(hass, entry) is True
    assert await hass.config_entries.async_setup(entry.entry_id)
    await _flush(hass, entry)
    assert await hass.config_entries.async_setup(entry.entry_id)  # the restart
    coord = entry.runtime_data

    # Bias evidence is restored into the live model, and the real save path
    # (``persist_learned``) writes it back: the seeded document alone proves nothing.
    ems_key = f"{DOMAIN}.{entry.entry_id}.ems"
    del hass_storage[ems_key]
    persist_learned(coord)
    await coord.ems_store.async_flush()
    assert (
        hass_storage[ems_key]["data"]["component_bias"]
        == before[ems_key]["component_bias"]
    )
    assert coord._ems_component_bias.correction("base") == 1.5

    # The schema-4 row decodes with its values; the newer fields stay None.
    row = decode_row(coord.decision_day_store.get_row(learned_seed.DAY))
    assert row["cycles"] == 2.0 and row["reasons"] == {"a": "b"}
    assert row["gap_counts"] is None and row["error_register"] is None

    # The journal store starts empty and writable.
    assert coord.learning_journal_store.lines() == []
    assert not coord.learning_journal_store.read_only
    await _flush(hass, entry)
    # Created without touching another store: every seeded document is equal.
    assert all(
        not missing_or_changed(before[key], hass_storage[key]["data"]) for key in seeds
    )
    assert hass_storage.get(journal_key, {"data": {"lines": []}})["data"] == {
        "lines": []
    }


T0 = datetime(2026, 8, 19, 0, 0, tzinfo=UTC)
NOW = T0 + timedelta(hours=7)
#: Battery minimum of the synthetic snapshot, in percent. The planner reads it
#: back as ``inputs.problem.battery.min_soc_frac`` (``battery_min_soc_percent`` / 100).
BATTERY_MIN_PERCENT = 10.0


def _series(value: float) -> ForecastSeries:
    values = (value,) * 400
    return ForecastSeries(T0, T0, 15, values, values, values)


def _inputs():
    snap = b.BridgeSnapshot(
        now=NOW,
        soc_kwh=5.0,
        battery_capacity_kwh=10.0,
        battery_min_soc_percent=BATTERY_MIN_PERCENT,
        battery_max_charge_kw=5.0,
        battery_max_discharge_kw=5.0,
        battery_round_trip_efficiency_percent=90.0,
        market_prices=tuple(0.1 for _ in range(400)),
        prices_start=T0,
        load_forecast=_series(0.0),
        pv_forecast=_series(0.1),
        tariff=TariffRules(
            energy_tax=0.1, purchase_margin=0.015, export_adjustment=0.0182
        ),
    )
    result = b.build_problem_inputs(snap)
    assert result.inputs is not None
    return result.inputs


class _Source:
    source_id = "fake"

    def __init__(self, report: SourceReport) -> None:
        self.report = report

    async def async_fetch(self, now: datetime) -> SourceReport:
        return self.report


class _Hass:
    async def async_add_executor_job(self, fn, *args):
        return fn(*args)


def _report(*, planned_interruption: bool) -> SourceReport:
    interruptions = ()
    if planned_interruption:
        interruptions = (
            Interruption(
                start=NOW + timedelta(hours=3),
                end=NOW + timedelta(hours=7),
                expected_duration=timedelta(hours=4),
                planned=True,
                source_id="fake",
                reference=None,
            ),
        )
    return SourceReport(
        source_id="fake",
        status=SourceStatus.OK,
        fetched_at=NOW,
        max_age=timedelta(hours=6),
        interruptions=interruptions,
    )


async def _assert_reserve_decision(
    reserve: str, options: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Run the real reserve runtime with the entry's options and check the state."""
    raised_case = reserve == "on_raised"
    monkeypatch.setattr(
        rt,
        "build_sources",
        lambda hass, opts, session: [
            _Source(_report(planned_interruption=raised_case))
        ],
    )
    inputs = _inputs()
    min_soc_frac = inputs.problem.battery.min_soc_frac
    # The LP floor is the rounded write floor of the minimum SoC (#3627).
    assert min_soc_frac == pytest.approx(
        rounded_cutoff_percent(BATTERY_MIN_PERCENT) / 100
    )
    # Off must clear a stale decision, so pre-set one. The on cases start from
    # the real initial value (None), because the runtime reads the previous risk.
    sentinel = object() if reserve == "off" else None
    coordinator = SimpleNamespace(
        hass=_Hass(),
        entry=SimpleNamespace(data={}, options=options),
        emergency_reserve=sentinel,
    )

    await rt.EmergencyReserveRuntime().async_prepare(coordinator, options, NOW, inputs)

    decision = coordinator.emergency_reserve
    if reserve == "off":
        assert decision is None
        return
    assert decision is not None
    assert decision.enabled is True
    floors = decision.floor_frac_per_step
    assert floors
    if raised_case:
        assert max(floors) > min_soc_frac
    else:
        assert max(floors) <= min_soc_frac + 1e-9


def test_day_payload_without_source_tag_loads_unchanged() -> None:
    from datetime import date

    from custom_components.alpha_ems_manager.storage import DayRecord

    old = DayRecord(day=date(2026, 1, 1), tz_key="UTC")
    old.measured[3] = 0.25
    old.pv[4] = 0.5
    payload = old.to_dict()
    assert "st" not in payload
    loaded = DayRecord.from_dict(date(2026, 1, 1), payload, "UTC")
    assert loaded is not None
    assert loaded.source_tag is None
    assert loaded.measured == old.measured and loaded.pv == old.pv
    assert loaded.to_dict() == payload
    bad = DayRecord.from_dict(date(2026, 1, 1), {**payload, "st": "x"}, "UTC")
    assert bad is not None and bad.source_tag is None


async def test_ev_session_store_keeps_sessions_across_an_upgrade(
    hass: HomeAssistant, hass_storage
) -> None:
    """A stored EV session document of an older layout survives a re-save."""
    from custom_components.alpha_ems_manager.const import EV_SESSIONS_STORAGE_KEY
    from custom_components.alpha_ems_manager.ems_store import EvSessionStore

    key = EV_SESSIONS_STORAGE_KEY.format(entry_id="E")
    hass_storage[key] = {
        "version": 0,
        "key": key,
        "data": [{"start": "2025-03-05T07:00:00", "kwh": 6.5, "peak_kw": 7.0}],
    }
    store = EvSessionStore(hass, "E")
    sessions = await store.async_load_sessions()
    assert [s.kwh for s in sessions] == [6.5]
    await store.async_save_sessions(sessions)
    again = await EvSessionStore(hass, "E").async_load_sessions()
    assert again == sessions


def test_previous_release_learned_state_keeps_load_and_trend_day() -> None:
    """The weather base profile does not change the load basis: nothing is wiped."""
    from custom_components.alpha_ems_manager.ems.forecast.state import LearnedState
    from custom_components.alpha_ems_manager.ems_history import (
        ensure_load_basis,
        load_basis,
    )

    stored = {
        "version": 1,
        "load": {"count": [3, 4], "bias": [1.02, 0.98]},
        "thermal": {"heating": {"status": "ok", "slope_kwh_per_k": 0.4}},
        "load_basis": "base:airco,boiler",
        "load_trend_day": {"day": "2026-12-01"},
    }
    state = LearnedState.from_dict(copy.deepcopy(stored))
    kept = ensure_load_basis(state, load_basis({"boiler", "airco"}))
    assert kept is state
    assert kept.load == stored["load"]
    assert kept.extra["load_trend_day"] == stored["load_trend_day"]
    assert kept.thermal == stored["thermal"]


def _bias_coord(extra: dict[str, Any]) -> Any:
    from custom_components.alpha_ems_manager.ems.forecast.state import LearnedState

    return SimpleNamespace(ems_learned=LearnedState(extra=extra))


def test_component_bias_survives_a_restart_through_learned_state() -> None:
    """Taught through the real call site, saved in extra, restored after restart."""
    from custom_components.alpha_ems_manager.ems.forecast.load_components import (
        ComponentBias,
    )
    from custom_components.alpha_ems_manager.ems.forecast.state import LearnedState
    from custom_components.alpha_ems_manager.ems_runtime.learned import (
        _teach_component_bias,
        restore_component_bias,
    )

    start = datetime(2026, 12, 1, tzinfo=UTC)
    coord = _bias_coord({})
    coord._ems_component_bias = ComponentBias()
    for i in range(100):
        s = start + timedelta(minutes=15 * i)
        coord._ems_issued_components = {s: (1.0, 0.0, 0.0)}
        _teach_component_bias(coord, SimpleNamespace(start_utc=s), 1.5, None)
    before = coord._ems_component_bias.correction("base")
    assert before == 1.5

    stored = LearnedState.from_dict(copy.deepcopy(coord.ems_learned.to_dict()))
    fresh = SimpleNamespace(ems_learned=stored)
    restore_component_bias(fresh)
    assert fresh._ems_component_bias.correction("base") == before


def test_learned_state_without_component_bias_key_is_neutral() -> None:
    from custom_components.alpha_ems_manager.ems_runtime.learned import (
        restore_component_bias,
    )

    coord = _bias_coord({"load_trend_day": {"day": "2026-12-01"}})
    restore_component_bias(coord)
    assert coord._ems_component_bias.correction("base") == 1.0


@pytest.mark.parametrize("bad", ["junk", 7, {"base": [[float("nan"), 1.0]] * 50}])
def test_corrupt_component_bias_key_is_neutral(bad: Any) -> None:
    from custom_components.alpha_ems_manager.ems_runtime.learned import (
        restore_component_bias,
    )

    coord = _bias_coord({"component_bias": bad})
    restore_component_bias(coord)
    assert coord._ems_component_bias.correction("base") == 1.0


def test_load_basis_change_drops_component_bias() -> None:
    from custom_components.alpha_ems_manager.ems_history import ensure_load_basis

    state = _bias_coord({"component_bias": {"base": [[1.0, 1.0]]}}).ems_learned
    assert "component_bias" not in ensure_load_basis(state, "base:boiler").extra


async def test_ev_session_store_old_payload_has_unknown_window(
    hass: HomeAssistant, hass_storage
) -> None:
    """A version 1 payload without the window keys loads with unknown fields."""
    from custom_components.alpha_ems_manager.const import EV_SESSIONS_STORAGE_KEY
    from custom_components.alpha_ems_manager.ems_store import EvSessionStore

    key = EV_SESSIONS_STORAGE_KEY.format(entry_id="W")
    hass_storage[key] = {
        "version": 1,
        "key": key,
        "data": {"sessions": [{"start": "2025-03-05T07:00:00", "kwh": 6.5}]},
    }
    (session,) = await EvSessionStore(hass, "W").async_load_sessions()
    assert session.kwh == 6.5
    assert session.plug_in is None and session.unplug is None
    assert session.available_min is None and session.soc_plug_in is None


@pytest.mark.parametrize("version", [1, 2])
async def test_finance_days_document_survives_upgrade(
    hass: HomeAssistant, hass_storage: dict[str, Any], version: int
) -> None:
    from custom_components.alpha_ems_manager.ems_finance_day_store import (
        FinanceDayStore,
    )

    key = f"{DOMAIN}.E.finance_days"
    days = {
        f"2026-08-{d:02d}": {"date": f"2026-08-{d:02d}", "planned_net_cost_eur": d}
        for d in range(1, 6)
    }
    hass_storage[key] = {
        "version": version,
        "minor_version": 1,
        "key": key,
        "data": {"days": copy.deepcopy(days)},
    }
    # Version 1 gains the cycle fields as None; every seeded value is kept.
    from custom_components.alpha_ems_manager.ems.insight.day_history import (
        CYCLE_FIELDS,
    )
    from custom_components.alpha_ems_manager.ems_finance_day_store import V3_FIELDS

    if version == 1:
        days = {d: {**dict.fromkeys(CYCLE_FIELDS), **row} for d, row in days.items()}
    days = {d: {**dict.fromkeys(V3_FIELDS), **row} for d, row in days.items()}
    store = FinanceDayStore(hass, "E")
    await store.async_load()
    assert {d: store.get_row(d) for d in store.days()} == days
    await store.async_flush()
    again = FinanceDayStore(hass, "E")
    await again.async_load()
    assert {d: again.get_row(d) for d in again.days()} == days


async def test_finance_days_v2_survives_upgrade_restart(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    from custom_components.alpha_ems_manager.ems_finance_day_store import (
        V3_FIELDS,
        FinanceDayStore,
    )

    key = f"{DOMAIN}.E.finance_days"
    old = {"date": "2026-08-01", "planned_net_cost_eur": 3.0, "tariff": "a:b"}
    hass_storage[key] = {
        "version": 2,
        "minor_version": 1,
        "key": key,
        "data": {"days": {"2026-08-01": copy.deepcopy(old)}},
    }
    store = FinanceDayStore(hass, "E")
    await store.async_load()
    await store.async_flush()
    again = FinanceDayStore(hass, "E")
    await again.async_load()
    row = again.get_row("2026-08-01") or {}
    assert all(row[k] == v for k, v in old.items())
    assert all(row[name] is None for name in V3_FIELDS)


async def test_finance_days_v3_without_periods_loads_empty(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    from custom_components.alpha_ems_manager.ems_finance_day_store import (
        FinanceDayStore,
    )

    key = f"{DOMAIN}.E.finance_days"
    days = {"2026-08-01": {"date": "2026-08-01", "planned_net_cost_eur": 1}}
    hass_storage[key] = {
        "version": 3,
        "minor_version": 1,
        "key": key,
        "data": {"days": copy.deepcopy(days)},
    }
    store = FinanceDayStore(hass, "E")
    await store.async_load()
    # Nothing is stored for the periods: the upgrade neither adds nor rewrites
    # them. ``period_records`` computes the running month and year on read
    # (``status: open``, #4871) and never persists them.
    assert store._months == {} and store._years == {}
    assert store.period_records(date(2026, 9, 1)) == {"months": {}, "years": {}}
    open_records = store.period_records(date(2026, 8, 20))
    assert open_records["months"]["2026-08"]["status"] == "open"
    assert open_records["years"]["2026"]["status"] == "open"
    assert store._months == {} and store._years == {}
    await store.async_flush()
    assert hass_storage[key]["data"] == {"days": days}
    assert store.days() == ["2026-08-01"]


async def test_finance_days_v3_without_backfill_loads_as_never_run(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    from custom_components.alpha_ems_manager.ems_finance_day_store import (
        FinanceDayStore,
    )

    key = f"{DOMAIN}.E.finance_days"
    hass_storage[key] = {
        "version": 3,
        "minor_version": 1,
        "key": key,
        "data": {"days": {"2026-08-01": {"date": "2026-08-01"}}},
    }
    store = FinanceDayStore(hass, "E")
    await store.async_load()
    assert store.backfill is None and not store.read_only
    store.set_backfill("2026-07-01", "2026-07-31")
    await store.async_flush()
    assert hass_storage[key]["version"] == 3
    assert hass_storage[key]["data"]["backfill"]["last"] == "2026-07-31"


# -- upgrade, downgrade, upgrade (frozen beta.121 codecs) -------------------


def _hold_known(day: dict[str, Any]) -> dict[str, Any]:
    """The seed fields beta.121 knows (newer fields are legitimately dropped).

    ``flags`` are derived and recomputed on every write, and one of them reads
    ``discharge_kwh_hold_peak`` (new in beta.122, dropped by a downgrade), so
    they are not learned data and are left out.
    """
    known = set(prev.prev_new_day("x"))
    return {k: v for k, v in day.items() if k in known}


def _round_trip(
    seed: dict[str, Any],
    *,
    day_to_dict: Callable[[Any], dict[str, Any]] = prev.prev_day_to_dict,
    encode: Callable[[Any], dict[str, Any]] = prev.prev_encode_day,
    drop_heating_days: bool = False,
) -> dict[str, Any]:
    """Current write, previous read+write (downgrade), current read+write."""
    from custom_components.alpha_ems_manager.ems.forecast.state import LearnedState
    from custom_components.alpha_ems_manager.ems.insight import (
        hold_gate_comparison as hg,
    )
    from custom_components.alpha_ems_manager.storage import DayRecord

    day = downgrade_seed.DAY
    old = prev.prev_day_from_dict(day, copy.deepcopy(seed["day"]), downgrade_seed.TZ)
    assert old is not None
    back = DayRecord.from_dict(day, day_to_dict(old), downgrade_seed.TZ)
    assert back is not None

    hold: dict[str, Any] = {}
    for key, raw in seed["hold_gate"].items():
        stored = encode(prev.prev_decode_day(copy.deepcopy(raw), key))
        decoded = hg.decode_day(stored, key)
        assert decoded is not None
        hold[key] = hg.encode_day(decoded)

    learned_raw = copy.deepcopy(seed["learned"])
    if drop_heating_days:
        learned_raw["thermal"]["heating"].pop("days")
    learned = LearnedState.from_dict(learned_raw).to_dict()
    return {"day": back.to_dict(), "hold_gate": hold, "learned": learned}


def _compare(seed: dict[str, Any], result: dict[str, Any]) -> list[str]:
    expected = {
        "day": {k: seed["day"][k] for k in ("ra", "rb")},
        "hold_gate": {k: _hold_known(v) for k, v in seed["hold_gate"].items()},
        "learned": {"thermal": seed["learned"]["thermal"]},
    }
    return missing_or_changed(expected, result)


def test_seed_has_role_series_hold_days_and_heating_days() -> None:
    seed = downgrade_seed.build()
    for key, nones in (
        ("ra", downgrade_seed.AIRCO_NONE),
        ("rb", downgrade_seed.BOILER_NONE),
    ):
        series = seed["day"][key]
        assert len(series) == 96
        assert [i for i, v in enumerate(series) if v is None] == list(nones)
        assert len(nones) >= 2
    assert len(seed["hold_gate"]) >= 3
    assert all(d["recent"] for d in seed["hold_gate"].values())
    assert seed["learned"]["thermal"]["heating"]["days"] == 13


def test_upgrade_downgrade_upgrade_keeps_learned_data() -> None:
    seed = downgrade_seed.build()
    result = _round_trip(seed)
    assert _compare(seed, result) == []
    assert result["learned"]["thermal"]["heating"]["days"] == 13
    assert all(d["recent"] for d in result["hold_gate"].values())


def test_none_quarters_stay_none_through_both_codecs() -> None:
    seed = downgrade_seed.build()
    result = _round_trip(seed)
    for key, nones in (
        ("ra", downgrade_seed.AIRCO_NONE),
        ("rb", downgrade_seed.BOILER_NONE),
    ):
        for index in range(96):
            if index in nones:
                assert result["day"][key][index] is None, (key, index)
                assert seed["day"][key][index] is None, (key, index)
            else:
                assert result["day"][key][index] is not None, (key, index)
                assert result["day"][key][index] == seed["day"][key][index]


def _drop_ra(rec: Any) -> dict[str, Any]:
    out = prev.prev_day_to_dict(rec)
    out.pop("ra", None)
    return out


def _drop_recent(rec: Any) -> dict[str, Any]:
    return {**prev.prev_encode_day(rec), "recent": []}


@pytest.mark.parametrize(
    "broken",
    [
        {"day_to_dict": _drop_ra},
        {"encode": _drop_recent},
        {"drop_heating_days": True},
    ],
    ids=["drops_ra", "drops_hold_gate_recent", "drops_heating_days"],
)
def test_broken_codec_is_caught_by_the_comparison(broken: dict[str, Any]) -> None:
    seed = downgrade_seed.build()
    assert _compare(seed, _round_trip(seed, **broken))
