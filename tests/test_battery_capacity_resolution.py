"""Battery capacity resolution: configured, discovered, learned, else unconfirmed."""

from __future__ import annotations

import asyncio
import inspect
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from custom_components.alpha_ems_manager import ems_bridge as b
from custom_components.alpha_ems_manager.const import CONF_BATTERY_CAPACITY_KWH
from custom_components.alpha_ems_manager.ems.assets.battery import BatterySpec
from custom_components.alpha_ems_manager.ems.discovery import capacity as cap
from custom_components.alpha_ems_manager.ems.discovery.confidence import (
    Confidence,
    Source,
    discovered,
)
from custom_components.alpha_ems_manager.ems.discovery.profile import (
    BatteryInfo,
    InstallationProfile,
)
from custom_components.alpha_ems_manager.ems.forecast import battery_learn as bl
from custom_components.alpha_ems_manager.ems.forecast.state import LearnedState
from custom_components.alpha_ems_manager.ems.reserve_model import rounded_cutoff_percent
from custom_components.alpha_ems_manager.ems_runtime import learned as learned_mod
from custom_components.alpha_ems_manager.option_suggestions import (
    suggest_battery_capacity,
)

from .test_ems_bridge import _snap

T0 = datetime(2027, 1, 1, tzinfo=UTC)


def _swings(capacity: float, n: int = 8, soc_lo=0.1, soc_hi=0.9, jitter=None):
    """Alternating full charge/discharge swings of a battery of ``capacity`` kWh."""
    out, t, soc = [], T0, soc_lo
    q = 0.25
    for i in range(n):
        up = i % 2 == 0
        target = soc_hi if up else soc_lo
        k = 8
        scale = 1.0 if jitter is None else jitter[i % len(jitter)]
        step = (target - soc) / k
        for _ in range(k):
            stored = abs(step) * capacity * scale
            t += timedelta(hours=q)
            soc += step
            out.append(
                bl.QuarterSample(
                    t,
                    q,
                    soc,
                    stored / (0.9**0.5) if up else 0.0,
                    stored * (0.9**0.5) if not up else 0.0,
                    False,
                )
            )
    return out


# --- resolver ---------------------------------------------------------------


def test_missing_capacity_is_unconfirmed_with_a_reason_and_no_value():
    r = cap.resolve_capacity()
    assert r.source == cap.SOURCE_UNCONFIRMED
    assert r.value_kwh is None and r.confidence is None and r.reason


@pytest.mark.parametrize("bad", [0, -3.0, float("nan"), float("inf"), True])
def test_unusable_values_never_resolve(bad):
    assert (
        cap.resolve_capacity(bad, bad, cap.SOURCE_REGISTER, None, bad).value_kwh is None
    )


def test_each_source_carries_source_and_confidence():
    reg = cap.resolve_capacity(None, 9.5, cap.SOURCE_REGISTER, Confidence.LIKELY)
    assert (reg.value_kwh, reg.source, reg.confidence) == (
        9.5,
        "register",
        Confidence.LIKELY,
    )
    attr = cap.resolve_capacity(None, 9.5, cap.SOURCE_ATTRIBUTE, Confidence.LIKELY)
    assert attr.source == "attribute"
    tab = cap.resolve_capacity(None, 10.0, cap.SOURCE_MODEL_TABLE, Confidence.CERTAIN)
    assert (tab.source, tab.confidence) == ("model_table", Confidence.CERTAIN)
    lrn = cap.resolve_capacity(learned_kwh=7.0)
    assert (lrn.value_kwh, lrn.source, lrn.confidence) == (
        7.0,
        "learned",
        Confidence.LIKELY,
    )


def test_learned_never_overrides_confirmed_or_discovered():
    conf = cap.resolve_capacity(10.0, 9.0, cap.SOURCE_REGISTER, Confidence.LIKELY, 7.0)
    assert (conf.value_kwh, conf.source) == (10.0, "configured")
    disc = cap.resolve_capacity(None, 9.0, cap.SOURCE_REGISTER, Confidence.LIKELY, 7.0)
    assert (disc.value_kwh, disc.source) == (9.0, "register")


# --- discovery --------------------------------------------------------------


def test_discovery_sources_are_register_and_model_table():
    from tests.ems.discovery.test_classify_battery_inverter import (
        GENERIC,
        _run,
        _sensor,
        _setup,
    )

    b1, _, bat = _setup()
    _sensor(
        b1, "sensor.test_battery_usable_capacity", bat, "kWh", "9.5", "energy_storage"
    )
    assert _run(b1)["batteries"][0].capacity_kwh_net.source.kind == "register"
    b2, _, _ = _setup()
    info = _run(b2, GENERIC)["batteries"][0]
    assert info.capacity_kwh_net.source.kind == "model_table"


# --- learner ----------------------------------------------------------------


def test_clean_swings_give_a_capacity():
    got = bl.learn_capacity(_swings(10.0))
    assert got is not None
    assert got.capacity_kwh == pytest.approx(10.0, rel=0.02)
    assert got.coverage_soc_delta >= bl.CAPACITY_MIN_COVERAGE_SOC_DELTA


