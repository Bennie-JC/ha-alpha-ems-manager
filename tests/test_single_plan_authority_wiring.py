# ruff: noqa: F811, E501
"""``splice_plan`` wired into the affirm path (#4513), behind execution_single_authority.

Real coordinator, refresh and 60 s tick against a simulated inverter on a fixed
clock (``refresh_at`` / ``frozen``); all data is synthetic.
"""

from __future__ import annotations

import hashlib
from dataclasses import replace

import pytest
from homeassistant.core import HomeAssistant

from tests.tariff_fixtures import confirmed_tariffs  # noqa: F401

from .test_beta24_live_charge import (  # noqa: F401
    LiveSurface,
    live_coordinator,
    live_surface,
)
from .test_execution_single_plan_authority import pub, refresh, setup, t, tick

pytestmark = pytest.mark.usefixtures("control_surface", "confirmed_tariffs")


def _rows(c) -> list[tuple]:
    return [
        (r.start, r.battery_kwh, r.grid_export_target_kwh, r.not_executable)
        for r in c._plan.rows
    ]


async def _scenario(hass, config_data, frank, surface, *, option, first, second):
    """A runs; B (newer, same intent, other id) arrives in the open quarter."""
    c, box = await setup(hass, config_data, frank, surface, None)
    c.config = replace(c.config, execution_single_authority=option)
    box["targets"] = (first,)
    await refresh(hass, c, surface, t(17, 45, 5))
    await refresh(hass, c, surface, t(18, 0, 5))
    await tick(hass, c, surface, t(18, 1, 10))
    identity = (c._carried.run_id, c._carried.admission_key, c._plan.plan_id)
    box["targets"] = (second,)
    return c, box, identity


def _a():
    return pub(
        t(18, 0),
        t(20, 0),
        {t(18, 0): 2.0, t(19, 0): 2.0},
        "net_export",
        "A",
        campaign_id="camp-A",
    )


def _b(rows=None):
    return pub(
        t(18, 15),
        t(20, 0),
        rows or {t(18, 30): 1.27, t(19, 0): 2.0},
        "net_export",
        "B",
        campaign_id="camp-B",
    )


async def test_option_on_executes_the_export_row_of_the_newer_plan(
    hass: HomeAssistant, config_data, source_entities, frank, live_surface: LiveSurface
):
    """AC-2, AC-3 (18:30 case), AC-4, AC-5, AC-7: the gap quarter takes B's export row."""
    c, _box, identity = await _scenario(
        hass, config_data, frank, live_surface, option=True, first=_a(), second=_b()
    )
    # mid-quarter publication: the open quarter is untouched (AC-6)
    open_before = (_rows(c)[0], c._quarter.quarter_start, c._quarter.battery_target_kwh)
    await refresh(hass, c, live_surface, t(18, 7, 5))
    assert (_rows(c)[0], c._quarter.quarter_start, c._quarter.battery_target_kwh) == (
        open_before
    )
    await refresh(hass, c, live_surface, t(18, 15, 5))
    row = {r.start: r for r in c._plan.rows}[t(18, 30)]
    assert row.executable and row.grid_export_target_kwh == pytest.approx(1.27)
    assert (c._carried.run_id, c._carried.admission_key, c._plan.plan_id) == identity
    assert c._splice_state["ran"] is True
    assert c._splice_state["from_plan_id"] == "B"
    await refresh(hass, c, live_surface, t(18, 30, 5))
    assert c._quarter is not None and c._quarter.quarter_start == t(18, 30)
    assert c._quarter.grid_export_target_kwh == pytest.approx(1.27)
    # the tick reads the same plan the refresh derived the quarter from
    await tick(hass, c, live_surface, t(18, 31, 10))
    assert c._plan.row_covering(t(18, 31)).grid_export_target_kwh == pytest.approx(1.27)
    assert not c._admission_abandoned(c._plan)
    assert identity[1] not in c._abandoned_admissions


async def test_option_on_17_45_case_gives_an_executable_row(
    hass: HomeAssistant, config_data, source_entities, frank, live_surface: LiveSurface
):
    """AC-3: a hold gap at 17:45 is filled by the newer plan's export row."""
    first = pub(
        t(17, 0),
        t(19, 0),
        {t(17, 0): 2.0, t(18, 30): 2.0},
        "net_export",
        "A",
        campaign_id="camp-A",
    )
    second = pub(
        t(17, 30),
        t(19, 0),
        {t(17, 45): 1.0, t(18, 30): 2.0},
        "net_export",
        "B",
        campaign_id="camp-B",
    )
    c, box = await setup(hass, config_data, frank, live_surface, None)
    c.config = replace(c.config, execution_single_authority=True)
    box["targets"] = (first,)
    await refresh(hass, c, live_surface, t(16, 45, 5))
    await refresh(hass, c, live_surface, t(17, 0, 5))
    box["targets"] = (second,)
    await refresh(hass, c, live_surface, t(17, 15, 5))
    await refresh(hass, c, live_surface, t(17, 30, 5))
    row = {r.start: r for r in c._plan.rows}[t(17, 45)]
    assert row.executable and row.grid_export_target_kwh == pytest.approx(1.0)


