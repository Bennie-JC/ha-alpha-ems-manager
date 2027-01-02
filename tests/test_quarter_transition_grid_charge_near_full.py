"""Quarter sequence 06:00-06:45 with grid_charge targets near full SoC (#5099).

Regression test that **reproduces and pins today's behaviour**; no production code
changes. Synthetic round numbers only: a 22.8 kWh battery, SoC 99.2 -> 98.4 %, and
grid_charge quarter targets of 0.29 / 0.387 kWh published for the quarters 06:00,
06:15 and 06:30 (a mid-quarter revision flips 0.29 <-> 0.387).

Findings (the follow-ups P-2528 and P-2530 build on them):

**Why no quarter opened (06:00, 06:15, 06:30).**
1. *Boundary.* The tick at a boundary answers ``awaiting_boundary_refresh``; the
   refresh a few seconds later is a boundary refresh, so the newest publication
   replaces the frozen schedule (``carry_plan_verbose``, "between quarters the
   newest publication governs", #4400). Stage A's horizon head is ``elapsed + 1``,
   so that publication starts at the *next* quarter: the row that was meant to open
   is gone and nothing covers ``now``. ``_note_planned_charge_without_row``
   (coordinator.py:14498) then files ``no_schedule_row`` from the LP plan view.
2. *06:30:25 refresh.* The publication of 06:30:05 describes the open quarter, yet
   the 06:30:25 refresh does not turn it into a schedule row: the carried run of
   06:30:05 re-affirms (``execution.affirms``: same intent, overlapping windows), so
   the run identity stays the earlier publication. The newer publication enters only
   through ``_splice_affirmed_schedule`` (coordinator.py:8659) ->
   ``splice_affirmed_plan`` -> ``splice_plan``, which replaces rows from the next
   quarter boundary and never touches the open quarter, and the open-row refresh
   (``execution_open_row_refresh``) only revises a row that already exists. Variant
   tried: the same publication delivered as the first one of the boundary refresh
   *does* open the quarter (see the contrast test), so the cause is the already
   taken run identity, not the row's content.

**What ends the run with ``stage_a_hold``.** ``execution.carry_forward``'s final
return (execution.py:3144, ``ended=EXECUTION_STOP_STAGE_A_HOLD``): no publication
affirms the run (here the revision moved the window past ``window_end``), the run is
not stale and its window has not opened. It is *not* the stop-reason inference in
``decide`` (execution.py:3818), which only runs when ``carry_ended`` is None, and
not an upstream ``no_soc_headroom`` decision (coordinator.py:2191, a financial-raise
note filed in the dispatch gap report, never a run stop). The tests assert the
``CarryOutcome`` of ``carry_forward`` and the absence of a ``no_soc_headroom`` record.

The wanted behaviour is encoded as strict xfail tests. Each follow-up passes its
option in the test config (``_with_option``) and removes the marker.
"""

from __future__ import annotations

import dataclasses
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest
from homeassistant.core import HomeAssistant

from custom_components.alpha_ems_manager import coordinator as coord_mod
from custom_components.alpha_ems_manager.const import (
    ACTION_CHARGE,
    CHARGE_NOT_STARTED_NO_SCHEDULE_ROW,
    CHARGE_NOT_STARTED_NO_SOC_HEADROOM,
    EXECUTION_INTENT_GRID_CHARGE,
    EXECUTION_INTENT_HOLD,
    EXECUTION_INTENT_NET_EXPORT,
    EXECUTION_STOP_STAGE_A_HOLD,
    EXECUTION_STOP_WINDOW_ENDED,
    REFUSAL_QUARTER_NOT_OPENED,
    SOC_STEP_PERCENT,
    STOP_SCOPE_ROW,
)
from custom_components.alpha_ems_manager.ems.execution.decision import (
    QuarterDecision,
)
from custom_components.alpha_ems_manager.execution import (
    admit_plan,
    admit_published_open_row,
    parse_target,
)
from tests.tariff_fixtures import confirmed_tariffs  # noqa: F401

from .conftest import BATTERY_SOC
from .forecast_helpers import NORMAL, local, refresh_at
from .start_cooldown_helpers import (
    _admitted,
    _assert_started,
    _coordinator,
    _refresh,
)
from .test_beta24_live_charge import LiveSurface, owned_live_charge
from .test_beta27_quarter_execution import install, quarter_at
from .test_stage_b_controller import raw_target
from .test_start_cooldown_window_continuation import LATE_START, NEXT_START, _started
from .test_start_cooldown_window_continuation import _stop as _stop_run

