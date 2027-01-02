"""Boiler payback ``control_state`` follows the writer outcome (#5687)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from custom_components.alpha_ems_manager.boiler_write import (
    BoilerWriteState,
    WriteResult,
)
from custom_components.alpha_ems_manager.sensor import _with_control_state


def _coordinator(permit, writer):
    options = {} if permit is None else {"permit_boiler": permit}
    return SimpleNamespace(
        entry=SimpleNamespace(data={}, options=options),
        ems_shadow=SimpleNamespace(boiler_write=writer),
    )


def _state(result=None, written=None):
    return BoilerWriteState(last_written_c=written, last_result=result)


WRITER_CASES = [
    (_state(), "not_executed"),
    (_state(written=55.0), "not_executed"),
    (_state(WriteResult("written"), 55.0), "active"),
    (_state(WriteResult("unchanged"), 55.0), "active"),
    (_state(WriteResult("failed"), 55.0), "not_executed"),
    (_state(WriteResult("verify_failed"), 55.0), "not_executed"),
    (_state(WriteResult("yield"), 55.0), "not_executed"),
    (_state(WriteResult("skipped", "mode_not_active"), 55.0), "not_executed"),
]


@pytest.mark.parametrize(("writer", "expected"), WRITER_CASES)
def test_permit_on_follows_the_writer(writer, expected):
    attrs = _with_control_state(_coordinator(True, writer), "payback_boiler", {})
    assert attrs["control_state"] == expected


@pytest.mark.parametrize("permit", [False, None])
@pytest.mark.parametrize(("writer", "_"), WRITER_CASES)
def test_permit_off_is_shadow_whatever_the_writer(permit, writer, _):
    attrs = _with_control_state(_coordinator(permit, writer), "payback_boiler", {})
    assert attrs["control_state"] == "shadow"


def test_unreadable_writer_is_not_executed():
    coordinator = SimpleNamespace(
        entry=SimpleNamespace(data={}, options={"permit_boiler": True})
    )
    attrs = _with_control_state(coordinator, "payback_boiler", {})
    assert attrs["control_state"] == "not_executed"


def test_heat_pump_has_no_control_state():
    attrs = _with_control_state(
        _coordinator(True, _state(WriteResult("written"))), "payback_heat_pump", {}
    )
    assert "control_state" not in attrs


def test_not_executed_carries_reason_and_detail():
    writer = _state(WriteResult("skipped", "legionella_run"), 55.0)
    attrs = _with_control_state(_coordinator(True, writer), "payback_boiler", {})
    assert attrs["control_state"] == "not_executed"
    assert attrs["control_reason"] == "skipped"
    assert attrs["control_detail"] == "legionella_run"
    never = _with_control_state(_coordinator(True, _state()), "payback_boiler", {})
    assert never["control_reason"] == "writer_never_ran"
    assert never["control_detail"] is None


@pytest.mark.parametrize("writer", [_state(WriteResult("written"), 55.0)])
def test_reason_not_set_for_active_or_shadow(writer):
    active = _with_control_state(_coordinator(True, writer), "payback_boiler", {})
    shadow = _with_control_state(_coordinator(False, writer), "payback_boiler", {})
    for attrs in (active, shadow):
        assert "control_reason" not in attrs
        assert "control_detail" not in attrs


def test_unreadable_writer_sets_no_reason():
    coordinator = SimpleNamespace(
        entry=SimpleNamespace(data={}, options={"permit_boiler": True})
    )
    attrs = _with_control_state(coordinator, "payback_boiler", {})
    assert "control_reason" not in attrs
