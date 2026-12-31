"""The dispatch field read-back: all four fields, one retry, never a false success.

Synthetic values only. The real ``_async_send_locked`` is driven against the
FakeAlphaEss registers, with ``async_execute`` replaced by a writer that can drop
one field, so the real read-back (``_staged_write_landed``) decides the result.
"""

from __future__ import annotations

import asyncio
from dataclasses import replace
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from homeassistant.core import HomeAssistant

from custom_components.alpha_ems_manager import const
from custom_components.alpha_ems_manager import coordinator as coord_mod
from custom_components.alpha_ems_manager.alphaess_device import (
    DISPATCH_CUTOFF_SOC,
    DISPATCH_DURATION,
    DISPATCH_MODE_SELECT,
    DISPATCH_MODE_SOC_CONTROL,
    DISPATCH_POWER,
    plan_dispatch_arm,
)

from .dispatch_labels import STANDARD_MODE_LABELS
from .fakes import FakeAlphaEss

NOW = datetime(2026, 12, 14, 12, 0, tzinfo=UTC)
_SETTLE_S = 0.123
FIELDS = (DISPATCH_MODE_SELECT, DISPATCH_POWER, DISPATCH_CUTOFF_SOC, DISPATCH_DURATION)


def _steps():
    return plan_dispatch_arm(
        mode=DISPATCH_MODE_SOC_CONTROL,
        power_kw=-3.0,
        cutoff_soc_percent=40,
        duration_minutes=20,
    )


def _rig(
    hass: HomeAssistant,
    monkeypatch,
    *,
    drop: str | None,
    drops: int,
    settle: bool | None = None,
    late: bool = False,
):
    """Return a bare coordinator whose writer drops ``drop`` ``drops`` times.

    ``settle`` sets ``dispatch_readback_settle`` (None leaves the key absent).
    With ``late`` a dropped step is applied when the patched settle sleep runs,
    like a helper that updates late.
    """
    FakeAlphaEss(hass)
    coord = object.__new__(coord_mod.AlphaEmsCoordinator)
    coord.hass = hass
    coord._schedule_options = None
    coord.config = SimpleNamespace(dry_run=False, serialize_control_writes=False)
    if settle is not None:
        coord.config.dispatch_readback_settle = settle
    coord.own_contexts = None
    coord._executing_intent = lambda: None
    coord._send_failure = None
    state = {"sends": 0, "dropped": 0, "sleeps": 0, "pending": []}

    async def call(step):
        data = {"entity_id": step.entity_id}
        if step.option is not None:
            data["option"] = step.option
        elif step.value is not None:
            data["value"] = step.value
        await hass.services.async_call(step.domain, step.service, data, blocking=True)

    real_sleep = asyncio.sleep

    async def fake_sleep(delay, *args, **kwargs):
        if delay != _SETTLE_S:
            return await real_sleep(delay, *args, **kwargs)
        state["sleeps"] += 1
        pending, state["pending"] = state["pending"], []
        for step in pending:
            await call(step)

    monkeypatch.setattr(coord_mod, "DISPATCH_READBACK_SETTLE_S", _SETTLE_S)
    monkeypatch.setattr(coord_mod.asyncio, "sleep", fake_sleep)

    async def write(hass_, steps, **_kwargs):
        state["sends"] += 1
        lose = drop is not None and state["dropped"] < drops
        if lose:
            state["dropped"] += 1
        for step in steps:
            if lose and step.entity_id == drop:
                if late:
                    state["pending"].append(step)
                continue
            await call(step)

    monkeypatch.setattr(coord_mod, "async_execute", write)
    return coord, state


async def test_a_healthy_write_passes_with_no_retry(hass, monkeypatch) -> None:
    coord, state = _rig(hass, monkeypatch, drop=None, drops=0)
    landed = await coord._async_send_locked(
        _steps(), now=NOW, verify=const.EXECUTION_VERIFY_DISPATCH_FIELDS
    )
    assert landed is True
    assert state["sends"] == 1


@pytest.mark.parametrize("field", FIELDS)
async def test_a_missing_field_is_retried_once_and_then_lands(
    hass, monkeypatch, field
) -> None:
    coord, state = _rig(hass, monkeypatch, drop=field, drops=1)
    landed = await coord._async_send_locked(
        _steps(), now=NOW, verify=const.EXECUTION_VERIFY_DISPATCH_FIELDS
    )
    assert landed is True
    assert state["sends"] == 2


