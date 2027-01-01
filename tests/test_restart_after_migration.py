"""A config migration that changes the options keeps the restart marker valid.

Synthetic data only. The migration leaves a one-shot in-memory token (same shape
as the unload token); the first ``_arm_restart`` then honours an otherwise valid
marker. Age and profile checks and the four live gate guards stay in force.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.alpha_ems_manager import async_migrate_entry, ems_runner
from custom_components.alpha_ems_manager.const import (
    CONF_AIRCO_DEVICES,
    CONFIG_ENTRY_MINOR_VERSION,
    DOMAIN,
    RELOAD_TOKEN_DATA_KEY,
)
from custom_components.alpha_ems_manager.ems.planner.restart_marker import (
    build_marker,
    options_hash,
)
from custom_components.alpha_ems_manager.ems_runtime import shadow
from tests.test_ems_live_steering import NOW
from tests.test_restart_scenarios import (
    OK,
    RECOVERY_ROUNDS,
    FakeStore,
    _guard_mutation,
    run_rounds,
)

CYCLE = timedelta(minutes=15)
OLD = options_hash({"before": 1})
ENTRY = "entry1"


def _token_hass(age=timedelta(seconds=30)):
    return SimpleNamespace(data={RELOAD_TOKEN_DATA_KEY: {ENTRY: NOW - age}})


def _marker(age=timedelta(minutes=1), profile=None, opts=OLD):
    return build_marker(NOW - age, "1.0.0", opts, profile)


def _with_token(coord):
    coord.hass = _token_hass()


# --- the migration sets the token only when the options change -------------


async def test_migration_that_changes_options_sets_a_token(hass: HomeAssistant):
    entry = MockConfigEntry(
        domain=DOMAIN,
        version=2,
        minor_version=14,
        data={},
        options={CONF_AIRCO_DEVICES: ["climate.a"]},
    )
    entry.add_to_hass(hass)
    before = options_hash(entry.options)
    assert await async_migrate_entry(hass, entry) is True
    assert options_hash(entry.options) != before
    stamp = hass.data[RELOAD_TOKEN_DATA_KEY][entry.entry_id]
    assert isinstance(stamp, datetime) and stamp.tzinfo is not None


async def test_migration_without_option_change_sets_no_token(hass: HomeAssistant):
    entry = MockConfigEntry(
        domain=DOMAIN,
        version=2,
        minor_version=16,
        data={},
        # The 2.16 -> 2.18 steps add these when missing; present, it changes nothing.
        options={
            "inverter_ac_max_kw": 10.0,
            "inverter_model": "SMILE-G3-T10",
            "boiler_comfort_c": 52.5,
        },
    )
    entry.add_to_hass(hass)
    assert await async_migrate_entry(hass, entry) is True
    assert entry.entry_id not in hass.data.get(RELOAD_TOKEN_DATA_KEY, {})


async def test_current_version_entry_sets_no_token(hass: HomeAssistant):
    entry = MockConfigEntry(
        domain=DOMAIN,
        version=2,
        minor_version=CONFIG_ENTRY_MINOR_VERSION,
        data={},
        options={"a": 1},
    )
    entry.add_to_hass(hass)
    assert await async_migrate_entry(hass, entry) is True
    assert entry.entry_id not in hass.data.get(RELOAD_TOKEN_DATA_KEY, {})


async def test_real_migration_token_makes_the_first_arm_warm(hass: HomeAssistant):
    """The token the migration writes is the one ``_arm_restart`` consumes."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        version=2,
        minor_version=14,
        data={},
        options={CONF_AIRCO_DEVICES: ["climate.a"]},
    )
    entry.add_to_hass(hass)
    await async_migrate_entry(hass, entry)
    stamp = hass.data[RELOAD_TOKEN_DATA_KEY][entry.entry_id]
    coord = SimpleNamespace(hass=hass, entry=entry)
    assert shadow._consume_reload_token(coord, stamp + timedelta(seconds=5), CYCLE)
    assert entry.entry_id not in hass.data[RELOAD_TOKEN_DATA_KEY]


# --- first start after a migration, through the live steering hook ---------


def test_first_start_after_migration_is_warm_and_steers_at_once():
    store = FakeStore(_marker())
    run = run_rounds(store, [OK], mutate=_with_token)
    assert run.steered == [True]
    live = run.live
    assert live.restart_source == "marker" and live.marker_honoured is True
    assert live.marker_invalid_reason is None
    assert not live.gate_pending


