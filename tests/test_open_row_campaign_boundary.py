"""Quarter-boundary row after a grid-charge campaign that ends on the boundary.

Synthetic replay of the 2027-01-01 sequence (rounded values only); **test only, no
production change**. A charge campaign with ``window_end`` 12:30 runs through a real
armed run (``owned_live_charge``), so a charge power really is written at 12:25.

**The trigger.** Stage A's horizon starts at ``elapsed + 1``: a solve made after the
12:30:00 boundary starts at 12:45 and cannot contain the open 12:30 quarter. So the
only publication after the boundary is the 12:45 one (0.343 kWh); the 12:30 quarter
(2.375 kWh) exists only in the LP plan view (patched in as the diagnostics showed).
The refresh at 12:30:07 (``_refresh_executing_quarter``) clears the quarter and files
``no_schedule_row`` for 12:30; the run stops at 12:30:10 (``quarter_expired``).

**Observed today (pinned).**

* Existing option ``open_row_for_published_grid_charge`` OFF: no 12:30 row, no charge
  written after the boundary, ``no_schedule_row`` for 12:30. 12:45 (0.343 kWh) opens
  a row at 12:45:05 but writes no charge.
* Existing option ON: the identical 12:30 and 12:45 outcome. No publication covers
  the open 12:30 quarter, because the horizon of every solve after the boundary
  starts at ``elapsed + 1`` (12:45).
* New option ``open_row_after_campaign_boundary`` (P-2769/P-2770): the wanted
  result (12:30 row opened from the LP row, a charge written, no refusal). The
  harness stops the run at 12:30:05 first, as production did.

**13:00 (2.375 kWh): not reproducible.** Production delivered 1.541 of 2.375 kWh at
13:00. This replay stops the run at 12:30:10 and does not model production's
fallback / new-campaign path that charged at 13:00, so no 13:00 outcome is asserted.
"""

from __future__ import annotations

from datetime import timedelta
from types import SimpleNamespace

import pytest
from homeassistant.core import HomeAssistant

from custom_components.alpha_ems_manager import coordinator as coord_mod
from custom_components.alpha_ems_manager.alphaess_adapter import read_snapshot
from custom_components.alpha_ems_manager.alphaess_device import DISPATCH_POWER
from custom_components.alpha_ems_manager.const import (
    ACTION_CHARGE,
    CHARGE_NOT_STARTED_NO_SCHEDULE_ROW,
    EXECUTION_STOP_QUARTER_EXPIRED,
    STOP_SCOPE_CAMPAIGN,
)
from tests.tariff_fixtures import confirmed_tariffs  # noqa: F401

from .conftest import BATTERY_SOC
from .forecast_helpers import refresh_at
from .test_beta24_live_charge import LiveSurface, owned_live_charge
from .test_beta27_quarter_execution import install, quarter_at
from .test_quarter_transition_grid_charge_near_full import (
    _at,
    _with_option,
    publication,
)

pytestmark = pytest.mark.usefixtures("control_surface", "confirmed_tariffs")

OPEN_ROW_OPTION = "open_row_for_published_grid_charge"
NEW_OPTION = "open_row_after_campaign_boundary"


@pytest.fixture
def live_surface(hass: HomeAssistant, control_surface: None) -> LiveSurface:
    return LiveSurface(hass)


def _pub(first: str, kwh: float, plan_id: str):
    raw = publication(first, 1, kwh, plan_id)
    raw["issued_at"] = _at(11, 50).isoformat()
    raw["stale_after"] = _at(15, 0).isoformat()
    return raw