@pytest.mark.parametrize("field", FIELDS)
async def test_a_second_failed_readback_is_not_a_success(
    hass, monkeypatch, field
) -> None:
    coord, state = _rig(hass, monkeypatch, drop=field, drops=5)
    landed = await coord._async_send_locked(
        _steps(), now=NOW, verify=const.EXECUTION_VERIFY_DISPATCH_FIELDS
    )
    assert landed is False
    assert state["sends"] == 2
    assert coord._send_failure is not None


async def test_the_expectation_comes_from_the_steps(hass) -> None:
    expected = coord_mod.AlphaEmsCoordinator._expected_dispatch_fields(_steps())
    assert expected == {
        "mode": DISPATCH_MODE_SOC_CONTROL,
        "power": -3.0,
        "cutoff": 40.0,
        "duration": 20.0,
    }


def _mode1_steps(power_kw: float = -3.0):
    return plan_dispatch_arm(
        mode=1,
        power_kw=power_kw,
        cutoff_soc_percent=40,
        duration_minutes=20,
        mode_labels=STANDARD_MODE_LABELS,
    )


async def test_mode_one_expects_the_pv_field_on_and_a_negative_power() -> None:
    expected = coord_mod.AlphaEmsCoordinator._expected_dispatch_fields(_mode1_steps())
    assert expected["mode"] == 1
    assert expected["pv"] is True
    # Mode 2 arms keep their four-field expectation.
    assert "pv" not in coord_mod.AlphaEmsCoordinator._expected_dispatch_fields(_steps())


async def test_a_healthy_mode_one_write_passes(hass, monkeypatch) -> None:
    coord, state = _rig(hass, monkeypatch, drop=None, drops=0)
    landed = await coord._async_send_locked(
        _mode1_steps(), now=NOW, verify=const.EXECUTION_VERIFY_DISPATCH_FIELDS
    )
    assert landed is True
    assert state["sends"] == 1


async def test_a_dropped_mode_one_select_is_retried_once_then_fails(
    hass, monkeypatch
) -> None:
    coord, state = _rig(hass, monkeypatch, drop=DISPATCH_MODE_SELECT, drops=5)
    landed = await coord._async_send_locked(
        _mode1_steps(), now=NOW, verify=const.EXECUTION_VERIFY_DISPATCH_FIELDS
    )
    assert landed is False
    assert state["sends"] == 2
    assert coord._send_failure is not None


async def test_a_mode_one_power_with_the_wrong_sign_is_not_a_success(
    hass, monkeypatch
) -> None:
    coord, state = _rig(hass, monkeypatch, drop=None, drops=0)
    landed = await coord._async_send_locked(
        _mode1_steps(power_kw=0.0),
        now=NOW,
        verify=const.EXECUTION_VERIFY_DISPATCH_FIELDS,
    )
    assert landed is False
    assert state["sends"] == 2


async def test_a_pv_field_reading_off_is_not_a_mode_one_success(
    hass, monkeypatch
) -> None:
    """The PV field reads back off after the send: retried once, then a failure."""
    coord, state = _rig(hass, monkeypatch, drop=None, drops=0)
    real = coord_mod.read_snapshot

    def off_pv(hass_, **kwargs):
        return replace(real(hass_, **kwargs), dispatch_pv_enabled=False)

    monkeypatch.setattr(coord_mod, "read_snapshot", off_pv)
    landed = await coord._async_send_locked(
        _mode1_steps(), now=NOW, verify=const.EXECUTION_VERIFY_DISPATCH_FIELDS
    )
    assert landed is False
    assert state["sends"] == 2
    assert coord._send_failure == coord_mod.BLOCK_READBACK_MISMATCH


# ---------------------------------------------------------------------------
# #4859: the failing field is recorded (passive record, no behaviour change)
# ---------------------------------------------------------------------------


async def _landed_rig(hass, monkeypatch, steps):
    """Write once so the registers hold the sent values; return (coord, real)."""
    coord, _state = _rig(hass, monkeypatch, drop=None, drops=0)
    assert await coord._async_send_locked(
        steps, now=NOW, verify=const.EXECUTION_VERIFY_DISPATCH_FIELDS
    )
    assert coord.readback_mismatches == []
    return coord, coord_mod.read_snapshot


def _patch_snapshot(monkeypatch, real, **changes):
    monkeypatch.setattr(
        coord_mod,
        "read_snapshot",
        lambda hass_, **kw: replace(real(hass_, **kw), **changes),
    )


