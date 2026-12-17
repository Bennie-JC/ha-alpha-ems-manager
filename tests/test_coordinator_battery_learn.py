"""Tests for the daily learned-battery hook on the coordinator."""

from __future__ import annotations

import dataclasses
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager import coordinator as coord
from custom_components.alpha_ems_manager.const import EMS_STORE_DATA_KEY
from custom_components.alpha_ems_manager.ems.forecast.battery_learn import (
    BatteryEstimate,
)
from custom_components.alpha_ems_manager.ems.forecast.state import LearnedState
from custom_components.alpha_ems_manager.ems_runtime import learned as learned_mod

Coordinator = coord.AlphaEmsCoordinator
EST = BatteryEstimate(standby_w=30.0, round_trip=0.9, capacity_kwh=9.0)
_PROVENANCE = {
    "days_used": 0,
    "days_skipped": 0,
    "mixed_meter_devices": False,
    "source_match": "no_fingerprint",
    "legacy_days_used": 0,
}


def _windowed_like(est):
    """A windowed result carrying the round trip of a stubbed ``estimate``."""
    return BatteryEstimate(
        None,
        est.round_trip,
        None,
        confidence={"round_trip": est.confidence.get("round_trip", 0.5)},
        round_trip_raw=est.round_trip,
        round_trip_visible=est.round_trip,
    )


def _stub_estimate(est):
    """Patch the whole-history and the windowed estimate to agree on ``est``."""
    from contextlib import ExitStack

    stack = ExitStack()
    stack.enter_context(patch.object(learned_mod, "estimate", return_value=est))
    stack.enter_context(
        patch.object(learned_mod, "estimate_windowed", return_value=_windowed_like(est))
    )
    return stack


class FakeStore:
    def __init__(self, state, fail=False):
        self.state, self.fail, self.saved = state, fail, []

    def async_save(self, state):
        if self.fail:
            raise RuntimeError("boom")
        self.saved.append(state)


class FakeHass:
    def __init__(self, store):
        self.data = {EMS_STORE_DATA_KEY: {"e1": store}} if store else {}
        self.tasks = []

    async def async_add_executor_job(self, fn, *args):
        return fn(*args)

    def async_create_task(self, task):
        self.tasks.append(task)
        task.close()


def _make(store, learned=None, state=None):
    return SimpleNamespace(
        ems_learned=state if state is not None else LearnedState(),
        hass=FakeHass(store),
        entry=SimpleNamespace(entry_id="e1"),
        config=SimpleNamespace(battery_capacity_kwh=10.0),
        store=SimpleNamespace(days={}),
        learned_battery=learned,
        _battery_learn_day=None,
    )


async def test_hook_sets_estimate_and_keeps_other_sections():
    state = LearnedState(load={"a": 1}, pv={"b": 2}, thermal={"c": 3}, extra={"z": 4})
    store = FakeStore(state)
    me = _make(store, state=state)
    with _stub_estimate(EST):
        await Coordinator.async_learn_battery(me)
    got = me.learned_battery
    assert (got.standby_w, got.round_trip, got.capacity_kwh) == (30.0, 0.9, 9.0)
    (saved,) = store.saved
    assert saved == dataclasses.replace(state, battery=dataclasses.asdict(got))
    assert saved.load == {"a": 1} and saved.extra == {"z": 4}


def _profile_coord(hass, soc_entity="sensor.soc"):
    return SimpleNamespace(
        hass=hass,
        config=SimpleNamespace(battery_soc_entity=soc_entity),
        inverter_profile=None,
        _inverter_profile_checked=None,
    )


def _registry_with_voltage(hass, model=None):
    """A synthetic device with a SoC entity and a voltage entity."""
    entry = MockConfigEntry(domain="test")
    entry.add_to_hass(hass)
    dev = dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={("test", "dev1")},
        manufacturer="Acme",
        model=model,
    )
    ereg = er.async_get(hass)
    ereg.async_get_or_create(
        "sensor", "test", "soc", suggested_object_id="soc", device_id=dev.id
    )
    ereg.async_get_or_create(
        "sensor",
        "test",
        "volt",
        suggested_object_id="batt_volt",
        device_id=dev.id,
        original_device_class="voltage",
    )