def test_without_the_token_the_same_start_is_cold():
    run = run_rounds(FakeStore(_marker()), [OK] * RECOVERY_ROUNDS)
    assert run.steered == [False] * (RECOVERY_ROUNDS - 1) + [True]
    assert run.live.restart_source == "cold"
    assert run.live.marker_invalid_reason == "options_hash_mismatch"


def test_warm_arm_starts_the_streak_at_recovery_cycles():
    run = run_rounds(FakeStore(_marker()), [None], mutate=_with_token)
    assert run.live.chain.ok_streak == RECOVERY_ROUNDS
    assert run.live.restart_source == "marker"


@pytest.mark.parametrize(
    ("marker", "reason"),
    [
        pytest.param(_marker(CYCLE * 2), "expired", id="expired"),
        pytest.param(_marker(profile=2), "profile_mismatch", id="profile"),
        pytest.param(None, "absent", id="absent"),
    ],
)
def test_invalid_markers_stay_cold_after_a_migration(marker, reason):
    run = run_rounds(FakeStore(marker), [None], mutate=_with_token)
    assert run.live.restart_source == "cold"
    assert run.live.chain.ok_streak == 0
    assert run.live.marker_invalid_reason == reason


def test_token_is_consumed_once():
    run = run_rounds(FakeStore(_marker()), [None], mutate=_with_token)
    tokens = run.coord.hass.data[RELOAD_TOKEN_DATA_KEY]
    assert ENTRY not in tokens
    again = run_rounds(
        FakeStore(_marker()),
        [None],
        mutate=lambda c: setattr(c, "hass", SimpleNamespace(data={})),
    )
    assert again.live.restart_source == "cold"


@pytest.mark.parametrize(
    "guard", ["reserve_floor", "tariff_confirmed", "inputs_fresh", "purchase_class_ok"]
)
def test_a_failing_guard_still_blocks_after_a_migration(guard):
    inner = _guard_mutation(guard)

    def mutate(coord):
        _with_token(coord)
        inner(coord)
        if guard == "purchase_class_ok":
            # No plan is restored after a migration, so force the class check.
            coord.ems_live._gate_purchase_block = lambda *a, **k: "blocked"

    run = run_rounds(FakeStore(_marker()), [OK], mutate=mutate)
    assert run.live.restart_source == "marker"
    assert run.steered == [False]
    assert run.live.gate_pending
    assert getattr(run.live.gate, guard) is False


# --- diagnostics ------------------------------------------------------------


def _gate(run):
    fake = SimpleNamespace(
        non_steerable_source=run.live,
        _recovery_block=ems_runner.ShadowRunner._recovery_block,
    )
    return ems_runner.ShadowRunner._restart_gate_block(fake)


def test_restart_gate_shows_marker_present_and_reason():
    cold = run_rounds(FakeStore(_marker()), [None])
    gate = _gate(cold)
    assert gate["marker_present"] is True
    assert gate["marker_invalid_reason"] == "options_hash_mismatch"
    absent = run_rounds(FakeStore(None), [None])
    gate = _gate(absent)
    assert gate["marker_present"] is False
    assert gate["marker_invalid_reason"] == "absent"
    warm = run_rounds(FakeStore(_marker()), [None], mutate=_with_token)
    gate = _gate(warm)
    assert gate["marker_present"] is True
    assert gate["marker_invalid_reason"] is None


def test_arm_logs_the_reason_without_option_values(caplog):
    caplog.set_level("INFO", logger=shadow.__name__)
    run_rounds(FakeStore(_marker()), [None])
    text = " ".join(r.getMessage() for r in caplog.records)
    assert "options_hash_mismatch" in text
    assert OLD not in text


# --- the reason helper -------------------------------------------------------

_T = datetime(2027, 1, 5, 10, 0, tzinfo=UTC)


def _raw(stamp=_T, opts="o", profile=1):
    return {
        "last_ok_at": stamp.isoformat(),
        "options_hash": opts,
        "profile_version": profile,
    }


@pytest.mark.parametrize(
    ("raw", "ignore", "expected"),
    [
        (None, False, "absent"),
        ({}, False, "absent"),
        ("junk", False, "malformed"),
        ({**_raw(), "last_ok_at": "bad"}, False, "malformed"),
        (_raw(opts="x"), False, "options_hash_mismatch"),
        (_raw(opts="x"), True, None),
        (_raw(profile=2), False, "profile_mismatch"),
        (_raw(_T - CYCLE * 2), False, "expired"),
        (_raw(_T + CYCLE), False, "expired"),
        (_raw(), False, None),
    ],
)
def test_marker_invalid_reason(raw, ignore, expected):
    assert shadow.marker_invalid_reason(raw, _T, "o", 1, CYCLE, ignore) == expected
