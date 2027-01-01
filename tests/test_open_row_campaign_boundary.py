"""Quarter-boundary row after a grid-charge campaign that ends on the boundary.

Synthetic replay of the 2027-01-01 sequence (rounded values only); **test only, no
production change**. A campaign covers 12:00-12:30; its stop is written at 12:30:05;
the publication of the 12:30 quarter (2.375 kWh) arrives 5 s later, then 12:45
(0.343 kWh) and 13:00 (2.375 kWh) follow.

**What the replay shows (it does NOT reproduce ``no_schedule_row`` for 12:30).**
The replay harness (``Replay``) never gets a charge authorised: every tick answers
``dispatch_not_active`` and no charge power is written, in every case below. What
it does show per quarter is whether a schedule row covers it:

* Option ``open_row_for_published_grid_charge`` OFF (today's default): the boundary
  refresh leaves no row, the publication of 12:30 arriving 10 s later opens the 12:30
  row by itself (a fresh schedule takes the first publication), 12:45 has NO row
  (named ``quarter_not_opened``, no ``no_schedule_row`` is filed) and 13:00 opens.
* Option ON: the same, except that 12:45 also opens a row (no refusal filed).
* New option ``open_row_after_campaign_boundary`` (P-2769/P-2770): strict xfail
  asserting that no quarter is left unopened.
"""

from __future__ import annotations

from datetime import timedelta
from types import SimpleNamespace

import pytest
from homeassistant.core import HomeAssistant

from custom_components.alpha_ems_manager import coordinator as coord_mod
from custom_components.alpha_ems_manager.const import (
    ACTION_CHARGE,
    CHARGE_NOT_STARTED_NO_SCHEDULE_ROW,
)
from tests.tariff_fixtures import confirmed_tariffs  # noqa: F401

from .test_beta24_live_charge import LiveSurface
from .test_quarter_transition_grid_charge_near_full import (
    Replay,
    _at,
    _with_option,
    publication,
)
from .test_quarter_transition_grid_charge_near_full import _replay as _base_replay

pytestmark = pytest.mark.usefixtures("control_surface", "confirmed_tariffs")


@pytest.fixture
def live_surface(hass: HomeAssistant, control_surface: None) -> LiveSurface:
    return LiveSurface(hass)


OPEN_ROW_OPTION = "open_row_for_published_grid_charge"
NEW_OPTION = "open_row_after_campaign_boundary"


class BoundaryReplay(Replay):
    """The LP plan view plans a charge for 12:30, 12:45 and 13:00."""

    def _lp_plan_says_charge(self, monkeypatch) -> None:
        coordinator = self.coordinator
        rows = []
        for hour, minute in ((12, 30), (12, 45), (13, 0)):
            start = _at(hour, minute)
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
            with monkeypatch.context() as scoped:
                scoped.setattr(coordinator, "lp_plan_view", lambda: view)
                scoped.setattr(
                    coord_mod, "plan_to_quarter_rows", lambda *_a, **_k: tuple(rows)
                )
                original(now)

        monkeypatch.setattr(
            coordinator, "_note_planned_charge_without_row", note_with_lp_view
        )


async def _replay(hass, config_data, frank, surface, monkeypatch, option=None):
    base = await _base_replay(hass, config_data, frank, surface, monkeypatch)
    replay = BoundaryReplay(hass, base.coordinator, surface, monkeypatch)
    if option:
        _with_option(replay.coordinator, option)
    return replay