def test_noisy_swings_are_rejected_by_the_spread_limit():
    noisy = _swings(10.0, jitter=[0.6, 1.4, 1.0, 0.7])
    assert bl.learn_capacity(noisy) is None


def test_narrow_soc_range_is_rejected_by_the_coverage_limit():
    assert bl.learn_capacity(_swings(10.0, soc_lo=0.5, soc_hi=0.65)) is None


def test_too_few_swings_give_nothing():
    assert bl.learn_capacity(_swings(10.0, n=3)) is None
    assert bl.learn_capacity([]) is None


class _Store:
    def __init__(self):
        self.saved = []

    def async_save(self, value):
        self.saved.append(value)


class _Hass:
    def __init__(self, store):
        self.data = {learned_mod.EMS_STORE_DATA_KEY: {"e1": store}}

    async def async_add_executor_job(self, fn, *a):
        return fn(*a)


def _coord(configured):
    return SimpleNamespace(
        hass=_Hass(_Store()),
        entry=SimpleNamespace(entry_id="e1"),
        config=SimpleNamespace(battery_capacity_kwh=configured),
        ems_learned=LearnedState(),
        learned_battery=None,
    )


@pytest.mark.parametrize("configured", [None, 0, -1.0])
def test_learn_battery_without_capacity_proposes_a_likely_value(configured):
    coord = _coord(configured)
    with (
        patch.object(learned_mod, "all_days", return_value=[]),
        patch.object(learned_mod, "samples_from_records", return_value=_swings(10.0)),
    ):
        asyncio.run(learned_mod.learn_battery(coord))
    est = coord.learned_battery
    assert est.capacity_kwh == pytest.approx(10.0, rel=0.02)
    assert est.capacity_source == "learned" and est.capacity_confidence == "likely"
    # The proposal is persisted through the save path (#2394) with its source.
    saved = coord.hass.data[learned_mod.EMS_STORE_DATA_KEY]["e1"].saved
    assert len(saved) == 1
    assert saved[0].battery["capacity_source"] == "learned"
    assert saved[0].battery["capacity_confidence"] == "likely"
    assert saved[0].battery["capacity_kwh"] == pytest.approx(est.capacity_kwh)
    assert coord.ems_learned is saved[0]


def test_learn_battery_without_capacity_and_weak_evidence_proposes_nothing():
    coord = _coord(None)
    with (
        patch.object(learned_mod, "all_days", return_value=[]),
        patch.object(learned_mod, "samples_from_records", return_value=[]),
    ):
        asyncio.run(learned_mod.learn_battery(coord))
    assert coord.learned_battery is None


# --- planner and spec -------------------------------------------------------

RESERVE_FLOORS = {"off": 10.0, "on_not_raised": 10.0, "on_raised": 40.0}


@pytest.mark.parametrize("state", list(RESERVE_FLOORS))
def test_planner_gets_no_battery_without_a_configured_capacity(state):
    snap = _snap(
        battery_capacity_kwh=None,
        battery_capacity_learned_kwh=8.0,
        battery_min_soc_percent=RESERVE_FLOORS[state],
    )
    assert b._battery(snap) is None


@pytest.mark.parametrize("state", list(RESERVE_FLOORS))
def test_learned_value_outside_the_band_never_overrides_a_configured_one(state):
    snap = _snap(
        battery_capacity_learned_kwh=3.0,
        battery_min_soc_percent=RESERVE_FLOORS[state],
    )
    spec = b._battery(snap)
    assert spec.capacity_kwh == 10.0
    # The LP floor is the rounded write floor of the physical floor (#3627).
    assert spec.min_soc_frac == pytest.approx(
        rounded_cutoff_percent(RESERVE_FLOORS[state]) / 100.0
    )


def test_battery_spec_has_no_default_capacity():
    assert inspect.signature(BatterySpec).parameters["capacity_kwh"].default is (
        inspect.Parameter.empty
    )
    with pytest.raises(TypeError):
        BatterySpec()


# --- suggestions ------------------------------------------------------------

SRC = Source("test", "b1")


def _profile(item=None):
    return InstallationProfile(
        batteries=(BatteryInfo(ref="b1", capacity_kwh_net=item),)
    )


def test_suggestion_without_any_source_is_unconfirmed_with_a_reason():
    r = suggest_battery_capacity(_profile(), {}, {})
    assert r.source == "unconfirmed" and r.value_kwh is None and r.reason
    assert suggest_battery_capacity(None, {}, {}).source == "unconfirmed"


def test_suggestion_uses_discovered_source_then_learned_and_stored_wins():
    item = discovered(9.5, Confidence.LIKELY, Source("register", "b1"))
    r = suggest_battery_capacity(_profile(item), {}, {}, learned_kwh=7.0)
    assert (r.value_kwh, r.source) == (9.5, "register")
    r = suggest_battery_capacity(_profile(), {}, {}, learned_kwh=7.0)
    assert (r.value_kwh, r.source, r.confidence) == (7.0, "learned", Confidence.LIKELY)
    r = suggest_battery_capacity(
        _profile(item), {CONF_BATTERY_CAPACITY_KWH: 12.0}, {}, 7.0
    )
    assert (r.value_kwh, r.source) == (12.0, "configured")
