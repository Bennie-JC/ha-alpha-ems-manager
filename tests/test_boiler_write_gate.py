"""Boiler write gate: options, range and precedence."""

from __future__ import annotations

import math

import pytest

from custom_components.alpha_ems_manager import boiler_write
from custom_components.alpha_ems_manager.boiler_write import (
    INVALID,
    SKIPPED,
    WRITE,
    YIELD,
    boiler_write_decision,
)
from custom_components.alpha_ems_manager.const import (
    CONF_BOILER_DEVICE,
    CONF_PERMIT_BOILER,
    CONTROL_MODE_ACTIVE,
)
from custom_components.alpha_ems_manager.ems.execution.ownership import Decision

OPEN = {CONF_PERMIT_BOILER: True, CONF_BOILER_DEVICE: "abc123"}


def decide(value=50.0, options=OPEN, mode=CONTROL_MODE_ACTIVE, own=Decision.WRITE):
    return boiler_write_decision(value, options, control_mode=mode, ownership=own)


def test_option_off_skips() -> None:
    for off in (
        {},
        {**OPEN, CONF_PERMIT_BOILER: False},
        {**OPEN, CONF_PERMIT_BOILER: "yes"},
    ):
        assert decide(options=off).status == SKIPPED


def test_legacy_flag_alone_is_not_a_permission() -> None:
    legacy = {"boiler_control_enabled": True, CONF_BOILER_DEVICE: "abc123"}
    assert decide(options=legacy).reason == "gate_closed"
    both = {**OPEN, CONF_PERMIT_BOILER: False, "boiler_control_enabled": True}
    assert decide(options=both).reason == "gate_closed"
    only_permit = {**OPEN, "boiler_control_enabled": False}
    assert decide(options=only_permit).status == WRITE


def test_steering_status_follows_permit_not_legacy_flag() -> None:
    from types import SimpleNamespace

    from custom_components.alpha_ems_manager.steering_status import build_facts

    def facts(options):
        return build_facts(
            SimpleNamespace(entry=SimpleNamespace(data={}, options=options))
        )

    assert (
        facts(
            {"permit_boiler": True, "boiler_control_enabled": False}
        ).boiler_control_enabled
        is True
    )
    assert (
        facts(
            {"permit_boiler": False, "boiler_control_enabled": True}
        ).boiler_control_enabled
        is False
    )
    assert facts({}).boiler_control_enabled is False


async def test_permit_flip_applies_without_restart(hass) -> None:
    from types import SimpleNamespace

    from pytest_homeassistant_custom_component.common import MockConfigEntry

    from custom_components.alpha_ems_manager.ems_bridge import entry_options
    from custom_components.alpha_ems_manager.steering_status import build_facts

    entry = MockConfigEntry(
        domain="alpha_ems_manager",
        options={
            "permit_boiler": False,
            "boiler_control_enabled": True,
            CONF_BOILER_DEVICE: "abc123",
        },
    )
    entry.add_to_hass(hass)
    coordinator = SimpleNamespace(entry=entry)  # built once, never rebuilt

    def probe():
        return (
            decide(options=entry_options(coordinator)).status,
            build_facts(coordinator).boiler_control_enabled,
        )

    assert probe() == (SKIPPED, False)
    hass.config_entries.async_update_entry(
        entry, options={**entry.options, "permit_boiler": True}
    )
    assert probe() == (WRITE, True)
    hass.config_entries.async_update_entry(
        entry, options={**entry.options, "permit_boiler": False}
    )
    assert probe() == (SKIPPED, False)


def test_mode_not_active_skips() -> None:
    result = decide(mode="shadow")
    assert (result.status, result.reason) == (SKIPPED, "mode_not_active")


@pytest.mark.parametrize("device", [None, "", "   ", 5])
def test_no_device_is_invalid(device) -> None:
    result = decide(options={CONF_PERMIT_BOILER: True, CONF_BOILER_DEVICE: device})
    assert (result.status, result.reason) == (INVALID, "no_device")
    assert decide(options={CONF_PERMIT_BOILER: True}).status == INVALID


@pytest.mark.parametrize(
    ("value", "status"),
    [
        (35.0, WRITE),
        (60.0, WRITE),
        (34.9, INVALID),
        (60.1, INVALID),
        (65, INVALID),
        (45, WRITE),
    ],
)
def test_range_boundaries(value, status) -> None:
    assert decide(value=value).status == status