async def test_inverter_profile_default_then_voltage_class_once_available(hass):
    """AC-5/AC-6: default while the voltage is unavailable, then one retry per hour."""
    _registry_with_voltage(hass)
    hass.states.async_set("sensor.batt_volt", "unavailable")
    me = _profile_coord(hass)
    Coordinator._resolve_inverter_profile(me)
    assert (me.inverter_profile.key, me.inverter_profile.source) == (
        "generic_default",
        "default",
    )
    first = me._inverter_profile_checked

    hass.states.async_set("sensor.batt_volt", "590")
    soon = first + timedelta(minutes=59)
    learned_mod.retry_inverter_profile(me, soon)
    assert me.inverter_profile.source == "default"  # at most one retry per hour

    learned_mod.retry_inverter_profile(me, first + timedelta(hours=1))
    assert (me.inverter_profile.key, me.inverter_profile.source) == (
        "hv_hybrid",
        "voltage_class",
    )

    # Resolved: no further lookup, however often it is called.
    with patch.object(learned_mod, "_device_identity", side_effect=AssertionError):
        for hours in range(2, 6):
            learned_mod.retry_inverter_profile(me, first + timedelta(hours=hours))
    assert me.inverter_profile.key == "hv_hybrid"

    # A reload rebuilds the same profile from the same registry and state.
    reloaded = _profile_coord(hass)
    Coordinator._resolve_inverter_profile(reloaded)
    assert reloaded.inverter_profile == me.inverter_profile


async def test_inverter_profile_registry_model_wins_over_voltage(hass):
    _registry_with_voltage(hass, model="MultiPlus-II 48/5000")
    hass.states.async_set("sensor.batt_volt", "590")
    me = _profile_coord(hass)
    Coordinator._resolve_inverter_profile(me)
    assert (me.inverter_profile.key, me.inverter_profile.source) == (
        "lv48_hybrid",
        "registry",
    )


async def test_inverter_profile_without_a_device_is_the_default(hass):
    me = _profile_coord(hass, soc_entity="sensor.unknown")
    Coordinator._resolve_inverter_profile(me)
    assert me.inverter_profile.source == "default"


async def test_inverter_profile_lookup_failure_never_raises(hass):
    me = _profile_coord(hass)
    with patch.object(learned_mod, "_device_identity", side_effect=RuntimeError("x")):
        Coordinator._resolve_inverter_profile(me)
    assert me.inverter_profile.source == "default"


async def test_physical_tick_and_quarter_hook_feed_the_retry():
    """The retry is wired into both call sites, not just defined."""
    calls = []
    now = datetime(2026, 1, 1, tzinfo=UTC)
    me = SimpleNamespace(control_mode="off", _note_tick=lambda *a: None)
    with patch.object(coord, "retry_inverter_profile", lambda c, n: calls.append(n)):
        await Coordinator._async_physical_tick(me, now)
    assert calls == [now]
    me2 = SimpleNamespace(hass=SimpleNamespace(), _battery_learn_day=None)
    with (
        patch.object(coord, "retry_inverter_profile", lambda c, n: calls.append(n)),
        patch.object(coord, "schedule_battery_learning"),
    ):
        Coordinator._schedule_battery_learning(me2)
    assert len(calls) == 2


async def test_learner_gets_the_profile_efficiency():
    state = LearnedState()
    me = _make(FakeStore(state), state=state)
    me.inverter_profile = SimpleNamespace(eta_i=1.0)
    with patch.object(learned_mod, "estimate", return_value=EST) as est:
        await Coordinator.async_learn_battery(me)
    assert est.call_args.args[2] == 1.0
    me2 = _make(FakeStore(LearnedState()))
    with patch.object(learned_mod, "estimate", return_value=EST) as est:
        await Coordinator.async_learn_battery(me2)
    assert est.call_args.args[2] is None