def _dispatch_stops(surface) -> int:
    return sum(
        1
        for call in surface.calls
        if call.service == "turn_off"
        and call.data["entity_id"] == "input_boolean.alphaess_helper_dispatch"
    )


def _c():
    """A third publication, another campaign again, overlapping A and B."""
    return pub(
        t(18, 30),
        t(20, 0),
        {t(18, 45): 0.9, t(19, 15): 1.1},
        "net_export",
        "C",
        campaign_id="camp-C",
    )


def _snapshot(c, surface, seen):
    """One trace entry: the schedule, the executing quarter and the new writes."""
    quarter = c._quarter
    plan = c._plan
    rows = None if plan is None else repr(_rows(c))
    return (
        None if plan is None else plan.plan_id,
        None if rows is None else hashlib.sha256(rows.encode()).hexdigest()[:12],
        None
        if quarter is None
        else (
            quarter.quarter_start.strftime("%H:%M"),
            quarter.battery_target_kwh,
            quarter.grid_export_target_kwh,
        ),
        [
            (call.service, sorted(dict(call.data).items()))
            for call in surface.calls[seen:]
        ],
    )


async def _trace(hass, config_data, frank, surface, *, option):
    """Drive a scripted multi-publication run and record every step."""
    c, box = await setup(hass, config_data, frank, surface, None)
    c.config = replace(c.config, execution_single_authority=option)
    steps = [
        ((_a(),), "refresh", t(17, 45, 5)),
        ((_a(),), "refresh", t(18, 0, 5)),
        ((_a(),), "tick", t(18, 1, 10)),
        ((_b(),), "refresh", t(18, 7, 5)),
        ((_b(),), "tick", t(18, 8, 10)),
        ((_b(),), "refresh", t(18, 15, 5)),
        ((_c(),), "refresh", t(18, 22, 5)),
        ((_c(),), "refresh", t(18, 30, 5)),
        ((_c(),), "tick", t(18, 31, 10)),
        ((_c(),), "refresh", t(18, 45, 5)),
        ((_c(),), "tick", t(18, 46, 10)),
        ((_c(),), "refresh", t(19, 0, 5)),
        ((_c(),), "tick", t(19, 1, 10)),
    ]
    trace = []
    for targets, kind, moment in steps:
        box["targets"] = targets
        seen = len(surface.calls)
        await (refresh if kind == "refresh" else tick)(hass, c, surface, moment)
        trace.append(_snapshot(c, surface, seen))
    return trace