@pytest.mark.parametrize("value", [math.nan, math.inf, -math.inf, True, "50", None])
def test_non_numbers_are_invalid(value) -> None:
    result = decide(value=value)
    assert (result.status, result.reason) == (INVALID, "bad_value")


def test_external_change_yields() -> None:
    result = decide(own=Decision.YIELD)
    assert (result.status, result.reason) == (YIELD, "external_change")


def test_open_gate_writes() -> None:
    assert decide().status == WRITE


def test_precedence() -> None:
    bad = {CONF_PERMIT_BOILER: True}
    # SKIPPED > INVALID
    assert decide(value=None, options={}, own=Decision.YIELD).status == SKIPPED
    assert decide(value=None, mode="shadow").status == SKIPPED
    # INVALID > YIELD
    assert decide(options=bad, own=Decision.YIELD).status == INVALID
    assert decide(value=99.0, own=Decision.YIELD).status == INVALID
    # YIELD > WRITE
    assert decide(own=Decision.YIELD).status == YIELD
    assert decide(own=Decision.WRITE).status == WRITE


def test_module_has_no_service_call() -> None:
    assert not hasattr(boiler_write, "hass")


def test_no_write_with_gate_closed_or_yield_window_on_due_day() -> None:
    """On a legionella due day the gate and a yield window still block writes.

    The value is the t_max boost the LP plans before the deadline; a closed
    gate or an open yield window never lets it through, so the device's own
    cycle is left alone. Device behaviour needs the one-shot hardware check
    (P-2431).
    """
    import asyncio
    from datetime import UTC, datetime
    from unittest.mock import AsyncMock, MagicMock

    from custom_components.alpha_ems_manager.boiler_write import (
        BoilerWriteState,
        async_write_boiler_setpoint,
    )

    def write(options, own, mode=CONTROL_MODE_ACTIVE):
        hass = MagicMock()
        hass.services.async_call = AsyncMock()
        state = BoilerWriteState()
        res = asyncio.run(
            async_write_boiler_setpoint(
                hass,
                60.0,
                options,
                control_mode=mode,
                ownership=own,
                state=state,
                now=datetime(2027, 1, 6, 12, tzinfo=UTC),
                base_c=45.0,
            )
        )
        hass.services.async_call.assert_not_called()
        assert state.last_written_c is None
        return res

    closed = {CONF_BOILER_DEVICE: "abc123"}
    assert write(closed, Decision.WRITE).detail == "gate_closed"
    assert write({**OPEN, CONF_PERMIT_BOILER: False}, Decision.WRITE).status == SKIPPED
    assert write(OPEN, Decision.YIELD).status == YIELD
    assert write(closed, Decision.YIELD).status == SKIPPED
    assert write(OPEN, Decision.WRITE, mode="shadow").status == SKIPPED


# --- external automation changes the setpoint (#4905) -----------------------


def test_external_setpoint_change_opens_yield_and_ems_writes_nothing() -> None:
    """An external automation moves the setpoint: a yield window opens, no EMS write.

    Assumption (hardware-specific, not verifiable here): the owner's number
    entity changes the ``water_heater`` ``temperature`` attribute that the
    runner reads back. The fake device models exactly that.
    """
    from datetime import timedelta

    from custom_components.alpha_ems_manager import ems_runner

    from .test_boiler_write_site import (
        LATER,
        _attrs,
        _hass,
        _own_write_then,
        _ro_cycle,
    )

    runner, hass = ems_runner.ShadowRunner(), _hass()
    _own_write_then(hass, runner)
    _attrs(hass)["temperature"] = 52.0  # the external writer
    _ro_cycle(runner, hass, LATER)
    until = runner.boiler_ownership.yield_until
    assert until is not None
    assert runner.boiler_write.yield_windows_7d(LATER) == 1
    # Further cycles inside the window, also after the intent changed: no write.
    for minutes in (5, 60, 200):
        _ro_cycle(runner, hass, LATER + timedelta(minutes=minutes))
    assert LATER + timedelta(minutes=200) < until
    hass.services.async_call.assert_not_called()
    assert _attrs(hass)["temperature"] == 52.0
    assert runner.boiler_write.yield_windows_7d(LATER) == 1  # still one window