pytestmark = pytest.mark.usefixtures("control_surface", "confirmed_tariffs")

CAPACITY_KWH = 22.8


@pytest.fixture
def live_surface(hass: HomeAssistant, control_surface: None) -> LiveSurface:
    return LiveSurface(hass)


def _at(hour: int, minute: int, second: int = 0) -> datetime:
    return local(NORMAL, hour, minute, second)


def publication(first: str, count: int, kwh: float, plan_id: str, revision: int = 1):
    """Return a synthetic grid_charge publication of ``count`` quarters from ``first``.

    ``first`` is ``"HH:MM"``. Every row carries ``kwh``; the head of Stage A's
    horizon is the quarter after the one being solved, so a publication issued in a
    quarter starts at the next one.
    """
    hour, minute = (int(part) for part in first.split(":"))
    rows = []
    for index in range(count):
        start = _at(hour, minute) + timedelta(minutes=15 * index)
        rows.append(
            {
                "start": start.isoformat(),
                "end": (start + timedelta(minutes=15)).isoformat(),
                "battery_kwh": kwh,
                "grid_authorised_kwh": kwh,
                "grid_export_target_kwh": 0.0,
                "grid_export_caused_kwh": 0.0,
                "desired_grid_kw": kwh * 4,
            }
        )
    return raw_target(
        plan_id=plan_id,
        revision=revision,
        window_start=rows[0]["start"],
        window_end=rows[-1]["end"],
        issued_at=_at(5, 50).isoformat(),
        stale_after=_at(8, 0).isoformat(),
        battery_target_kwh=kwh * count,
        quarter_schedule=rows,
        reserve_floor_kwh=0.0,
        required_headroom_kwh=None,
        max_end_energy_kwh=None,
        headroom_until=None,
    )


def _with_option(coordinator, name: str) -> None:
    """Switch an option of a follow-up issue on, only if the config has it yet."""
    names = {field.name for field in dataclasses.fields(type(coordinator.config))}
    if name in names:
        coordinator.config = dataclasses.replace(coordinator.config, **{name: True})


class Replay:
    """One coordinator replaying the 06:00-06:45 sequence publication by publication."""

    def __init__(self, hass, coordinator, surface, monkeypatch) -> None:
        self.hass = hass
        self.coordinator = coordinator
        self.surface = surface
        self.published: list = []
        self.carry_forward_outcomes: list = []
        coordinator.config = dataclasses.replace(
            coordinator.config, battery_capacity_kwh=CAPACITY_KWH
        )

        async def live_targets(now, view, published_before=()):
            return list(self.published)

        coordinator._async_live_targets = live_targets
        original = coord_mod.carry_forward

        def spy(*args, **kwargs):
            outcome = original(*args, **kwargs)
            self.carry_forward_outcomes.append(outcome)
            return outcome

        monkeypatch.setattr(coord_mod, "carry_forward", spy)
        self._lp_plan_says_charge(monkeypatch)

    def _lp_plan_says_charge(self, monkeypatch) -> None:
        """The LP plan view plans a charge in every quarter, as the live plan did."""
        coordinator = self.coordinator
        rows = []
        for minute in (0, 15, 30):
            start = _at(6, minute)
            rows.append(
                SimpleNamespace(
                    start=start,
                    end=start + timedelta(minutes=15),
                    action=ACTION_CHARGE,
                    not_executable=None,
                )
            )
        view = SimpleNamespace(
            plan=SimpleNamespace(steps=(object(),)), anchor=rows[0].start
        )
        original = coordinator._note_planned_charge_without_row

        def note_with_lp_view(now):
            # The LP plan view is swapped in for this one diagnostic only.
            with monkeypatch.context() as scoped:
                scoped.setattr(coordinator, "lp_plan_view", lambda: view)
                scoped.setattr(
                    coord_mod, "plan_to_quarter_rows", lambda *_a, **_k: tuple(rows)
                )
                original(now)

        monkeypatch.setattr(
            coordinator, "_note_planned_charge_without_row", note_with_lp_view
        )

    def soc(self, percent: float) -> None:
        self.hass.states.async_set(BATTERY_SOC, str(percent))

    async def tick(self, moment: datetime) -> str:
        self.surface.at(moment)
        await self.coordinator._async_physical_tick(moment)
        await self.hass.async_block_till_done()
        return self.coordinator._tick_outcome.reason

    async def refresh(self, moment: datetime, *publications: dict) -> None:
        self.published = list(publications)
        await _refresh(self.hass, self.coordinator, self.surface, moment)

    @property
    def plan_starts(self) -> list[str]:
        plan = self.coordinator._plan
        return [] if plan is None else [r.start.strftime("%H:%M") for r in plan.rows]

    @property
    def quarter(self) -> str | None:
        quarter = self.coordinator._quarter
        return None if quarter is None else quarter.quarter_start.strftime("%H:%M")

    def gap_reasons(self, reason: str) -> list[str]:
        return sorted(
            datetime.fromisoformat(r["quarter_start"]).strftime("%H:%M")
            for r in self.coordinator.dispatch_gap_report
            if r["kind"] == "charge_not_started" and r["reason"] == reason
        )


