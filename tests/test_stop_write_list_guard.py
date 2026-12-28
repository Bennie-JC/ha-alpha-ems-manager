# ruff: noqa: F811
"""Guard: a stop of an own charge row writes only the stop and cleanup steps (#4677).

Coordinator level, real call sites, a simulated inverter. Every stop reason that
ends a running own charge row is driven through its real call site, with
``execution_stop_on_live_hold`` off and on, and the complete list of writes is
compared with the steps of ``plan_dispatch_stop()`` followed by
``plan_dispatch_cleanup(cutoff)`` (the emergency self-stop: the stop steps only).

The other callers of ``_async_stop_dispatch`` (the abort-scope safety stops and the
refresh path) share the one writer; the per-site mutation proof in the PR covers
them through ``_async_stop_dispatch`` itself. All data is synthetic.
"""

from __future__ import annotations

import pytest
from homeassistant.core import HomeAssistant

from custom_components.alpha_ems_manager import coordinator as coordinator_module
from custom_components.alpha_ems_manager.alphaess_adapter import read_snapshot
from custom_components.alpha_ems_manager.alphaess_device import (
    DISPATCH_CUTOFF_SOC,
    DISPATCH_ENABLE,
    DISPATCH_POWER,
    SERVICE_SELECT_OPTION,
    plan_dispatch_cleanup,
    plan_dispatch_stop,
)
from tests.tariff_fixtures import confirmed_tariffs  # noqa: F401

from .test_beta24_live_charge import (  # noqa: F401
    LiveSurface,
    live_coordinator,
    live_surface,
)
from .test_execution_single_plan_authority import (
    _live_hold,
    _patch_hold_reason,
    _spy_stops,
    pub,
    refresh,
    setup,
    t,
    tick,
)

pytestmark = pytest.mark.usefixtures("control_surface", "confirmed_tariffs")


#: Register addresses that no stop path may touch, in hex and decimal (0x0712,
#: 0x084F, and the backup reserve 0x0850, which only its own writer may write).
FORBIDDEN_ADDRESSES = {0x0712, 0x084F, 0x0850}


class WriteRecorder:
    """Record every service call that reaches the Home Assistant service registry.

    The inverter is only reachable through service calls, so wrapping the one
    ``async_call`` entry point sees every write of every domain, including one
    that names a raw register in its data, and a write cannot hide behind a
    particular entity helper.
    """

    def __init__(self, hass: HomeAssistant, monkeypatch) -> None:
        self.calls: list[tuple[str, str, dict]] = []
        registry = type(hass.services)
        real = registry.async_call

        async def async_call(this, domain, service, data=None, *args, **kwargs):
            if this is hass.services:
                self.calls.append((domain, service, dict(data or {})))
            return await real(this, domain, service, data, *args, **kwargs)

        monkeypatch.setattr(registry, "async_call", async_call)

    def clear(self) -> None:
        self.calls.clear()


def _as_call(step):
    data = {"entity_id": step.entity_id}
    if step.value is not None:
        data["value"] = step.value
    if step.option is not None:
        data["option"] = step.option
    return (step.domain, step.service, data)


def _expected(steps_and_cleanup):
    return [_as_call(step) for step in steps_and_cleanup]


def _numbers(data):
    for value in data.values():
        if isinstance(value, str):
            try:
                yield int(value, 0)
            except ValueError:
                continue
        elif isinstance(value, (int, float)):
            yield int(value)


def _assert_no_discharge_intent(calls) -> None:
    """No positive power, no mode select, no raw write to a forbidden register."""
    for domain, service, data in calls:
        entity = data.get("entity_id")
        if entity == DISPATCH_POWER:
            assert float(data["value"]) <= 0, calls
        assert (domain, service) != SERVICE_SELECT_OPTION, calls
        assert "option" not in data, calls
        assert "mode" not in str(entity).lower(), calls
        assert not FORBIDDEN_ADDRESSES & set(_numbers(data)), calls
        assert not any(
            f"{addr:04x}" in str(entity).lower() or f"{addr:04x}" in str(data).lower()
            for addr in FORBIDDEN_ADDRESSES
        ), calls


