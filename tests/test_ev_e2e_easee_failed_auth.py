"""End-to-end EV live path when the simulated Easee refuses the authorization.

Reuses the simulated charger, fake clock and harness of ``test_ev_e2e_easee``.
The charger ignores every ``start`` and stays ``awaiting_authorization``. The
real runner (``ShadowRunner._write_ev``) and the real writer run every cycle.

What is pinned, end to end:

* the release limit: one ``start`` per off->on write cycle (``resume_sent`` in
  ``easee_write``), however many cycles follow;
* the failure reason: after ``EV_TAKEOVER_CONFIRM_S`` the planned-release check
  of the runner sets ``ev_planned_release_failure`` (the value the diagnostics
  ``ev_write.planned_release_failure`` key shows). The code the check also puts
  on ``ev_write.last_result`` is overwritten by the limit write of the same
  cycle, so the marker is the one place the reason is visible;
* one message: the marker is set exactly once and stays, the charge-now switch
  reason ``ev_takeover_failure`` stays empty, and no Home Assistant persistent
  notification is created.

The issue names P-2188 as the source of the reason and the limit. P-2188 (#4434)
is about charge-now in trial mode; the release limit comes from #4435 and the
reason from #4438, which this file therefore pins.
"""

from __future__ import annotations

from datetime import timedelta
from unittest.mock import MagicMock

from custom_components.alpha_ems_manager.easee_write import (
    EV_TAKEOVER_CONFIRM_S,
    UNCHANGED,
    WRITTEN,
)

from . import test_ev_e2e_easee as _base
from .test_ev_e2e_easee import CHARGE_KW, CYCLE, Clock, Harness, SimEasee

# Re-export the fixtures of the base module under the same names.
charger = _base.charger
clock = _base.clock

#: The releases the writer may send per off->on write cycle (``resume_sent``).
RELEASE_LIMIT = 1
#: The reason code the runner sets (``ems_runner._ev_planned_release_check``);
#: the integration has no named constant for it.
AUTHORIZATION_REQUIRED = "authorization_required"
#: Well past the confirmation window, so a retry would have shown up.
CYCLES = 3 * int(timedelta(seconds=EV_TAKEOVER_CONFIRM_S) / CYCLE) + 10


class Trace:
    """What the user-facing outputs said after every cycle."""

    def __init__(self) -> None:
        self.markers: list[str | None] = []
        self.details: list[str | None] = []
        self.takeover: list[str | None] = []
        self.starts: list[int] = []


def _run(
    charger: SimEasee, clock: Clock, monkeypatch, *, refuse: bool = True
) -> tuple[Harness, Trace, MagicMock]:
    notify = MagicMock()
    monkeypatch.setattr(
        "homeassistant.components.persistent_notification.async_create", notify
    )
    charger.refuse_authorization = refuse
    charger.plugged = True
    h = Harness(charger, clock)
    trace = Trace()
    for _ in range(CYCLES):
        h.cycle(CHARGE_KW)
        result = h.runner.ev_write.last_result
        trace.markers.append(h.runner.ev_planned_release_failure)
        trace.details.append(None if result is None else result.detail)
        trace.takeover.append(h.runner.ev_takeover_failure)
        trace.starts.append(len(charger.services("action_command")))
    return h, trace, notify


def test_refused_authorization_stops_at_the_release_limit(
    charger: SimEasee, clock: Clock, monkeypatch
) -> None:
    h, trace, _ = _run(charger, clock, monkeypatch)
    # AC-2: far more cycles than the limit, still only the limit in releases,
    # also after the failure was detected.
    assert len(h.statuses) == CYCLES > RELEASE_LIMIT
    assert charger.services("action_command") == ["action_command"] * RELEASE_LIMIT
    assert trace.starts[0] == RELEASE_LIMIT
    assert set(trace.starts) == {RELEASE_LIMIT}
    assert set(h.statuses) == {"awaiting_authorization"}
    assert not charger.authorized
    # The limit is written and not re-sent every cycle.
    assert charger.services("set_charger_dynamic_limit")
    assert h.runner.ev_write.last_result.status in {WRITTEN, UNCHANGED}


def test_refused_authorization_status_carries_the_reason(
    charger: SimEasee, clock: Clock, monkeypatch
) -> None:
    h, trace, _ = _run(charger, clock, monkeypatch)
    # AC-1: the runner, fed only by the simulated charger, ends with the reason.
    assert h.runner.ev_planned_release_failure == AUTHORIZATION_REQUIRED
    # Not before the confirmation window has passed since the release.
    window = int(timedelta(seconds=EV_TAKEOVER_CONFIRM_S) / CYCLE)
    assert trace.markers[0] is None
    first = trace.markers.index(AUTHORIZATION_REQUIRED)
    assert first == window
    # It stays for every later cycle although last_result is overwritten.
    assert set(trace.markers[first:]) == {AUTHORIZATION_REQUIRED}


def test_refused_authorization_gives_exactly_one_status_message(
    charger: SimEasee, clock: Clock, monkeypatch
) -> None:
    _, trace, _ = _run(charger, clock, monkeypatch)
    # AC-3: the marker changes exactly once (None -> authorization_required);
    # no second message appears: the write result never reports a failure and
    # the charge-now switch reason is never used for the planned path.
    changes = [
        (before, after)
        for before, after in zip([None, *trace.markers], trace.markers, strict=False)
        if before != after
    ]
    assert changes == [(None, AUTHORIZATION_REQUIRED)]
    assert set(trace.details) <= {None}
    assert set(trace.takeover) == {None}


def test_accepted_authorization_sets_no_failure_reason(
    charger: SimEasee, clock: Clock, monkeypatch
) -> None:
    """Counter-proof: the same run with a charger that accepts the start."""
    h, trace, _ = _run(charger, clock, monkeypatch, refuse=False)
    assert charger.authorized
    assert h.statuses[-1] == "charging"
    assert charger.services("action_command") == ["action_command"]
    assert set(trace.markers) == {None}
    assert AUTHORIZATION_REQUIRED not in trace.details


def test_refused_authorization_creates_no_persistent_notification(
    charger: SimEasee, clock: Clock, monkeypatch
) -> None:
    _, _, notify = _run(charger, clock, monkeypatch)
    # AC-4: nothing reached the notification helper, and the simulated charger
    # (which rejects any non-easee domain) saw no persistent_notification call.
    notify.assert_not_called()
    assert {c[0] for c in charger.calls} <= {
        "action_command",
        "set_charger_dynamic_limit",
    }