async def _replay(hass, config_data, frank, surface, monkeypatch) -> Replay:
    coordinator = await _coordinator(hass, config_data, frank, monkeypatch)
    return Replay(hass, coordinator, surface, monkeypatch)


async def _sequence_to_0630_25(replay: Replay) -> dict[str, list]:
    """Replay 05:50-06:30:25; return the observed state per refresh."""
    seen: dict[str, list] = {}
    replay.soc(99.2)
    await replay.refresh(_at(5, 50), publication("06:00", 1, 0.29, "q0600"))
    assert replay.plan_starts == ["06:00"]
    # 06:00: the boundary tick waits for the refresh; the refresh swaps the schedule.
    seen["tick_0600"] = [await replay.tick(_at(6, 0))]
    await replay.refresh(_at(6, 0, 5), publication("06:15", 1, 0.29, "q0615"))
    seen["after_0600"] = [replay.quarter, replay.plan_starts]
    # 06:15 with a mid-quarter revision 0.29 -> 0.387 -> 0.29 of the next quarter.
    seen["tick_0615"] = [await replay.tick(_at(6, 15))]
    await replay.refresh(_at(6, 15, 5), publication("06:30", 1, 0.29, "q0630"))
    seen["after_0615"] = [replay.quarter, replay.plan_starts]
    await replay.refresh(_at(6, 17), publication("06:30", 1, 0.387, "q0630", 2))
    await replay.refresh(_at(6, 24), publication("06:30", 1, 0.29, "q0630", 3))
    seen["after_revisions"] = [replay.quarter, replay.plan_starts]
    # 06:30 at SoC 98.4: boundary tick, then the 06:30:05 and 06:30:25 refreshes.
    replay.soc(98.4)
    seen["tick_0630"] = [await replay.tick(_at(6, 30))]
    await replay.refresh(_at(6, 30, 5), publication("06:45", 1, 0.29, "q0645"))
    seen["after_0630_05"] = [replay.quarter, replay.plan_starts]
    await replay.refresh(_at(6, 30, 25), publication("06:30", 2, 0.387, "q0630b"))
    seen["after_0630_25"] = [replay.quarter, replay.plan_starts]
    return seen


async def test_sequence_opens_no_quarter_and_names_no_schedule_row(
    hass: HomeAssistant,
    config_data: dict,
    source_entities: None,
    frank,
    live_surface: LiveSurface,
    monkeypatch,
) -> None:
    """AC-1/AC-3: today no quarter opens; each one is named ``no_schedule_row``."""
    replay = await _replay(hass, config_data, frank, live_surface, monkeypatch)
    seen = await _sequence_to_0630_25(replay)

    # The boundary tick waits for the refresh, and the refresh swaps the schedule
    # for the newest publication, which starts at the next quarter.
    assert seen["tick_0600"] == ["awaiting_boundary_refresh"]
    assert seen["after_0600"] == [None, ["06:15"]]
    assert seen["tick_0615"] == ["awaiting_boundary_refresh"]
    assert seen["after_0615"] == [None, ["06:30"]]
    assert seen["after_revisions"] == [None, ["06:30"]]
    assert seen["tick_0630"] == ["awaiting_boundary_refresh"]
    assert seen["after_0630_05"] == [None, ["06:45"]]
    # 06:30:25: the 06:30:05 publication describes the open quarter, no row appears.
    assert seen["after_0630_25"] == [None, ["06:45"]]
    assert replay.coordinator._plan.rows[0].battery_kwh == pytest.approx(0.387)
    assert replay.coordinator._carried.plan_id == "q0645"  # run identity unchanged
    splice = replay.coordinator._splice_state
    assert splice["ran"] is True
    assert splice["from_plan_id"] == "q0630b"
    assert splice["rows_changed"] is True
    assert "open_row_refresh" not in splice  # nothing revises a row that is absent
    # Nothing was written to the inverter and every quarter has a named refusal.
    assert not [c for c in live_surface.calls if float(c.data["value"]) < 0.0]
    assert replay.gap_reasons(CHARGE_NOT_STARTED_NO_SCHEDULE_ROW) == [
        "06:00",
        "06:15",
        "06:30",
    ]