def _assert_stop_list(c, calls, cutoff, *, cleanup: bool) -> None:
    expected = tuple(plan_dispatch_stop())
    if cleanup:
        expected += tuple(plan_dispatch_cleanup(cutoff))
    assert calls == _expected(expected)
    _assert_no_discharge_intent(calls)
    if cleanup:
        cutoffs = [
            d["value"] for _, _, d in calls if d["entity_id"] == DISPATCH_CUTOFF_SOC
        ]
        assert cutoffs and all(v >= cutoff for v in cutoffs), calls
        assert calls[0][2]["entity_id"] == DISPATCH_ENABLE


async def _run(
    hass,
    config_data,
    frank,
    surface,
    monkeypatch,
    *,
    decide,
    rows,
    on,
    end=None,
    **extra,
):
    """A running own charge row of 10:00, then the recorder starts clean."""
    c, box = await setup(hass, config_data, frank, surface, decide)
    _patch_hold_reason(c)
    _live_hold(c, on)
    stops = _spy_stops(c)
    box["targets"] = (pub(t(10, 0), end or t(14, 0), rows, pid="A", **extra),)
    await refresh(hass, c, surface, t(9, 45, 5))
    await refresh(hass, c, surface, t(10, 0, 5))
    await tick(hass, c, surface, t(10, 1, 10))
    assert await tick(hass, c, surface, t(10, 1, 40)) == "on"
    cutoff = c._discharge_cutoff_readback()
    assert cutoff is not None
    recorder = WriteRecorder(hass, monkeypatch)
    return c, stops, recorder, cutoff


ROWS3 = {t(10, 0): 2.0, t(10, 15): 2.0, t(10, 30): 2.0}


async def _case_quarter_expired(hass, c, surface):
    """Row 10:00 ends, a later row remains: no boundary refresh completes within the
    lookback, so the tick itself ends the row (``_async_end_row``)."""
    await tick(hass, c, surface, t(10, 17, 1))


async def _case_quarter_expired_orphan(hass, c, surface):
    """The boundary refresh moved on first: the tick ends the orphan run (:6481)."""
    await refresh(hass, c, surface, t(10, 15, 5))
    await tick(hass, c, surface, t(10, 16, 10))


async def _case_decision_hold(hass, c, surface):
    """The decision latched for 10:15 is a hold: the tick stops the run."""
    await refresh(hass, c, surface, t(10, 15, 5))
    await tick(hass, c, surface, t(10, 16, 10))


async def _case_live_hold(hass, c, surface):
    """The decision flips from charge to hold inside the running quarter."""
    await tick(hass, c, surface, t(10, 3, 10))


async def _case_campaign_end(hass, c, surface):
    """No executable row follows: the ending row is final (campaign scope), ended by
    the tick through ``_async_end_row`` as in the quarter_expired case."""
    await tick(hass, c, surface, t(10, 17, 1))


async def _case_outage(hass, c, surface):
    """The outage gate opens while the own run is on: the tick stops it."""
    c._outage_active = True
    await tick(hass, c, surface, t(10, 3, 10))


def _hold_from(moment):
    return lambda now: ("hold", 0.0) if now >= moment else ("charge", 9.0)


#: name: (decide, rows, extra publication fields, driver, (reason, scope))
CASES = {
    "quarter_expired": (
        None,
        {t(10, 0): 2.0, t(10, 30): 2.0},
        {},
        _case_quarter_expired,
        ("quarter_expired", "row"),
    ),
    "quarter_expired_orphan": (
        None,
        {t(10, 0): 2.0, t(10, 30): 2.0},
        {},
        _case_quarter_expired_orphan,
        ("quarter_expired", "row"),
    ),
    "quarter_decision_hold": (
        _hold_from(t(10, 15)),
        ROWS3,
        {},
        _case_decision_hold,
        ("quarter_decision_hold", "row"),
    ),
    "campaign_end": (
        None,
        {t(10, 0): 2.0},
        {},
        _case_campaign_end,
        ("quarter_expired", "campaign"),
    ),
    "outage_stop": (
        None,
        {t(10, 0): 2.0, t(10, 30): 2.0},
        {},
        _case_outage,
        ("safety", "abort"),
    ),
}


