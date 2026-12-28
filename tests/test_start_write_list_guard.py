# ruff: noqa: F811
"""Guard: starting an own charge or discharge row writes in the safe order (#4744).

Coordinator level, real call sites, a simulated inverter. The start side twin of
``test_stop_write_list_guard`` (#4684). The three places that begin or renew an
own dispatch row are driven and their complete write list is compared with the
safe start order: mode, power, cutoff and duration first, ``DISPATCH_ENABLE``
last, no ``DISPATCH_POWER`` above the row's power, no forbidden register.

* arm site: ``arming = True`` in the refresh (``plan_dispatch_arm``);
* sustain site: the ``sustaining`` renewal branch of the same refresh;
* hold site: ``_async_arm_hold_after_stop`` (row power 0).

Besides the list, the recorder keeps the register state *before* every write, so a
mode write over an already enabled dispatch whose ``DISPATCH_POWER`` is stale or
full is seen as what it is: the new mode meets the old power for a moment.
All data is synthetic.
"""

from __future__ import annotations

from dataclasses import replace

import pytest
from homeassistant.core import HomeAssistant

from custom_components.alpha_ems_manager.alphaess_adapter import read_snapshot
from custom_components.alpha_ems_manager.alphaess_device import (
    DISPATCH_CUTOFF_SOC,
    DISPATCH_DURATION,
    DISPATCH_ENABLE,
    DISPATCH_MODE_SELECT,
    DISPATCH_POWER,
)
from tests.tariff_fixtures import confirmed_tariffs  # noqa: F401

from .test_beta24_live_charge import (  # noqa: F401
    LiveSurface,
    live_coordinator,
    live_surface,
    owned_live_charge,
)
from .test_execution_single_plan_authority import (
    pub,
    refresh,
    setup,
    t,
    tick,
)
from .test_stop_write_list_guard import FORBIDDEN_ADDRESSES, WriteRecorder, _numbers

pytestmark = pytest.mark.usefixtures("control_surface", "confirmed_tariffs")

BATTERY_POWER = "sensor.alphaess_power_battery"
EPS = 1e-9


class StateRecorder(WriteRecorder):
    """A WriteRecorder that also keeps the register state before each write."""

    def __init__(self, hass, monkeypatch) -> None:
        super().__init__(hass, monkeypatch)
        self.hass = hass
        self.before: list[dict] = []
        registry = type(hass.services)
        wrapped = registry.async_call  # the recording wrapper installed above

        async def async_call(this, domain, service, data=None, *args, **kwargs):
            if this is hass.services:
                self.before.append(self._regs())
            return await wrapped(this, domain, service, data, *args, **kwargs)

        monkeypatch.setattr(registry, "async_call", async_call)

    def _regs(self) -> dict:
        def val(entity):
            state = self.hass.states.get(entity)
            return None if state is None else state.state

        return {
            "enable": val(DISPATCH_ENABLE),
            "power": val(DISPATCH_POWER),
            "mode": val(DISPATCH_MODE_SELECT),
        }

    def clear(self) -> None:
        super().clear()
        self.before.clear()


def _idx(calls, entity):
    return [i for i, (_, _, d) in enumerate(calls) if d.get("entity_id") == entity]


def check_start_list(calls, row_kw, before=None) -> None:
    """The safe start order and magnitudes for one sequence of writes."""
    limit = abs(row_kw) + EPS
    modes = _idx(calls, DISPATCH_MODE_SELECT)
    powers = _idx(calls, DISPATCH_POWER)
    enables = _idx(calls, DISPATCH_ENABLE)
    cutoffs = _idx(calls, DISPATCH_CUTOFF_SOC)
    durations = _idx(calls, DISPATCH_DURATION)
    # Magnitude: no power write above the row, at any point.
    for i in powers:
        assert abs(float(calls[i][2]["value"])) <= limit, calls
    # Mode before power, always.
    if modes and powers:
        assert max(modes) < min(powers), calls
    # The enable turn-on is the last dispatch write; everything else precedes it.
    turn_ons = [i for i in enables if calls[i][1] == "turn_on"]
    if turn_ons:
        last_dispatch = max(modes + powers + cutoffs + durations + enables)
        assert turn_ons[-1] == last_dispatch, calls
        assert modes and powers and cutoffs and durations, calls
        assert max(modes + powers + cutoffs + durations) < turn_ons[0], calls
    # No forbidden register, by number or by name.
    for _, _, data in calls:
        assert not FORBIDDEN_ADDRESSES & set(_numbers(data)), calls
        text = str(data).lower()
        assert not any(f"{a:04x}" in text for a in FORBIDDEN_ADDRESSES), calls
    # A mode *change* over an enabled dispatch must not meet a power above the row.
    if before is not None:
        for i in modes:
            reg = before[i]
            if reg["mode"] == calls[i][2].get("option"):
                continue  # the same mode again changes nothing in the inverter
            if reg["enable"] == "on" and reg["power"] not in (None, "unknown"):
                assert abs(float(reg["power"])) <= limit, (calls, reg)