async def test_named_refusal_quarter_not_opened_in_addition_to_bare_token(
    hass: HomeAssistant,
    config_data: dict,
    source_entities: None,
    frank,
    live_surface: LiveSurface,
    monkeypatch,
) -> None:
    """#5100 AC-1/AC-6: the event names ``quarter_not_opened`` next to the old one."""
    replay = await _replay(hass, config_data, frank, live_surface, monkeypatch)
    assert replay.coordinator.config.named_refusal_no_open_quarter is True
    monkeypatch.setattr(replay.coordinator, "_read_soc_percent", lambda: 98.4)
    await _sequence_to_0630_25(replay)
    events = replay.coordinator._control_events
    named = [e for e in events if e["refusal"] == REFUSAL_QUARTER_NOT_OPENED]
    assert named
    assert named[0]["plan_id"] == "q0630b"
    assert named[0]["soc_percent"] == 98.4
    assert named[0]["window_start"] and named[0]["window_end"]
    # The bare refusal of the safety decision stays, the named one is added.
    assert [e for e in events if e["refusal"] == "nothing_to_command"]
    gaps = [
        r
        for r in replay.coordinator.dispatch_gap_report
        if r["kind"] == "quarter_not_opened"
    ]
    assert gaps and gaps[0]["plan_id"] == "q0630b"
    assert not [c for c in live_surface.calls if float(c.data["value"]) < 0.0]


async def test_named_refusal_option_off_records_only_the_bare_token(
    hass: HomeAssistant,
    config_data: dict,
    source_entities: None,
    frank,
    live_surface: LiveSurface,
    monkeypatch,
) -> None:
    replay = await _replay(hass, config_data, frank, live_surface, monkeypatch)
    replay.coordinator.config = dataclasses.replace(
        replay.coordinator.config, named_refusal_no_open_quarter=False
    )
    await _sequence_to_0630_25(replay)
    refusals = [e["refusal"] for e in replay.coordinator._control_events]
    assert REFUSAL_QUARTER_NOT_OPENED not in refusals
    assert "nothing_to_command" in refusals
    assert not [
        r
        for r in replay.coordinator.dispatch_gap_report
        if r["kind"] == "quarter_not_opened"
    ]


async def test_variant_open_quarter_publication_first_at_boundary_is_admitted(
    hass: HomeAssistant,
    config_data: dict,
    source_entities: None,
    frank,
    live_surface: LiveSurface,
    monkeypatch,
) -> None:
    """AC-3 variant: the same open-quarter publication opens a row when it is first.

    So the 06:30:25 outcome is the run identity taken by the 06:30:05 publication,
    not the content of the row.
    """
    replay = await _replay(hass, config_data, frank, live_surface, monkeypatch)
    replay.soc(98.4)
    await replay.refresh(_at(6, 20), publication("06:30", 1, 0.29, "q0630"))
    await replay.refresh(_at(6, 30, 5), publication("06:30", 2, 0.387, "q0630b"))
    assert replay.quarter == "06:30"
    assert replay.plan_starts == ["06:30", "06:45"]