@pytest.mark.parametrize("on", [False, True], ids=["option_off", "option_on"])
@pytest.mark.parametrize("name", sorted(CASES))
async def test_stop_of_an_own_charge_row_writes_only_stop_and_cleanup(
    hass: HomeAssistant,
    config_data,
    source_entities,
    frank,
    live_surface: LiveSurface,
    monkeypatch,
    name,
    on,
):
    """AC-1..4: stop steps then cleanup steps, in that order, and nothing else."""
    decide, rows, extra, drive, (reason, scope) = CASES[name]
    c, stops, rec, cutoff = await _run(
        hass,
        config_data,
        frank,
        live_surface,
        monkeypatch,
        decide=decide,
        rows=rows,
        on=on,
        **extra,
    )
    await drive(hass, c, live_surface)
    assert len(stops) == 1, stops
    assert stops[0] == (reason, scope)
    assert live_surface.hass.states.get(DISPATCH_ENABLE).state == "off"
    _assert_stop_list(c, rec.calls, cutoff, cleanup=True)


@pytest.mark.parametrize("on", [False, True], ids=["option_off", "option_on"])
async def test_emergency_self_stop_writes_only_the_stop_steps(
    hass: HomeAssistant,
    config_data,
    source_entities,
    frank,
    live_surface: LiveSurface,
    monkeypatch,
    on,
):
    """AC-1..3, case 6: the emergency authority grants the stop steps, no cleanup.

    Driven by a direct call, by design: it is not reachable through the tick, and
    it does not use ``_async_stop_dispatch``. Only the authorisation is forced.
    """
    c, stops, rec, cutoff = await _run(
        hass,
        config_data,
        frank,
        live_surface,
        monkeypatch,
        decide=None,
        rows={t(10, 0): 2.0, t(10, 30): 2.0},
        on=on,
    )
    monkeypatch.setattr(
        coordinator_module,
        "authorize_emergency_self_stop",
        lambda **kw: type("D", (), {"authorized": True})(),
    )
    snapshot = read_snapshot(hass, options=c._schedule_options)
    await c._async_emergency_self_stop(t(10, 3, 10), snapshot)
    assert stops == []  # not through _async_stop_dispatch
    assert c.last_stop["reason"] == "ownership_marker_lost"
    _assert_stop_list(c, rec.calls, cutoff, cleanup=False)


async def test_live_hold_option_on_writes_the_same_list_as_the_decision_hold(
    hass: HomeAssistant,
    config_data,
    source_entities,
    frank,
    live_surface: LiveSurface,
    monkeypatch,
):
    """AC-5: option on, a live hold inside the quarter gives the case-2 list."""
    c, stops, rec, cutoff = await _run(
        hass,
        config_data,
        frank,
        live_surface,
        monkeypatch,
        decide=_hold_from(t(10, 2, 31)),
        rows={t(10, 0): 2.0, t(10, 30): 2.0},
        on=True,
    )
    await _case_live_hold(hass, c, live_surface)
    assert stops == [("quarter_decision_hold", "row")]
    _assert_stop_list(c, rec.calls, cutoff, cleanup=True)


async def test_live_hold_option_off_over_a_hold_quarter_writes_no_stop(
    hass: HomeAssistant,
    config_data,
    source_entities,
    frank,
    live_surface: LiveSurface,
    monkeypatch,
):
    """AC-5: option off, a mid-quarter hold changes nothing: no stop, no stop write."""
    c, stops, rec, _cutoff = await _run(
        hass,
        config_data,
        frank,
        live_surface,
        monkeypatch,
        decide=_hold_from(t(10, 2, 31)),
        rows={t(10, 0): 2.0, t(10, 30): 2.0},
        on=False,
    )
    await _case_live_hold(hass, c, live_surface)
    await tick(hass, c, live_surface, t(10, 7, 10))
    assert stops == []
    assert live_surface.hass.states.get(DISPATCH_ENABLE).state == "on"
    assert not [x for x in rec.calls if x[1] == "turn_off"]
    assert not [x for x in rec.calls if x[2]["entity_id"] == DISPATCH_CUTOFF_SOC]
    _assert_no_discharge_intent(rec.calls)