@pytest.mark.parametrize(
    ("field", "change", "want"),
    [
        ("mode", {"dispatch_selected_mode": 99}, DISPATCH_MODE_SOC_CONTROL),
        ("power", {"dispatch_setpoint_kw": -1.0}, -3.0),
        ("cutoff", {"dispatch_cutoff_percent": 45.0}, 40.0),
        ("duration", {"dispatch_duration_minutes": 25.0}, 20.0),
    ],
)
async def test_each_failing_field_is_recorded(
    hass, monkeypatch, field, change, want
) -> None:
    coord, real = await _landed_rig(hass, monkeypatch, _steps())
    _patch_snapshot(monkeypatch, real, **change)
    assert (
        coord._staged_write_landed(const.EXECUTION_VERIFY_DISPATCH_FIELDS, _steps())
        is False
    )
    (entry,) = coord.readback_mismatches
    assert set(entry) == {
        "at",
        "attempt",
        "fields",
        "expected",
        "got",
        "kind",
        "delta",
        "tolerance",
        "retry_landed",
    }
    assert entry["fields"] == [field]
    assert entry["expected"] == {field: want}
    assert entry["got"][field] == next(iter(change.values()))
    assert entry["attempt"] == 1
    assert entry["kind"] == "mismatch"
    assert entry["delta"] == {field: pytest.approx(next(iter(change.values())) - want)}
    assert entry["retry_landed"] is False
    assert coord.readback_mismatch_counts == {field: 1}
    assert coord._send_failure == coord_mod.BLOCK_READBACK_MISMATCH


async def test_a_pv_mismatch_is_recorded(hass, monkeypatch) -> None:
    coord, real = await _landed_rig(hass, monkeypatch, _mode1_steps())
    _patch_snapshot(monkeypatch, real, dispatch_pv_enabled=False)
    assert (
        coord._staged_write_landed(
            const.EXECUTION_VERIFY_DISPATCH_FIELDS, _mode1_steps()
        )
        is False
    )
    (entry,) = coord.readback_mismatches
    assert entry["fields"] == ["pv"]
    assert entry["expected"] == {"pv": True}
    assert entry["got"] == {"pv": False}


async def test_a_missing_reading_is_kind_unavailable(hass, monkeypatch) -> None:
    coord, real = await _landed_rig(hass, monkeypatch, _steps())
    _patch_snapshot(monkeypatch, real, dispatch_cutoff_percent=None)
    coord._staged_write_landed(const.EXECUTION_VERIFY_DISPATCH_FIELDS, _steps())
    (entry,) = coord.readback_mismatches
    assert entry["fields"] == ["cutoff"]
    assert entry["got"] == {"cutoff": None}
    assert entry["kind"] == "unavailable"
    assert coord._send_failure == coord_mod.BLOCK_ENTITY_UNAVAILABLE


@pytest.mark.parametrize("power", [None, 0.0, 1.5])
async def test_a_mode_one_power_not_negative_records_power(
    hass, monkeypatch, power
) -> None:
    coord, real = await _landed_rig(hass, monkeypatch, _mode1_steps(power_kw=-3.0))
    _patch_snapshot(monkeypatch, real, dispatch_setpoint_kw=power)
    # A zero or positive reading with a -3.0 expectation also fails the tolerance
    # check; the sign check on its own is covered by the sent 0.0 below.
    coord._staged_write_landed(
        const.EXECUTION_VERIFY_DISPATCH_FIELDS, _mode1_steps(power_kw=-3.0)
    )
    (entry,) = coord.readback_mismatches
    assert entry["fields"] == ["power"]
    assert entry["kind"] == ("unavailable" if power is None else "mismatch")


async def test_the_mode_one_sign_check_alone_records_power(hass, monkeypatch) -> None:
    """Power matches what was sent (0.0) but is not below zero: only the sign fails."""
    coord, _state = _rig(hass, monkeypatch, drop=None, drops=0)
    assert (
        await coord._async_send_locked(
            _mode1_steps(power_kw=0.0),
            now=NOW,
            verify=const.EXECUTION_VERIFY_DISPATCH_FIELDS,
        )
        is False
    )
    assert [e["attempt"] for e in coord.readback_mismatches] == [1, 2]
    for entry in coord.readback_mismatches:
        assert entry["fields"] == ["power"]
        assert entry["kind"] == "mismatch"