class Boundary:
    """An armed charge run replayed across the 12:30 and 12:45 boundaries."""

    def __init__(self, hass, coordinator, surface, monkeypatch) -> None:
        self.hass = hass
        self.c = coordinator
        self.surface = surface
        self.published: list = []
        self.sent: list = []
        self.wire: list = []
        self.tick_reasons: dict[str, str] = {}
        self.state: dict[str, tuple] = {}
        self._lp_view(monkeypatch)

        async def live_targets(now, view, published_before=()):
            return list(self.published)

        coordinator._async_live_targets = live_targets
        original = coordinator._async_send_locked

        async def send(steps, **kwargs):
            self.sent.extend((s.entity_id, s.value) for s in steps)
            return await original(steps, **kwargs)

        coordinator._async_send_locked = send
        original_execute = coord_mod.async_execute

        async def execute(hass_, steps, *args, **kwargs):
            # Everything that reaches the device, including the start the quarter
            # refresh sends (that path does not go through ``_async_send_locked``).
            self.wire.extend((s.entity_id, s.value) for s in steps)
            return await original_execute(hass_, steps, *args, **kwargs)

        monkeypatch.setattr(coord_mod, "async_execute", execute)

    def _lp_view(self, monkeypatch) -> None:
        """The LP plan view holds a charge row for 12:30 and 12:45."""
        c = self.c
        rows = []
        for hour, minute in ((12, 30), (12, 45)):
            start = _at(hour, minute)
            rows.append(
                SimpleNamespace(
                    start=start,
                    end=start + timedelta(minutes=15),
                    action=ACTION_CHARGE,
                    not_executable=None,
                    battery_kwh=2.375,
                    grid_authorised_kwh=2.375,
                    grid_export_target_kwh=0.0,
                    grid_export_caused_kwh=0.0,
                    desired_grid_kw=9.5,
                )
            )
        view = SimpleNamespace(
            plan=SimpleNamespace(steps=(object(),)), anchor=rows[0].start
        )

        def scoped_view(method):
            def wrapped(*args, **kwargs):
                with monkeypatch.context() as scoped:
                    scoped.setattr(c, "lp_plan_view", lambda: view)
                    scoped.setattr(
                        coord_mod,
                        "plan_to_quarter_rows",
                        lambda *_a, **_k: tuple(rows),
                    )
                    return method(*args, **kwargs)

            return wrapped

        for name in ("_note_planned_charge_without_row", "_lp_charge_row_covering"):
            monkeypatch.setattr(c, name, scoped_view(getattr(c, name)))

    def _snapshot(self) -> tuple:
        quarter = self.c._quarter
        plan = self.c._plan
        return (
            None if quarter is None else quarter.quarter_start.strftime("%H:%M"),
            [] if plan is None else [r.start.strftime("%H:%M") for r in plan.rows],
        )

    async def refresh(self, key: str, moment, *publications: dict) -> None:
        self.published = list(publications)
        self.surface.at(moment)
        await refresh_at(self.c, moment)
        await self.hass.async_block_till_done()
        self.state[key] = self._snapshot()

    async def tick(self, key: str, moment) -> None:
        self.surface.at(moment)
        await self.c._async_physical_tick(moment)
        await self.hass.async_block_till_done()
        self.tick_reasons[key] = self.c._tick_outcome.reason

    def charge_writes(self) -> int:
        return len(
            [1 for entity, value in self.sent if entity == DISPATCH_POWER and value < 0]
        )

    def wire_charge_writes(self) -> int:
        return len(
            [1 for entity, value in self.wire if entity == DISPATCH_POWER and value < 0]
        )

    def gap_quarters(self) -> list[str]:
        return sorted(
            r["quarter_start"][11:16]
            for r in self.c.dispatch_gap_report
            if r["kind"] == "charge_not_started"
            and r["reason"] == CHARGE_NOT_STARTED_NO_SCHEDULE_ROW
        )


async def _sequence(hass, config_data, frank, surface, monkeypatch, option=None):
    c = await owned_live_charge(hass, config_data, frank, surface)
    if option:
        _with_option(c, option)
    run = Boundary(hass, c, surface, monkeypatch)
    # The campaign's plan: one executable charge row up to window_end 12:30.
    install(c, quarter_at(12, 15, battery=2.0, authorised=2.0))
    await run.tick("t1225", _at(12, 25))
    run.before_boundary = run.charge_writes()
    await run.tick("t1230", _at(12, 30))
    if option == NEW_OPTION:
        # Production order of 2027-01-01: the campaign stop (quarter_expired,
        # campaign scope) landed at 12:30:05, before the boundary refresh. The
        # harness would only stop the run after that refresh, so stop it here.
        stop_at = _at(12, 30, 5)
        surface.at(stop_at)
        await run.c._async_stop_dispatch(
            stop_at,
            read_snapshot(hass),
            EXECUTION_STOP_QUARTER_EXPIRED,
            scope=STOP_SCOPE_CAMPAIGN,
        )
        await hass.async_block_till_done()
    run.wire_before_1230_refresh = run.wire_charge_writes()
    # 12:30:07: the only publication now starts at 12:45 (elapsed + 1).
    await run.refresh("r1230", _at(12, 30, 7), _pub("12:45", 0.343, "q1245"))
    run.after_1230_refresh = run.charge_writes()
    run.wire_after_1230_refresh = run.wire_charge_writes()
    await run.tick("t1230b", _at(12, 30, 10))
    await run.refresh("r1245", _at(12, 45, 5), _pub("12:45", 0.343, "q1245"))
    await run.tick("t1245", _at(12, 45, 20))
    run.after_1245 = run.charge_writes()
    return run


def _assert_observed_today(run: Boundary) -> None:
    # Non-vacuous: the campaign really wrote a charge power before the boundary.
    assert run.before_boundary >= 1
    assert run.tick_reasons["t1225"] == "power_written"
    assert run.tick_reasons["t1230"] == "awaiting_boundary_refresh"
    # 12:30: no row covers the quarter, the run stops, nothing is charged after it.
    assert run.state["r1230"] == (None, ["12:45"])
    assert run.tick_reasons["t1230b"] == "stopped_quarter_expired"
    assert run.after_1230_refresh == run.before_boundary == run.charge_writes()
    assert "12:30" in run.gap_quarters()
    # 12:45 (0.343 kWh): the row opens at 12:45:05 and writes no charge.
    assert run.state["r1245"] == ("12:45", ["12:45"])
    assert run.tick_reasons["t1245"] == "within_deadband"
    assert run.after_1245 == run.before_boundary
    # 13:00 is not asserted: not reproducible (see the module docstring).