@pytest.mark.parametrize("failing", ["estimator", "store"])
async def test_failures_leave_the_value_unchanged(failing):
    store = FakeStore(LearnedState(), fail=failing == "store")
    me = _make(store, learned=EST)
    before = me.ems_learned
    if failing == "estimator":
        with patch.object(learned_mod, "estimate", side_effect=ValueError("x")):
            await Coordinator.async_learn_battery(me)
    else:
        await Coordinator.async_learn_battery(me)
    assert me.learned_battery == EST
    assert me.ems_learned is before


async def test_missing_store_is_a_no_op():
    me = _make(None)
    await Coordinator.async_learn_battery(me)
    assert me.learned_battery is None


async def test_none_standby_keeps_previous_value_and_confidence():
    prev = BatteryEstimate(
        standby_w=30.0,
        round_trip=0.9,
        capacity_kwh=9.0,
        confidence={"standby_w": 0.8},
    )
    new = BatteryEstimate(
        standby_w=None,
        round_trip=0.85,
        capacity_kwh=9.5,
        confidence={"round_trip": 0.6},
    )
    state = LearnedState()
    store = FakeStore(state)
    me = _make(store, learned=prev, state=state)
    with _stub_estimate(new):
        await Coordinator.async_learn_battery(me)
    assert me.learned_battery.standby_w == 30.0
    conf = me.learned_battery.confidence
    assert conf["round_trip"] == 0.6 and conf["standby_w"] == 0.8
    assert me.learned_battery.round_trip == 0.85
    (saved,) = store.saved
    assert saved.battery["standby_w"] == 30.0
    assert saved.battery["capacity_kwh"] == 9.5


async def test_sequence_new_standby_replaces_then_none_keeps_it():
    state = LearnedState()
    store = FakeStore(state)
    me = _make(store, state=state)
    first = BatteryEstimate(30.0, 0.9, 9.0, confidence={"standby_w": 0.7})
    second = BatteryEstimate(45.0, 0.9, 9.0, confidence={"standby_w": 0.9})
    empty = BatteryEstimate(None, 0.9, 9.0)
    for est in (first, second, empty):
        with patch.object(learned_mod, "estimate", return_value=est):
            await Coordinator.async_learn_battery(me)
        me._battery_learn_day = None
    assert me.learned_battery.standby_w == 45.0
    assert me.learned_battery.confidence["standby_w"] == 0.9


def _trusted_est(rt=0.85, conf=0.8, windows=6):
    return BatteryEstimate(
        30.0, rt, 9.0, confidence={"round_trip": conf}, windows_valid=windows
    )


async def _run(me, est, day):
    with (
        patch.object(learned_mod, "estimate", return_value=est),
        patch.object(learned_mod, "estimate_windowed", return_value=est),
        patch.object(
            learned_mod.dt_util,
            "now",
            return_value=datetime.combine(day, datetime.min.time()),
        ),
    ):
        await Coordinator.async_learn_battery(me)
    me._battery_learn_day = None


async def test_last_trusted_survives_rejected_runs_and_a_restart():
    """AC-1/AC-2: good, rejected, rejected keeps the stored value; restart too."""
    state = LearnedState()
    store = FakeStore(state)
    me = _make(store, state=state)
    d0 = date(2026, 3, 1)
    await _run(me, _trusted_est(), d0)
    held = {"value_pct": 85.0, "confidence": 0.8, "day": d0.isoformat()}
    assert me.learned_battery.last_trusted == held
    low_conf = _trusted_est(conf=0.1)
    out_of_range = _trusted_est(rt=0.5, conf=0.9)
    thin = _trusted_est(windows=1)
    nothing = BatteryEstimate(None, None, 9.0)
    for i, est in enumerate((low_conf, out_of_range, thin, nothing), start=1):
        await _run(me, est, d0 + timedelta(days=i))
        assert me.learned_battery.last_trusted == held
        assert store.saved[-1].battery["last_trusted"] == held
    restarted = SimpleNamespace(ems_learned=me.ems_learned, learned_battery=None)
    learned_mod.restore_learned_battery(restarted)
    assert restarted.learned_battery.last_trusted == held
    # A newer trusted result replaces it.
    await _run(me, _trusted_est(rt=0.88, conf=0.9), d0 + timedelta(days=9))
    assert me.learned_battery.last_trusted["value_pct"] == 88.0