#: The trace of the scripted run with the splice hook removed (the beta.113
#: behaviour): per step the plan id, a digest of every schedule row, the
#: executing quarter (start, battery kWh, export kWh) and the writes sent.
GOLDEN_BETA113 = [
    ("A", "67debf4d7761", None, []),
    (
        "A",
        "67debf4d7761",
        ("18:00", 2.0, 2.0),
        [
            ("turn_on", [("entity_id", "input_boolean.alpha_ems_dispatch_owner")]),
            (
                "select_option",
                [
                    ("entity_id", "input_select.alphaess_helper_dispatch_mode"),
                    ("option", "State of Charge Control (2)"),
                ],
            ),
            (
                "set_value",
                [
                    ("entity_id", "input_number.alphaess_helper_dispatch_power"),
                    ("value", 5.0),
                ],
            ),
            (
                "set_value",
                [
                    ("entity_id", "input_number.alphaess_helper_dispatch_cutoff_soc"),
                    ("value", 21.0),
                ],
            ),
            (
                "set_value",
                [
                    ("entity_id", "input_number.alphaess_helper_dispatch_duration"),
                    ("value", 3.0),
                ],
            ),
            (
                "turn_on",
                [("entity_id", "input_boolean.alphaess_helper_dispatch_pv_switch")],
            ),
            ("turn_on", [("entity_id", "input_boolean.alphaess_helper_dispatch")]),
        ],
    ),
    (
        "A",
        "67debf4d7761",
        ("18:00", 2.0, 2.0),
        [
            (
                "set_value",
                [
                    ("entity_id", "input_number.alphaess_helper_dispatch_duration"),
                    ("value", 2.5),
                ],
            )
        ],
    ),
    (
        "A",
        "67debf4d7761",
        ("18:00", 2.0, 2.0),
        [
            (
                "select_option",
                [
                    ("entity_id", "input_select.alphaess_helper_dispatch_mode"),
                    ("option", "State of Charge Control (2)"),
                ],
            ),
            (
                "set_value",
                [
                    ("entity_id", "input_number.alphaess_helper_dispatch_power"),
                    ("value", 5.0),
                ],
            ),
            (
                "set_value",
                [
                    ("entity_id", "input_number.alphaess_helper_dispatch_cutoff_soc"),
                    ("value", 21.0),
                ],
            ),
            (
                "set_value",
                [
                    ("entity_id", "input_number.alphaess_helper_dispatch_duration"),
                    ("value", 3.0),
                ],
            ),
        ],
    ),
    (
        "A",
        "67debf4d7761",
        ("18:00", 2.0, 2.0),
        [
            (
                "set_value",
                [
                    ("entity_id", "input_number.alphaess_helper_dispatch_duration"),
                    ("value", 2.5),
                ],
            )
        ],
    ),
    ("A", "67debf4d7761", None, []),
    ("A", "67debf4d7761", None, []),
    ("A", "67debf4d7761", None, []),
    (
        "A",
        "67debf4d7761",
        None,
        [
            ("turn_off", [("entity_id", "input_boolean.alphaess_helper_dispatch")]),
            (
                "set_value",
                [
                    ("entity_id", "input_number.alphaess_helper_dispatch_power"),
                    ("value", 0.0),
                ],
            ),
            (
                "set_value",
                [
                    ("entity_id", "input_number.alphaess_helper_dispatch_duration"),
                    ("value", 5.0),
                ],
            ),
            (
                "set_value",
                [
                    ("entity_id", "input_number.alphaess_helper_dispatch_cutoff_soc"),
                    ("value", 4.0),
                ],
            ),
            (
                "turn_on",
                [("entity_id", "input_boolean.alphaess_helper_dispatch_pv_switch")],
            ),
            ("turn_off", [("entity_id", "input_boolean.alpha_ems_dispatch_owner")]),
        ],
    ),
    (
        "C",
        "7a7be7781e5c",
        ("18:45", 0.9, 0.9),
        [
            ("turn_on", [("entity_id", "input_boolean.alpha_ems_dispatch_owner")]),
            (
                "select_option",
                [
                    ("entity_id", "input_select.alphaess_helper_dispatch_mode"),
                    ("option", "State of Charge Control (2)"),
                ],
            ),
            (
                "set_value",
                [
                    ("entity_id", "input_number.alphaess_helper_dispatch_power"),
                    ("value", 3.6),
                ],
            ),
            (
                "set_value",
                [
                    ("entity_id", "input_number.alphaess_helper_dispatch_cutoff_soc"),
                    ("value", 21.0),
                ],
            ),
            (
                "set_value",
                [
                    ("entity_id", "input_number.alphaess_helper_dispatch_duration"),
                    ("value", 3.0),
                ],
            ),
            (
                "turn_on",
                [("entity_id", "input_boolean.alphaess_helper_dispatch_pv_switch")],
            ),
            ("turn_on", [("entity_id", "input_boolean.alphaess_helper_dispatch")]),
        ],
    ),
    (
        "C",
        "7a7be7781e5c",
        ("18:45", 0.9, 0.9),
        [
            (
                "set_value",
                [
                    ("entity_id", "input_number.alphaess_helper_dispatch_power"),
                    ("value", 3.9000000000000004),
                ],
            ),
            (
                "set_value",
                [
                    ("entity_id", "input_number.alphaess_helper_dispatch_duration"),
                    ("value", 2.5),
                ],
            ),
        ],
    ),
    ("C", "7a7be7781e5c", None, []),
    (
        "C",
        "7a7be7781e5c",
        None,
        [
            ("turn_off", [("entity_id", "input_boolean.alphaess_helper_dispatch")]),
            (
                "set_value",
                [
                    ("entity_id", "input_number.alphaess_helper_dispatch_power"),
                    ("value", 0.0),
                ],
            ),
            (
                "set_value",
                [
                    ("entity_id", "input_number.alphaess_helper_dispatch_duration"),
                    ("value", 5.0),
                ],
            ),
            (
                "set_value",
                [
                    ("entity_id", "input_number.alphaess_helper_dispatch_cutoff_soc"),
                    ("value", 4.0),
                ],
            ),
            (
                "turn_on",
                [("entity_id", "input_boolean.alphaess_helper_dispatch_pv_switch")],
            ),
            ("turn_off", [("entity_id", "input_boolean.alpha_ems_dispatch_owner")]),
        ],
    ),
]