# --- the checker itself: every assertion fails on its own mutation -------------


def _call(entity, **data):
    domain = entity.split(".")[0]
    return (domain, "x", {"entity_id": entity, **data})


def _good():
    return [
        ("input_select", "select_option", {"entity_id": DISPATCH_MODE_SELECT}),
        ("input_number", "set_value", {"entity_id": DISPATCH_POWER, "value": -0.3}),
        ("input_number", "set_value", {"entity_id": DISPATCH_CUTOFF_SOC, "value": 40}),
        ("input_number", "set_value", {"entity_id": DISPATCH_DURATION, "value": 3}),
        ("input_boolean", "turn_on", {"entity_id": DISPATCH_ENABLE}),
    ]


def test_checker_accepts_the_safe_order() -> None:
    check_start_list(_good(), -0.3)


@pytest.mark.parametrize(
    "mutate",
    [
        lambda c: c.append(c.pop(0)),  # mode last
        lambda c: c.insert(0, c.pop(4)),  # enable first
        lambda c: c.insert(2, c.pop(4)),  # enable before cutoff and duration
        lambda c: c[1][2].update(value=-0.4),  # power above the row
        lambda c: c.append(_call("input_number.raw", value=0x0850)),  # raw 0x0850
        lambda c: c.append(_call("input_number.x", register="0x084F")),
        lambda c: c.append(_call("number.x", address=0x0712)),
        lambda c: c.remove(c[3]),  # no duration before the enable
    ],
    ids=[
        "mode-last",
        "enable-first",
        "enable-before-cutoff",
        "power-above-row",
        "raw-0850",
        "raw-084f",
        "raw-0712",
        "no-duration",
    ],
)
def test_checker_fails_on_each_mutation(mutate) -> None:
    calls = _good()
    mutate(calls)
    with pytest.raises(AssertionError):
        check_start_list(calls, -0.3)


def test_checker_fails_on_a_mode_write_over_a_stale_full_power() -> None:
    calls = _good()[:2]
    before = [
        {"enable": "on", "power": "-10.0", "mode": "x"},
        {"enable": "on", "power": "-10.0", "mode": "x"},
    ]
    with pytest.raises(AssertionError):
        check_start_list(calls, -0.3, before)


# --- the real call sites --------------------------------------------------------

CASES = [
    pytest.param("grid_charge", "charge", 2.0, id="charge-2kw"),
    pytest.param("net_export", "discharge", 2.0, id="discharge-2kw"),
    pytest.param("net_export", "discharge", 0.3, id="discharge-0.3kw"),
]


def _rows(kw):
    kwh = kw / 4
    return {t(10, 0): kwh, t(10, 15): kwh, t(10, 30): kwh}


async def _arm(hass, config_data, frank, surface, monkeypatch, intent, action, kw):
    c, box = await setup(hass, config_data, frank, surface, lambda now: (action, kw))
    box["targets"] = (pub(t(10, 0), t(14, 0), _rows(kw), pid="A", intent=intent),)
    await refresh(hass, c, surface, t(9, 45, 5))
    rec = StateRecorder(hass, monkeypatch)
    await refresh(hass, c, surface, t(10, 0, 5))
    return c, box, rec