@pytest.mark.parametrize(("minutes", "records"), [(20.04, 0), (20.06, 1)])
async def test_the_duration_tolerance_is_unchanged(
    hass, monkeypatch, minutes, records
) -> None:
    coord, real = await _landed_rig(hass, monkeypatch, _steps())
    _patch_snapshot(monkeypatch, real, dispatch_duration_minutes=minutes)
    landed = coord._staged_write_landed(
        const.EXECUTION_VERIFY_DISPATCH_FIELDS, _steps()
    )
    assert landed is (records == 0)
    assert len(coord.readback_mismatches) == records


async def test_cutoff_and_power_tolerances_are_unchanged(hass, monkeypatch) -> None:
    coord, real = await _landed_rig(hass, monkeypatch, _steps())
    step = coord_mod.DISPATCH_POWER_STEP_KW
    _patch_snapshot(
        monkeypatch,
        real,
        dispatch_cutoff_percent=40.4,
        dispatch_setpoint_kw=-3.0 + step * 0.9,
    )
    assert coord._staged_write_landed(const.EXECUTION_VERIFY_DISPATCH_FIELDS, _steps())
    _patch_snapshot(monkeypatch, real, dispatch_cutoff_percent=40.5)
    assert not coord._staged_write_landed(
        const.EXECUTION_VERIFY_DISPATCH_FIELDS, _steps()
    )
    assert coord.readback_mismatches[-1]["fields"] == ["cutoff"]


@pytest.mark.parametrize("field", [DISPATCH_MODE_SELECT, DISPATCH_DURATION])
async def test_send_helper_records_attempt_one_then_two(
    hass, monkeypatch, field
) -> None:
    """AC-6: the send helper passes the attempt number explicitly."""
    coord, state = _rig(hass, monkeypatch, drop=field, drops=5)
    landed = await coord._async_send_locked(
        _steps(), now=NOW, verify=const.EXECUTION_VERIFY_DISPATCH_FIELDS
    )
    assert landed is False
    # AC-9: sends and failure value are the same as without the record.
    assert state["sends"] == 2
    assert coord._send_failure is not None
    assert [e["attempt"] for e in coord.readback_mismatches] == [1, 2]


async def test_a_retry_that_lands_records_only_the_first_attempt(
    hass, monkeypatch
) -> None:
    coord, state = _rig(hass, monkeypatch, drop=DISPATCH_DURATION, drops=1)
    assert await coord._async_send_locked(
        _steps(), now=NOW, verify=const.EXECUTION_VERIFY_DISPATCH_FIELDS
    )
    assert state["sends"] == 2
    assert [e["attempt"] for e in coord.readback_mismatches] == [1]


async def test_the_list_is_bounded_but_the_counts_are_not(hass, monkeypatch) -> None:
    coord, real = await _landed_rig(hass, monkeypatch, _steps())
    _patch_snapshot(monkeypatch, real, dispatch_cutoff_percent=90.0)
    for _ in range(25):
        coord._staged_write_landed(const.EXECUTION_VERIFY_DISPATCH_FIELDS, _steps())
    assert len(coord.readback_mismatches) == 20
    assert coord.readback_mismatch_counts == {"cutoff": 25}


async def test_a_recording_failure_never_breaks_the_readback(hass, monkeypatch) -> None:
    coord, real = await _landed_rig(hass, monkeypatch, _steps())
    _patch_snapshot(monkeypatch, real, dispatch_cutoff_percent=90.0)
    coord._readback_mismatch_counts = None
    monkeypatch.setattr(
        coord_mod.dt_util, "now", lambda: (_ for _ in ()).throw(ValueError("x"))
    )
    assert (
        coord._staged_write_landed(const.EXECUTION_VERIFY_DISPATCH_FIELDS, _steps())
        is False
    )


async def test_delta_tolerance_and_max_abs_delta(hass, monkeypatch) -> None:
    coord, real = await _landed_rig(hass, monkeypatch, _steps())
    _patch_snapshot(
        monkeypatch,
        real,
        dispatch_duration_minutes=17.5,
        dispatch_setpoint_kw=-3.0 - 3 * coord_mod.DISPATCH_POWER_STEP_KW,
        dispatch_selected_mode=99,
    )
    coord._staged_write_landed(const.EXECUTION_VERIFY_DISPATCH_FIELDS, _steps())
    (entry,) = coord.readback_mismatches
    assert entry["delta"]["duration"] == pytest.approx(-2.5)
    assert entry["tolerance"]["duration"] == 0.05
    assert entry["tolerance"]["power"] == coord_mod.DISPATCH_POWER_STEP_KW
    assert entry["tolerance"]["mode"] is None
    assert entry["delta"]["mode"] == 99 - DISPATCH_MODE_SOC_CONTROL
    assert coord.readback_mismatch_max_abs_delta["duration"] == pytest.approx(2.5)
    _patch_snapshot(monkeypatch, real, dispatch_duration_minutes=21.0)
    coord._staged_write_landed(const.EXECUTION_VERIFY_DISPATCH_FIELDS, _steps())
    assert coord.readback_mismatch_max_abs_delta["duration"] == pytest.approx(2.5)