async def test_rejected_first_run_stores_no_last_trusted():
    state = LearnedState()
    me = _make(FakeStore(state), state=state)
    await _run(me, _trusted_est(conf=0.1), date(2026, 3, 1))
    assert me.learned_battery.last_trusted is None


async def test_none_standby_without_previous_stays_none():
    state = LearnedState()
    me = _make(FakeStore(state), state=state)
    new = BatteryEstimate(None, 0.9, 9.0)
    with _stub_estimate(new):
        await Coordinator.async_learn_battery(me)
    assert me.learned_battery.standby_w is None
    assert me.learned_battery.round_trip == 0.9
    assert me.learned_battery.capacity_kwh == 9.0


def test_stored_section_without_standby_confidence_still_loads():
    old = {"standby_w": 30.0, "round_trip": 0.9, "capacity_kwh": 9.0}
    me = SimpleNamespace(ems_learned=LearnedState(battery=old), learned_battery=None)
    learned_mod.restore_learned_battery(me)
    assert me.learned_battery.standby_w == 30.0
    assert me.learned_battery.confidence == {}


def test_runs_at_most_once_per_local_day():
    me = _make(FakeStore(LearnedState()))
    me.async_learn_battery = lambda: coro()

    async def coro():
        return None

    Coordinator._schedule_battery_learning(me)
    Coordinator._schedule_battery_learning(me)
    assert len(me.hass.tasks) == 1
    me._battery_learn_day = None
    Coordinator._schedule_battery_learning(me)
    assert len(me.hass.tasks) == 2


def _tagged_days(spec):
    from custom_components.alpha_ems_manager.storage import DayRecord

    return [
        DayRecord(
            day=date(2027, 1, 1 + i),
            tz_key="Europe/Amsterdam",
            source_tag=None if fp is None else {"fingerprint": fp},
        )
        for i, fp in enumerate(spec)
    ]


async def test_learn_battery_feeds_only_the_current_source_set_and_reports_it():
    state = LearnedState()
    store = FakeStore(state)
    c = _make(store, state=state)
    c.source_tag = {"fingerprint": "a", "single_device": False}
    days = _tagged_days(["a"] * 8 + ["b"] * 3)
    with (
        patch.object(learned_mod, "all_days", return_value=days),
        patch.object(
            learned_mod,
            "samples_from_records",
            wraps=learned_mod.samples_from_records,
        ) as spy,
    ):
        await learned_mod.learn_battery(c)
    assert [r.source_tag["fingerprint"] for r in spy.call_args.args[0]] == ["a"] * 8
    est = c.learned_battery
    assert (est.days_used, est.days_skipped) == (8, 3)
    assert est.mixed_meter_devices is True
    assert est.source_match == "matched"
    assert store.saved[0].battery["days_used"] == 8


async def test_learn_battery_reports_legacy_fallback():
    state = LearnedState()
    c = _make(FakeStore(state), state=state)
    c.source_tag = {"fingerprint": "a", "single_device": True}
    with patch.object(
        learned_mod, "all_days", return_value=_tagged_days(["a"] * 2 + [None] * 3)
    ):
        await learned_mod.learn_battery(c)
    assert c.learned_battery.source_match == "legacy_fallback"
    assert c.learned_battery.legacy_days_used == 3
    assert c.learned_battery.days_used == 5


_PREVIOUS_KEYS = {
    "standby_w",
    "round_trip",
    "capacity_kwh",
    "charge_eff",
    "discharge_eff",
    "confidence",
    "round_trip_raw",
    "capacity_source",
    "capacity_confidence",
    "days_used",
    "days_skipped",
    "mixed_meter_devices",
    "source_match",
    "legacy_days_used",
    "round_trip_visible",
    "inverter_efficiency",
    "rejected_reason",
    "windows_skipped",
}
_NEW_KEYS = {
    "windows_valid",
    "window_reject_reasons",
    "last_trusted",
    "inverter_source",
}


def _weekly_samples(rts):
    from tests.ems.forecast.test_battery_learn import _weeks

    return _weeks(rts)