@pytest.mark.parametrize(("intent", "action", "kw"), CASES)
async def test_arm_site_writes_the_safe_start_order(
    hass: HomeAssistant,
    config_data,
    source_entities,
    frank,
    live_surface: LiveSurface,
    monkeypatch,
    intent,
    action,
    kw,
):
    """Arm site (``arming = True``): from an idle dispatch, enable last."""
    _c, _box, rec = await _arm(
        hass, config_data, frank, live_surface, monkeypatch, intent, action, kw
    )
    assert rec.before[0]["enable"] != "on"
    assert _idx(rec.calls, DISPATCH_ENABLE), rec.calls  # it really armed
    check_start_list(rec.calls, kw, rec.before)
    assert rec.calls[-1][2]["entity_id"] == DISPATCH_ENABLE


@pytest.mark.parametrize(("intent", "action", "kw"), CASES)
async def test_sustain_site_writes_mode_and_power_without_exceeding_the_row(
    hass: HomeAssistant,
    config_data,
    source_entities,
    frank,
    live_surface: LiveSurface,
    monkeypatch,
    intent,
    action,
    kw,
):
    """Sustain site: the renewal at the next quarter, dispatch enabled, same row."""
    c, _box, rec = await _arm(
        hass, config_data, frank, live_surface, monkeypatch, intent, action, kw
    )
    await tick(hass, c, live_surface, t(10, 1, 10))
    rec.clear()
    await refresh(hass, c, live_surface, t(10, 15, 5))
    assert _idx(rec.calls, DISPATCH_POWER), rec.calls  # it really sustained
    assert not _idx(rec.calls, DISPATCH_ENABLE) or rec.calls[-1][1] == "turn_on"
    check_start_list(rec.calls, kw, rec.before)


def _seed(hass, *, mode="Other Mode (9)", power="-10.0"):
    """Dispatch already enabled, power stale and full, mode of another run."""
    hass.states.async_set(DISPATCH_ENABLE, "on")
    prev = hass.states.get(DISPATCH_POWER)
    hass.states.async_set(DISPATCH_POWER, power, dict(prev.attributes) if prev else {})
    prev = hass.states.get(DISPATCH_MODE_SELECT)
    hass.states.async_set(
        DISPATCH_MODE_SELECT, mode, dict(prev.attributes) if prev else {}
    )


async def test_seed_arm_site_over_an_enabled_dispatch_with_stale_power(
    hass: HomeAssistant,
    config_data,
    source_entities,
    frank,
    live_surface: LiveSurface,
    monkeypatch,
):
    """Seed case, arm site: enabled dispatch, stale full power, another mode.

    Outcome: no violation. The refresh sees a dispatch it does not own and writes
    nothing (fail closed), so there is no mode write to meet the stale power.
    """
    kw = 0.3
    c, box = await setup(
        hass, config_data, frank, live_surface, lambda now: ("discharge", kw)
    )
    box["targets"] = (pub(t(10, 0), t(14, 0), _rows(kw), pid="A", intent="net_export"),)
    await refresh(hass, c, live_surface, t(9, 45, 5))
    _seed(hass)
    rec = StateRecorder(hass, monkeypatch)
    await refresh(hass, c, live_surface, t(10, 0, 5))
    check_start_list(rec.calls, kw, rec.before)


async def test_seed_sustain_site_over_stale_power(
    hass: HomeAssistant,
    config_data,
    source_entities,
    frank,
    live_surface: LiveSurface,
    monkeypatch,
):
    """Seed case, sustain site: a running small discharge, power register stale.

    Outcome: no violation. The power read-back no longer matches the run, the
    ownership is unproven and the renewal writes nothing.
    """
    kw = 0.3
    c, _box, rec = await _arm(
        hass,
        config_data,
        frank,
        live_surface,
        monkeypatch,
        "net_export",
        "discharge",
        kw,
    )
    await tick(hass, c, live_surface, t(10, 1, 10))
    _seed(hass, mode=hass.states.get(DISPATCH_MODE_SELECT).state)
    rec.clear()
    await refresh(hass, c, live_surface, t(10, 15, 5))
    check_start_list(rec.calls, kw, rec.before)


