# ruff: noqa: F811, E501
"""Replay of the 28-12 hold gap behind ``execution_single_authority`` (#4820).

Hard acceptance point 1 of D-0513: a frozen plan marks a stretch of quarters
``lp_other_intent`` (0 kWh) while a newer LP publication of the same intent
exports in exactly those quarters. With the option ON the export rows are
commanded; with it OFF they are not (the control stays inhibited).

The real path is driven: coordinator refresh, ``_splice_affirmed_schedule``, the
executing quarter and the 60 s tick, against a simulated inverter on a fixed
clock. Every figure is synthetic and generic: the stretch is 19:30-20:15 local
(18:30-19:15Z), the shape of the observed case, not its data.

Replay data NOT available (never invented here; see the PR). Checked in the two
read-only snapshots taken on 28-12 (19:15Z and 19:44Z), diagnostics keys
``execution.admitted_plan.rows``, ``execution.admission``, ``execution.target``,
``execution.recent_stops``, ``quarter_history.quarters``, ``decision_days.rows``,
``regret_attribution``, ``dispatch_gap_records`` plus the 48 h logbook:

* 28-12: the frozen plan rows (the ``lp_other_intent`` stretch) are present, but
  no key keeps the rows of the *newer* publication (no ``quarter_schedule`` in
  diagnostics or states), so the export rows of the newer LP stay synthetic here.
* 27-12 (the EUR 0.66 loss, 7 deviating quarters): ``decision_days`` holds only
  daily aggregates, ``quarter_history`` starts at 27-12 19:15Z (about 19
  quarters of that day), ``admitted_plan`` is the 28-12 plan and
  ``regret_attribution`` says ``no_issued_plan`` for 27-12. Neither the frozen
  plan nor the newer publication of 27-12 is stored, so what blocked the sale
  cannot be replayed. No 27-12 test exists on purpose: a test built on assumed
  rows would pass by construction.

The snapshot itself and any derived household data must never be committed;
``test_no_snapshot_derived_file_is_tracked`` guards that.
"""

from __future__ import annotations

import subprocess
from dataclasses import replace
from pathlib import Path

import pytest
from homeassistant.core import HomeAssistant

from tests.tariff_fixtures import confirmed_tariffs  # noqa: F401

from .test_beta24_live_charge import (  # noqa: F401
    LiveSurface,
    live_coordinator,
    live_surface,
)
from .test_execution_single_plan_authority import pub, refresh, setup, state, t, tick

pytestmark = pytest.mark.usefixtures("control_surface", "confirmed_tariffs")

#: The newer LP's export rows inside the frozen plan's ``lp_other_intent`` stretch
#: (19:30-20:15 local, 18:30-19:15Z).
NEWER_EXPORT = {t(19, 30): 1.2, t(19, 45): 1.0, t(20, 0): 1.5}
DISPATCH = "input_boolean.alphaess_helper_dispatch"


def frozen_plan():
    """The admitted plan: export at 19:00, then a stretch of other-intent rows."""
    return pub(
        t(19, 0),
        t(21, 0),
        {t(19, 0): 2.0, t(20, 30): 2.0},
        "net_export",
        "F",
        campaign_id="camp-F",
    )


def newer_lp(rows=None):
    """A newer publication, another campaign, exporting in the held stretch."""
    return pub(
        t(19, 15),
        t(21, 0),
        rows or {**NEWER_EXPORT, t(20, 30): 2.0},
        "net_export",
        "N",
        campaign_id="camp-N",
    )


async def replay_hold_gap(hass, config_data, frank, surface, *, option, newer=None):
    """Run the frozen plan, then publish the newer LP; return (coordinator, identity)."""
    c, box = await setup(hass, config_data, frank, surface, None)
    c.config = replace(c.config, execution_single_authority=option)
    box["targets"] = (frozen_plan(),)
    await refresh(hass, c, surface, t(18, 45, 5))
    await refresh(hass, c, surface, t(19, 0, 5))
    await tick(hass, c, surface, t(19, 1, 10))
    identity = (c._carried.run_id, c._carried.admission_key, c._plan.plan_id)
    box["targets"] = (newer or newer_lp(),)
    await refresh(hass, c, surface, t(19, 15, 5))
    return c, identity


def _dispatch_stops(surface, since):
    return sum(
        1
        for call in surface.calls[since:]
        if call.service == "turn_off" and call.data["entity_id"] == DISPATCH
    )


def _power_writes(surface, since):
    """Dispatch power writes above zero: the commanded export setpoints."""
    return [
        call.data["value"]
        for call in surface.calls[since:]
        if call.service == "set_value"
        and call.data["entity_id"] == "input_number.alphaess_helper_dispatch_power"
        and call.data["value"] > 0
    ]