async def test_stage_a_hold_comes_from_carry_forward_not_headroom(
    hass: HomeAssistant,
    config_data: dict,
    source_entities: None,
    frank,
    live_surface: LiveSurface,
    monkeypatch,
) -> None:
    """AC-4: the run ends in ``carry_forward`` (execution.py:3144), not elsewhere.

    The window is moved past the carried run's ``window_end`` (the quantisation
    step shifted the campaign). The outcome of ``carry_forward`` itself carries
    ``ended == stage_a_hold`` with the carried run, which excludes the inference in
    ``decide`` (it only runs with ``carry_ended`` None); no ``no_soc_headroom``
    record exists, which excludes the upstream headroom decision.
    """
    replay = await _replay(hass, config_data, frank, live_surface, monkeypatch)
    replay.soc(99.2)
    await replay.refresh(_at(6, 20, 5), publication("06:30", 1, 0.29, "hold-a"))
    carried = replay.coordinator._carried
    assert carried is not None and carried.plan_id == "hold-a"
    assert not [o for o in replay.carry_forward_outcomes if o.ended]

    await replay.refresh(_at(6, 21, 44), publication("07:00", 1, 0.387, "hold-b"))

    ended = [o for o in replay.carry_forward_outcomes if o.ended]
    assert [o.ended for o in ended] == [EXECUTION_STOP_STAGE_A_HOLD]
    assert ended[0].ended_run == carried
    assert ended[0].carried is None
    assert replay.gap_reasons(CHARGE_NOT_STARTED_NO_SOC_HEADROOM) == []


async def test_published_grid_charge_target_opens_a_row(
    hass: HomeAssistant,
    config_data: dict,
    source_entities: None,
    frank,
    live_surface: LiveSurface,
    monkeypatch,
) -> None:
    replay = await _replay(hass, config_data, frank, live_surface, monkeypatch)
    _with_option(replay.coordinator, "open_row_for_published_grid_charge")
    seen = await _sequence_to_0630_25(replay)
    assert seen["after_0630_25"][0] == "06:30"


async def test_revision_within_soc_step_causes_no_stage_a_hold(
    hass: HomeAssistant,
    config_data: dict,
    source_entities: None,
    frank,
    live_surface: LiveSurface,
    monkeypatch,
) -> None:
    replay = await _replay(hass, config_data, frank, live_surface, monkeypatch)
    _with_option(replay.coordinator, "execution_carry_within_soc_step")
    assert replay.coordinator.config.execution_carry_within_soc_step is True
    replay.soc(99.2)
    await replay.refresh(_at(6, 20, 5), publication("06:30", 1, 0.29, "hold-a"))
    # One SoC step (0.4 %) of 22.8 kWh is 0.0912 kWh; 0.29 -> 0.37 is below it.
    assert SOC_STEP_PERCENT / 100.0 * CAPACITY_KWH > 0.37 - 0.29
    await replay.refresh(_at(6, 21, 44), publication("07:00", 1, 0.37, "hold-b"))
    assert EXECUTION_STOP_STAGE_A_HOLD not in [
        o.ended for o in replay.carry_forward_outcomes
    ]


async def test_revision_of_one_step_or_more_still_ends_the_run_with_option_on(
    hass: HomeAssistant,
    config_data: dict,
    source_entities: None,
    frank,
    live_surface: LiveSurface,
    monkeypatch,
) -> None:
    """The live flip 0.29 -> 0.387 kWh (0.097) is larger than one step of 22.8 kWh."""
    replay = await _replay(hass, config_data, frank, live_surface, monkeypatch)
    _with_option(replay.coordinator, "execution_carry_within_soc_step")
    replay.soc(99.2)
    await replay.refresh(_at(6, 20, 5), publication("06:30", 1, 0.29, "hold-a"))
    assert SOC_STEP_PERCENT / 100.0 * CAPACITY_KWH <= 0.387 - 0.29
    await replay.refresh(_at(6, 21, 44), publication("07:00", 1, 0.387, "hold-b"))
    assert EXECUTION_STOP_STAGE_A_HOLD in [
        o.ended for o in replay.carry_forward_outcomes
    ]


async def test_restart_after_stage_a_hold_is_not_refused_by_cooldown(
    hass: HomeAssistant,
    config_data: dict,
    source_entities: None,
    frank,
    live_surface: LiveSurface,
    monkeypatch,
) -> None:
    coordinator = await _coordinator(hass, config_data, frank, monkeypatch)
    _with_option(coordinator, "start_cooldown_after_stage_a_hold_exempt")
    assert coordinator.config.start_cooldown_after_stage_a_hold_exempt is True
    await _admitted(hass, coordinator, live_surface)
    await _started(hass, coordinator, live_surface, LATE_START)
    await _stop_run(
        hass,
        coordinator,
        live_surface,
        local(NORMAL, 10, 42),
        EXECUTION_STOP_STAGE_A_HOLD,
        STOP_SCOPE_ROW,
    )
    since = len(live_surface.calls)
    report = await _refresh(hass, coordinator, live_surface, local(NORMAL, 10, 43))
    _assert_started(hass, report, live_surface, since)