async def test_missing_reading_has_no_delta(hass, monkeypatch) -> None:
    coord, real = await _landed_rig(hass, monkeypatch, _steps())
    _patch_snapshot(monkeypatch, real, dispatch_cutoff_percent=None)
    coord._staged_write_landed(const.EXECUTION_VERIFY_DISPATCH_FIELDS, _steps())
    assert coord.readback_mismatches[-1]["delta"] == {"cutoff": None}
    assert coord.readback_mismatch_max_abs_delta == {}


async def test_retry_landed_is_set_only_when_attempt_two_passes(
    hass, monkeypatch
) -> None:
    coord, _state = _rig(hass, monkeypatch, drop=DISPATCH_DURATION, drops=1)
    assert await coord._async_send_locked(
        _steps(), now=NOW, verify=const.EXECUTION_VERIFY_DISPATCH_FIELDS
    )
    (entry,) = coord.readback_mismatches
    assert entry["attempt"] == 1
    assert entry["retry_landed"] is True
    failed, _s = _rig(hass, monkeypatch, drop=DISPATCH_DURATION, drops=5)
    await failed._async_send_locked(
        _steps(), now=NOW, verify=const.EXECUTION_VERIFY_DISPATCH_FIELDS
    )
    assert [e["retry_landed"] for e in failed.readback_mismatches] == [False, False]


def test_warning_summary_names_fields_expected_and_read() -> None:
    summary = coord_mod.AlphaEmsCoordinator._readback_mismatch_summary(
        [
            {
                "attempt": 2,
                "fields": ["duration", "power"],
                "expected": {"duration": 3.0, "power": -8.7},
                "got": {"duration": 2.5, "power": -9.2},
            }
        ]
    )
    assert summary == "duration 3.0->2.5, power -8.7->-9.2"


@pytest.mark.parametrize(
    "records", [None, [], [{"attempt": 1, "fields": ["power"]}], [{"attempt": 2}]]
)
def test_warning_summary_without_usable_record_is_none(records) -> None:
    assert coord_mod.AlphaEmsCoordinator._readback_mismatch_summary(records) is None


# --- dispatch_readback_settle (#5078) ---------------------------------------


async def test_off_a_late_duration_is_resent_once_and_recorded(
    hass, monkeypatch
) -> None:
    coord, state = _rig(
        hass, monkeypatch, drop=DISPATCH_DURATION, drops=1, settle=False, late=True
    )
    landed = await coord._async_send_locked(
        _steps(), now=NOW, verify=const.EXECUTION_VERIFY_DISPATCH_FIELDS
    )
    assert landed is True
    assert state["sends"] == 2
    assert state["sleeps"] == 0
    assert [e["attempt"] for e in coord.readback_mismatches] == [1]


async def test_off_a_field_that_never_updates_warns_after_one_retry(
    hass, monkeypatch
) -> None:
    coord, state = _rig(
        hass, monkeypatch, drop=DISPATCH_DURATION, drops=5, settle=False
    )
    landed = await coord._async_send_locked(
        _steps(), now=NOW, verify=const.EXECUTION_VERIFY_DISPATCH_FIELDS
    )
    assert landed is False
    assert state["sends"] == 2
    assert state["sleeps"] == 0
    assert [e["attempt"] for e in coord.readback_mismatches] == [1, 2]


async def test_on_a_late_duration_needs_no_resend_and_records_nothing(
    hass, monkeypatch
) -> None:
    coord, state = _rig(
        hass, monkeypatch, drop=DISPATCH_DURATION, drops=1, settle=True, late=True
    )
    landed = await coord._async_send_locked(
        _steps(), now=NOW, verify=const.EXECUTION_VERIFY_DISPATCH_FIELDS
    )
    assert landed is True
    assert state["sends"] == 1
    assert state["sleeps"] == 1
    assert coord.readback_mismatches == []
    assert coord.readback_mismatch_counts == {}