def _dispatch_turn_ons(surface, since):
    return [
        call
        for call in surface.calls[since:]
        if call.service == "turn_on" and call.data["entity_id"] == DISPATCH
    ]


async def test_option_on_commands_the_newer_lps_export_rows(
    hass: HomeAssistant, config_data, source_entities, frank, live_surface: LiveSurface
):
    """AC-1 (ON): 19:30-20:15 local rows of the newer LP are commanded."""
    c, identity = await replay_hold_gap(
        hass, config_data, frank, live_surface, option=True
    )
    rows = {r.start: r for r in c._plan.rows}
    for start, kwh in NEWER_EXPORT.items():
        assert rows[start].executable, start
        assert rows[start].grid_export_target_kwh == pytest.approx(kwh)
    # same run, same claim: the splice replaced rows only
    assert (c._carried.run_id, c._carried.admission_key, c._plan.plan_id) == identity
    assert c._splice_state["ran"] is True and c._splice_state["rows_changed"] is True
    since = len(live_surface.calls)
    for start, kwh in NEWER_EXPORT.items():
        await refresh(hass, c, live_surface, start.replace(second=5))
        assert c._quarter is not None and c._quarter.quarter_start == start
        assert c._quarter.grid_export_target_kwh == pytest.approx(kwh)
        await tick(
            hass, c, live_surface, start.replace(minute=start.minute + 1, second=10)
        )
        assert state(hass, c) == "on"
        assert c._carried.run_id == identity[0]
    # one continuous sale from the frozen plan's 19:00 row: no stop in between
    assert _dispatch_stops(live_surface, since) == 0
    assert _power_writes(live_surface, since)
    assert hass.states.get("input_boolean.alpha_ems_dispatch_owner").state == "on"


async def test_option_off_does_not_command_the_newer_lps_export_rows(
    hass: HomeAssistant, config_data, source_entities, frank, live_surface: LiveSurface
):
    """AC-1 (OFF): the frozen other-intent rows stand; nothing is commanded."""
    c, _identity = await replay_hold_gap(
        hass, config_data, frank, live_surface, option=False
    )
    assert c._splice_state in (None, {}) or not c._splice_state.get("ran")
    rows = {r.start: r for r in c._plan.rows}
    for start in NEWER_EXPORT:
        assert not rows[start].executable, start
    since = len(live_surface.calls)
    # 19:30 and 19:45: the frozen plan is stopped by the 19:31 tick and the newer
    # LP is only adopted at 19:45, too late for its own 19:45 row (observed:
    # control inhibited, nothing commanded). From 20:00 the newer LP is admitted
    # as a fresh run, which is outside what the option changes.
    for start in (t(19, 30), t(19, 45)):
        await refresh(hass, c, live_surface, start.replace(second=5))
        assert c._quarter is None, start
        await tick(
            hass, c, live_surface, start.replace(minute=start.minute + 1, second=10)
        )
        assert state(hass, c) == "off", start
    assert _dispatch_turn_ons(live_surface, since) == []
    assert _power_writes(live_surface, since) == []


def _tracked_files() -> list[str]:
    root = Path(__file__).resolve().parent.parent
    out = subprocess.run(
        ["git", "ls-files", "tests"],
        cwd=root,
        capture_output=True,
        text=True,
        check=True,
    )
    return out.stdout.splitlines()


#: Fixture files this issue may add; anything else snapshot-shaped is refused.
ALLOWED_REPLAY_FIXTURES: frozenset[str] = frozenset()


def snapshot_derived(paths) -> list[str]:
    """Return tracked paths that look like a snapshot or a derived real-data dump."""
    bad = []
    for path in paths:
        low = path.lower()
        name = low.rsplit("/", 1)[-1]
        if path in ALLOWED_REPLAY_FIXTURES:
            continue
        dump = "replay" in name and name.endswith((".json", ".json.gz", ".csv", ".zip"))
        if "ha-snapshot" in low or "ha_snapshot" in low or dump:
            bad.append(path)
    return bad


def test_no_snapshot_derived_file_is_tracked():
    """AC-3: no snapshot, and no replay data dump, is tracked under tests/."""
    assert snapshot_derived(_tracked_files()) == []


@pytest.mark.parametrize(
    "forbidden",
    [
        "tests/fixtures/ha-snap" + "shot-20261228-191505.json",
        "tests/data/ha_snapshot_diag.json",
        "tests/fixtures/replay_28_12_rows.json",
    ],
)
def test_snapshot_guard_catches_a_forbidden_file_name(forbidden):
    """Mutation check: adding a forbidden name makes the guard fail."""
    assert snapshot_derived([*_tracked_files(), forbidden]) == [forbidden]