def test_constants_used_by_the_replay_exist() -> None:
    """The stop reasons the replay names are real constants (guards renames)."""
    assert EXECUTION_STOP_STAGE_A_HOLD == "stage_a_hold"
    assert EXECUTION_STOP_WINDOW_ENDED == "window_ended"
    assert NEXT_START > LATE_START


# --- P-2528: option open_row_for_published_grid_charge ---------------------------


def _frozen(plan_id: str, first: str, count: int, kwh: float, *, intent=None):
    """Return an admitted plan (the frozen schedule A) built from a synthetic target."""
    raw = publication(first, count, kwh, plan_id)
    if intent is not None:
        raw["intent"] = intent
    return admit_plan(parse_target(raw), run=None, now=_at(5, 50))


def _row_at(plan, moment):
    return None if plan is None else plan.row_covering(moment)


async def test_option_on_replay_each_quarter_opened_or_named_refusal(
    hass: HomeAssistant,
    config_data: dict,
    source_entities: None,
    frank,
    live_surface: LiveSurface,
    monkeypatch,
) -> None:
    """AC-2: with the option on every quarter has an opened row or a named refusal."""
    replay = await _replay(hass, config_data, frank, live_surface, monkeypatch)
    _with_option(replay.coordinator, "open_row_for_published_grid_charge")
    assert replay.coordinator.config.open_row_for_published_grid_charge is True
    seen = await _sequence_to_0630_25(replay)
    assert seen["after_0630_25"][0] == "06:30"
    named = set(replay.gap_reasons(CHARGE_NOT_STARTED_NO_SCHEDULE_ROW))
    # 06:30 opened a row at 06:30:25 (the earlier named refusals of that quarter are
    # history); 06:00 and 06:15 had no publication covering them: named refusal.
    assert {"06:00", "06:15"} <= named
    for quarter in ("06:00", "06:15", "06:30"):
        assert quarter in named or seen["after_0630_25"][0] == quarter


async def test_option_off_and_absent_give_the_same_replay(
    hass: HomeAssistant,
    config_data: dict,
    source_entities: None,
    frank,
    live_surface: LiveSurface,
    monkeypatch,
) -> None:
    """AC-1 (replay form): the default (False) is the pre-change behaviour."""
    replay = await _replay(hass, config_data, frank, live_surface, monkeypatch)
    assert replay.coordinator.config.open_row_for_published_grid_charge is False
    seen = await _sequence_to_0630_25(replay)
    assert seen["after_0630_25"] == [None, ["06:45"]]


NOW = _at(6, 30, 25)


@pytest.mark.parametrize("frozen", ["none", "other_quarter", "exec_row", "hold_row"])
@pytest.mark.parametrize("published", ["charge", "export", "hold", "no_cover"])
def test_ab_disagreement_matrix(frozen: str, published: str) -> None:
    """AC-5: frozen schedule A vs newer publication B, per combination.

    A and B are both ``admit_plan`` results of synthetic targets; the pure helper
    decides whether B opens a row where A has none (and only then).
    """
    if frozen == "none":
        a = None
    elif frozen == "other_quarter":
        a = _frozen("a", "06:45", 2, 0.3)
    elif frozen == "exec_row":
        a = _frozen("a", "06:30", 1, 0.3)
    else:  # a frozen hold: the row covering now carries no energy
        a = _frozen("a", "06:30", 1, 0.0)
    first = "06:45" if published == "no_cover" else "06:30"
    raw = publication(first, 1, 0.0 if published == "hold" else 0.4, "b", 2)
    if published == "export":
        raw["intent"] = EXECUTION_INTENT_NET_EXPORT
    result = admit_published_open_row(a, [raw], NOW)
    a_acts = a is not None and a.row_covering(NOW) is not None
    a_acts = a_acts and a.row_covering(NOW).executable
    b_charges = published == "charge"
    if a_acts:
        # A acts where B charges, holds or exports: A is never replaced here.
        assert result is None
    elif b_charges:
        # B acts where A has no executable row: one plan from B, same plan id.
        assert result is not None and result.plan_id == "b"
        assert result.row_covering(NOW).battery_kwh == pytest.approx(0.4)
    else:
        # B export / hold / not covering now: nothing is opened by this option.
        assert result is None