async def test_on_a_field_that_never_updates_sends_twice_and_warns(
    hass, monkeypatch
) -> None:
    coord, state = _rig(hass, monkeypatch, drop=DISPATCH_DURATION, drops=5, settle=True)
    landed = await coord._async_send_locked(
        _steps(), now=NOW, verify=const.EXECUTION_VERIFY_DISPATCH_FIELDS
    )
    assert landed is False
    assert state["sends"] == 2
    assert state["sleeps"] == 2  # at most one per attempt
    assert coord._send_failure is not None
    # Exactly one record per failed attempt, never two for the same attempt.
    assert [e["attempt"] for e in coord.readback_mismatches] == [1, 2]
    assert coord.readback_mismatch_counts == {"duration": 2}


async def test_on_both_attempts_failing_never_marks_the_retry_landed(
    hass, monkeypatch
) -> None:
    # The passive (record=False) attempt-2 check fails too; it must not flag
    # the attempt-1 record as retried (#5095 next to #5078).
    coord, state = _rig(hass, monkeypatch, drop=DISPATCH_DURATION, drops=5, settle=True)
    landed = await coord._async_send_locked(
        _steps(), now=NOW, verify=const.EXECUTION_VERIFY_DISPATCH_FIELDS
    )
    assert landed is False
    assert state["sleeps"] == 2
    assert [e["attempt"] for e in coord.readback_mismatches] == [1, 2]
    assert [e["retry_landed"] for e in coord.readback_mismatches] == [False, False]


async def test_on_a_healthy_write_never_sleeps(hass, monkeypatch) -> None:
    coord, state = _rig(hass, monkeypatch, drop=None, drops=0, settle=True)
    landed = await coord._async_send_locked(
        _steps(), now=NOW, verify=const.EXECUTION_VERIFY_DISPATCH_FIELDS
    )
    assert landed is True
    assert (state["sends"], state["sleeps"]) == (1, 0)


@pytest.mark.parametrize("settle", [None, False, True])
async def test_the_step_set_never_writes_forbidden_registers(
    hass, monkeypatch, settle
) -> None:
    sent: list = []
    coord, _state = _rig(
        hass, monkeypatch, drop=DISPATCH_DURATION, drops=5, settle=settle
    )
    inner = coord_mod.async_execute

    async def spy(hass_, steps, **kwargs):
        sent.extend(steps)
        await inner(hass_, steps, **kwargs)

    monkeypatch.setattr(coord_mod, "async_execute", spy)
    await coord._async_send_locked(
        _steps(), now=NOW, verify=const.EXECUTION_VERIFY_DISPATCH_FIELDS
    )
    blob = " ".join(str(step) for step in sent).lower()
    for register in ("0x0712", "0x084f", "0x0850"):
        assert register not in blob
    cutoffs = {step.value for step in sent if step.entity_id == DISPATCH_CUTOFF_SOC}
    assert cutoffs == {40}


async def test_mode_mismatch_still_fails_readback(hass, monkeypatch) -> None:
    """#5193: widening the duration exemption never accepts a wrong mode."""
    coord, real = await _landed_rig(hass, monkeypatch, _steps())
    _patch_snapshot(monkeypatch, real, dispatch_selected_mode=99)
    for attempt in (1, 2):
        assert not coord._staged_write_landed(
            const.EXECUTION_VERIFY_DISPATCH_FIELDS, _steps(), attempt=attempt
        )
    assert [e["fields"] for e in coord.readback_mismatches] == [["mode"], ["mode"]]


@pytest.mark.parametrize("power", [-1.0, 3.0])
async def test_power_mismatch_still_fails_readback(hass, monkeypatch, power) -> None:
    """Wrong magnitude and wrong sign both still fail, also after the retry."""
    coord, real = await _landed_rig(hass, monkeypatch, _steps())
    _patch_snapshot(monkeypatch, real, dispatch_setpoint_kw=power)
    for attempt in (1, 2):
        assert not coord._staged_write_landed(
            const.EXECUTION_VERIFY_DISPATCH_FIELDS, _steps(), attempt=attempt
        )
    assert coord.readback_mismatches[-1]["fields"] == ["power"]


async def test_cutoff_mismatch_still_fails_readback(hass, monkeypatch) -> None:
    coord, real = await _landed_rig(hass, monkeypatch, _steps())
    _patch_snapshot(monkeypatch, real, dispatch_cutoff_percent=45.0)
    for attempt in (1, 2):
        assert not coord._staged_write_landed(
            const.EXECUTION_VERIFY_DISPATCH_FIELDS, _steps(), attempt=attempt
        )
    assert coord.readback_mismatches[-1]["fields"] == ["cutoff"]
