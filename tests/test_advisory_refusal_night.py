"""Option ``named_refusal_no_open_quarter`` (#5100): night comparison and readers.

The named refusal is a diagnostic. The same synthetic quarter sequence (the
replay of ``test_quarter_transition_grid_charge_near_full``: 22.8 kWh battery,
grid_charge targets of 0.29 / 0.387 kWh, no quarter opens) is run with the option
on and off: the executed rows, the reserve and the inverter write sequence must
be identical.
"""

from __future__ import annotations

import dataclasses
import re
from pathlib import Path

import pytest
from homeassistant.core import HomeAssistant

from custom_components.alpha_ems_manager.const import (
    DEFAULT_NAMED_REFUSAL_NO_OPEN_QUARTER,
    REFUSAL_QUARTER_NOT_OPENED,
)
from tests.tariff_fixtures import confirmed_tariffs  # noqa: F401

from .test_beta24_live_charge import LiveSurface
from .test_quarter_transition_grid_charge_near_full import (
    _replay,
    _sequence_to_0630_25,
    live_surface,  # noqa: F401
)

pytestmark = pytest.mark.usefixtures("control_surface", "confirmed_tariffs")

COMPONENT = Path(__file__).parents[1] / "custom_components" / "alpha_ems_manager"


async def _run(hass, config_data, frank, surface, monkeypatch, *, option: bool):
    replay = await _replay(hass, config_data, frank, surface, monkeypatch)
    replay.coordinator.config = dataclasses.replace(
        replay.coordinator.config, named_refusal_no_open_quarter=option
    )
    await _sequence_to_0630_25(replay)
    coordinator = replay.coordinator
    plan = coordinator._plan
    return {
        "writes": [(c.service, c.data) for c in surface.calls],
        "rows": [(r.start, r.end, r.battery_kwh) for r in plan.rows],
        "reserve": getattr(plan, "reserve", None),
        "quarter": coordinator._quarter,
        "carried": coordinator._carried.plan_id,
        "named": [
            e
            for e in coordinator._control_events
            if e["refusal"] == REFUSAL_QUARTER_NOT_OPENED
        ],
    }


@pytest.mark.parametrize("option", [True, False])
async def test_night_option_on_equals_option_off(
    hass: HomeAssistant,
    config_data: dict,
    source_entities: None,
    frank,
    live_surface: LiveSurface,  # noqa: F811
    monkeypatch,
    option: bool,
) -> None:
    """AC-2: executed rows, reserve and write sequence do not depend on the option.

    One run per option value (a second coordinator cannot share the test's hass);
    both are held to the same pinned outcome, so they are equal to each other.
    """
    assert DEFAULT_NAMED_REFUSAL_NO_OPEN_QUARTER is True
    out = await _run(hass, config_data, frank, live_surface, monkeypatch, option=option)
    assert out["writes"] == []  # nothing reached the inverter, either way
    assert [(r[0].strftime("%H:%M"), r[2]) for r in out["rows"]] == [("06:45", 0.387)]
    assert out["reserve"] is None
    assert out["quarter"] is None
    assert out["carried"] == "q0645"
    assert bool(out["named"]) is option


def test_readers_of_the_bare_tokens_ignore_the_additional_one() -> None:
    """AC-5: every reader of the bare tokens in custom_components is listed here.

    The new reason is added next to them, never substituted, so a reader that
    matches the old token still sees it. Readers are the places that *compare*
    with a token (``==``, ``in``, ``.get``); the rest only define or write it.
    """
    pattern = re.compile(
        r"no_commands|legacy_charge_arm_not_executable|"
        r"REFUSE_NO_COMMANDS|REASON_NO_COMMANDS|SKIP_LEGACY_CHARGE_ARM_NOT_EXECUTABLE"
    )
    hits: dict[str, int] = {}
    for path in sorted(COMPONENT.rglob("*.py")):
        count = len(pattern.findall(path.read_text(encoding="utf-8")))
        if count:
            hits[path.name] = count
    # A new reader of these tokens must be reviewed against ``quarter_not_opened``.
    assert set(hits) <= {
        "const.py",
        "coordinator.py",
        "safety.py",
        "actuator.py",
    }, hits
    # None of those compares an event ``refusal`` for equality with a token in a
    # way that the additional record can break: the consumer of the control event
    # trail (``steering_status``) only reads ``branch == "start"`` events.
    steering = (COMPONENT / "steering_status.py").read_text(encoding="utf-8")
    assert 'event.get("branch") != "start"' in steering
    assert not pattern.search(steering)