async def _learn_with(samples):
    state = LearnedState()
    store = FakeStore(state)
    c = _make(store, state=state)
    with (
        patch.object(learned_mod, "all_days", return_value=[]),
        patch.object(learned_mod, "samples_from_records", return_value=samples),
    ):
        await learned_mod.learn_battery(c)
    return c, store


async def test_learn_battery_uses_window_round_trip_and_full_standby_capacity():
    from custom_components.alpha_ems_manager.ems.forecast import battery_learn as bl

    # Seven synthetic weeks, one of them an outlier.
    samples = _weekly_samples([0.9, 0.9, 0.5, 0.9, 0.9, 0.9, 0.9])
    c, store = await _learn_with(samples)
    full = bl.estimate(samples, 10.0, None)
    win = bl.estimate_windowed(samples, 10.0, None)
    est = c.learned_battery
    assert (est.standby_w, est.capacity_kwh) == (full.standby_w, full.capacity_kwh)
    assert est.round_trip == win.round_trip is not None
    assert est.round_trip_visible == win.round_trip_visible
    assert est.round_trip_raw == win.round_trip_raw
    assert est.confidence["round_trip"] == win.confidence["round_trip"]
    assert est.rejected_reason == win.rejected_reason
    assert est.windows_skipped >= 1 and est.windows_valid >= bl.MIN_VALID_WINDOWS
    assert est.window_reject_reasons == win.window_reject_reasons
    section = store.saved[-1].battery
    assert set(section) == _PREVIOUS_KEYS | _NEW_KEYS
    assert section["windows_valid"] == est.windows_valid


async def test_learn_battery_too_few_windows_gives_none_with_zero_confidence():
    c, store = await _learn_with(_weekly_samples([0.9] * 2))
    est = c.learned_battery
    assert est.round_trip is None and est.round_trip_visible is None
    assert est.confidence["round_trip"] == 0.0
    assert store.saved[-1].battery["round_trip"] is None


async def test_stored_battery_without_source_fields_loads_and_is_re_estimated():
    old = {"standby_w": 30.0, "round_trip": 0.9, "capacity_kwh": 9.0}
    state = LearnedState(battery=old)
    store = FakeStore(state)
    c = _make(store, state=state)
    learned_mod.restore_learned_battery(c)
    assert c.learned_battery.round_trip == 0.9
    assert c.learned_battery.days_used is None
    with patch.object(learned_mod, "all_days", return_value=[]):
        await learned_mod.learn_battery(c)
    assert c.learned_battery.days_used == 0
    assert len(store.saved) == 1


async def test_learn_battery_identical_on_old_and_new_store():
    from tests.test_storage_reader import VERIFIED, _coord_for, _healthy

    records = _healthy()
    today = records[-1].day
    assert any(r.day == today and r.is_learned is not None for r in records)
    results = []
    seen = []
    for marker in (None, VERIFIED):
        base = _coord_for(records, marker)
        state = LearnedState()
        store = FakeStore(state)
        c = _make(store, state=state)
        c.store, c.storage_marker = base.store, base.storage_marker
        c.quarter_store, c.daily_rows = base.quarter_store, base.daily_rows
        with patch.object(
            learned_mod,
            "samples_from_records",
            wraps=learned_mod.samples_from_records,
        ) as spy:
            await learned_mod.learn_battery(c)
        recs = spy.call_args.args[0]
        seen.append([(r.day, r.to_dict()) for r in recs])
        results.append((c.learned_battery, len(store.saved)))
    assert seen[0] == seen[1]
    assert today in {d for d, _ in seen[0]}
    assert results[0] == results[1] and results[0][1] == 1


# --- coordinator readers behind storage_reader (issue #594) ---------------------


def _reader_pair():
    from tests.test_storage_reader import VERIFIED, _coord_for, _healthy

    today = date(2027, 1, 7)
    records = _healthy(today)
    for record in records[1:3]:
        record.final_benefit = {
            "at": "2027-01-09T00:00:00+00:00",
            "bv": "b1",
            "v": 0.25,
        }
    old = _coord_for(records, None)
    new = _coord_for(records, VERIFIED)
    for each in (old, new):
        each.store.sealed_benefit_eur = 1.5
        each.store.sealed_day_count = 3
        each.store.sealed_through = date(2026, 12, 31)
    return today, old, new