async def _sequence(replay: BoundaryReplay, surface) -> dict:
    """Replay 12:00-13:00; return, per refresh, the open quarter and schedule rows."""
    seen: dict = {}
    replay.soc(60.0)
    await replay.refresh(_at(12, 0), publication("12:00", 2, 2.375, "q1200"))
    await replay.refresh(_at(12, 15, 5), publication("12:15", 1, 2.375, "q1215"))
    # The campaign's last row ends at 12:30: the boundary refresh has only the old
    # plan, the stop is written at 12:30:05 (no run is armed in this harness).
    seen["tick_1230"] = await replay.tick(_at(12, 30))
    await replay.refresh(_at(12, 30, 5), publication("12:00", 2, 2.375, "q1200"))
    seen["boundary"] = [replay.quarter, replay.plan_starts]
    await replay.refresh(_at(12, 30, 10), publication("12:30", 1, 2.375, "q1230"))
    seen["after_1230"] = [replay.quarter, replay.plan_starts]
    await replay.refresh(_at(12, 45), publication("12:45", 1, 0.343, "q1245"))
    seen["after_1245"] = [replay.quarter, replay.plan_starts]
    await replay.refresh(_at(13, 0), publication("13:00", 1, 2.375, "q1300"))
    seen["after_1300"] = [replay.quarter, replay.plan_starts]
    seen["charge_writes"] = [
        c for c in surface.calls if "value" in c.data and float(c.data["value"]) < 0.0
    ]
    return seen


def _unopened(replay: BoundaryReplay) -> list[str]:
    return sorted(
        r["quarter_start"][11:16]
        for r in replay.coordinator.dispatch_gap_report
        if r["kind"] == "quarter_not_opened"
    )


async def test_option_off_pins_todays_boundary_sequence(
    hass, config_data, source_entities, frank, live_surface, monkeypatch
) -> None:
    """AC-1/AC-3 (observed): 12:30 row opens from the delayed publication, 12:45 not."""
    replay = await _replay(hass, config_data, frank, live_surface, monkeypatch)
    assert replay.coordinator.config.open_row_for_published_grid_charge is False
    seen = await _sequence(replay, live_surface)
    assert seen["tick_1230"] == "awaiting_boundary_refresh"
    assert seen["boundary"] == [None, []]
    assert seen["after_1230"] == ["12:30", ["12:30"]]
    assert seen["after_1245"] == [None, []]  # 0.343 kWh quarter: no row
    assert seen["after_1300"] == ["13:00", ["13:00"]]  # 2.375 kWh quarter opens
    assert seen["charge_writes"] == []  # the harness authorises no charge at all
    assert replay.gap_reasons(CHARGE_NOT_STARTED_NO_SCHEDULE_ROW) == []
    assert _unopened(replay) == ["12:45"]


async def test_existing_option_on_pins_observation(
    hass, config_data, source_entities, frank, live_surface, monkeypatch
) -> None:
    """AC-2/AC-3 (observed): the existing option also opens the 12:45 row.

    Rows open for 12:30, 12:45 and 13:00 and nothing is refused; no charge power is
    written (the harness authorises none, also with the option off).
    """
    replay = await _replay(
        hass, config_data, frank, live_surface, monkeypatch, OPEN_ROW_OPTION
    )
    assert replay.coordinator.config.open_row_for_published_grid_charge is True
    seen = await _sequence(replay, live_surface)
    assert seen["after_1230"] == ["12:30", ["12:30"]]
    assert seen["after_1245"] == ["12:45", ["12:45"]]
    assert seen["after_1300"] == ["13:00", ["13:00"]]
    assert seen["charge_writes"] == []
    assert replay.gap_reasons(CHARGE_NOT_STARTED_NO_SCHEDULE_ROW) == []
    assert _unopened(replay) == []


@pytest.mark.xfail(strict=True, reason="option built by P-2769/P-2770")
async def test_new_option_leaves_no_quarter_unopened(
    hass, config_data, source_entities, frank, live_surface, monkeypatch
) -> None:
    """AC-4: with the new option every quarter opens; P-2770 removes the marker."""
    replay = await _replay(
        hass, config_data, frank, live_surface, monkeypatch, NEW_OPTION
    )
    seen = await _sequence(replay, live_surface)
    assert seen["after_1230"] == ["12:30", ["12:30"]]
    assert seen["after_1245"] == ["12:45", ["12:45"]]
    assert seen["after_1300"] == ["13:00", ["13:00"]]
    assert _unopened(replay) == []