def test_ems_resumes_after_yield_window_expires() -> None:
    from datetime import timedelta

    from custom_components.alpha_ems_manager import ems_runner

    from .test_boiler_write_site import (
        LATER,
        _attrs,
        _hass,
        _own_write_then,
        _ro_cycle,
    )

    runner, hass = ems_runner.ShadowRunner(), _hass()
    _own_write_then(hass, runner)
    _attrs(hass)["temperature"] = 52.0
    _ro_cycle(runner, hass, LATER)
    until = runner.boiler_ownership.yield_until
    _ro_cycle(runner, hass, until + timedelta(seconds=1))
    hass.services.async_call.assert_awaited_once()
    assert hass.services.async_call.await_args.args[2]["temperature"] == 60.0
    assert runner.boiler_ownership.yield_until is None
    (window,) = runner.boiler_write.yield_windows
    assert window["close"] == until.isoformat()


# --- release once when the permit closes (#4907) ----------------------------


def _release_runner(release_on=True):
    from custom_components.alpha_ems_manager import ems_runner

    from .test_boiler_write_site import _hass

    runner, hass = ems_runner.ShadowRunner(), _hass()
    opts = {**_release_opts(True), "boiler_release_on_gate_close": release_on}
    _own_write_then_opts(hass, runner, opts)
    assert runner.boiler_write.last_written_c == 60.0
    return runner, hass


def _release_opts(permit):
    return {"permit_boiler": permit, "boiler_device": "water_heater.synthetic"}


def _own_write_then_opts(hass, runner, opts):
    from .test_boiler_write_site import NOW, _ro_cycle

    _ro_cycle(runner, hass, NOW, options=opts)
    assert hass.services.async_call.await_count == 1
    hass.services.async_call.reset_mock()


def _closed(release_on=True):
    return {**_release_opts(False), "boiler_release_on_gate_close": release_on}


def _temps(hass):
    return [c.args[2]["temperature"] for c in hass.services.async_call.mock_calls]


def test_gate_decision_keyword_skips_only_the_permit() -> None:
    closed = {CONF_BOILER_DEVICE: "abc123"}

    def d(options=closed, mode=CONTROL_MODE_ACTIVE, value=45.0, own=Decision.WRITE):
        return boiler_write_decision(
            value,
            options,
            control_mode=mode,
            ownership=own,
            gate_close_release=True,
        )

    assert d().status == "write"
    assert d(mode="shadow").reason == "mode_not_active"
    assert d(options={}).reason == "no_device"
    assert d(value=20.0).reason == "bad_value"
    assert d(own=Decision.YIELD).status == YIELD
    assert decide(options=closed).reason == "gate_closed"  # default unchanged


def test_gate_close_releases_once_to_base() -> None:
    from datetime import timedelta

    from .test_boiler_write_site import LATER, _ro_cycle

    runner, hass = _release_runner()
    _ro_cycle(runner, hass, LATER, options=_closed())
    assert _temps(hass) == [45.0]
    assert runner.boiler_write.last_written_c == 45.0
    for minutes in (5, 60, 120):  # repeated gate-closed cycles
        _ro_cycle(runner, hass, LATER + timedelta(minutes=minutes), options=_closed())
    assert _temps(hass) == [45.0]


def test_gate_close_release_again_after_reopen_and_close() -> None:
    from datetime import timedelta

    from .test_boiler_write_site import LATER, _ro_cycle

    runner, hass = _release_runner()
    _ro_cycle(runner, hass, LATER, options=_closed())
    hass.services.async_call.reset_mock()
    opened = {**_closed(), "permit_boiler": True}
    _ro_cycle(runner, hass, LATER + timedelta(minutes=10), options=opened)
    assert _temps(hass) == [60.0]  # the open gate writes the intent again
    hass.services.async_call.reset_mock()
    _ro_cycle(runner, hass, LATER + timedelta(minutes=20), options=_closed())
    assert _temps(hass) == [45.0]


def test_gate_close_with_option_off_writes_nothing() -> None:
    from .test_boiler_write_site import LATER, _ro_cycle

    runner, hass = _release_runner(release_on=False)
    _ro_cycle(runner, hass, LATER, options=_closed(False))
    hass.services.async_call.assert_not_called()
    assert runner.boiler_write.last_written_c == 60.0


def test_gate_close_without_option_key_writes_nothing() -> None:
    """A stored options dict without the key (older entry) behaves as off."""
    from .test_boiler_write_site import LATER, _ro_cycle

    runner, hass = _release_runner()
    _ro_cycle(runner, hass, LATER, options=_release_opts(False))
    hass.services.async_call.assert_not_called()


def test_gate_close_no_release_when_last_written_at_or_below_base() -> None:
    from .test_boiler_write_site import LATER, _ro_cycle

    for written in (45.0, 40.0, None):
        runner, hass = _release_runner()
        runner.boiler_write.last_written_c = written
        _ro_cycle(runner, hass, LATER, options=_closed())
        hass.services.async_call.assert_not_called()