def test_ab_running_dispatch_and_quarter_decision_keep_frozen_row() -> None:
    """AC-5: a running A row keeps governing although B holds or exports."""
    a = _frozen("a", "06:30", 1, 0.3)
    for intent, kwh in (
        (EXECUTION_INTENT_HOLD, 0.0),
        (EXECUTION_INTENT_NET_EXPORT, 0.4),
    ):
        raw = publication("06:30", 1, kwh, "b", 2)
        raw["intent"] = intent
        assert admit_published_open_row(a, [raw], NOW) is None
    # A without a row, B charge, but the intent is not executable right now.
    raw = publication("06:30", 1, 0.4, "b", 2)
    assert (
        admit_published_open_row(None, [raw], NOW, executable_intents=frozenset())
        is None
    )
    # Newest revision wins when two targets cover now.
    old = publication("06:30", 1, 0.2, "b", 1)
    new = publication("06:30", 1, 0.4, "b", 3)
    got = admit_published_open_row(None, [old, new], NOW)
    assert got.row_covering(NOW).battery_kwh == pytest.approx(0.4)


def _published(intent: str, kwh: float):
    """Publication B for the 20:30 quarter, fresh at the refresh below."""
    raw = publication("20:30", 1, kwh, "pb", 2)
    raw["intent"] = intent
    raw["issued_at"] = _at(20, 20).isoformat()
    raw["stale_after"] = _at(23, 0).isoformat()
    return raw


def _hold_decision(_now=None):
    return QuarterDecision(
        start=_at(20, 30),
        action="hold",
        power_kw=0.0,
        reason=None,
        purchase_class=None,
        floor_kwh=1.0,
        plan_id="x",
    )


@pytest.mark.parametrize("decision", [None, "hold"])
@pytest.mark.parametrize("b", ["charge", "export", "hold"])
@pytest.mark.parametrize("a", ["none", "charge"])
@pytest.mark.parametrize("running", [False, True])
@pytest.mark.parametrize("option_on", [False, True])
async def test_ab_disagreement_through_refresh_and_tick(
    hass: HomeAssistant,
    config_data: dict,
    source_entities: None,
    frank,
    live_surface: LiveSurface,
    option_on: bool,
    running: bool,
    a: str,
    b: str,
    decision: str | None,
) -> None:
    """AC-5 and AC-6 through the real refresh and the real tick.

    A is the frozen schedule (none, or an executable 20:30 charge row), B the newer
    publication for the same quarter (charge, export or hold), with a live dispatch
    (``running``) or without, and with or without a hold quarter decision. The plan
    the dispatch layer sees after the refresh is the observable of who governs; the
    tick and its writes show what is executed. Every write is checked against the
    cutoff configured in the test config and against the forbidden registers.
    """
    from custom_components.alpha_ems_manager.alphaess_device import (
        DISPATCH_CUTOFF_SOC,
        NUMBER_DISCHARGE_CUTOFF_SOC,
    )

    c = await owned_live_charge(hass, config_data, frank, live_surface)
    configured_cutoff = float(hass.states.get(NUMBER_DISCHARGE_CUTOFF_SOC).state)
    if option_on:
        c.config = dataclasses.replace(
            c.config, open_row_for_published_grid_charge=True
        )
    if not running:
        c._applied_setpoint_kw = None
    if a == "charge":
        install(c, quarter_at(20, 30, battery=2.0, authorised=2.0))
    else:
        c._plan = None
        c._quarter = None
    intent = {
        "charge": EXECUTION_INTENT_GRID_CHARGE,
        "export": EXECUTION_INTENT_NET_EXPORT,
        "hold": EXECUTION_INTENT_HOLD,
    }[b]
    raw = _published(intent, 0.0 if b == "hold" else 0.4)

    async def live_targets(now, view, published_before=()):
        return [raw]

    c._async_live_targets = live_targets
    if decision == "hold":
        c.current_quarter_decision = _hold_decision
    seen: list = []
    sent: list = []
    original_dispatch = c._async_dispatch
    original_send = c._async_send_locked

    async def dispatch(control, now, *args, **kwargs):
        plan = c._plan
        seen.append(None if plan is None else (plan.plan_id, plan.rows[0].battery_kwh))
        return await original_dispatch(control, now, *args, **kwargs)

    async def send(steps, **kwargs):
        sent.extend(steps)
        return await original_send(steps, **kwargs)

    c._async_dispatch = dispatch
    c._async_send_locked = send
    refresh_moment = _at(20, 30, 25)
    live_surface.at(refresh_moment)
    await refresh_at(c, refresh_moment)
    await hass.async_block_till_done()
    tick = _at(20, 30, 40)
    live_surface.at(tick)
    await c._async_physical_tick(tick)
    await hass.async_block_till_done()

    (governing,) = seen
    if a == "charge" and b == "charge":
        # The newer publication governs the open quarter in both option states.
        assert governing == ("pb", 0.4)
    elif a == "charge":
        # A acts where B holds or exports: A keeps its row, option or not.
        assert governing is not None and governing[0] != "pb"
        assert governing[1] == pytest.approx(2.0)
    elif option_on and b == "charge":
        # B acts where A has no row: one row from that single target.
        assert governing == ("pb", 0.4)
    else:
        # Option off, or B is no executable charge (export never opens a row).
        assert governing is None

    if a == "charge" and b == "charge" and decision is None:
        assert c._tick_outcome.reason == "within_deadband"
        assert len(sent) == 1
    elif a == "charge" and b == "charge":
        assert c._tick_outcome.reason == "stopped_quarter_decision_hold"
    else:
        assert c._tick_outcome.reason == "dispatch_not_active"
        assert sent == []
    if c._tick_outcome.reason == "stopped_quarter_decision_hold":
        # Non-vacuous: this scenario writes, so the cutoff guard really runs.
        cutoffs = [s.value for s in sent if s.entity_id == DISPATCH_CUTOFF_SOC]
        assert cutoffs
    for step in sent:
        assert not any(r in step.entity_id.lower() for r in ("0712", "084f", "0850"))
        if step.entity_id == DISPATCH_CUTOFF_SOC:
            assert float(step.value) >= configured_cutoff