async def test_option_off_boundary_charge_row_missing_no_schedule_row(
    hass, config_data, source_entities, frank, live_surface, monkeypatch
) -> None:
    """AC-1/AC-3: today the 12:30 quarter has no row and is named no_schedule_row."""
    run = await _sequence(hass, config_data, frank, live_surface, monkeypatch)
    assert run.c.config.open_row_for_published_grid_charge is False
    _assert_observed_today(run)


async def test_existing_option_on_does_not_cover_this_sequence(
    hass, config_data, source_entities, frank, live_surface, monkeypatch
) -> None:
    """AC-2/AC-3: the existing option changes nothing here.

    After the 12:30 boundary no publication covers the open 12:30 quarter: the
    horizon of every solve starts at ``elapsed + 1`` (12:45). The 12:30 and 12:45
    outcome is identical to the option-off case.
    """
    run = await _sequence(
        hass, config_data, frank, live_surface, monkeypatch, OPEN_ROW_OPTION
    )
    assert run.c.config.open_row_for_published_grid_charge is True
    _assert_observed_today(run)


async def test_new_option_opens_the_boundary_row_and_charges(
    hass, config_data, source_entities, frank, live_surface, monkeypatch
) -> None:
    """AC-4: the wanted result (option built by P-2770)."""
    run = await _sequence(
        hass, config_data, frank, live_surface, monkeypatch, NEW_OPTION
    )
    assert run.state["r1230"][0] == "12:30"
    # The refresh starts a new charge run for 12:30 from the LP row (1.3 kW here:
    # the synthetic house and PV leave that much for the grid).
    assert run.wire_after_1230_refresh > run.wire_before_1230_refresh
    assert "12:30" not in run.gap_quarters()
    # 12:45 follows its publication.
    assert run.state["r1245"] == ("12:45", ["12:45"])
    assert run.tick_reasons["t1245"] == "within_deadband"


async def _guarded_boundary(
    hass,
    config_data,
    frank,
    surface,
    monkeypatch,
    *,
    soc=None,
    end_at="stop",
    abandoned=False,
):
    """The new-option sequence up to the 12:30:07 refresh, with one guard changed.

    ``end_at``: ``"stop"`` keeps the record of the real campaign stop at 12:30:05,
    ``None`` removes it, a datetime replaces it.
    """
    c = await owned_live_charge(hass, config_data, frank, surface)
    _with_option(c, NEW_OPTION)
    run = Boundary(hass, c, surface, monkeypatch)
    install(c, quarter_at(12, 15, battery=2.0, authorised=2.0))
    await run.tick("t1225", _at(12, 25))
    if soc is not None:
        hass.states.async_set(BATTERY_SOC, str(soc), {"unit_of_measurement": "%"})
    await run.tick("t1230", _at(12, 30))
    stop_at = _at(12, 30, 5)
    surface.at(stop_at)
    await c._async_stop_dispatch(
        stop_at,
        read_snapshot(hass),
        EXECUTION_STOP_QUARTER_EXPIRED,
        scope=STOP_SCOPE_CAMPAIGN,
    )
    if end_at != "stop":
        c._last_campaign_end_at = end_at
    if abandoned:
        c._abandoned_quarters.append(_at(12, 30).isoformat())
    await run.refresh("r1230", _at(12, 30, 7), _pub("12:45", 0.343, "q1245"))
    return run


async def test_new_option_full_battery_admits_no_row(
    hass, config_data, source_entities, frank, live_surface, monkeypatch
) -> None:
    """AC-3: a full battery admits no row; no_soc_headroom is the recorded reason."""
    run = await _guarded_boundary(
        hass, config_data, frank, live_surface, monkeypatch, soc=100
    )
    assert run.state["r1230"] == (None, ["12:45"])
    reasons = [g["reason"] for g in run.c.dispatch_gap_report]
    assert "no_soc_headroom" in reasons


@pytest.mark.parametrize(
    "guard",
    [
        "no_campaign_end",
        "campaign_end_too_old",
        "campaign_end_before_quarter",
        "abandoned_quarter",
    ],
)
async def test_new_option_guards_refuse_the_boundary_row(
    hass, config_data, source_entities, frank, live_surface, monkeypatch, guard
) -> None:
    """AC-4: each guard alone keeps today's outcome (no row for 12:30)."""
    end_at = {
        "no_campaign_end": None,
        "campaign_end_too_old": _at(12, 31, 30),
        "campaign_end_before_quarter": _at(12, 29, 0),
    }.get(guard, "stop")
    run = await _guarded_boundary(
        hass,
        config_data,
        frank,
        live_surface,
        monkeypatch,
        end_at=end_at,
        abandoned=guard == "abandoned_quarter",
    )
    assert run.state["r1230"] == (None, ["12:45"])