@pytest.mark.parametrize("hook", ["real", "removed", "raising"])
async def test_option_off_matches_the_beta113_golden_trace(
    hass: HomeAssistant,
    config_data,
    source_entities,
    frank,
    live_surface: LiveSurface,
    monkeypatch,
    hook,
):
    """AC-1: default OFF, three publications: rows, quarters and writes are golden.

    ``removed`` replaces the splice by the identity (what beta.113 does);
    ``raising`` proves the OFF path never even calls it.
    """
    from custom_components.alpha_ems_manager import coordinator as module

    if hook == "removed":
        monkeypatch.setattr(
            module, "splice_affirmed_plan", lambda p, _pub, _n: (p, False)
        )
    elif hook == "raising":

        def boom(*_a):
            raise AssertionError("the splice ran with the option OFF")

        monkeypatch.setattr(module, "splice_affirmed_plan", boom)
    trace = await _trace(hass, config_data, frank, live_surface, option=False)
    assert trace == GOLDEN_BETA113


async def test_option_on_changes_the_scripted_run(
    hass: HomeAssistant, config_data, source_entities, frank, live_surface: LiveSurface
):
    """The golden comparison is not vacuous: with the option ON the trace differs."""
    trace = await _trace(hass, config_data, frank, live_surface, option=True)
    assert trace != GOLDEN_BETA113


async def test_option_on_consecutive_export_quarters_run_without_a_stop(
    hass: HomeAssistant, config_data, source_entities, frank, live_surface: LiveSurface
):
    """Two same-direction quarters taken from the newer plan: one continuous sale."""
    c, _box, identity = await _scenario(
        hass,
        config_data,
        frank,
        live_surface,
        option=True,
        first=_a(),
        second=_b({t(18, 30): 1.0, t(18, 45): 1.2}),
    )
    await refresh(hass, c, live_surface, t(18, 15, 5))
    rows = {r.start: r for r in c._plan.rows}
    assert rows[t(18, 30)].executable and rows[t(18, 45)].executable
    await refresh(hass, c, live_surface, t(18, 30, 5))
    stops_before = _dispatch_stops(live_surface)
    assert c._quarter.grid_export_target_kwh == pytest.approx(1.0)
    await tick(hass, c, live_surface, t(18, 31, 10))
    await refresh(hass, c, live_surface, t(18, 45, 5))
    assert c._quarter.quarter_start == t(18, 45)
    assert c._quarter.grid_export_target_kwh == pytest.approx(1.2)
    await tick(hass, c, live_surface, t(18, 46, 10))
    assert c._carried.run_id == identity[0]
    assert _dispatch_stops(live_surface) == stops_before


@pytest.mark.parametrize("option", [False, True])
async def test_same_campaign_publication_is_taken_whole_with_or_without_the_option(
    hass: HomeAssistant,
    config_data,
    source_entities,
    frank,
    live_surface: LiveSurface,
    option,
):
    """Same campaign id: #4400 adopts the newer plan; the option changes nothing."""
    c, box = await setup(hass, config_data, frank, live_surface, None)
    c.config = replace(c.config, execution_single_authority=option)
    box["targets"] = (_a(),)
    await refresh(hass, c, live_surface, t(17, 45, 5))
    await refresh(hass, c, live_surface, t(18, 0, 5))
    same = pub(
        t(18, 15),
        t(20, 0),
        {t(18, 30): 1.27},
        "net_export",
        "B",
        campaign_id="camp-A",
    )
    box["targets"] = (same,)
    await refresh(hass, c, live_surface, t(18, 15, 5))
    assert c._plan.plan_id == "B"
    row = {r.start: r for r in c._plan.rows}[t(18, 30)]
    assert row.executable and row.grid_export_target_kwh == pytest.approx(1.27)


async def test_option_on_restart_at_a_boundary_keeps_the_spliced_quarter(
    hass: HomeAssistant, config_data, source_entities, frank, live_surface: LiveSurface
):
    """A restart after the splice still executes the export row at 18:30."""
    from .test_beta27_restart import simulate_restart

    c, _box, _ = await _scenario(
        hass, config_data, frank, live_surface, option=True, first=_a(), second=_b()
    )
    await refresh(hass, c, live_surface, t(18, 15, 5))
    simulate_restart(c)
    await refresh(hass, c, live_surface, t(18, 20, 5))
    await refresh(hass, c, live_surface, t(18, 30, 5))
    assert c._quarter is not None
    assert c._quarter.quarter_start == t(18, 30)
    assert c._quarter.grid_export_target_kwh == pytest.approx(1.27)