def _note_codes(soc, capacity, row_kwh=0.29):
    """Run the real no-schedule-row note on doubles; return the recorded codes."""
    start = _at(6, 0)
    row = SimpleNamespace(
        start=start,
        end=start + timedelta(minutes=15),
        action=ACTION_CHARGE,
        not_executable=None,
        battery_kwh=row_kwh,
    )
    notes: list = []
    me = SimpleNamespace(
        lp_plan_view=lambda: SimpleNamespace(
            plan=SimpleNamespace(steps=(object(),)), anchor=start
        ),
        config=SimpleNamespace(allow_grid_charging=True, battery_capacity_kwh=capacity),
        _note_charge_not_started=lambda *a: notes.append(a),
        _read_soc_percent=lambda: soc,
    )
    original = coord_mod.plan_to_quarter_rows
    coord_mod.plan_to_quarter_rows = lambda *_a, **_k: (row,)
    try:
        coord_mod.AlphaEmsCoordinator._note_planned_charge_without_row(me, _at(6, 5))
    finally:
        coord_mod.plan_to_quarter_rows = original
    return [n[0] for n in notes]


def test_planned_charge_on_full_battery_is_named_no_soc_headroom() -> None:
    """AC-1: 98.8 % of 22.8 kWh leaves 0.27 kWh, under the row and under 1.0 kWh."""
    assert _note_codes(98.8, CAPACITY_KWH) == [CHARGE_NOT_STARTED_NO_SOC_HEADROOM]


def test_planned_charge_with_headroom_is_named_no_schedule_row() -> None:
    """AC-2: ample headroom keeps the old code."""
    assert _note_codes(50.0, CAPACITY_KWH) == [CHARGE_NOT_STARTED_NO_SCHEDULE_ROW]


@pytest.mark.parametrize(
    ("soc", "capacity"),
    [(None, CAPACITY_KWH), (98.8, None), (98.8, 0), (98.8, -1.0)],
)
def test_unknown_soc_or_capacity_is_named_no_schedule_row(soc, capacity) -> None:
    """AC-3: without both figures the battery counts as able to take the row."""
    assert _note_codes(soc, capacity) == [CHARGE_NOT_STARTED_NO_SCHEDULE_ROW]