def test_gate_close_no_release_when_yield_window_open() -> None:
    from datetime import timedelta

    from .test_boiler_write_site import LATER, _attrs, _ro_cycle

    runner, hass = _release_runner()
    _attrs(hass)["temperature"] = 52.0  # an external writer
    _ro_cycle(runner, hass, LATER, options={**_closed(), "permit_boiler": True})
    assert runner.boiler_ownership.yield_until is not None
    _ro_cycle(runner, hass, LATER + timedelta(minutes=5), options=_closed())
    hass.services.async_call.assert_not_called()
    assert _attrs(hass)["temperature"] == 52.0


def test_gate_close_release_needs_active_mode_and_a_prior_open_cycle() -> None:
    from .test_boiler_write_site import LATER, _ro_cycle

    runner, hass = _release_runner()
    _ro_cycle(runner, hass, LATER, options=_closed(), mode="shadow")
    hass.services.async_call.assert_not_called()
    # A fresh runner that first sees a closed gate has no edge: nothing sent.
    from custom_components.alpha_ems_manager import ems_runner

    fresh, hass2 = ems_runner.ShadowRunner(), _release_runner()[1]
    fresh.boiler_write.last_written_c = 60.0
    hass2.services.async_call.reset_mock()
    _ro_cycle(fresh, hass2, LATER, options=_closed())
    hass2.services.async_call.assert_not_called()


# --- no setpoint write during a recognised legionella run (#5458) -----------


def test_legionella_run_skips_with_reason() -> None:
    d = boiler_write_decision(
        50.0,
        OPEN,
        control_mode=CONTROL_MODE_ACTIVE,
        ownership=Decision.WRITE,
        legionella_run=True,
    )
    assert (d.status, d.reason) == (SKIPPED, "legionella_run")
    assert decide().status == WRITE  # default (argument absent) unchanged
    # The permit and mode reasons keep precedence.
    closed = boiler_write_decision(
        50.0,
        {},
        control_mode=CONTROL_MODE_ACTIVE,
        ownership=Decision.WRITE,
        legionella_run=True,
    )
    assert closed.reason == "gate_closed"


def test_runner_writes_nothing_while_run_open_and_resumes_after_close() -> None:
    import asyncio
    from datetime import timedelta
    from types import SimpleNamespace

    from custom_components.alpha_ems_manager import ems_runner
    from custom_components.alpha_ems_manager.ems.assets.boiler_legionella import (
        LegionellaTracker,
    )

    from .test_boiler_write_site import NOW, OPTIONS, _hass

    runner, hass = ems_runner.ShadowRunner(), _hass()
    tracker = LegionellaTracker()

    def cycle(now):
        coord = SimpleNamespace(
            hass=hass,
            control_mode=CONTROL_MODE_ACTIVE,
            entry=SimpleNamespace(data={}, options=OPTIONS),
            boiler_write_store=None,
            legionella_tracker=tracker,
        )
        inputs = SimpleNamespace(boiler=SimpleNamespace(t_min_c=45.0, t_max_c=60.0))
        outcome = SimpleNamespace(
            status="ok", plan=SimpleNamespace(loads={"boiler_buffer": [2.0, 2.0]})
        )
        asyncio.run(runner._write_boiler(coord, now, inputs, outcome))

    tracker.observe(NOW, 66.0)  # above max: a run opens
    assert tracker.run_open
    cycle(NOW)
    hass.services.async_call.assert_not_called()
    assert runner.boiler_write.last_result.detail == "legionella_run"
    # Run closes (sample back below the run threshold after the grace).
    close = NOW + timedelta(hours=2)
    tracker.observe(close, 40.0)
    tracker.observe(close + timedelta(hours=1), 40.0)
    assert not tracker.run_open
    cycle(close + timedelta(hours=1, seconds=1))
    hass.services.async_call.assert_awaited_once()


def test_above_max_raises_nothing_at_audited_sites() -> None:
    """Audit (#5458): no site reads a boiler max; above-max stays silent."""
    import inspect

    from custom_components.alpha_ems_manager.ems.insight import boiler_exit_checks
    from custom_components.alpha_ems_manager.ems.status import steering_blockers

    for mod in (boiler_exit_checks, steering_blockers):
        src = inspect.getsource(mod).lower()
        assert "t_max" not in src
        assert "above_max" not in src
