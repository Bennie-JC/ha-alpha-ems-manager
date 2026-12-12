"""beta.49: what a campaign start line is entitled to say.

A Trading Log renders one sentence when execution physically begins:

    Verkopen gestart —> 4.52 kWh —> economische verkoop

Neither figure in it existed. The ``started`` event carried ``planned_kwh``, which is
the *creation* snapshot -- frozen when the campaign opened, and immutable, so it is
the right number for the plan-created line and the wrong one here. The execution
target frozen at first activation, ``_campaign_frozen_target_kwh``, was published
nowhere at all: at terminal it is recoverable as realised plus shortfall, but at
``started`` there is no shortfall yet.

And no classification was captured at first execution. ``classification_at_creation``
is the wrong instant, ``final_classification`` is the terminal-time live value, and
the live value legitimately moves -- a campaign spanning two admitted plans reads one
category and then another under one unchanged instance id. Rendering either would
make a historical line change its own meaning afterwards.

Two additive fields, publication-only. Nothing else in this release.
"""

from __future__ import annotations

from typing import Any

import pytest
from homeassistant.core import callback

from custom_components.alpha_ems_manager.const import (
    EVENT_CAMPAIGN_LIFECYCLE,
    LIFECYCLE_KIND_STARTED,
)


@pytest.fixture
def lifecycle_events(hass) -> list[dict[str, Any]]:
    """Record every lifecycle event, in fire order."""
    seen: list[dict[str, Any]] = []

    @callback
    def _record(event: Any) -> None:
        seen.append(event.data)

    hass.bus.async_listen(EVENT_CAMPAIGN_LIFECYCLE, _record)
    return seen


def _started(events: list[dict[str, Any]]) -> dict[str, Any]:
    """Return the single ``started`` payload, insisting there is exactly one."""
    starts = [e for e in events if e.get("kind") == LIFECYCLE_KIND_STARTED]
    assert len(starts) == 1, [e.get("kind") for e in events]
    return starts[0]


def test_no_decision_path_reads_the_start_payload_fields() -> None:
    """**Structural.** Publication-only means publication-only."""
    import pathlib

    import custom_components.alpha_ems_manager.coordinator as module

    names = ("classification_at_start", "_campaign_classification_at_start")
    root = pathlib.Path(module.__file__).parent
    for path in root.glob("*.py"):
        if path.name == "coordinator.py":
            continue
        source = path.read_text(encoding="utf-8")
        for name in names:
            assert name not in source, (path.name, name)