def test_learned_day_dates_equal_on_both_paths_and_skip_in_progress_day() -> None:
    from unittest.mock import patch

    from custom_components.alpha_ems_manager import coordinator as module

    today, old, new = _reader_pair()
    with patch.object(module.dt_util, "now") as now:
        now.return_value = datetime(2027, 1, 7, 12, tzinfo=UTC)
        dates_old = module.AlphaEmsCoordinator.learned_day_dates(old)
        dates_new = module.AlphaEmsCoordinator.learned_day_dates(new)
    assert dates_old == dates_new
    assert today not in dates_new
    assert date(2026, 3, 29) in dates_new and date(2026, 10, 25) in dates_new


def test_lifetime_benefit_equal_on_both_paths() -> None:
    from custom_components.alpha_ems_manager import coordinator as module

    today, old, new = _reader_pair()
    for since in (None, date(2027, 1, 2)):
        a = module.AlphaEmsCoordinator.lifetime_benefit(old, today, since=since)
        b = module.AlphaEmsCoordinator.lifetime_benefit(new, today, since=since)
        assert a == b
        if since is None:
            assert a["sealed_days"] == 5
            assert a["cumulative_realised_benefit_eur"] == 2.0


def test_coordinator_readers_fall_back_when_the_marker_is_not_verified() -> None:
    from custom_components.alpha_ems_manager import coordinator as module

    today, old, _ = _reader_pair()
    old.quarter_store = None  # a new-layout read would raise
    assert module.AlphaEmsCoordinator.lifetime_benefit(old, today)["sealed_days"] > 0


def test_update_data_reads_learning_days_through_the_adapter() -> None:
    import inspect

    from custom_components.alpha_ems_manager import coordinator as module

    source = inspect.getsource(module.AlphaEmsCoordinator._async_update_data)
    assert "_storage_reader.learned_days(self, before=today)" in source
    assert "self.store.learned_days(" not in source


# --- issue #2305: keep the previous capacity, persist the proposal -------------


def _capacity_prior(source="learned", confidence="likely"):
    return BatteryEstimate(
        None,
        None,
        8.0,
        capacity_source=source,
        capacity_confidence=confidence,
    )


async def test_empty_capacity_result_keeps_previous_capacity():
    store = FakeStore(LearnedState())
    me = _make(store, learned=_capacity_prior())
    empty = BatteryEstimate(standby_w=25.0, round_trip=0.9, capacity_kwh=None)
    with patch.object(learned_mod, "estimate", return_value=empty):
        await Coordinator.async_learn_battery(me)
    assert me.learned_battery.capacity_kwh == 8.0
    assert me.learned_battery.capacity_source == "learned"
    assert me.learned_battery.capacity_confidence == "likely"
    assert me.learned_battery.standby_w == 25.0
    (saved,) = store.saved
    assert saved.battery["capacity_kwh"] == 8.0


async def test_new_capacity_replaces_previous_one():
    store = FakeStore(LearnedState())
    me = _make(store, learned=_capacity_prior())
    with patch.object(learned_mod, "estimate", return_value=EST):
        await Coordinator.async_learn_battery(me)
    assert me.learned_battery.capacity_kwh == 9.0


async def test_proposal_is_stored_and_restored_as_likely():
    state = LearnedState()
    store = FakeStore(state)
    me = _make(store, state=state)
    me.config = SimpleNamespace(battery_capacity_kwh=None)
    found = SimpleNamespace(capacity_kwh=7.5, spread_frac=0.1)
    with patch.object(learned_mod, "learn_capacity", return_value=found):
        await Coordinator.async_learn_battery(me)
    (saved,) = store.saved
    assert saved.battery["capacity_kwh"] == 7.5
    restarted = SimpleNamespace(ems_learned=saved, learned_battery=None)
    learned_mod.restore_learned_battery(restarted)
    assert restarted.learned_battery.capacity_kwh == 7.5
    assert restarted.learned_battery.capacity_confidence == "likely"
    assert (
        restarted.learned_battery.capacity_source == me.learned_battery.capacity_source
    )