async def _hold(hass, c, surface, monkeypatch, *, seeded):
    c.config = replace(c.config, execution_hold_after_charge_stop=True)
    c._deadman_confirmed_short = lambda *_: True
    c._discharge_cutoff_readback = lambda: 10
    c._floor_hold_percent = lambda: 20
    c._known_inverter_cutoff = lambda: (10, "test")
    c._outage_active = False
    c._outage_confirmed = False
    c.store.execution_record = None
    hass.states.async_set(
        "sensor.alphaess_soc_battery", "79.2", {"unit_of_measurement": "%"}
    )
    if seeded:
        _seed(hass)
    else:  # after a verified stop: dispatch off, power at rest
        hass.states.async_set(DISPATCH_ENABLE, "off")
        prev = hass.states.get(DISPATCH_POWER)
        hass.states.async_set(DISPATCH_POWER, "0.0", dict(prev.attributes))
    rec = StateRecorder(hass, monkeypatch)
    now = t(10, 46, 20)
    surface.at(now)
    await c._async_arm_hold_after_stop(now, read_snapshot(hass))
    assert _idx(rec.calls, DISPATCH_ENABLE), rec.calls  # the hold was written
    return rec


async def test_hold_site_after_a_stop_writes_the_safe_start_order(
    hass: HomeAssistant,
    config_data,
    source_entities,
    frank,
    live_surface: LiveSurface,
    monkeypatch,
):
    """Hold site (``_async_arm_hold_after_stop``): idle dispatch, enable last."""
    c = await owned_live_charge(hass, config_data, frank, live_surface)
    rec = await _hold(hass, c, live_surface, monkeypatch, seeded=False)
    check_start_list(rec.calls, 0.0, rec.before)
    assert rec.calls[-1][2]["entity_id"] == DISPATCH_ENABLE


@pytest.mark.xfail(
    strict=True,
    reason=(
        "plan_dispatch_arm writes the mode first; over an enabled dispatch whose "
        "DISPATCH_POWER still holds a stale full value the new mode meets that "
        "power until the power write follows (mode and power are not atomic)"
    ),
)
async def test_seed_hold_site_over_an_enabled_dispatch_with_stale_power(
    hass: HomeAssistant,
    config_data,
    source_entities,
    frank,
    live_surface: LiveSurface,
    monkeypatch,
):
    """Seed case, hold site: ``_async_arm_hold_after_stop`` over an enabled dispatch."""
    c = await owned_live_charge(hass, config_data, frank, live_surface)
    rec = await _hold(hass, c, live_surface, monkeypatch, seeded=True)
    check_start_list(rec.calls, 0.0, rec.before)


async def test_replay_of_the_first_seconds_of_a_small_discharge_start(
    hass: HomeAssistant,
    config_data,
    source_entities,
    frank,
    live_surface: LiveSurface,
    monkeypatch,
):
    """Replay: a -0.305 kW start while the battery sensor reads 3.0 to 10.4 kW.

    Synthetic series shaped like the third dispatch transient of 28-12-2026: the
    row asks for 0.305 kW, the battery power sensor shows thousands of watts in
    the first seconds. Whatever the controller reacts with, no power write may
    exceed the row's power and no forbidden register may be touched.
    """
    kw = 0.305
    c, box = await setup(
        hass, config_data, frank, live_surface, lambda now: ("discharge", kw)
    )
    box["targets"] = (pub(t(10, 0), t(14, 0), _rows(kw), pid="A", intent="net_export"),)
    await refresh(hass, c, live_surface, t(9, 45, 5))
    rec = StateRecorder(hass, monkeypatch)
    await refresh(hass, c, live_surface, t(10, 0, 5))
    assert _idx(rec.calls, DISPATCH_ENABLE), rec.calls
    check_start_list(rec.calls, kw, rec.before)  # the start itself, enable last
    for second, watts in zip((10, 15, 20, 25), (3005, 10421, 9498, 6583), strict=True):
        hass.states.async_set(BATTERY_POWER, str(watts), {"unit_of_measurement": "W"})
        await tick(hass, c, live_surface, t(10, 0, second))
    # The reaction to the series (renewals, corrections) keeps to the row as well.
    for _, _, data in rec.calls:
        assert not FORBIDDEN_ADDRESSES & set(_numbers(data)), rec.calls
        if data["entity_id"] == DISPATCH_POWER:
            assert abs(float(data["value"])) <= kw + EPS, rec.calls
